from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image

from coop_title_templates import CoopTitleTemplates
from engine import Runner
from vision import Vision


class TitleImageTests(unittest.TestCase):
    root = Path(__file__).parent
    ready = root / '验证/公开自由房双局/free-easy-20261115-002827/round-1-ready-observed.png'
    seed = root / 'presets/cn/coop_titles'

    def setUp(self):
        with Image.open(self.ready) as image:
            self.screen = image.convert('RGB')
        self.crop = np.array(self.screen)[540:578,102:559]

    def test_packaged_reference_accepts_whole_title_and_rejects_extra_text(self):
        templates = CoopTitleTemplates(self.seed)
        self.assertEqual(templates.match(self.crop)[0], 'xv')
        changed = self.crop.copy()
        changed[:,80:125] = self.crop[:,7:52]
        self.assertIsNone(templates.match(changed))
        self.assertIsNone(templates.match(np.full_like(self.crop,255)))

    def test_cache_survives_restart_and_tied_candidates_abstain(self):
        with TemporaryDirectory() as temp:
            caches = [Path(temp)/'cn',Path(temp)/'jp']
            first = CoopTitleTemplates(caches[1],caches[0])
            first.remember(self.crop,'xv')
            reloaded = CoopTitleTemplates(caches[1],caches[0])
            self.assertEqual(reloaded.match(self.crop)[0],'xv')
            reloaded.remember(self.crop,'lookalike')
            self.assertIsNone(reloaded.match(self.crop))
            self.assertFalse(CoopTitleTemplates(caches[1]).match(self.crop))
            with Image.open(next(caches[0].glob('*.png'))) as image:
                self.assertEqual(image.mode,'L')
                self.assertLess(image.height,34)
                self.assertEqual(set(image.info),{'bandori_title_key'})

    def test_run_evidence_keeps_title_and_level_without_room_player_cards(self):
        runner = Runner.__new__(Runner)
        runner.vision = Vision.__new__(Vision)
        runner.vision.content_box = (0.,0.,1.,1.)
        runner.log = lambda message: None
        with TemporaryDirectory() as temp:
            runner.run_directory = Path(temp)
            runner._save_unread_footer(self.screen,2,1)
            with Image.open(Path(temp)/'准备页曲名-002-1.png') as saved:
                np.testing.assert_array_equal(np.array(saved),np.array(self.screen)[540:609,102:559])
