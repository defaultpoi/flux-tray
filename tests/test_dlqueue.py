import threading
import time
import unittest
from unittest import mock

from facade import rt


WAIT = 10  # seconds a test gives a thread before it calls it stuck


def job(key, run=None, group=None):
    return rt.DownloadJob(key, run or (lambda control: None), group)


class Gate:
    """A job that holds still until the test lets it go: says when it started, and what it was told meanwhile."""

    def __init__(self, notices_cancel=True):
        self.started, self.release, self.saw_cancel = threading.Event(), threading.Event(), []
        self.notices_cancel = notices_cancel

    def __call__(self, control):
        self.started.set()
        while not self.release.wait(0.01):
            if self.notices_cancel and control.cancelled():
                self.saw_cancel.append(True)
                return
        self.saw_cancel.append(control.cancelled())


class QueueCase(unittest.TestCase):
    def setUp(self):
        self.changes = []
        self.queue = rt.DownloadQueue(on_change=lambda: self.changes.append(self.queue.states()))
        self.gates = []
        self.addCleanup(self.let_everything_go)

    def gate(self, **kwargs):
        gate = Gate(**kwargs)
        self.gates.append(gate)
        return gate

    def let_everything_go(self):
        for gate in self.gates:
            gate.release.set()
        self.queue.wait_idle(WAIT)

    def idle(self):
        self.assertTrue(self.queue.wait_idle(WAIT), 'the queue did not empty')


