import unittest
from pathlib import Path
import cv2,numpy as np
from PIL import Image
from coop_records import CoopRecords
from coop_results import CoopResultReader

class ZeroProofTests(unittest.TestCase):
    def glyphs(self,text):
        image=np.full((45,120),255,np.uint8)
        cv2.putText(image,text,(1,34),cv2.FONT_HERSHEY_SIMPLEX,1,(190,),2,cv2.LINE_AA)
        return image
    def test_blank_is_not_four_zero_glyphs(self):
        self.assertFalse(CoopRecords._four_zero_glyphs(np.full((45,120),255,np.uint8)))
    def test_missing_or_nonzero_glyph_is_rejected(self):
        for text in ('000','0008','0009','0006','0001'):
            with self.subTest(text=text):self.assertFalse(CoopRecords._four_zero_glyphs(self.glyphs(text)))
    def test_four_complete_zero_counters(self):
        self.assertTrue(CoopRecords._four_zero_glyphs(self.glyphs('0000')))

    def test_faint_leading_zeros_need_consistent_ocr_and_visual_proof(self):
        with Image.open(Path(__file__).parent / 'tests/fixtures/coop-bad-leading-zeros.png') as im:
            gray = cv2.cvtColor(np.array(im.convert('RGB')), cv2.COLOR_RGB2GRAY)
        templates = CoopResultReader(None).templates
        recorder = CoopRecords.__new__(CoopRecords)
        recorder.zeros = [recorder._zero_shape(cv2.cvtColor(templates[key][0], cv2.COLOR_RGB2GRAY))
                          for key in ('personal-zero', 'personal-zero-bad')]
        partial = {'zero_support': False, 'readable': {0}}
        self.assertTrue(recorder._confirmed_zero(gray, partial))
        for evidence in ({}, {'readable': {0, 8}}, {'zero_support': True, 'readable': {8}}):
            with self.subTest(evidence=evidence):
                self.assertFalse(recorder._confirmed_zero(gray, evidence))
        for text in ('', '000', '0001', '0006', '0008', '0009'):
            with self.subTest(text=text):
                self.assertFalse(recorder._confirmed_zero(self.glyphs(text), partial))
        recorder.zeros = []
        self.assertFalse(recorder._confirmed_zero(gray, partial))

if __name__=='__main__':unittest.main()
