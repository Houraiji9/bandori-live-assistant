"""Recorded preparation latency regressions; no device access."""
from pathlib import Path
import unittest
from unittest.mock import patch
from PIL import Image
import cv2,numpy as np
from vision import Vision
ROOT=Path(__file__).parent
F184=next(ROOT.rglob('free-easy-photogate-20261115-0056'))
F793=next(ROOT.rglob('free-easy-20261115-002827'))/'round-1-ready-observed.png'
def screen(path):
 with Image.open(path) as im:return im.convert('RGB')
class PreparationFastTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.v=Vision()
 def setUp(self):
  self.v._coop_preparation_cache=None;self.v._coop_preparation_history={}
 def test_recorded_movie_icon_ready_and_short_title_need_no_detector(self):
  with patch.object(self.v,'_run_ocr',side_effect=AssertionError('unnecessary text detection')):
   for path,sid,level in [(F184/'nav-0131.jpg',184,9),(F184/'nav-0132.jpg',184,9),(F793,793,7)]:
    result=self.v.recognize_coop_preparation(screen(path))
    self.assertEqual((result['song_id'],result['difficulty'],result['level']),(sid,'easy',level))
 def test_exact_multi_frame_cache_does_not_redecode_a_b_a(self):
  a,b=screen(F184/'nav-0131.jpg'),screen(F184/'nav-0132.jpg')
  first=self.v.recognize_coop_preparation(a);self.v.recognize_coop_preparation(b)
  with patch.object(self.v,'_read_coop_japanese_title',side_effect=AssertionError('cache miss')),patch.object(self.v,'_read_coop_level_line',side_effect=AssertionError('cache miss')):
   self.assertEqual(self.v.recognize_coop_preparation(a),first)
   a.paste('black',(100,10,1180,525));self.assertEqual(self.v.recognize_coop_preparation(a),first)
 def test_song_changes_do_not_reuse_old_identity(self):
  with patch.object(self.v,'_run_ocr',side_effect=AssertionError('unnecessary text detection')):
   values=[self.v.recognize_coop_preparation(screen(p))['song_id'] for p in [F184/'nav-0131.jpg',F793,F184/'nav-0131.jpg']]
  self.assertEqual(values,[184,793,184])
 def test_changed_level_and_unknown_title_are_not_guessed(self):
  original=screen(F184/'nav-0131.jpg');self.v.recognize_coop_preparation(original)
  wrong=original.copy();wrong.paste('white',(102,578,192,609))
  with patch.object(self.v,'_read_coop_level_line',return_value=(8,.99)),patch.object(self.v,'_run_ocr',side_effect=AssertionError('conflict must reject')):
   self.assertIsNone(self.v.recognize_coop_preparation(wrong))
  for text in ['UNREGISTERED SONG','ON YOUR']:
   unknown=np.array(original);unknown[540:578,102:559]=255
   cv2.putText(unknown,text,(115,568),cv2.FONT_HERSHEY_SIMPLEX,.65,(45,45,45),2)
   with patch.object(self.v,'_run_ocr',return_value=[]):self.assertIsNone(self.v.recognize_coop_preparation(Image.fromarray(unknown)))
 def test_download_and_missing_title_cannot_keep_previous_song(self):
  self.v.recognize_coop_preparation(screen(F184/'nav-0131.jpg'))
  self.assertIsNone(self.v.recognize_coop_preparation(screen(F184/'nav-0133.jpg')))
  missing=screen(F184/'nav-0131.jpg');missing.paste('white',(102,540,559,578))
  with patch.object(self.v,'_run_ocr',return_value=[]):self.assertIsNone(self.v.recognize_coop_preparation(missing))
 def test_idle_warmup_does_not_use_screenshots_or_text_detection(self):
  with patch.object(self.v,'_run_ocr',side_effect=AssertionError('not a warmup')):
   self.assertEqual(self.v.prepare_coop_recognition(),dict(level=True,title=True))
if __name__=='__main__':unittest.main()
