"""Real voting frames; direct confirmation never reads a song or uses OCR."""
import time
import statistics
from pathlib import Path
import unittest
from unittest.mock import patch
from PIL import Image, ImageEnhance
from vision import Vision
from public_vote_page import public_vote_action, vote_engine_pick, vote_display, DIRECT_CONFIRM_LABEL

ROOT=Path(__file__).parent
class PublicVoteTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.v=Vision()
  cls.root=next((ROOT/'验证').rglob('legend-exist-20261115063136'))
 def image(self,name):
  with Image.open(self.root/name) as src:return src.convert('RGB')
 def test_direct_uses_enabled_confirm_without_reading_any_song(self):
  with patch.object(self.v,'_run_ocr',side_effect=AssertionError('OCR forbidden')),patch.object(self.v,'recognize_coop_preparation',side_effect=AssertionError('song forbidden')):
   for name in ('nav-0006.jpg','nav-0031.jpg'):
    hit=public_vote_action(self.v,self.image(name),'直接点确定')
    self.assertIsNotNone(hit);self.assertEqual(hit[0],'协力投票确定')
 def test_unspecified_and_specified_paths_remain_distinct(self):
  im=self.image('nav-0006.jpg')
  self.assertEqual(public_vote_action(self.v,im,'不指定歌曲')[0],'不指定歌曲')
  self.assertIsNone(public_vote_action(self.v,im,'指定歌曲'))
 def test_overlay_dark_or_other_page_cannot_confirm(self):
  im=self.image('nav-0006.jpg')
  cases=[ImageEnhance.Brightness(im).enhance(.55),self.image('nav-0019.jpg'),self.image('nav-0020.jpg')]
  for rect in [(400,250,880,480),(580,310,700,390)]:
   other=im.copy();other.paste('white',rect);cases.append(other)
  for other in cases:self.assertIsNone(public_vote_action(self.v,other,'直接点确定'))
 def test_legacy_display_preserves_selection_meaning(self):
  for value in ('直接点确定','直接确认',DIRECT_CONFIRM_LABEL):
   self.assertEqual(vote_display(value),DIRECT_CONFIRM_LABEL)
   self.assertEqual(vote_engine_pick(value),'直接点确定')
  self.assertEqual(vote_engine_pick('当前谱面'),'指定歌曲')
  self.assertEqual(vote_engine_pick('不指定歌曲'),'不指定歌曲')
 def test_recorded_action_latency(self):
  im=self.image('nav-0006.jpg');public_vote_action(self.v,im,'直接点确定')
  timings=[]
  for _ in range(12):
   start=time.perf_counter();self.assertIsNotNone(public_vote_action(self.v,im,'直接点确定'));timings.append((time.perf_counter()-start)*1000)
  print('vote_action_ms median=%.2f max=%.2f'%(statistics.median(timings),max(timings)))

 def test_bottom_right_loading_occluding_confirm_still_votes_safely(self):
  import numpy as np
  im=self.image('nav-0006.jpg')
  # Simulate dark bottom-right Loading overlay covering 确定 button completely.
  arr=np.asarray(im).copy()
  arr[605:715, 935:1270]=(30, 32, 40)
  arr[635:685, 980:1225]=(235, 238, 244)
  loading_vote=Image.fromarray(arr)
  with patch.object(self.v,'_run_ocr',side_effect=AssertionError('OCR forbidden')),patch.object(self.v,'recognize_coop_preparation',side_effect=AssertionError('song forbidden')):
   self.assertEqual(self.v.coop_fast_page(loading_vote),'vote')
   hit=public_vote_action(self.v,loading_vote,'直接点确定')
   self.assertIsNotNone(hit)
   self.assertEqual(hit[0],'协力投票确定')
   self.assertAlmostEqual(hit[1]*1280,1070.5,delta=1.0)
   self.assertAlmostEqual(hit[2]*720,647.5,delta=1.0)
   self.assertLess(hit[3],.90)
   self.assertEqual(public_vote_action(self.v,loading_vote,'不指定歌曲')[0],'不指定歌曲')
  # Empty-favorites (no pink selected song row + disabled confirm): must NEVER direct-confirm,
  # even if bottom-right Loading also covers the disabled confirm button!
  disabled=Image.open(ROOT/'presets/cn/buttons/coop-vote-confirm-disabled.png').convert('RGB')
  empty_fav=im.copy()
  empty_fav.paste((245,245,245),(190,130,580,590))
  empty_fav.paste(disabled,(955,615))
  self.assertEqual(self.v.coop_fast_page(empty_fav),'vote')
  self.assertIsNone(public_vote_action(self.v,empty_fav,'直接点确定'))
  self.assertEqual(public_vote_action(self.v,empty_fav,'不指定歌曲')[0],'不指定歌曲')
  empty_loading=empty_fav.copy()
  empty_loading.paste((30,32,40),(935,605,1270,715))
  self.assertIsNone(public_vote_action(self.v,empty_loading,'直接点确定'))
  # Brightness-shifted gray disabled confirm button (anchor diff >= 10) must STILL reject!
  gray_disabled=im.copy()
  gray_disabled.paste((120,120,120),(955,615,1183,676))
  self.assertIsNone(public_vote_action(self.v,gray_disabled,'直接点确定'))
  # Dimmed or center modal on top of loading_vote must still be rejected.
  self.assertIsNone(self.v.coop_fast_page(ImageEnhance.Brightness(loading_vote).enhance(.55)))
  self.assertIsNone(public_vote_action(self.v,ImageEnhance.Brightness(loading_vote).enhance(.55),'直接点确定'))
  modal_vote=loading_vote.copy();modal_vote.paste('white',(580,310,700,390))
  self.assertIsNone(self.v.coop_fast_page(modal_vote))
  self.assertIsNone(public_vote_action(self.v,modal_vote,'直接点确定'))
  # Slide-out transition frame after voting must still be rejected.
  slide_out=ROOT/'验证/传说房不指定歌曲实测/legend-hard-20261115T072220/nav-0005.jpg'
  if slide_out.is_file():
   with Image.open(slide_out) as s_im:
    slide=s_im.convert('RGB')
   self.assertIsNone(self.v.coop_fast_page(slide))
   self.assertIsNone(public_vote_action(self.v,slide,'直接点确定'))
if __name__=='__main__':unittest.main()
