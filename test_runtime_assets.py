"""Offline resource contract; no device, network or upstream app is used."""
import json
import tempfile
import unittest
from pathlib import Path

from runtime_paths import APP_ROOT, RESOURCE_ROOT
from songbook import SongBook, read_chart
from ui.assets import Assets
from vision import Vision, DEFAULT_BASE


class RuntimeAssetsTest(unittest.TestCase):
    def test_defaults_and_readable_catalog(self):
        import app
        self.assertEqual(app.DATA, RESOURCE_ROOT)
        self.assertEqual(DEFAULT_BASE, RESOURCE_ROOT)
        self.assertEqual(RESOURCE_ROOT.parent, APP_ROOT)
        book = SongBook(RESOURCE_ROOT)
        self.assertGreater(len(book._charts), 3000)
        for path in book._charts.values():
            read_chart(path)

    def test_both_regions_and_user_template_priority(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as temporary:
            custom = Path(temporary)
            (custom / 'buttons').mkdir()
            Image.new('RGB', (13, 17), 'red').save(custom / 'buttons/pause.png')
            for region in ('cn', 'jp'):
                vision = Vision(region=region, custom=custom)
                self.assertEqual(vision.base, RESOURCE_ROOT)
                self.assertGreater(len(vision.jackets), 800)
                self.assertEqual(vision.buttons['pause'][0].shape, (17, 13))

    def test_manifest_and_ui_override(self):
        manifest = json.loads((RESOURCE_ROOT / 'manifest.json').read_text('utf-8'))
        self.assertTrue(manifest['files'])
        self.assertTrue(all(Path(item['path']).suffix in ('.json', '.ssmc', '.png') for item in manifest['files']))
        with tempfile.TemporaryDirectory() as temporary:
            user = Path(temporary)
            assets = Assets({'game_data': str(RESOURCE_ROOT), 'user': str(user)})
            self.assertIsNotNone(assets.jacket_file(1))
            self.assertIsNotNone(assets.mascot_file('alert'))
            (user / 'jackets').mkdir()
            replacement = user / 'jackets/1.png'
            from PIL import Image
            Image.new('RGB', (4, 4), 'blue').save(replacement)
            fresh = Assets({'game_data': str(RESOURCE_ROOT), 'user': str(user)})
            self.assertEqual(fresh.jacket_file(1), replacement)


if __name__ == '__main__':
    unittest.main()
