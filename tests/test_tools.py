"""The scripts in tools/ that the owner runs: tools/rename_saved.py (the files of the saved songs get the clean name and folder),
and tools/ci.py (what CI said of a pushed commit; a session runs it)."""
import contextlib
import importlib.util
import io
import os
import pathlib
import shutil
import tempfile
import unittest
from unittest import mock

from facade import rt

TOOLS = pathlib.Path(__file__).resolve().parent.parent / 'tools'
MIX = 'https://www.youtube.com/playlist?list=PLmix'


def load_tool(name='rename_saved'):
    spec = importlib.util.spec_from_file_location(name + '_tool', TOOLS / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRenameSavedTool(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db_path = os.path.join(self.dir, 'media.db')
        self.music = os.path.join(self.dir, 'Music')
        self.tool = load_tool()
        db = rt.open_db(self.db_path, rt.MEDIA_MIGRATIONS)
        store = rt.MusicStore(db)
        song = {'id': 'a', 'site': 'youtube', 'title': 'Band - Song (Official Music Video)', 'artist': 'Warner Records Vault',
                'duration': 200.0, 'url': 'https://media.example/a'}
        store.merge(MIX, 'Old Title', [song], 1000)
        store.save(song, 'Old Title', 1000)
        self.old = os.path.join(self.music, 'Old Title', 'Warner Records Vault - Band - Song (Official Music Video).webm')
        os.makedirs(os.path.dirname(self.old))
        open(self.old, 'wb').write(b'x')
        store.set_saved_file('youtube', 'a', self.old)
        db.close()
        self.new = os.path.join(self.music, 'New Name', 'Band - Song.webm')
        for name, value in (('MEDIA_DB_FILE', self.db_path), ('load_music_settings', lambda: {'path': self.music}),
                            ('load_music_sources', lambda: [(MIX, 'New Name', False, False)])):
            patcher = mock.patch.object(self.tool, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_tool(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.tool.main(list(args))
        return code, out.getvalue()

    def test_it_opens_media_db_with_the_list_of_migrations_the_app_uses(self):
        self.assertIs(self.tool.MEDIA_MIGRATIONS, rt.MEDIA_MIGRATIONS)

    def test_without_apply_it_shows_the_plan_and_touches_nothing(self):
        code, out = self.run_tool()
        self.assertEqual(code, 0)
        self.assertIn('-> New Name/Band - Song.webm', out)
        self.assertIn('1 would be renamed: run it with --apply', out)
        self.assertTrue(os.path.isfile(self.old))
        self.assertFalse(os.path.exists(self.new))

    def test_with_apply_it_renames_and_media_db_follows(self):
        code, out = self.run_tool('--apply')
        self.assertEqual(code, 0)
        self.assertIn('1 renamed', out)
        self.assertTrue(os.path.isfile(self.new))
        self.assertFalse(os.path.exists(os.path.dirname(self.old)))
        db = rt.open_db(self.db_path, rt.MEDIA_MIGRATIONS)
        self.addCleanup(db.close)
        self.assertEqual(rt.MusicStore(db).saved_paths(), {('youtube', 'a'): self.new})
        self.assertEqual(self.run_tool('--apply')[1].strip(), 'every saved file already has its name')

    def test_without_a_media_db_it_says_so(self):
        os.remove(self.db_path)
        code, out = self.run_tool('--apply')
        self.assertEqual(code, 2)
        self.assertIn('nothing is saved yet', out)
        self.assertFalse(os.path.exists(self.db_path))  # and does not make an empty one

    def test_a_media_db_that_cannot_be_opened_says_to_quit_the_app(self):
        with mock.patch.object(self.tool, 'open_db', side_effect=OSError('database is locked')):
            code, out = self.run_tool('--apply')
        self.assertEqual(code, 2)
        self.assertIn('quit it and run this again', out)
        self.assertTrue(os.path.isfile(self.old))


class TestCiTool(unittest.TestCase):
    def setUp(self):
        self.tool = load_tool('ci')
        self.answers, self.asked = {}, []
        for name, value in (('get', self.get), ('POLL_SECONDS', 0)):
            patcher = mock.patch.object(self.tool, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def get(self, path):
        self.asked.append(path)
        answer = self.answers[path.split('?')[0]]
        return answer.pop(0) if path.startswith('actions/') else answer

    def runs(self, *states):
        self.answers['actions/runs'] = [{'workflow_runs': [{'status': s, 'conclusion': c}] if s else []} for s, c in states]

    def test_it_waits_for_the_run_and_says_it_passed(self):
        self.runs((None, None), ('in_progress', None), ('completed', 'success'))
        self.assertEqual(self.tool.wait_for('abcdef0123', 60), (0, 'CI passed for abcdef0'))
        self.assertEqual(len(self.asked), 3)

    def test_a_failure_names_the_job_and_its_failed_tests(self):
        self.runs(('completed', 'failure'))
        self.answers['commits/abcdef0123/check-runs'] = {'check_runs': [{'id': 7, 'name': 'test', 'conclusion': 'failure'}]}
        self.answers['check-runs/7/annotations'] = [{'annotation_level': 'warning', 'message': 'old action'},
                                                    {'annotation_level': 'failure', 'message': 'FAIL: test_x'}]
        self.assertEqual(self.tool.wait_for('abcdef0123', 60), (1, 'CI FAILED for abcdef0\ntest: failure\n  FAIL: test_x'))

    def test_a_run_that_does_not_finish_is_not_a_pass(self):
        self.runs(('queued', None))
        with mock.patch.object(self.tool, 'POLL_SECONDS', 1):
            self.assertEqual(self.tool.wait_for('abcdef0123', 0)[0], 2)

    def test_a_refusal_of_github_is_said_and_is_not_a_pass(self):
        error = self.tool.urllib.error.HTTPError('u', 403, 'rate limit exceeded', {}, None)
        out = io.StringIO()
        with mock.patch.object(self.tool, 'get', side_effect=error), contextlib.redirect_stdout(out):
            self.assertEqual(self.tool.main(['HEAD']), 2)
        self.assertIn('GITHUB_TOKEN', out.getvalue())