class TestRunningJobs(QueueCase):
    def test_jobs_run_in_the_order_given_and_never_two_at_once(self):
        running, most, order = [0], [0], []

        def make(n):
            def run(control):
                running[0] += 1
                most[0] = max(most[0], running[0])
                order.append(n)
                running[0] -= 1
            return job(n, run)
        self.queue.enqueue([make(n) for n in range(30)])
        self.idle()
        self.assertEqual(order, list(range(30)))
        self.assertEqual(most[0], 1)

    def test_a_job_that_is_done_leaves_no_state(self):
        self.queue.enqueue([job('a')])
        self.idle()
        self.assertIsNone(self.queue.state('a'))
        self.assertEqual(self.queue.states(), {})
        self.assertFalse(self.queue.busy())

    def test_a_job_is_queued_then_downloading_with_its_percent(self):
        first, seen = self.gate(), {}

        def second(control):
            seen['at start'] = self.queue.state('b')
            control.progress(1, 4)
            seen['after progress'] = self.queue.state('b')
        self.queue.enqueue([job('a', first), job('b', second)])
        self.assertTrue(first.started.wait(WAIT))
        self.assertEqual(self.queue.state('a'), {'state': 'downloading', 'percent': 0})
        self.assertEqual(self.queue.state('b'), {'state': 'queued'})
        self.assertEqual(self.queue.queued(), ['b'])
        first.release.set()
        self.idle()
        self.assertEqual(seen['at start'], {'state': 'downloading', 'percent': 0})
        self.assertEqual(seen['after progress'], {'state': 'downloading', 'percent': 25})

    def test_progress_is_a_whole_percent_between_0_and_100(self):
        seen = []

        def run(control):
            for done, total in ((0, 0), (5, 0), (1, 3), (3, 3), (9, 3), (-1, 3)):
                control.progress(done, total)
                seen.append(self.queue.state('a')['percent'])
        self.queue.enqueue([job('a', run)])
        self.idle()
        self.assertEqual(seen, [0, 0, 33, 100, 100, 0])

    def test_a_change_is_told_when_the_percent_changes_and_not_when_it_does_not(self):
        go, before = threading.Event(), []

        def run(control):
            go.wait(WAIT)  # the notice of the start is told twice at most, from the worker and from `enqueue`: both are done by now
            before.append(len(self.changes))
            for done in (0, 1, 1, 1, 2, 2):
                control.progress(done, 100)
            control.progress(2, 100)
        self.queue.enqueue([job('a', run)])
        go.set()
        self.idle()
        percents = [states['a']['percent'] for states in self.changes[before[0]:] if 'a' in states and states['a']['state'] == 'downloading']
        self.assertEqual(percents, [1, 2])  # only the two that were new (the first 0 was the same as the start)

    def test_what_a_job_set_stays_while_it_runs_and_goes_with_it(self):
        seen = []

        def run(control):
            control.set(part='/videos/a.ts.part', length=90)
            control.progress(10, 100)
            seen.append(self.queue.state('a'))
        self.queue.enqueue([job('a', run)])
        self.idle()
        self.assertEqual(seen, [{'state': 'downloading', 'percent': 10, 'part': '/videos/a.ts.part', 'length': 90}])
        self.assertIsNone(self.queue.state('a'))

    def test_the_state_handed_out_is_a_copy(self):
        gate = self.gate()
        self.queue.enqueue([job('a', gate)])
        self.assertTrue(gate.started.wait(WAIT))
        self.queue.state('a')['percent'] = 77
        self.queue.states()['a']['state'] = 'failed'
        self.assertEqual(self.queue.state('a'), {'state': 'downloading', 'percent': 0})

    def test_a_key_that_is_queued_or_running_is_not_queued_again(self):
        gate = self.gate()
        self.assertEqual(self.queue.enqueue([job('a', gate), job('b'), job('b'), job('a')]), ['a', 'b'])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertEqual(self.queue.enqueue([job('a'), job('b'), job('c')]), ['c'])
        self.assertEqual(self.queue.queued(), ['b', 'c'])

    def test_jobs_at_the_front_go_next_in_the_order_given_behind_the_one_that_runs(self):
        gate, order = self.gate(), []
        note = lambda key: job(key, lambda control: order.append(key))
        self.queue.enqueue([job('run', gate), note('x'), note('y')])
        self.assertTrue(gate.started.wait(WAIT))
        self.queue.enqueue([note('p'), note('q')], front=True)
        self.assertEqual(self.queue.queued(), ['p', 'q', 'x', 'y'])
        gate.release.set()
        self.idle()
        self.assertEqual(order, ['p', 'q', 'x', 'y'])

    def test_the_queue_says_when_a_job_is_queued_starts_and_ends(self):
        self.queue.enqueue([job('a')])
        self.idle()
        states = [s.get('a') for s in self.changes]
        self.assertEqual(states[0], {'state': 'queued'})
        self.assertIn({'state': 'downloading', 'percent': 0}, states)
        self.assertIsNone(states[-1])

    def test_queued_is_told_before_the_worker_can_say_it_downloads_however_slowly_it_is_taken(self):
        seen, caller = [], threading.current_thread()

        def on_change():
            if threading.current_thread() is caller:
                time.sleep(0.2)  # long enough for a worker that was already started to take the job
            seen.append(queue.state('a'))
        queue = rt.DownloadQueue(on_change=on_change)
        queue.enqueue([job('a')])
        self.assertTrue(queue.wait_idle(WAIT))
        self.assertEqual(seen[0], {'state': 'queued'})

    def test_wait_idle_gives_up_after_its_timeout(self):
        gate = self.gate()
        self.queue.enqueue([job('a', gate)])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertFalse(self.queue.wait_idle(0.05))
        self.assertTrue(self.queue.busy())


