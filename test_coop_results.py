import unittest
from unittest.mock import patch
from coop_results import CoopResultReader
from test_navigation import frame,prepare,make_runner,Options,EndScenario

def result(kind='group',hit='next',safe=True,confirmed=True):
 im=frame('\u6f14\u51fa\u7ed3\u7b97');im['coop_result']=dict(kind=kind,startup_safe=safe,confirmed=confirmed,hit=(hit,.86,.9,.99) if hit else None,signature=(kind,()))
 return im
class FakeReader:
 def __init__(self,vision,mode='\u534f\u529b'):pass
 def read(self,image,in_result=False):return image.get('coop_result')
class CoopResultFlowTests(unittest.TestCase):
 def run_frames(self,images,count=1):
  r=make_runner(Options(mode='\u534f\u529b',count=count),images)
  with patch('coop_results.CoopResultReader',FakeReader):
   try:r.navigate()
   except EndScenario:pass
  return r
 def test_recover_previous_result_then_play_one_new_round(self):
  images=[result(),result(),result('personal'),frame('\u786e\u5b9a'),frame('\u623f\u95f4\u5217\u8868'),frame('\u623f\u95f4\u5217\u8868')]
  images+=prepare(3,'\u51c6\u5907\u5b8c\u6bd5','\u5339\u914d\u6b4c\u66f2')+[result()]
  r=self.run_frames(images)
  self.assertEqual(r.done,1);self.assertEqual(r.played,[3]);self.assertEqual(r.presses.count('next'),2)
  self.assertNotIn('\u786e\u5b9a',r.presses)
  self.assertTrue(any('\u524d\u5c40\u4e0d\u8ba1' in x for x in r.logs))
 def test_recovered_results_never_count_without_our_playback(self):
  r=self.run_frames([result(),result(),result('personal'),frame(),frame(),result()])
  self.assertEqual(r.done,0);self.assertEqual(r.played,[])
 def test_unknown_footer_cannot_escape_result_or_click_entry(self):
  r=self.run_frames([result(hit=None),frame('\u786e\u5b9a'),frame('\u6311\u6218\u6f14\u51fa'),frame('\u786e\u5b9a')])
  self.assertEqual(r.presses,[]);self.assertEqual(r.done,0)
 def test_untrusted_startup_personal_page_does_not_recover(self):
  r=self.run_frames([result(safe=False)])
  self.assertEqual(r.presses,[]);self.assertEqual(r.done,0)
 def test_automatic_results_count_once_across_group_and_personal(self):
  images=prepare(3,'\u51c6\u5907\u5b8c\u6bd5','\u5339\u914d\u6b4c\u66f2')+[result(),result('personal'),result('personal')]
  r=self.run_frames(images,count=2)
  self.assertEqual(r.done,1);self.assertEqual(r.played,[3])
class ResultClassificationTests(unittest.TestCase):
 def rows(self,*texts):return [(s,.86,.9,.99) for s in texts]
 def test_explicit_group_and_unique_footer(self):
  value=CoopResultReader.classify(self.rows('\u56e2\u4f53\u6f14\u51fa\u7ed3\u679c'),[],self.rows('\u4e0b\u4e00\u6b65'))
  self.assertTrue(value['startup_safe']);self.assertTrue(value['confirmed']);self.assertIsNotNone(value['hit'])
 def test_personal_context_and_repeated_footer_are_conservative(self):
  header=self.rows('\u4e2a\u4eba\u7ed3\u679c');body=self.rows('GREAT','GOOD','BAD','MISS')
  self.assertIsNone(CoopResultReader.classify(header,body,self.rows('\u786e\u5b9a')))
  value=CoopResultReader.classify(header,body,self.rows('\u786e\u5b9a','\u786e\u5b9a'),True)
  self.assertFalse(value['startup_safe']);self.assertIsNone(value['hit']);self.assertTrue(value['confirmed'])
class ActualCoopResultTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  from pathlib import Path
  from vision import Vision
  cls.root=next(Path('.').rglob('private-hard-20261115T072912'));cls.vision=Vision()
  cls.vision._run_ocr=lambda a:(_ for _ in ()).throw(AssertionError('Captured group must not OCR'))
 def image(self,number):
  from PIL import Image
  return Image.open(self.root/('nav-'+number+'.jpg')).convert('RGB')
 def test_animation_confirmed_group_and_lit_footer_are_distinct(self):
  reader=CoopResultReader(self.vision)
  value=reader.read(self.image('0061'));self.assertEqual(value['kind'],'group_animation');self.assertFalse(value['confirmed']);self.assertIsNone(value['hit'])
  value=reader.read(self.image('0062'));self.assertTrue(value['confirmed']);self.assertIsNone(value['hit'])
  self.assertIsNone(reader.read(self.image('0073'))['hit'])
  self.assertEqual(reader.read(self.image('0073'))['hit'][0],'\u4e0b\u4e00\u6b65')
 def test_real_startup_result_recovery_counts_zero_and_clicks_once(self):
  r=make_runner(Options(mode='\u534f\u529b',count=1),[self.image('0073') for _ in range(3)]);r.vision=self.vision
  with self.assertRaises(EndScenario):r.navigate()
  self.assertEqual(r.done,0);self.assertEqual(r.played,[]);self.assertEqual(r.presses,['\u4e0b\u4e00\u6b65'])
 def test_center_modal_and_dimmed_page_cannot_quick_recover(self):
  from PIL import ImageEnhance
  reader=CoopResultReader(self.vision);im=self.image('0073');im.paste('white',(370,230,910,490))
  self.assertFalse(reader.quick(im));self.assertFalse(reader.quick(ImageEnhance.Brightness(self.image('0073')).enhance(.55)))
if __name__=='__main__':unittest.main()

