"""Real title crops; composite full pages below are explicitly synthetic."""
from pathlib import Path
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image
from vision import Vision
from coop_line_recognition import normalize_catalog_title

ROOT=Path(__file__).parent
FIXTURES=ROOT/'tests/fixtures/coop-short-title-20261115'
class ShortTitlePaddingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v=Vision()
        cls.v.prepare_coop_recognition()
    def test_actual_crops_read_complete_title_without_changing_threshold(self):
        for path in sorted(FIXTURES.glob('*.png')):
            with Image.open(path) as image:crop=np.array(image.convert('RGB'))[:38]
            read=self.v._read_coop_japanese_title(crop)
            self.assertIsNotNone(read)
            self.assertEqual(normalize_catalog_title(read[0]),normalize_catalog_title('「僕は...」'))
            self.assertGreaterEqual(read[1],.96)
    def test_composite_page_uses_title_proof_and_rejects_catalog_conflict(self):
        source=ROOT/'验证/自由房不指定歌曲实测/free-easy-20261115T065156/replay-frames/prep-karma-easy.png'
        with Image.open(source) as image:screen=image.convert('RGB')
        with Image.open(FIXTURES/'title-1.png') as image:screen.paste(image,(102,540))
        v=self.v
        for level,expected in [(25,595),(24,None)]:
            v._coop_preparation_cache=None;v._coop_preparation_history={}
            with patch.object(v,'coop_personal_difficulty',return_value='expert'),patch.object(v,'_read_coop_level_line',return_value=(level,.999)),patch.object(v,'_run_ocr',side_effect=AssertionError('full line must bypass detector')):
                result=v.recognize_coop_preparation(screen)
            self.assertEqual(result['song_id'] if result else None,expected)
    def test_blank_title_is_never_filled_from_level(self):
        self.assertIsNone(self.v._read_coop_japanese_title(np.full((38,457,3),255,np.uint8)))
if __name__=='__main__':unittest.main()
