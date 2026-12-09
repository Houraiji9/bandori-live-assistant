import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import updates

CHART = [{'type': 'BPM', 'beat': 0, 'bpm': 120},
         {'type': 'Single', 'beat': 2, 'lane': 3}]


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_catalog_atomic_and_retains_unavailable_songs(self):
        catalog = {'1': {'musicTitle': ['A']}, '9999': {'musicTitle': ['New']}}
        with patch.object(updates, '_fetch', return_value=json.dumps(catalog).encode()) as fetch:
            self.assertEqual(updates.update_catalog(self.root), 2)
            self.assertEqual(fetch.call_args.args[0], updates.CATALOG_URL)
        self.assertEqual(json.loads((self.root / 'all.5.json').read_text()), catalog)
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_download_compiles_and_skips_present(self):
        with patch.object(updates, '_fetch', return_value=json.dumps(CHART).encode()) as fetch:
            target = updates.download_chart(self.root, 1, 'expert')
            self.assertEqual(fetch.call_args.args[0], 'https://bestdori.com/api/charts/1/expert.json')
            self.assertEqual(updates.download_chart(self.root, '1', 'expert'), target)
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(target, self.root / 'charts' / '1' / 'expert.json')

    def test_import_and_invalid_preserves_previous(self):
        source = self.root / 'input.json'
        source.write_text(json.dumps(CHART))
        target = updates.import_chart(self.root, 1, 'easy', source)
        previous = target.read_bytes()
        source.write_text('[{"type":"malformed"}]')
        with self.assertRaises(updates.UpdateError):
            updates.import_chart(self.root, 1, 'easy', source)
        self.assertEqual(target.read_bytes(), previous)

    def test_path_ids_difficulties_and_arbitrary_urls_rejected(self):
        with patch.object(updates, '_fetch') as fetch:
            for sid, difficulty in (('../1', 'expert'), (True, 'easy'), (0, 'easy'), (1, '../x')):
                with self.assertRaises(updates.UpdateError):
                    updates.download_chart(self.root, sid, difficulty)
            fetch.assert_not_called()
        with self.assertRaises(updates.UpdateError):
            updates._fetch('https://example.com/chart.json', 100)
        with self.assertRaises(updates.UpdateError):
            updates._NoRedirect().redirect_request(None, None, 302, '', None, 'http://evil')

    def test_size_timeout_and_nonfinite_rejected(self):
        response = Mock()
        response.headers = {'Content-Length': '1000'}
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(updates.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaises(updates.UpdateError):
                updates._fetch(updates.CATALOG_URL, 100)
        response.headers = {}
        response.read1.return_value = b'x' * 101
        with patch.object(updates.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaisesRegex(updates.UpdateError, '过大'):
                updates._fetch(updates.CATALOG_URL, 100)
        with patch.object(updates.urllib.request, 'build_opener', return_value=opener), \
             patch.object(updates.time, 'monotonic', side_effect=[0, 31]):
            with self.assertRaisesRegex(updates.UpdateError, '超时'):
                updates._fetch(updates.CATALOG_URL, 100)
        with self.assertRaises(updates.UpdateError):
            updates._json(b'{"a":NaN}')
        expensive = CHART[:1] + [{'type': 'Slide', 'connections': [
            {'beat': 0, 'lane': 0}, {'beat': 100000, 'lane': 1}]}]
        with self.assertRaises(updates.UpdateError):
            updates._validate_chart(expensive)

    def test_atomic_replace_failure_preserves_original(self):
        target = self.root / 'all.5.json'
        target.write_text('original')
        with patch.object(updates.os, 'replace', side_effect=OSError('denied')):
            with self.assertRaises(OSError):
                updates._atomic_json(target, {'new': True})
        self.assertEqual(target.read_text(), 'original')
        self.assertEqual(len(list(self.root.iterdir())), 1)


if __name__ == '__main__':
    unittest.main()
