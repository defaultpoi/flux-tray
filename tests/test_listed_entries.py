"""Entries listed by name, in a real mpv with Lua (`entries.lua`): skipped where there is none."""
import functools
import http.server
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from facade import rt


def lua_mpv():
    """A directory of an mpv that was built with Lua, or None."""
    for found in (shutil.which('mpv'), '/usr/bin/mpv'):
        if found and os.path.exists(found):
            said = subprocess.run([found, '-v', '--no-config', '--idle=once', os.devnull], capture_output=True, text=True, timeout=30).stdout
            if any(word.startswith('lua') for line in said.splitlines() if 'enabled features' in line for word in line.split()):
                return found
    return None


MPV = lua_mpv()


@unittest.skipUnless(MPV and shutil.which('ffmpeg'), 'needs ffmpeg and an mpv with Lua')
class TestListedEntries(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.clip = os.path.join(folder, 'clip.mp4')
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc=duration=60:size=160x90', self.clip], check=True)
        socket = os.path.join(folder, 'mpv.sock')
        mpv = subprocess.Popen([MPV, '--no-config', '--vo=null', '--ao=null', '--idle=yes', f'--input-ipc-server={socket}'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(mpv.wait, 10)
        self.addCleanup(mpv.kill)
        patcher = mock.patch.object(rt, 'MPV_IPC_SOCKET', socket)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.wait(lambda: rt._mpv_get_properties(['pid']))

    def wait(self, what):
        end = time.time() + 10
        while time.time() < end:
            if what():
                return
            time.sleep(0.05)
        self.fail(f'never: {self.now()}')

    def now(self):
        return rt._mpv_get_properties(['path', 'media-title', 'time-pos', 'pause', 'playlist'])

    def test_an_entry_is_listed_by_name_waits_for_its_stream_and_is_let_go_by_next(self):
        self.assertTrue(rt.mpv_load_script())
        self.assertTrue(rt.mpv_load_script())  # (once)
        self.assertTrue(rt.mpv_add_entries([('flux://t/1', 'Echo E1'), ('flux://t/2', 'Echo, E2: two'), ('flux://t/3', 'Echo E3')]))
        self.assertEqual([e['title'] for e in self.now()['playlist']], ['Echo E1', 'Echo, E2: two', 'Echo E3'])
        rt._mpv_ipc([['set_property', 'playlist-pos', 0]])
        self.wait(lambda: self.now()['path'] == 'flux://t/1')
        self.assertIsNone(self.now()['time-pos'])
        rt.mpv_give_entry('flux://t/1', rt.mpv_entry_data(self.clip, 'Echo E1', start=20))
        self.wait(lambda: (self.now()['time-pos'] or 0) >= 19)
        self.assertEqual((self.now()['path'], self.now()['media-title']), ('flux://t/1', 'Echo E1'))
        rt._mpv_ipc([['playlist-next']])
        self.wait(lambda: self.now()['path'] == 'flux://t/2')
        rt._mpv_ipc([['playlist-next']])  # while it is waited for
        self.wait(lambda: self.now()['path'] == 'flux://t/3')
        rt.mpv_give_entry('flux://t/3', {'why': 'needs the app'})
        self.wait(lambda: self.now()['time-pos'] is not None)
        self.assertEqual((self.now()['path'], self.now()['pause']), ('flux://t/3', True))

    def test_a_stream_is_asked_for_with_its_headers_also_from_a_local_copy_of_its_playlist(self):
        folder = os.path.dirname(self.clip)
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', self.clip, '-f', 'hls', '-hls_time', '10', '-hls_list_size', '0',
                        os.path.join(folder, 'v.m3u8')], check=True)
        seen = []

        class Served(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen.append((self.path, self.headers.get('Referer'), self.headers.get('User-Agent'), self.headers.get('X-Token')))
                super().do_GET()

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Served, directory=folder))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f'http://127.0.0.1:{server.server_port}/'
        with open(os.path.join(folder, 'v.m3u8'), encoding='utf-8') as playlist:
            whole = ''.join(line if line.startswith('#') else base + line for line in playlist)
        copy = os.path.join(folder, 'copy.m3u8')
        ours = mock.patch.object(rt, 'PLAYLIST_COPIES', folder)
        ours.start()
        self.addCleanup(ours.stop)
        with open(copy, 'w', encoding='utf-8') as out:
            out.write(whole)
        headers = {'Referer': 'https://a.example/', 'User-Agent': 'Agent (a, b)', 'X-Token': '1'}
        self.assertTrue(rt.mpv_load_script())
        for number, url in enumerate((base + 'v.m3u8', copy), 1):
            seen.clear()
            self.assertTrue(rt.mpv_give_entry(f'flux://t/{number}', rt.mpv_entry_data(url, 'Echo', headers)))
            self.assertTrue(rt.mpv_play_entry(f'flux://t/{number}', 'Echo'))  # (the second time over one that plays)
            self.wait(lambda: self.now()['path'] == f'flux://t/{number}' and (self.now()['time-pos'] or 0) > 1)
            self.assertTrue(seen)
            for _path, referer, agent, token in seen:
                self.assertEqual((referer, agent, token), ('https://a.example/', 'Agent (a, b)', '1'))


if __name__ == '__main__':
    unittest.main()
