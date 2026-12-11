"""A TMDb and an OMDb on this computer for the tests, and the owner's own samples (docs/samples/) as what TMDb answers.

`load_samples()` gives the answers of the run of tools/tmdb_samples.py, by path without its query. The samples were cut
down to be read (a list longer than two items ends with a string like "... 18 more"), which is what the code under test
has to tolerate anyway: a string where a result should be is not a title.
"""
import json
import pathlib
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SAMPLES = pathlib.Path(__file__).resolve().parent.parent / 'docs' / 'samples' / 'tmdb-2026-12-01.txt'


def load_samples():
    """{path: the JSON TMDb answered} from the owner's sample file, e.g. '/3/movie/550' or '/4/list/8721821'."""
    parts = re.split(r'^=== GET (.*)\n=== .*\n', SAMPLES.read_text(), flags=re.MULTILINE)
    return {urllib.parse.urlsplit(parts[i]).path: json.loads(parts[i + 1]) for i in range(1, len(parts), 2)}


class FakeApi:
    """A server on 127.0.0.1 that answers what `routes` say and records what was asked.

    `routes` maps a path to what is answered: JSON (a dict or list, HTTP 200) or a function(query, headers) giving
    (status, body, headers) where body is JSON or bytes. A path that is not there is a 404. `requests` is the list of
    (path, {param: value}, {header: value}) in the order they came."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.requests = []
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parts = urllib.parse.urlsplit(self.path)
                query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
                headers = {k.lower(): v for k, v in self.headers.items()}
                api.requests.append((parts.path, query, headers))
                route = api.routes.get(parts.path)
                if route is None:
                    status, body, extra = 404, {'success': False, 'status_code': 34}, {}
                elif callable(route):
                    status, body, extra = route(query, headers)
                else:
                    status, body, extra = 200, route, {}
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                for name, value in extra.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._server.daemon_threads = True
        self.base = f'http://127.0.0.1:{self._server.server_address[1]}'
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(5)

    @property
    def v3(self):
        return self.base + '/3'

    @property
    def v4(self):
        return self.base + '/4'

    def asked(self, path):
        """[(query, headers)] of the requests for `path`."""
        return [(q, h) for p, q, h in self.requests if p == path]


def result(kind, ident, title, date='2024-05-01', vote=7.0, votes=100, genre_ids=(18,), poster='/p.jpg', language=None):
    """One result of trending or of a list, as TMDb gives it (only what the code reads, with the names TMDb uses).
    `language` is its `original_language`; None leaves the field out."""
    name = {'title' if kind == 'movie' else 'name': title}
    when = {'release_date' if kind == 'movie' else 'first_air_date': date}
    spoken = {'original_language': language} if language else {}
    return {'media_type': kind, 'id': ident, **name, **when, 'vote_average': vote, 'vote_count': votes,
            'genre_ids': list(genre_ids), 'poster_path': poster, 'overview': f'About {title}.', **spoken}


def without_markers(data):
    """`data` without the "... 18 more" strings that the samples were cut down with (real TMDb never sends them), for code
    that, unlike the library's, does not tolerate them."""
    if isinstance(data, list):
        return [without_markers(x) for x in data if not (isinstance(x, str) and re.fullmatch(r'\.\.\. \d+ more', x))]
    if isinstance(data, dict):
        return {k: without_markers(v) for k, v in data.items()}
    return data
