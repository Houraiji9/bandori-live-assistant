"""Independent public draw strategy; actual crops on explicitly composite pages."""
from pathlib import Path
from unittest.mock import patch
import unittest
import cv2
import numpy as np
from PIL import Image
from vision import Vision
from public_draw_recognition import title_candidates,disambiguate_band
ROOT=Path(__file__).parent
class PublicDrawTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.v=Vision();cls.v.prepare_coop_recognition()
 def setUp(self):
  self.v.reset_public_draw();self.v._public_ad_templates={}
 def screen(self,index=1):
  image=Image.new('RGB',(1280,720),'white')
  with Image.open(ROOT/f'tests/fixtures/coop-short-title-20261115/title-{index}.png') as crop:image.paste(crop,(102,540))
  return image
 def test_actual_titles_identify_without_level_or_old_gates(self):
  from public_draw_recognition import load_ad_templates
  self.v._public_ad_templates=load_ad_templates([ROOT/'packaging/public-seed/templates/cn/music-ad'])
  with patch.object(self.v,'coop_personal_difficulty',return_value=None),patch.object(self.v,'recognize_coop_preparation',side_effect=AssertionError('old algorithm forbidden')),patch.object(self.v,'_read_coop_level_line',side_effect=AssertionError('Lv forbidden')):
   for i in (1,2):
    self.v.reset_public_draw();result=self.v.recognize_public_draw(self.screen(i))
    self.assertEqual(result['song_id'],595);self.assertIsNone(result['difficulty'])
 def test_one_weak_fuzzy_read_cannot_authorize_a_different_song(self):
  from test_refill_and_duplicate_draw import EXPERT, FOOTERS
  with Image.open(EXPERT) as original, Image.open(next(FOOTERS.glob('*.png'))) as footer:
   screen=original.convert('RGB');screen.paste(footer,(102,540))
  self.v.reset_public_draw()
  with patch.object(self.v,'_public_draw_read_title',return_value=[('TARINAJ',.61)]):
   self.assertIsNone(self.v.recognize_public_draw(screen))
   self.assertEqual(self.v._public_draw_diagnostics['stage'],'weak_fuzzy_title')
 def test_two_template_identities_fall_back_to_ocr(self):
  image=self.screen();ref=cv2.cvtColor(np.array(image)[540:578,102:559],cv2.COLOR_RGB2GRAY)
  self.v._public_ad_templates={1:[ref],2:[ref]}
  with patch.object(self.v,'_public_draw_read_title',return_value=[('「僕は...」',.50)]) as reader:
   self.assertEqual(self.v.recognize_public_draw(image)['song_id'],595)
   reader.assert_called_once()
  self.assertEqual(len(self.v._public_draw_diagnostics['top_two']),2)
 def test_same_and_near_titles_cannot_be_guessed_from_level(self):
  catalog={'1':{'musicTitle':['Identical Title'],'bandId':1},'2':{'musicTitle':['Identical Title'],'bandId':2},'3':{'musicTitle':['Identical Titlf'],'bandId':2}}
  with patch.object(self.v,'_catalog',catalog),patch.object(self.v,'_public_draw_read_title',return_value=[('Identical Title',.999)]),patch.object(self.v,'_read_coop_level_line',side_effect=AssertionError('Lv forbidden')):
   self.assertIsNone(self.v.recognize_public_draw(self.screen()))
   self.assertEqual(self.v._public_draw_diagnostics['stage'],'ambiguous_title')
  bands={'1':{'bandName':['One Band']},'2':{'bandName':['Other Band']}}
  self.assertEqual(disambiguate_band({1,2},'One Band',catalog,bands),1)
  self.assertIsNone(disambiguate_band({2,3},'Other Band',catalog,bands))
 def test_cache_and_room_invalidation(self):
  with patch.object(self.v,'_public_draw_read_title',return_value=[('「僕は...」',.5)]) as reader:
   image=self.screen();self.v.recognize_public_draw(image);self.v.recognize_public_draw(image)
   self.assertEqual(reader.call_count,1)
   image.paste('black',(530,550,540,560));self.v.recognize_public_draw(image)
   self.assertEqual(reader.call_count,2)
   self.v.reset_public_draw();self.v.recognize_public_draw(image)
   self.assertEqual(reader.call_count,3)
 def test_unknown_and_changed_title_do_not_keep_identity(self):
  with patch.object(self.v,'_public_draw_read_title',return_value=[('「僕は...」',.5)]):self.assertIsNotNone(self.v.recognize_public_draw(self.screen()))
  changed=self.screen();changed.paste('white',(102,540,559,578))
  self.assertIsNone(self.v.recognize_public_draw(changed))
 def public_runner(self,v,image):
  from engine import Runner
  from types import SimpleNamespace
  from unittest.mock import Mock
  r=Runner.__new__(Runner);r.vision=v;r.o=SimpleNamespace(diff='expert',pick='random')
  r.wait=Mock();r.foreground=Mock();r.frame=Mock(return_value=image)
  r.device=Mock();r.phase=Mock()
  return r
 def test_public_runner_ready_uses_cached_draw_without_legacy_or_fullscreen_ocr(self):
  v=Vision(base=ROOT/'packaging/public-seed');image=self.screen()
  hit=('准备完毕',.8,.8,1.)
  with patch.object(v,'coop_personal_difficulty',return_value='expert'):
   self.assertEqual(v.recognize_public_draw(image)['song_id'],595)
   r=self.public_runner(v,image)
   with patch.object(v,'coop_fast_page',return_value='difficulty'),patch.object(v,'button',return_value=hit),patch.object(v,'_run_ocr',side_effect=AssertionError('full-screen OCR forbidden')),patch.object(v,'recognize_coop_preparation',side_effect=AssertionError('legacy forbidden')),patch.object(v,'coop_control_still_visible',side_effect=AssertionError('two-frame gate forbidden')),patch.object(v,'_read_coop_level_line',side_effect=AssertionError('Lv forbidden')),patch.object(v,'_public_draw_read_title',side_effect=AssertionError('cached title requires no OCR')):
    self.assertTrue(r.press_public_control('start',595))
    r.device.tap.assert_called_once_with(.8,.8,hold_seconds=.045)
    r.frame.assert_called_once_with(fast=True)
 def test_public_runner_changed_song_difficulty_cancel_or_page_never_taps(self):
  v=self.v;image=self.screen();hit=('准备完毕',.8,.8,1.)
  for draw in ({'song_id':1,'difficulty':'expert'},{'song_id':595,'difficulty':'easy'},None):
   r=self.public_runner(v,image)
   with patch.object(v,'coop_fast_page',return_value='difficulty'),patch.object(v,'button',return_value=hit),patch.object(v,'recognize_public_draw',return_value=draw):
    self.assertFalse(r.press_public_control('start',595));r.device.tap.assert_not_called()
  r=self.public_runner(v,image)
  with patch.object(v,'coop_fast_page',return_value='difficulty'),patch.object(v,'button',return_value=None),patch.object(v,'recognize_public_draw',side_effect=AssertionError('cancelled ready must not read title')):
   self.assertFalse(r.press_public_control('start',595));r.device.tap.assert_not_called()
  with patch.object(v,'coop_fast_page',return_value='playing'),patch.object(v,'recognize_public_draw',side_effect=AssertionError('playing must not read title')):
   self.assertFalse(r.press_public_control('start',595));r.device.tap.assert_not_called()
 def test_public_runner_vote_does_not_recognize_song(self):
  v=self.v;r=self.public_runner(v,self.screen());hit=('不指定歌曲',.5,.5,1.)
  with patch('public_vote_page.public_vote_action',return_value=hit),patch.object(v,'recognize_public_draw',side_effect=AssertionError('vote must not read song')),patch.object(v,'recognize_coop_preparation',side_effect=AssertionError('legacy forbidden')),patch.object(v,'_run_ocr',side_effect=AssertionError('full-screen OCR forbidden')):
   self.assertTrue(r.press_public_control('pick',None))
   r.device.tap.assert_called_once_with(.5,.5,hold_seconds=.045)

 def test_packaged_public_seed_has_six_working_template_identities_without_ocr(self):
  import json
  seed=ROOT/'packaging/public-seed';v=Vision(base=seed)
  manifest=json.loads((seed/'templates/cn/music-ad/provenance.json').read_text(encoding='utf-8'))
  seen=set()
  with patch.object(v,'_public_draw_read_title',side_effect=AssertionError('packaged template must work')):
   for item in manifest['templates']:
    with Image.open(item['source']) as source:original=source.convert('RGB')
    source_crop=np.asarray(original.crop(tuple(item['source_box'])))
    with Image.open(seed/'templates/cn/music-ad'/item['file']) as title:
     self.assertTrue(np.array_equal(np.asarray(title),cv2.cvtColor(source_crop,cv2.COLOR_RGB2GRAY)))
    if original.size==(1280,720):image=original
    else:
     image=Image.new('RGB',(1280,720),'white');image.paste(original,(102,540))
    v.reset_public_draw();result=v.recognize_public_draw(image)
    self.assertEqual(result['song_id'],item['song_id'])
    self.assertEqual(v._public_draw_diagnostics['stage'],'confirmed_template')
    seen.add(result['song_id'])
  self.assertGreaterEqual(len(seen),6)
 def test_no_negative_cache_and_second_model_is_not_skipped(self):
  image=self.screen()
  with patch.object(self.v,'_public_draw_read_title',side_effect=[[],[('「僕は...」',.5)]]) as reader:
   self.assertIsNone(self.v.recognize_public_draw(image))
   self.assertEqual(self.v.recognize_public_draw(image)['song_id'],595)
   self.assertEqual(reader.call_count,2)
  self.v.reset_public_draw()
  with patch.object(self.v,'_coop_japanese_ocr',return_value=([('unknown Japanese',.99)],0.)),patch.object(self.v,'_coop_level_ocr',return_value=([('「僕は...」',.7)],0.)) as second:
   self.assertEqual(self.v.recognize_public_draw(image)['song_id'],595)
   second.assert_called_once()
 def test_short_template_cannot_slide_inside_long_title(self):
  from test_coop_catalog_line import RECORDED
  image=Image.open(RECORDED).convert('RGB')
  title=np.asarray(image)[540:578,102:559]
  # A genuine short substring may score perfectly in sliding matching, but
  # never bypasses the complete-title OCR decision on this real long title.
  ref=cv2.cvtColor(title[:,:60],cv2.COLOR_RGB2GRAY)
  self.v._public_ad_templates={595:[ref]}
  with patch.object(self.v,'_public_draw_read_title',return_value=[]) as reader:
   self.assertIsNone(self.v.recognize_public_draw(image))
   reader.assert_called_once()

 def test_single_exact_template_does_not_hide_duplicate_catalog_identity(self):
  image=self.screen();ref=cv2.cvtColor(np.asarray(image)[540:578,102:559],cv2.COLOR_RGB2GRAY)
  self.v._public_ad_templates={1:[ref]}
  catalog={'1':{'musicTitle':['Same Name'],'bandId':1},'2':{'musicTitle':['Same Name'],'bandId':2}}
  with patch.object(self.v,'_catalog',catalog),patch.object(self.v,'_public_draw_read_title',return_value=[('Same Name',1.)]) as reader:
   self.assertIsNone(self.v.recognize_public_draw(image))
   reader.assert_called_once()
   self.assertEqual(self.v._public_draw_diagnostics['exact_template_candidates'],[1,2])

 def test_real_model_fallback_on_both_short_title_crops_and_full_preparation(self):
  self.assertEqual(self.v.prepare_coop_recognition(),dict(level=True,title=True))
  frames=[(self.screen(1),595),(self.screen(2),595)]
  full=ROOT/'验证/传说房EXIST实测/legend-exist-20261115063136/nav-0019.jpg'
  frames.append((Image.open(full).convert('RGB'),672))
  for image,sid in frames:
   self.v.reset_public_draw();result=self.v.recognize_public_draw(image)
   self.assertEqual(result['song_id'],sid)
   self.assertEqual(self.v._public_draw_diagnostics['stage'],'confirmed_title')

 def test_friend_runtime_reads_immutable_seed_when_mutable_template_directory_is_empty(self):
  from tempfile import TemporaryDirectory
  seed=ROOT/'packaging/public-seed';v=Vision(base=seed)
  with TemporaryDirectory() as temp:
   v.base=Path(temp)
   with patch('runtime_paths.BUNDLED_RESOURCES',seed),patch.object(v,'_public_draw_read_title',side_effect=AssertionError('bundled template required')):
    self.assertEqual(v.recognize_public_draw(self.screen())['song_id'],595)
 def test_models_disagreeing_on_two_catalog_titles_remain_ambiguous(self):
  catalog={'1':{'musicTitle':['First Song']},'2':{'musicTitle':['Other Track']}}
  with patch.object(self.v,'_catalog',catalog),patch.object(self.v,'_public_draw_read_title',return_value=[('First Song',.99),('Other Track',.99)]):
   self.assertIsNone(self.v.recognize_public_draw(self.screen()))

 def test_verified_band_scoring_and_ties(self):
  catalog={'1':{'bandId':1},'2':{'bandId':2}}
  bands={'1':{'bandName':['Poppin Party']},'2':{'bandName':['Other Band']}}
  self.assertEqual(disambiguate_band({1,2},'Poppin',catalog,bands),1)
  self.assertEqual(disambiguate_band({1,2},'Poppin Partx',catalog,bands),1)
  self.assertIsNone(disambiguate_band({1,2},'unrelated',catalog,bands))
  bands['2']={'bandName':['Poppin Party']}
  self.assertIsNone(disambiguate_band({1,2},'Poppin',catalog,bands))

 def test_catalog_and_band_pixels_invalidate_success_cache(self):
  catalog={'1':{'musicTitle':['Same Name'],'bandId':1},'2':{'musicTitle':['Same Name'],'bandId':2}}
  bands={'1':{'bandName':['One Band']},'2':{'bandName':['Other Band']}}
  image=self.screen()
  with patch.object(self.v,'_catalog',catalog),patch.object(self.v,'_bands',bands),patch.object(self.v,'public_draw_band_box',(.1,.1,.3,.2),create=True),patch.object(self.v,'_public_draw_read_title',return_value=[('Same Name',1.)]),patch.object(self.v,'_run_ocr',side_effect=[[('One Band',1.)],[('Other Band',1.)]]):
   self.assertEqual(self.v.recognize_public_draw(image)['song_id'],1)
   changed=image.copy();changed.paste('black',(130,75,140,85))
   self.assertEqual(self.v.recognize_public_draw(changed)['song_id'],2)
  self.v.reset_public_draw()
  with patch.object(self.v,'_public_draw_read_title',return_value=[('First Song',1.)]):
   with patch.object(self.v,'_catalog',{'1':{'musicTitle':['First Song']}}):
    self.assertEqual(self.v.recognize_public_draw(image)['song_id'],1)
   with patch.object(self.v,'_catalog',{'2':{'musicTitle':['First Song']}}):
    self.assertEqual(self.v.recognize_public_draw(image)['song_id'],2)

 def test_real_region_files_manual_priority_and_template_compatibility(self):
  import json
  from tempfile import TemporaryDirectory
  from public_draw_recognition import load_ad_templates
  with TemporaryDirectory() as temp:
   root=Path(temp)/'识别区域/cn';root.mkdir(parents=True)
   (root/'_ocr_region.json').write_text(json.dumps(dict(x=0,y=0,w=50,h=20)))
   (root/'_ocr_region_manual.json').write_text(json.dumps(dict(x=102,y=540,w=457,h=38)))
   with patch('runtime_paths.USER_ROOT',Path(temp)):v=Vision()
   v._public_ad_templates=load_ad_templates([ROOT/'packaging/public-seed/templates/cn/music-ad'])
   with patch.object(v,'_public_draw_read_title',side_effect=AssertionError('template crop must remain compatible')):
    self.assertEqual(v.recognize_public_draw(self.screen())['song_id'],595)
   self.assertEqual(v._public_draw_diagnostics['title_roi_source'],'_ocr_region_manual')
   self.assertEqual(v._public_draw_diagnostics['title_roi_pixels'],(102,540,559,578))

 def test_real_region_file_normal_fallback_and_invalid_defaults(self):
  import json
  from tempfile import TemporaryDirectory
  with TemporaryDirectory() as temp:
   root=Path(temp)/'识别区域/cn';root.mkdir(parents=True)
   normal=root/'_ocr_region.json'
   normal.write_text(json.dumps(dict(x=102,y=540,w=457,h=38)))
   (root/'_ocr_region_manual.json').write_text('{}')
   with patch('runtime_paths.USER_ROOT',Path(temp)):v=Vision()
   v._public_ad_templates={}
   with patch.object(v,'_public_draw_read_title',return_value=[('「僕は...」',1.)]):
    self.assertEqual(v.recognize_public_draw(self.screen())['song_id'],595)
   self.assertEqual(v._public_draw_diagnostics['title_roi_source'],'_ocr_region')
   self.assertIn('_ocr_region_manual',v._public_draw_diagnostics['region_config_errors'])
   normal.write_text(json.dumps(dict(x=9999,y=0,w=20,h=20)))
   with patch('runtime_paths.USER_ROOT',Path(temp)):v=Vision()
   v._public_ad_templates={}
   with patch.object(v,'_public_draw_read_title',return_value=[('「僕は...」',1.)]):
    self.assertEqual(v.recognize_public_draw(self.screen())['song_id'],595)
   self.assertEqual(v._public_draw_diagnostics['title_roi_source'],'local recorded preparation footer')

 def test_real_band_region_loading_and_invert_fallback(self):
  import json
  from tempfile import TemporaryDirectory
  catalog={'1':{'musicTitle':['Same Name'],'bandId':1},'2':{'musicTitle':['Same Name'],'bandId':2}}
  bands={'1':{'bandName':['One Band']},'2':{'bandName':['Other Band']}}
  with TemporaryDirectory() as temp:
   root=Path(temp)/'识别区域/cn';root.mkdir(parents=True)
   (root/'_ocr_region_band.json').write_text(json.dumps(dict(x=100,y=100,w=200,h=30)))
   with patch('runtime_paths.USER_ROOT',Path(temp)):v=Vision()
   v._public_ad_templates={}
   with patch.object(v,'_catalog',catalog),patch.object(v,'_bands',bands),patch.object(v,'_public_draw_read_title',return_value=[('Same Name',1.)]),patch.object(v,'_run_ocr',side_effect=[[],[('One Band',0.,0.,1.)]]) as reader:
    self.assertEqual(v.recognize_public_draw(self.screen())['song_id'],1)
   original,inverted=(call.args[0] for call in reader.call_args_list)
   self.assertEqual(original.shape,(30,200,3))
   self.assertTrue(np.array_equal(inverted,255-original))
   self.assertEqual(v._public_draw_diagnostics['band_roi_source'],'_ocr_region_band')

 def test_similarity_cutoff(self):
  catalog={'1':{'musicTitle':['abcdefghijklmn']}}
  self.assertEqual(set(title_candidates('abcdefghijklmX',catalog)),{1})
  self.assertFalse(title_candidates('abcdefghijkXYZ',catalog))

 def controlled_public_draw(self,candidates):
  """Production public entry with controlled correlations on real title pixels."""
  image=self.screen();gray=cv2.cvtColor(np.asarray(image)[540:578,102:559],cv2.COLOR_RGB2GRAY)
  self.v._public_ad_templates={}
  for index,(sid,width,score) in enumerate(candidates):
   ref=gray[:,:width].copy();ref[0,0]=index
   self.v._public_ad_templates[sid]=[ref]
  self.v.reset_public_draw()
  with patch.object(self.v,'coop_personal_difficulty',return_value=None),patch('public_draw_recognition.rank_templates',return_value=[]),patch('public_draw_recognition.cv2.matchTemplate',side_effect=[np.array([[score]],np.float64) for sid,width,score in candidates]),patch.object(self.v,'_public_draw_read_title',return_value=[]) as reader:
   result=self.v.recognize_public_draw(image)
  return result,reader.call_count

 def test_verified_public_high_width_and_equal_width_first(self):
  for candidates,expected in [([(595,456,.99),(793,457,.91)],793),
                              ([(595,457,.91),(793,457,.99)],595),
                              ([(595,457,.95),(793,457,.95)],595)]:
   result,calls=self.controlled_public_draw(candidates)
   self.assertEqual(result['song_id'],expected);self.assertEqual(calls,0)

 def test_verified_public_ordinary_threshold_margin_and_strict_high(self):
  for candidates,expected in [([(595,457,.81),(793,457,.70)],595),
                              ([(595,457,.79),(793,457,.60)],None),
                              ([(595,457,.89),(793,457,.80)],None),
                              ([(595,457,.90),(793,457,.89)],None),
                              ([(595,457,.90001),(793,457,.90)],595)]:
   result,calls=self.controlled_public_draw(candidates)
   self.assertEqual(result['song_id'] if result else None,expected)
   self.assertEqual(calls,1 if expected is None else 0)

 def test_public_templates_match_once_per_reference_and_deduplicate_runner_up(self):
  image=self.screen();gray=cv2.cvtColor(np.asarray(image)[540:578,102:559],cv2.COLOR_RGB2GRAY)
  other=gray.copy();other[0,0]=0
  self.v._public_ad_templates={595:[gray,gray.copy()],793:[other]}
  with patch.object(self.v,'coop_personal_difficulty',return_value=None),patch('public_draw_recognition.cv2.matchTemplate',side_effect=[np.array([[s]],np.float64) for s in (.81,.81,.70)]) as matcher,patch.object(self.v,'_public_draw_read_title',side_effect=AssertionError('ordinary identity margin should accept')):
   result=self.v.recognize_public_draw(image)
  self.assertEqual(result['song_id'],595)
  self.assertEqual(matcher.call_count,3)
  self.assertEqual([item['song_id'] for item in self.v._public_draw_diagnostics['top_two']],[595,793])

 def test_cross_model_complement_resolves_sansan_with_exact_level_and_rejects_wrong_level(self):
  from test_refill_and_duplicate_draw import EXPERT
  with Image.open(EXPERT) as original:
   screen=original.convert('RGB')
  self.v.reset_public_draw()
  # Exact reproduction of CN #526 燦々 (EXPERT Lv.28): JP model lacks '燦' ('燎々'), CN model misreads '々' as '勺' ('燦勺').
  with patch.object(self.v,'_public_draw_read_title',return_value=[('燎々',.619),('燦勺',.971),('紫々',.676)]), \
       patch.object(self.v,'_read_coop_level_line',return_value=(28,.998)):
   result=self.v.recognize_public_draw(screen)
  self.assertIsNotNone(result)
  self.assertEqual((result['song_id'],result['difficulty']),(526,'expert'))
  self.assertEqual(self.v._public_draw_diagnostics['stage'],'confirmed_cross_model')
  # Wrong level must still reject!
  self.v.reset_public_draw()
  with patch.object(self.v,'_public_draw_read_title',return_value=[('燎々',.619),('燦勺',.971)]), \
       patch.object(self.v,'_read_coop_level_line',return_value=(27,.998)):
   self.assertIsNone(self.v.recognize_public_draw(screen))
  # Weak confidence on both models must still reject!
  self.v.reset_public_draw()
  with patch.object(self.v,'_public_draw_read_title',return_value=[('燎々',.61),('燦勺',.62)]), \
       patch.object(self.v,'_read_coop_level_line',return_value=(28,.998)):
   self.assertIsNone(self.v.recognize_public_draw(screen))

 def test_kana_exact_promotion_fixes_atoz_and_high_conf_fuzzy_verifies_level(self):
  from test_refill_and_duplicate_draw import EXPERT
  with Image.open(EXPERT) as original:
   screen=original.convert('RGB')
  # Exact reproduction of CN #125 天下トーイツ A to Z☆: small ッ vs large ツ -> kana-exact 1.0!
  self.v.reset_public_draw()
  with patch.object(self.v,'_public_draw_read_title',return_value=[('天下トーイッＡｔｏｚ☆',.852),('下t',.897)]), \
       patch.object(self.v,'_read_coop_level_line',side_effect=AssertionError('kana-exact needs no Lv fallback')):
   result=self.v.recognize_public_draw(screen)
  self.assertIsNotNone(result)
  self.assertEqual((result['song_id'],result['difficulty']),(125,'expert'))
  self.assertEqual(self.v._public_draw_diagnostics['stage'],'confirmed_title')
  # High-confidence non-kana 1-char fuzzy read corroborates via exact Lv; wrong Lv rejects even at 0.99 conf!
  for conf in (.90, .99):
   self.v.reset_public_draw()
   with patch.object(self.v,'_public_draw_read_title',return_value=[('HOWLING AMBITI0N',conf)]), \
        patch.object(self.v,'_read_coop_level_line',return_value=(26,.998)):
    result2=self.v.recognize_public_draw(screen)
   self.assertIsNotNone(result2)
   self.assertEqual(result2['song_id'],672)
   self.assertEqual(self.v._public_draw_diagnostics['stage'],'confirmed_fuzzy_level')
   self.v.reset_public_draw()
   with patch.object(self.v,'_public_draw_read_title',return_value=[('HOWLING AMBITI0N',conf)]), \
        patch.object(self.v,'_read_coop_level_line',return_value=(25,.998)):
    self.assertIsNone(self.v.recognize_public_draw(screen))
    self.assertEqual(self.v._public_draw_diagnostics['stage'],'weak_fuzzy_title')
  # Cross-model complement refuses same-engine read pairs (Grok 4.7 P1-5 catch!)
  from coop_line_recognition import cross_model_complement_candidates
  same_engine=[('japanese','燎々',.90),('japanese','燦勺',.97)]
  self.assertIsNone(cross_model_complement_candidates(same_engine,self.v._public_title_index.exact,self.v._catalog,'expert',28,'cn'))
  diff_engine=[('japanese','燎々',.62),('multilingual','燦勺',.97)]
  self.assertEqual(cross_model_complement_candidates(diff_engine,self.v._public_title_index.exact,self.v._catalog,'expert',28,'cn')[0],526)
if __name__=='__main__':unittest.main()
