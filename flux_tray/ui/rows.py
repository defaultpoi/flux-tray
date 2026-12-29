"""What the media lists of the popup share: the marker colours of a row, how an error and a time ahead read in one, taking
a list's rows down, and the hover's content (poster, rating, plot)."""

import threading

from ..gi_env import GLib, Gdk, GdkPixbuf, Gtk
from ..network import request_failed
from ..providers import NoProvider

MEDIA_MARKER_COLORS = {'ready': '#2e8b57', 'busy': '#d08000', 'failed': '#c0392b', 'idle': '#808080', 'playing': '#2980b9'}
KIND_TAGS = {'movie': ('MOVIE', '#b35900'), 'series': ('SERIES', '#1c5fa8')}  # amber and blue, dark enough on the popup's white


def kind_tag(kind):
    """The tag that starts the second line of a title's row in Find, Track and Seen: `MOVIE` in amber or `SERIES` in blue,
    bold and small, as the markup of a Gtk.Label. A library type of `movie` is a movie, anything else (`tv`, `series`) a series."""
    word, color = KIND_TAGS['movie' if kind == 'movie' else 'series']
    return f'<span foreground="{color}" weight="bold" size="small">{word}</span>'


def media_accordion_height():
    """How tall the Movies accordion is when it is open, and the Podcasts and Music ones: half the screen. One number, so
    that the three stay as tall as each other."""
    try:
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        screen_height = monitor.get_geometry().height
    except Exception:
        screen_height = 1080
    return int(screen_height * 0.5)


def screen_geometry():
    """The primary monitor's rectangle."""
    display = Gdk.Display.get_default()
    return (display.get_primary_monitor() or display.get_monitor(0)).get_geometry()


def place_beside(popup, window, height):
    """Moves `window` to the left of the popup (towards the centre of the screen), its top level with the popup's and
    `height` pixels of it on the screen. Returns the popup's width, which is the window's."""
    main_x, main_y = popup.get_position()
    width = popup.get_size()[0]
    geo = screen_geometry()
    x = max(main_x - width - 12, geo.x)  # 12 px from the popup
    y = max(main_y, geo.y)
    if y + height > geo.y + geo.height:
        y = geo.y + geo.height - height
    window.move(x, y)
    return width


def describe_media_error(error):
    """A source's failure as one line for its row: a driver's own message as it is
    (a ValueError, or no driver), anything else with the kind of error."""
    message = str(error).strip()
    if isinstance(error, (NoProvider, ValueError)) and message:
        return message[:300]
    return f'{error.__class__.__name__}: {message}'[:300].rstrip(': ')


