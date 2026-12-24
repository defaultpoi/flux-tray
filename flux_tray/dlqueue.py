"""The download queue the media code shares (episodes now; podcast episodes and saved songs later).

Jobs run one at a time on one worker thread, which starts when there is a job and ends when there is none. A job is
a key (what the rows look it up by), a function and, optionally, a group (the source, podcast or playlist it belongs
to, so that all of its jobs can be cancelled at once). The queue knows nothing of what a job downloads, of GTK or of
the files: the job does the work and its own clean-up; the queue keeps who waits, who runs and who failed, and says
when that changed (`on_change`, called on whichever thread changed it: a widget hands it to the main loop).

What it promises: whatever a job raises, or whatever `describe_error` or `on_change` raise, ends that job and never
the worker, so the jobs behind it still run (the old queue was wedged for good by one clean-up that raised). If the
worker is lost to a fault of the queue's own, the job it was on is failed and the next `enqueue` starts another.
"""

import collections
import threading

from .log import _log


DownloadJob = collections.namedtuple('DownloadJob', 'key run group', defaults=(None,))
DownloadJob.__doc__ = """`run(control)` does the download and returns when it is done; it raises to fail, and should stop
soon after `control.cancelled()` turns true (raising, or returning, either is fine)."""


def _describe(error):
    return f'{error.__class__.__name__}: {error}'[:300].rstrip(': ')


class DownloadControl:
    """What a running job is given."""

    def __init__(self, queue, key, cancel):
        self._queue, self._key, self._cancel, self._shown = queue, key, cancel, 0  # (a job starts at 0 %)

    def cancelled(self):
        return self._cancel.is_set()

    def progress(self, done, total):
        """Sets the percent (0 to 100, 0 while the total is unknown); the queue says so only when the number changed."""
        percent = max(0, min(100, int(done * 100 / total))) if total else 0
        if percent != self._shown:
            self._shown = percent
            self._queue._update(self._key, {'percent': percent})

    def set(self, **fields):
        """Adds fields to the job's state, which stay there while it runs (a file that can be played while it grows, say)."""
        self._queue._update(self._key, fields)