class TestTheWorkerThread(QueueCase):
    def queue_threads(self):
        return [t for t in threading.enumerate() if t.name == 'dlqueue']

    def test_the_worker_ends_when_there_is_nothing_left_and_another_starts_for_the_next_job(self):
        ran = []
        self.queue.enqueue([job('a', lambda control: ran.append('a'))])
        self.idle()
        self.assertEqual(self.queue_threads(), [])
        self.queue.enqueue([job('b', lambda control: ran.append('b'))])
        self.idle()
        self.assertEqual(ran, ['a', 'b'])

    def test_a_job_queued_as_the_worker_finishes_is_not_lost(self):
        count = [0]

        def run(control):
            count[0] += 1
        for n in range(400):  # each quick job can end its worker just as the next is queued
            self.queue.enqueue([job(n, run)])
        self.idle()
        self.assertEqual(count[0], 400)

    def test_a_job_queued_just_as_the_worker_finds_the_queue_empty_is_not_lost(self):
        done = threading.Semaphore(0)
        for n in range(60):
            self.queue.enqueue([job(n, lambda control: done.release())])
            self.assertTrue(done.acquire(timeout=3), f'job {n} was lost')
            time.sleep(0.001)  # long enough for the worker to be at the look at an empty queue

    def test_jobs_queued_from_several_threads_each_run_once(self):
        ran = []
        lock = threading.Lock()

        def make(n):
            def run(control):
                with lock:
                    ran.append(n)
            return job(n, run)

        def feed(start):
            for n in range(start, start + 50):
                self.queue.enqueue([make(n)])
        threads = [threading.Thread(target=feed, args=(i * 50,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(WAIT)
        self.idle()
        self.assertEqual(sorted(ran), list(range(400)))


class TestAJobThatGoesWrong(QueueCase):
    def test_a_job_that_raises_is_failed_with_a_line_about_it_and_the_next_job_still_runs(self):
        ran = []

        def bad(control):
            raise ValueError('no stream in its page')
        self.queue.enqueue([job('a', bad), job('b', lambda control: ran.append('b'))])
        self.idle()
        self.assertEqual(ran, ['b'])
        self.assertEqual(self.queue.state('a'), {'state': 'failed', 'error': 'ValueError: no stream in its page'})
        self.assertIsNone(self.queue.state('b'))

    def test_the_line_is_the_callers_own_when_it_gives_one(self):
        queue = rt.DownloadQueue(describe_error=lambda error: f'oops {error}')
        queue.enqueue([job('a', lambda control: 1 / 0)])
        queue.wait_idle(WAIT)
        self.assertEqual(queue.state('a'), {'state': 'failed', 'error': 'oops division by zero'})

    def test_a_line_that_cannot_be_made_does_not_stop_the_queue(self):
        def broken(error):
            raise RuntimeError('describing failed')
        ran = []
        queue = rt.DownloadQueue(describe_error=broken)
        queue.enqueue([job('a', lambda control: 1 / 0), job('b', lambda control: ran.append('b'))])
        queue.wait_idle(WAIT)
        self.assertEqual(ran, ['b'])
        self.assertEqual(queue.state('a')['state'], 'failed')

    def test_a_widget_that_cannot_be_updated_does_not_stop_the_queue(self):
        ran = []

        def broken():
            raise RuntimeError('the popup is gone')
        queue = rt.DownloadQueue(on_change=broken)
        with mock.patch.object(rt, '_log') as log:
            queue.enqueue([job('a', lambda control: ran.append('a')), job('b', lambda control: ran.append('b'))])
            queue.wait_idle(WAIT)
        self.assertEqual(ran, ['a', 'b'])
        self.assertIn('the popup is gone', log.call_args[0][0])

    def test_a_job_whose_cleanup_raises_after_a_cancel_does_not_wedge_the_queue(self):
        """The old queue's defect (R0): cancelling a download killed its worker with an error from the clean-up, and every
        later download stayed queued until a restart."""
        gate, ran = self.gate(notices_cancel=False), []

        def download(control):
            try:
                gate(control)
                raise RuntimeError('cancelled')
            except RuntimeError:
                {}['video']  # the clean-up of what was left behind, which raises inside the except branch
        self.queue.enqueue([job(('src', 1), download, 'src'), job(('other', 1), lambda control: ran.append('other'), 'other')])
        self.assertTrue(gate.started.wait(WAIT))
        self.queue.cancel_group('src')
        gate.release.set()
        self.idle()
        self.assertEqual(ran, ['other'])
        self.assertIsNone(self.queue.state(('src', 1)))  # told to stop, so not a failure
        self.queue.enqueue([job('later', lambda control: ran.append('later'))])
        self.idle()
        self.assertEqual(ran, ['other', 'later'])

    def test_a_failed_job_stays_until_it_is_forgotten_and_is_tried_again_when_queued_again(self):
        attempts = []

        def flaky(control):
            attempts.append(len(attempts))
            if len(attempts) == 1:
                raise OSError('connection reset')
        self.queue.enqueue([job('a', flaky)])
        self.idle()
        self.assertEqual(self.queue.state('a')['state'], 'failed')
        self.assertEqual(self.queue.enqueue([job('a', flaky)]), ['a'])
        self.idle()
        self.assertEqual(attempts, [0, 1])
        self.assertIsNone(self.queue.state('a'))

    def test_forgetting_takes_off_a_failed_job_and_touches_no_other(self):
        gate = self.gate()
        self.queue.enqueue([job('bad', lambda control: 1 / 0), job('run', gate), job('wait')])
        self.assertTrue(gate.started.wait(WAIT))
        self.queue.forget('bad')
        self.queue.forget('run')
        self.queue.forget('wait')
        self.queue.forget('never there')
        self.assertEqual(sorted(self.queue.states()), ['run', 'wait'])

    def test_a_job_that_exits_is_failed_and_does_not_end_the_worker(self):
        ran = []

        def quits(control):
            raise SystemExit
        self.queue.enqueue([job('a', quits), job('b', lambda control: ran.append('b'))])
        self.idle()
        self.assertEqual(ran, ['b'])
        self.assertEqual(self.queue.state('a')['state'], 'failed')

    def test_a_worker_lost_to_a_fault_of_the_queue_fails_its_job_and_the_next_enqueue_starts_another(self):
        ran = []
        with mock.patch.object(threading, 'excepthook'), mock.patch.object(self.queue, '_run', side_effect=RuntimeError('a bug')):
            self.queue.enqueue([job('a'), job('b', lambda control: ran.append('b'))])
            self.assertFalse(self.queue.wait_idle(0.3))  # b waits: nothing is running it
        self.assertEqual(self.queue.state('a'), {'state': 'failed', 'error': 'the download was stopped'})
        self.assertEqual(self.queue.queued(), ['b'])
        self.queue.enqueue([job('c', lambda control: ran.append('c'))])
        self.idle()
        self.assertEqual(ran, ['b', 'c'])


class TestCancelling(QueueCase):
    def test_a_queued_job_that_is_cancelled_never_runs_and_leaves_no_state(self):
        gate, ran = self.gate(), []
        self.queue.enqueue([job('run', gate), job('a', lambda control: ran.append('a')), job('b', lambda control: ran.append('b'))])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertTrue(self.queue.cancel_keys(['a', 'never there']))
        self.assertIsNone(self.queue.state('a'))
        gate.release.set()
        self.idle()
        self.assertEqual(ran, ['b'])

    def test_a_group_is_cancelled_whole_and_the_others_are_left(self):
        gate, ran = self.gate(), []
        note = lambda key, group: job(key, lambda control: ran.append(key), group)
        self.queue.enqueue([job('run', gate, 'x'), note('x2', 'x'), note('y1', 'y'), note('x3', 'x'), note('y2', 'y'), note('none', None)])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertFalse(self.queue.cancel_group('x'))  # the one that runs has only been told
        self.assertEqual(self.queue.queued(), ['y1', 'y2', 'none'])
        gate.release.set()
        self.idle()
        self.assertEqual(ran, ['y1', 'y2', 'none'])

    def test_a_running_job_is_told_and_stops_when_it_looks(self):
        gate = self.gate()
        self.queue.enqueue([job('a', gate, 'src')])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertTrue(self.queue.cancel_group('src', wait=WAIT))
        self.assertEqual(gate.saw_cancel, [True])
        self.assertIsNone(self.queue.state('a'))

    def test_cancelling_by_key_tells_a_running_one_too(self):
        gate = self.gate()
        self.queue.enqueue([job('a', gate)])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertTrue(self.queue.cancel_keys(['a'], wait=WAIT))
        self.assertEqual(gate.saw_cancel, [True])

    def test_a_job_that_does_not_look_is_waited_for_only_so_long_and_is_still_told(self):
        gate = self.gate(notices_cancel=False)
        self.queue.enqueue([job('a', gate, 'src')])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertFalse(self.queue.cancel_group('src', wait=0.05))
        gate.release.set()
        self.idle()
        self.assertEqual(gate.saw_cancel, [True])  # the note was not taken back when the wait was over

    def test_a_job_that_stops_by_raising_after_being_told_is_not_failed(self):
        started = threading.Event()

        def run(control):
            started.set()
            while not control.cancelled():
                control.progress(1, 2)
            raise RuntimeError('cancelled by the user')
        self.queue.enqueue([job('a', run, 'src')])
        self.assertTrue(started.wait(WAIT))
        self.assertTrue(self.queue.cancel_group('src', wait=WAIT))
        self.assertIsNone(self.queue.state('a'))

    def test_a_failed_job_of_a_group_is_forgotten_with_it_and_another_group_keeps_its_own(self):
        self.queue.enqueue([job('a', lambda control: 1 / 0, 'x'), job('b', lambda control: 1 / 0, 'y')])
        self.idle()
        self.queue.cancel_group('x')
        self.assertEqual(sorted(self.queue.states()), ['b'])

    def test_a_job_does_not_wait_for_itself_when_it_cancels_its_own_group(self):
        results = []

        def run(control):
            results.append(self.queue.cancel_group('g', wait=WAIT))
        start = time.monotonic()
        self.queue.enqueue([job('a', run, 'g')])
        self.idle()
        self.assertEqual(results, [False])
        self.assertLess(time.monotonic() - start, 5)

    def test_a_key_that_was_cancelled_can_be_asked_for_again_while_the_old_job_winds_down(self):
        first, order = self.gate(notices_cancel=False), []
        self.queue.enqueue([job('k', first, 'g')])
        self.assertTrue(first.started.wait(WAIT))
        self.queue.cancel_keys(['k'])
        self.assertEqual(self.queue.enqueue([job('k', lambda control: order.append('second'), 'g')]), ['k'])
        self.assertEqual(self.queue.state('k')['state'], 'downloading')  # the old one is still the one that runs
        first.release.set()
        self.idle()
        self.assertEqual(order, ['second'])
        self.assertIsNone(self.queue.state('k'))
        seen = []
        for states in self.changes:
            if not seen or states.get('k') != seen[-1]:
                seen.append(states.get('k'))
        queued, downloading = {'state': 'queued'}, {'state': 'downloading', 'percent': 0}
        self.assertEqual(seen, [queued, downloading, queued, downloading, None])  # asked for again, so it is queued as the old one ends

    def test_asking_again_then_cancelling_again_while_the_old_job_winds_down_wedges_nothing(self):
        first, ran = self.gate(notices_cancel=False), []
        self.queue.enqueue([job('k', first, 'g')])
        self.assertTrue(first.started.wait(WAIT))
        self.queue.cancel_group('g')
        self.queue.enqueue([job('k', lambda control: ran.append('second'), 'g')])
        self.queue.cancel_group('g')
        self.queue.enqueue([job('other', lambda control: ran.append('other'))])
        first.release.set()
        self.idle()
        self.assertEqual(ran, ['other'])
        self.assertEqual(self.queue.states(), {})

    def test_a_job_that_is_running_and_not_cancelled_is_not_queued_again(self):
        gate = self.gate()
        self.queue.enqueue([job('k', gate)])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertEqual(self.queue.enqueue([job('k')]), [])


class TestDroppingWhatWaits(QueueCase):
    """docs/STREAM-PLAN.md, fork 5: in mode=stream the queued downloads are dropped and the one that runs finishes."""

    def test_the_jobs_that_wait_never_run_and_leave_no_state_and_the_one_that_runs_is_not_told_to_stop(self):
        gate, ran = self.gate(), []
        self.queue.enqueue([job('run', gate, 'x'), job('a', lambda control: ran.append('a'), 'x'), job('b', lambda control: ran.append('b'))])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertEqual(self.queue.drop_waiting(), 2)
        self.assertEqual(self.queue.queued(), [])
        self.assertEqual((self.queue.state('a'), self.queue.state('b')), (None, None))
        self.assertEqual(self.queue.state('run')['state'], 'downloading')
        gate.release.set()
        self.idle()
        self.assertEqual((ran, gate.saw_cancel, self.queue.states()), ([], [False], {}))

    def test_the_change_is_told_only_when_there_was_something_to_drop(self):
        gate = self.gate()
        self.queue.enqueue([job('run', gate), job('a')])
        self.assertTrue(gate.started.wait(WAIT))
        before = len(self.changes)
        self.assertEqual(self.queue.drop_waiting(), 1)
        self.assertEqual(len(self.changes), before + 1)
        self.assertEqual(self.queue.drop_waiting(), 0)
        self.assertEqual(len(self.changes), before + 1)

    def test_with_groups_only_the_jobs_of_those_groups_that_wait_are_dropped(self):
        gate, ran = self.gate(), []
        self.queue.enqueue([job('run', gate, 'x'), job('a', lambda control: ran.append('a'), 'x'), job('b', lambda control: ran.append('b'), 'y'),
                            job('c', lambda control: ran.append('c'))])
        self.assertTrue(gate.started.wait(WAIT))
        self.assertEqual(self.queue.drop_waiting({'x', 'z'}), 1)  # 'a' (the one of 'x' that runs is left to finish, no group has 'z')
        self.assertEqual((self.queue.state('a'), self.queue.state('run')['state']), (None, 'downloading'))
        self.assertEqual(sorted(self.queue.queued()), ['b', 'c'])
        self.assertEqual(self.queue.drop_waiting(set()), 0)
        gate.release.set()
        self.idle()
        self.assertEqual(sorted(ran), ['b', 'c'])

    def test_a_failed_job_stays_on_the_list_and_an_empty_queue_has_nothing_to_drop(self):
        self.assertEqual(self.queue.drop_waiting(), 0)
        self.queue.enqueue([job('bad', lambda control: 1 / 0)])
        self.idle()
        self.assertEqual(self.queue.drop_waiting(), 0)
        self.assertEqual(self.queue.state('bad')['state'], 'failed')

    def test_a_key_that_was_dropped_can_be_queued_again(self):
        gate, ran = self.gate(), []
        self.queue.enqueue([job('run', gate), job('a', lambda control: ran.append('a'))])
        self.assertTrue(gate.started.wait(WAIT))
        self.queue.drop_waiting()
        self.assertEqual(self.queue.enqueue([job('a', lambda control: ran.append('again'))]), ['a'])
        gate.release.set()
        self.idle()
        self.assertEqual(ran, ['again'])

    def test_a_job_that_was_told_to_stop_and_wound_down_keeps_its_state_when_the_same_key_waited_again(self):
        gate = self.gate()
        self.queue.enqueue([job('run', gate)])
        self.assertTrue(gate.started.wait(WAIT))
        self.queue.cancel_keys(['run'])  # (it is told to stop; it takes its time)
        self.assertEqual(self.queue.enqueue([job('run', lambda control: None)]), ['run'])
        self.assertEqual(self.queue.drop_waiting(), 1)
        self.assertEqual(self.queue.state('run')['state'], 'downloading')  # still the one that winds down: nothing of it is lost
        gate.release.set()
        self.idle()
        self.assertEqual(self.queue.states(), {})
