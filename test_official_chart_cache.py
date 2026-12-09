"""Offline regression checks for official-only micro chart cache retrieval."""
import json
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.error

import updates
from songbook import SongBook, bestdori_hit_nodes, compile_bestdori
from ui_micro import _official

CHART = [{'type': 'BPM', 'beat': 0, 'bpm': 120},
         {'type': 'Single', 'beat': 1, 'lane': 1}]

class OfficialCacheTests(unittest.TestCase):
    def test_existing_snapshot_discovers_official_download_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base/'all.5.json').write_text('{}')
            (base/'assets/star/forassetbundle/startapp/musicscore').mkdir(parents=True)
            book = SongBook(base, base/'overlay')
            self.assertIsNone(book.official_chart_path(448, 'expert'))
            with patch.object(updates, '_fetch', return_value=json.dumps(CHART).encode()):
                path = updates.download_chart(book.overlay, 448, 'expert')
            self.assertEqual(book.official_chart_path(448, 'expert'), path)
            self.assertEqual(_official(book, 448, 'expert'), CHART)
            for identity in [(True, 'expert'), ('448', 'expert'), (448, '../expert')]:
                with self.assertRaises(ValueError):book.official_chart_path(*identity)

    def test_system_download_fallback_keeps_bounds_and_rejects_redirect(self):
        failure = updates.UpdateError('urllib failed')
        failure.__cause__ = urllib.error.URLError('test transport')
        commands = []
        def spawn(command, **kwargs):
            commands.append(command)
            self.assertEqual(command[command.index('--output')+1], '-')
            process = Mock(returncode=0, stdout=io.BytesIO(b'[]\nBESTDORI_HTTP_STATUS:200'), stderr=io.BytesIO())
            process.poll.return_value = 0
            return process
        with patch.object(updates, '_fetch_urllib', side_effect=failure), \
             patch.object(updates.shutil, 'which', return_value='curl.exe'), \
             patch.object(updates.subprocess, 'Popen', side_effect=spawn):
            self.assertEqual(updates._fetch(updates.CATALOG_URL, 123), b'[]')
            command = commands[0]
            self.assertNotIn('--location', command)
            self.assertEqual(command[command.index('--max-filesize')+1], '123')
            self.assertEqual(command[command.index('--max-redirs')+1], '0')
        process = Mock(returncode=0, stdout=io.BytesIO(b'[]\nBESTDORI_HTTP_STATUS:302'), stderr=io.BytesIO())
        process.poll.return_value = 0
        with patch.object(updates, '_fetch_urllib', side_effect=failure), \
             patch.object(updates.shutil, 'which', return_value='curl.exe'), \
             patch.object(updates.subprocess, 'Popen', return_value=process):
            with self.assertRaisesRegex(updates.UpdateError, 'HTTP status'):
                updates._fetch(updates.CATALOG_URL, 123)

    def test_headerless_oversized_body_is_capped_before_cache_or_disk(self):
        class HugeStream(io.BytesIO):
            consumed = 0
            def read1(self, size):
                self.consumed += size
                return b'x' * size
        stream = HugeStream()
        process = Mock(returncode=None, stdout=stream, stderr=io.BytesIO())
        process.poll.side_effect = lambda: process.returncode
        process.kill.side_effect = lambda: setattr(process, 'returncode', -9)
        with patch.object(updates.subprocess, 'Popen', return_value=process), \
             patch.object(updates, '_atomic_json') as write_cache, \
             patch.object(updates.tempfile, 'TemporaryDirectory') as make_directory:
            with self.assertRaisesRegex(updates.UpdateError, 'size limit'):
                updates._fetch_curl('curl.exe', updates.CATALOG_URL, 100)
            self.assertLessEqual(stream.consumed, 100 + len(b'\nBESTDORI_HTTP_STATUS:') + 4)
            process.kill.assert_called_once()
            write_cache.assert_not_called()
            make_directory.assert_not_called()

    def test_exact_body_limit_succeeds_but_one_extra_byte_and_missing_status_fail(self):
        for raw, succeeds in [(b'x'*100 + b'\nBESTDORI_HTTP_STATUS:200', True),
                              (b'x'*101 + b'\nBESTDORI_HTTP_STATUS:200', False),
                              (b'[]', False)]:
            with self.subTest(length=len(raw), succeeds=succeeds):
                process = Mock(returncode=0, stdout=io.BytesIO(raw), stderr=io.BytesIO())
                process.poll.return_value = 0
                with patch.object(updates.subprocess, 'Popen', return_value=process):
                    if succeeds:
                        self.assertEqual(updates._fetch_curl('curl.exe', updates.CATALOG_URL, 100), b'x'*100)
                    else:
                        with self.assertRaises(updates.UpdateError):
                            updates._fetch_curl('curl.exe', updates.CATALOG_URL, 100)

    def test_transfer_cancel_kills_child_and_keeps_no_cache(self):
        stop = threading.Event()
        class CancellingStream(io.BytesIO):
            def read1(self, size):
                stop.set()
                return super().read1(size)
        process = Mock(returncode=None, stdout=CancellingStream(b'partial'), stderr=io.BytesIO())
        process.poll.side_effect = lambda: process.returncode
        process.kill.side_effect = lambda: setattr(process, 'returncode', -9)
        with patch.object(updates.subprocess, 'Popen', return_value=process):
            with self.assertRaises(updates.UpdateError):
                updates._fetch_curl('curl.exe', updates.CATALOG_URL, 100, stop)
            process.kill.assert_called_once()

    def test_transfer_total_timeout_kills_child(self):
        process = Mock(returncode=None, stdout=io.BytesIO(), stderr=io.BytesIO())
        process.poll.side_effect = lambda: process.returncode
        process.kill.side_effect = lambda: setattr(process, 'returncode', -9)
        with patch.object(updates.subprocess, 'Popen', return_value=process), \
             patch.object(updates.time, 'monotonic', side_effect=[0, 31]):
            with self.assertRaisesRegex(updates.UpdateError, 'timeout'):
                updates._fetch_curl('curl.exe', updates.CATALOG_URL, 100)
            process.kill.assert_called_once()

    def test_full_late_slide_head_is_preserved_without_clipping(self):
        # Real #448 EXPERT local shape: head beat19, tail19.5 at BPM197.
        raw = [{'type': 'BPM', 'beat': 0, 'bpm': 197},
               {'type': 'Slide', 'connections': [
                   {'lane': 5, 'beat': 19}, {'lane': 4, 'beat': 19.5}]}]
        hits = bestdori_hit_nodes(raw)
        adjusted = {1: hits[0]['time'] + 12.5 / 60,
                    2: hits[1]['time'] + 3.5 / 60}
        events = compile_bestdori(raw, note_time_overrides=adjusted)
        self.assertAlmostEqual(events[0].t, adjusted[1])
        self.assertGreater(adjusted[2] - adjusted[1], .002)
        self.assertLess(adjusted[2] - adjusted[1], .003)
        self.assertAlmostEqual(events[-1].t, adjusted[2] + .004)

    def test_cancel_does_not_start_system_download(self):
        stop = threading.Event(); stop.set()
        with patch.object(updates.subprocess, 'Popen') as spawn:
            with self.assertRaises(updates.UpdateError):updates._fetch(updates.CATALOG_URL, 123, stop)
            spawn.assert_not_called()

if __name__ == '__main__':unittest.main()
