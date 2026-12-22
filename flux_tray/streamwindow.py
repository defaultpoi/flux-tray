"""The playlist window of a session (docs/STREAM-PLAN.md, M3), without GTK or mpv: which address or file of mpv's playlist is
which episode of the title that was clicked, and what the window of `ahead` and `behind` needs done to mpv's list.
`ui/following.py` runs it (it asks the provider for the episodes and `playback.py` puts them in mpv)."""

import threading


class StreamSession:
    """What one click on a title of Watch started, a stream or a file. In memory only: an address may carry a lifetime and needs
    its headers, so what mpv's playlist holds is not kept (STATUS.md)."""

    def __init__(self, key):
        self.key = key
        self.addresses = {}  # the address or file path mpv was given -> the id of the episode it plays (not the provider's: the version picked for the screen)
        self.skipped = set()  # ids of episodes left out of the list: a browser window was asked for, or the provider failed; not asked again by this session
        self.lock = threading.Lock()  # guards the two flags below
        self.running = False  # a thread is making the window
        self.again = False  # the window was asked for again while it was being made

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


def plan_window(entries, known, ahead, behind):
    """What mpv's playlist needs for a window of `ahead` entries after the one that plays and `behind` before it, both leaving
    the playing one out. `entries` is `playback.mpv_playlist()`'s answer and `known` the session's {address: episode id}: an
    entry that is not the session's is neither counted nor removed. None when the entry mpv is on is not the session's (mpv
    plays something else, or nothing). Else {'remove': the addresses of the entries before the playing one beyond the `behind`
    nearest to it (none when `behind` is None), 'missing': how many entries are to be appended so that `ahead` follow the
    playing one (none when there are as many already, or more, as after a *previous*), 'last': the id of the episode of the
    last entry that is the session's, the playing one when none follows}."""
    current = next((i for i, entry in enumerate(entries) if entry['current']), None)
    if current is None or entries[current]['filename'] not in known:
        return None
    before = [entry['filename'] for entry in entries[:current] if entry['filename'] in known]
    after = [entry['filename'] for entry in entries[current + 1:] if entry['filename'] in known]
    remove = [] if behind is None else before[:max(0, len(before) - behind)]
    return {'remove': remove, 'missing': max(0, ahead - len(after)), 'last': known[(after or [entries[current]['filename']])[-1]]}
