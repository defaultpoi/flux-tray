"""The playlist window of a session (docs/STREAM-PLAN.md, M3), without GTK or mpv: which address or file of mpv's playlist is
which episode of the title that was clicked, and what the window of `ahead` and `behind` needs done to mpv's list.
`ui/following.py` runs it (it asks the provider for the episodes and `playback.py` puts them in mpv)."""

import threading
import uuid

LISTED = 'flux://'  # an entry listed by name, whose stream is looked up when mpv comes near it (entries.lua)


class StreamSession:
    """What one click on a title of Watch started, a stream or a file. In memory only: an address may carry a lifetime and needs
    its headers, so what mpv's playlist holds is not kept (STATUS.md)."""

    def __init__(self, key):
        self.key = key
        self.addresses = {}  # the address or file path mpv was given -> the id of the episode it plays (not the provider's: the version picked for the screen)
        self.skipped = set()  # ids of episodes left out of the list: a browser window was asked for, or the provider failed; not asked again by this session
        self.token = uuid.uuid4().hex[:12]
        self.given = set()  # listed addresses whose stream (or why there is none) mpv has been told
        self.names = {}  # season -> {episode number: TMDb's name for it}
        self.lock = threading.Lock()  # guards the two flags below
        self.running = False  # a thread is making the window
        self.again = False  # the window was asked for again while it was being made

    def listed(self, episode_id):
        """The address an episode is listed under before its stream is known: the same each time it is asked."""
        return f'{LISTED}{self.token}/{uuid.uuid5(uuid.NAMESPACE_URL, str(episode_id)).hex[:12]}'

    def add(self, address, episode_id):
        self.addresses[address] = episode_id

    def forget(self, address):
        self.addresses.pop(address, None)

    def episode_of(self, address):
        """The id of the episode that mpv plays at this address, or None for an address that is not this session's."""
        return self.addresses.get(address)

    def asked_for(self):
        """The ids of the episodes that the session has put in mpv's list or left out (the ones the window does not take again)."""
        return set(self.addresses.values()) | self.skipped


def current_entry(entries, known):
    """The address of the entry mpv is on when it is one of the session's (`known` is its {address: episode id}), else None:
    mpv plays something else, or nothing."""
    address = next((entry['filename'] for entry in entries if entry['current']), None)
    return address if address in known else None


def plan_season(entries, known, episodes, skipped):
    """What mpv's playlist needs to hold the whole season of the episode that plays, with the nearest episode before that
    season and the nearest after it, so that *previous* and *next* cross into another one. `entries` is
    `playback.mpv_playlist()`'s answer, `episodes` the title's in watching order and `skipped` the ids that cannot be put
    in. None when the entry mpv is on is not the session's. Else {'remove': the addresses of the session's entries that do
    not belong (never the playing one), 'missing': the ids still to put in, those after the playing one first, then those
    before it, the nearest first}."""
    playing = current_entry(entries, known)
    order = [e['id'] for e in episodes]
    if playing is None or known[playing] not in order:
        return None
    at = order.index(known[playing])
    season = [i for i, e in enumerate(episodes) if e['season'] == episodes[at]['season']]
    wanted = [order[i] for i in season if order[i] not in skipped or i == at]
    before = next((i for i in reversed(order[:season[0]]) if i not in skipped), None)
    after = next((i for i in order[season[-1] + 1:] if i not in skipped), None)
    wanted = [i for i in (before, *wanted, after) if i is not None]
    addresses = [entry['filename'] for entry in entries if entry['filename'] in known]
    present = {known[address] for address in addresses}
    here = wanted.index(order[at])
    return {'remove': [a for a in addresses if a != playing and known[a] not in wanted],
            'missing': [i for i in wanted[here + 1:] + wanted[:here][::-1] if i not in present]}


def entry_to_stand_before(entries, known, order, episode_id):
    """The address of the first of the session's entries whose episode comes after `episode_id` in `order`: an entry of
    that episode belongs before it. None when there is none: it belongs at the end."""
    place = order.index(episode_id)
    return next((entry['filename'] for entry in entries
                 if known.get(entry['filename']) in order and order.index(known[entry['filename']]) > place), None)