class DownloadQueue:
    def __init__(self, describe_error=_describe, on_change=None):
        """`describe_error(exception)` is the line a failed row shows; `on_change()` is told after every change."""
        self._describe, self._on_change = describe_error, on_change
        self._cond = threading.Condition()
        self._pending = []  # DownloadJob, next first
        self._current = None  # (job, cancel Event) of the job that runs
        self._status = {}  # key -> {'state': 'queued' | 'downloading' | 'failed', ...}, kept for a failed one until it is forgotten
        self._jobs = {}  # key -> the DownloadJob that `_status[key]` is about
        self._thread = None

    # ---- what the rows ask ------------------------------------------------------

    def state(self, key):
        """A copy of the state of a key, or None when it is neither queued, running nor failed."""
        with self._cond:
            status = self._status.get(key)
            return dict(status) if status else None

    def states(self):
        with self._cond:
            return {key: dict(status) for key, status in self._status.items()}

    def queued(self):
        """The keys waiting, the next first."""
        with self._cond:
            return [job.key for job in self._pending]

    def busy(self):
        with self._cond:
            return bool(self._pending or self._current)

    def wait_idle(self, timeout=None):
        """Waits until nothing is queued or running; False if `timeout` seconds passed first."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._pending and self._thread is None, timeout)

    # ---- what changes it --------------------------------------------------------

    def enqueue(self, jobs, front=False):
        """Queues jobs at the back, or at the front in the order given. A key already waiting, or running and not
        cancelled, is left as it is. A failed one is tried again. Returns the keys that were queued."""
        worker = None
        with self._cond:
            taken = {job.key for job in self._pending}
            if self._current and not self._current[1].is_set():
                taken.add(self._current[0].key)
            fresh = []
            for job in jobs:
                if job.key not in taken:
                    taken.add(job.key)
                    fresh.append(job)
            if not fresh:
                return []
            self._pending = fresh + self._pending if front else self._pending + fresh
            for job in fresh:
                self._jobs[job.key] = job
                if not (self._current and self._current[0].key == job.key):  # (a cancelled one still winding down keeps its state)
                    self._status[job.key] = {'state': 'queued'}
            if self._thread is None:
                self._thread = worker = threading.Thread(target=self._work, name='dlqueue', daemon=True)
        try:
            self._changed()  # before the worker runs, so that `queued` is told before `downloading`
        finally:
            if worker:
                worker.start()
        return [job.key for job in fresh]

    def cancel_keys(self, keys, wait=0):
        """Drops the queued jobs of `keys` and tells a running one of them to stop (see `_cancel`)."""
        keys = set(keys)
        return self._cancel(lambda job: job.key in keys, wait)

    def cancel_group(self, group, wait=0):
        """The same for every job of `group`, and a failed one of it is forgotten."""
        return self._cancel(lambda job: job.group == group, wait)

    def drop_waiting(self, groups=None):
        """Drops every job that waits (with `groups`, only those of these groups); the one that runs is left to finish
        (cancelling it would throw away what it has), and a failed one stays on the list. Returns how many were dropped."""
        with self._cond:
            if groups is None:
                dropped, self._pending = self._pending, []
            else:
                wanted = set(groups)
                dropped = [job for job in self._pending if job.group in wanted]
                self._pending = [job for job in self._pending if job.group not in wanted]
            for job in dropped:
                if not (self._current and self._current[0].key == job.key):  # (the one that runs is settled by `_run`)
                    self._status.pop(job.key, None)
                    self._jobs.pop(job.key, None)
        if dropped:
            self._changed()
        return len(dropped)

    def forget(self, key):
        """Takes a failed job off the list; a queued or running one is not touched."""
        with self._cond:
            if (self._status.get(key) or {}).get('state') != 'failed':
                return
            del self._status[key]
            self._jobs.pop(key, None)
        self._changed()

    def _cancel(self, matches, wait):
        """Returns True when no job that was asked to stop is still running: at once, or within `wait` seconds (a job
        cancelling its own kind never waits for itself). The running job is told, it is not killed: it stops when it looks."""
        with self._cond:
            dropped = [job for job in self._pending if matches(job)]
            self._pending = [job for job in self._pending if not matches(job)]
            for key, job in list(self._jobs.items()):
                if matches(job) and (job in dropped or self._status.get(key, {}).get('state') == 'failed'):
                    if job not in dropped:
                        dropped.append(job)
                    if not (self._current and self._current[0].key == key):  # (the one that runs is settled by `_run`)
                        self._status.pop(key, None)
                        self._jobs.pop(key, None)
            running = self._current
            hit = running is not None and matches(running[0])
            if hit:
                running[1].set()
        if dropped or hit:
            self._changed()
        if not hit:
            return True
        if wait and threading.current_thread() is not self._thread:
            with self._cond:
                return self._cond.wait_for(lambda: self._current is not running, wait)
        return False

    # ---- the worker -------------------------------------------------------------

    def _update(self, key, fields):
        with self._cond:
            status = self._status.get(key)
            if not status or status['state'] != 'downloading':
                return
            status.update(fields)
        self._changed()

    def _changed(self):
        if self._on_change:
            try:
                self._on_change()
            except Exception as error:  # a widget that cannot be updated is not a reason to stop downloading
                _log(f'download queue: on_change raised {error!r}')

    def _work(self):
        try:
            while True:
                with self._cond:
                    if not self._pending:
                        self._thread = None  # in the same hold as the look at the queue: nothing is queued unseen
                        self._cond.notify_all()
                        return
                    job = self._pending.pop(0)
                    cancel = threading.Event()
                    self._current = (job, cancel)
                    self._status[job.key] = {'state': 'downloading', 'percent': 0}
                    self._jobs[job.key] = job
                self._changed()
                self._run(job, cancel)
        finally:
            with self._cond:  # only when the thread is leaving without having emptied the queue: the next job must be able to start another
                if self._thread is threading.current_thread():
                    if self._current:
                        self._status[self._current[0].key] = {'state': 'failed', 'error': 'the download was stopped'}
                    self._thread = None
                    self._current = None
                    self._cond.notify_all()

    def _run(self, job, cancel):
        failure = None
        try:
            job.run(DownloadControl(self, job.key, cancel))
        except BaseException as error:  # this job ends, not the queue behind it (nor does a SystemExit end the worker)
            if not cancel.is_set():  # (one that was told to stop and raised is a stop, not a failure)
                try:
                    failure = {'state': 'failed', 'error': self._describe(error)}
                except Exception:
                    failure = {'state': 'failed', 'error': _describe(error)}
        with self._cond:
            waiting = any(queued.key == job.key for queued in self._pending)
            if waiting:
                self._status[job.key] = {'state': 'queued'}  # asked for again while it was winding down
            elif failure:
                self._status[job.key] = failure
            else:
                self._status.pop(job.key, None)
                self._jobs.pop(job.key, None)
            self._current = None
            self._cond.notify_all()
        self._changed()