def create_metadata_tooltip(meta, footer=None):
    """Create a custom tooltip widget with poster image and metadata.
    Layout: top-left image, top-right details, bottom plot (full width).
    Returns a Gtk.Box widget or None if no metadata."""
    if not meta:
        return None

    # Main vertical container: top section (horizontal), bottom plot (full width)
    main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    main_box.set_margin_start(8)
    main_box.set_margin_end(8)
    main_box.set_margin_top(6)
    main_box.set_margin_bottom(6)

    # Top horizontal section: image on left, details on right
    top_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    top_box.set_valign(Gtk.Align.START)

    # Poster image (top-left, 200px max width)
    imdb_id = meta.get('imdb_id')
    tmdb_id = meta.get('tmdb_id')
    title = meta.get('title') or meta.get('Title')
    poster_path = None
    if title:
        from ..posters import get_cached_poster
        poster_path = get_cached_poster(title, imdb_id=imdb_id, tmdb_id=tmdb_id)

    if poster_path:
        try:
            image = Gtk.Image()
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(poster_path)
            # Scale to reasonable width (200px max)
            if pixbuf.get_width() > 200:
                pixbuf = pixbuf.scale_simple(200, int(200 * pixbuf.get_height() / pixbuf.get_width()), GdkPixbuf.InterpType.BILINEAR)
            image.set_from_pixbuf(pixbuf)
            image.set_halign(Gtk.Align.START)
            image.set_valign(Gtk.Align.START)
            top_box.pack_start(image, False, False, 0)
        except Exception:
            pass
    else:
        # Fallback: load from URL in background (for cases where poster not yet cached)
        poster_url = meta.get('poster') or meta.get('Poster')
        imdb_id = meta.get('imdb_id')
        tmdb_id = meta.get('tmdb_id')
        title_for_key = meta.get('title') or meta.get('Title')
        if poster_url and poster_url != 'N/A' and title_for_key:
            try:
                image = Gtk.Image()
                image.set_halign(Gtk.Align.START)
                image.set_valign(Gtk.Align.START)
                # Load poster asynchronously in background
                def load_poster():
                    try:
                        import urllib.request
                        from ..posters import POSTER_USER_AGENT, _save_poster_data, _parse_title_year, _make_key
                        ua = POSTER_USER_AGENT
                        req = urllib.request.Request(poster_url, headers={'User-Agent': ua})
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            data = resp.read()
                        # Save to poster cache for future use
                        clean_title, year = _parse_title_year(title_for_key)
                        media_type = 'movie'  # default, the key is only used if no imdb/tmdb id
                        cache_key = f'tmdb:{tmdb_id}' if tmdb_id else f'imdb:{imdb_id}' if imdb_id else _make_key(clean_title, year, media_type)
                        _save_poster_data(data, poster_url, cache_key)
                        loader = GdkPixbuf.PixbufLoader()
                        loader.write(data)
                        loader.close()
                        pixbuf = loader.get_pixbuf()
                        # Scale to reasonable width (200px max)
                        if pixbuf.get_width() > 200:
                            pixbuf = pixbuf.scale_simple(200, int(200 * pixbuf.get_height() / pixbuf.get_width()), GdkPixbuf.InterpType.BILINEAR)
                        GLib.idle_add(image.set_from_pixbuf, pixbuf)
                    except Exception:
                        request_failed()
                        GLib.idle_add(image.set_from_icon_name, 'image-missing', Gtk.IconSize.DIALOG)
                threading.Thread(target=load_poster, daemon=True).start()
                top_box.pack_start(image, False, False, 0)
            except Exception:
                pass

    # Details on the right (top-right)
    details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    details_box.set_valign(Gtk.Align.START)
    details_box.set_hexpand(True)

    # Title + year
    title = meta.get('title') or meta.get('Title')
    year = meta.get('year') or meta.get('Year')
    if title:
        year_str = f" ({year})" if year else ''
        # Escape title for markup (e.g., "Law & Order" -> "Law & Order")
        escaped_title = GLib.markup_escape_text(title)
        title_label = Gtk.Label(label=f'{title}{year_str}')
        title_label.set_markup(f'<b><span size="large">{escaped_title}{year_str}</span></b>')
        title_label.set_xalign(0)
        title_label.set_line_wrap(True)
        title_label.set_max_width_chars(60)
        title_label.set_margin_bottom(8)  # empty row below title
        details_box.pack_start(title_label, False, False, 0)

    # Helper to add a field row
    def add_field(label_text, value_text):
        if value_text is None or value_text == '' or value_text == 'N/A':
            return
        field_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        field_box.set_margin_top(1)
        field_box.set_margin_bottom(1)
        label = Gtk.Label(label=label_text)
        label.set_xalign(0)
        label.get_style_context().add_class('menu-text')
        label.set_markup(f'<b>{GLib.markup_escape_text(label_text)}</b>')
        value = Gtk.Label(label=value_text)
        value.set_xalign(0)
        value.set_line_wrap(True)
        value.set_max_width_chars(50)
        field_box.pack_start(label, False, False, 0)
        field_box.pack_start(value, True, True, 0)
        details_box.pack_start(field_box, False, False, 0)

    # Ratings: combine rating + votes on same line
    imdb_rating = meta.get('imdb_rating') or meta.get('imdbRating')
    imdb_votes = meta.get('imdb_votes') or meta.get('imdbVotes')
    if imdb_rating is not None and imdb_rating != 'N/A':
        rating_str = f'{imdb_rating:.1f}/10'
        if imdb_votes and imdb_votes != 'N/A':
            rating_str += f' ({imdb_votes} votes)'
        add_field('IMDb', rating_str)

    tmdb_rating = meta.get('tmdb_rating') or meta.get('tmdbRating')
    tmdb_votes = meta.get('tmdb_votes') or meta.get('tmdbVotes')
    if tmdb_rating is not None and tmdb_rating != 'N/A':
        rating_str = f'{tmdb_rating:.1f}/10'
        if tmdb_votes and tmdb_votes != 'N/A':
            rating_str += f' ({tmdb_votes} votes)'
        add_field('TMDb', rating_str)

    metascore = meta.get('metascore') or meta.get('Metascore')
    if metascore is not None and metascore != 'N/A':
        add_field('Metascore', f'{metascore}/100')

    # Ratings from OMDB (Rotten Tomatoes, etc.) - exclude IMDb/TMDb/Metacritic since shown above
    ratings = meta.get('ratings') or meta.get('Ratings')
    if ratings:
        for r in ratings:
            if isinstance(r, dict) and r.get('Source') and r.get('Value'):
                source = r['Source']
                if source not in ('Internet Movie Database', 'Metacritic'):
                    add_field(source, r['Value'])

    # Fields to display (excluding: production countries, production companies, imdb id, tmdb id, homepage, status, spoken languages, source, plot)
    field_mappings = [
        ('Type', ['type', 'Type']),
        ('Genre', ['genre', 'Genre']),
        ('Runtime', ['runtime', 'Runtime']),
        ('Released', ['released', 'Released']),
        ('Language', ['language', 'Language']),
        ('Country', ['country', 'Country']),
        ('Awards', ['awards', 'Awards']),
        ('Director', ['director', 'Director']),
        ('Writer', ['writer', 'Writer']),
        ('Actors', ['actors', 'Actors']),
        ('Tagline', ['tagline']),
        ('Total Seasons', ['total_seasons', 'totalSeasons']),
        ('Total Episodes', ['total_episodes', 'totalEpisodes']),
        ('Budget', ['budget']),
        ('Box Office', ['box_office']),
    ]

    # Find value from any of the possible keys
    for display_label, keys in field_mappings:
        value = None
        for key in keys:
            value = meta.get(key)
            if value is not None and value != '':
                break
        if value is not None:
            # Format lists/arrays
            if isinstance(value, list):
                if value and isinstance(value[0], dict):
                    value = ', '.join(str(v.get('name', v)) for v in value)
                else:
                    value = ', '.join(str(v) for v in value)
            # Format numbers
            elif isinstance(value, float):
                value = f'{value:.1f}'
            # Skip null/empty/N/A
            elif value == '' or value == 'null' or value == 'N/A':
                continue

            # Limit writers to first 1, actors to first 3
            if display_label == 'Writer':
                parts = [p.strip() for p in str(value).split(',')]
                value = parts[0] if parts else str(value)
            elif display_label == 'Actors':
                parts = [p.strip() for p in str(value).split(',')]
                value = ', '.join(parts[:3]) if parts else str(value)

            add_field(display_label, str(value))

    top_box.pack_start(details_box, True, True, 0)
    main_box.pack_start(top_box, False, False, 0)

    # Plot: full-width at bottom (below both image and details)
    plot_value = None
    for key in ['overview', 'Plot']:
        v = meta.get(key)
        if v is not None and v != '' and v != 'N/A':
            plot_value = v
            break

    if plot_value:
        plot_label = Gtk.Label(label=str(plot_value))
        plot_label.set_line_wrap(True)
        plot_label.set_max_width_chars(80)
        plot_label.set_xalign(0)
        plot_label.set_yalign(0)
        plot_label.set_margin_top(8)
        plot_label.set_margin_bottom(4)
        plot_label.get_style_context().add_class('menu-text')
        main_box.pack_start(plot_label, False, False, 0)

    if footer:  # where the data comes from (the library's TMDb notice), small, under all the rest
        footer_label = Gtk.Label(label=footer)
        footer_label.set_line_wrap(True)
        footer_label.set_max_width_chars(80)
        footer_label.set_xalign(0)
        footer_label.set_margin_top(6)
        footer_label.get_style_context().add_class('menu-text')
        footer_label.get_style_context().add_class('dim-label')
        main_box.pack_start(footer_label, False, False, 0)

    main_box.show_all()
    return main_box


def _destroy_rows(listbox):
    """Destroys the rows of a list, so that nothing of them outlives it (see LibraryAccordion.dispose)."""
    if listbox is not None:
        for row in listbox.get_children():
            row.destroy()
