import unittest,pathlib
from unittest.mock import patch
from PIL import Image,ImageEnhance
from vision import Vision
from test_navigation import make_runner,Options,EndScenario,frame
class RecruitmentTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.root=next(pathlib.Path('.').rglob('free-easy-20261115T065156'));cls.v=Vision()
 def image(self):return Image.open(self.root/'nav-0009.jpg').convert('RGB')
 def test_real_lit_button_and_other_character_cards(self):
  r=self.v.recognize_coop_recruitment(self.image());self.assertTrue(r['start_enabled']);self.assertEqual(r['other_players'],3)
 def test_actual_decorated_single_peer_lit_and_earlier_dark_lobby(self):
  root=pathlib.Path(__file__).parent/'验证/公开自由房双局/free-easy-handoff-20261115-0115'
  lit=Image.open(root/'nav-0237.jpg').convert('RGB')
  result=self.v.recognize_coop_recruitment(lit)
  self.assertEqual(result['other_players'],1);self.assertTrue(result['start_enabled'])
  self.assertEqual(result['hit'][0],'立刻开始')
  dark=Image.open(root/'nav-0100.jpg').convert('RGB')
  result=self.v.recognize_coop_recruitment(dark)
  self.assertEqual(result['other_players'],0);self.assertFalse(result['start_enabled']);self.assertIsNone(result['hit'])
  # A lit control without any peer is still unauthorized; a peer without a
  # lit control also remains passive, even with the decorative border.
  no_peer=lit.copy();no_peer.paste(dark.crop((325,110,515,325)),(325,110))
  result=self.v.recognize_coop_recruitment(no_peer)
  self.assertFalse(result['start_enabled']);self.assertEqual(result['other_players'],0)
  grey=lit.copy();grey.paste(dark.crop((920,615,1185,680)),(920,615))
  self.assertFalse(self.v.recognize_coop_recruitment(grey)['start_enabled'])
  modal=lit.copy();modal.paste('white',(440,245,840,450))
  self.assertIsNone(self.v.recognize_coop_recruitment(modal))
 def test_real_empty_lobby_shifted_badges_wait_without_click(self):
  root=next(pathlib.Path('.').rglob('two-free-20261115T072002'))
  im=Image.open(root/'nav-0010.jpg').convert('RGB')
  result=self.v.recognize_coop_recruitment(im)
  self.assertEqual(result['other_players'],0)
  self.assertFalse(result['start_enabled']);self.assertIsNone(result['hit'])
  self.assertEqual(self.v.coop_fast_page(im),'recruitment')
 def test_grey_button_or_empty_seats_never_enable_start(self):
  im=self.image();im.paste('grey',(920,615,1180,679));r=self.v.recognize_coop_recruitment(im);self.assertIsNotNone(r);self.assertFalse(r['start_enabled'])
  im=self.image()
  for x in (325,540,755,970):im.paste('grey',(x,110,x+190,325))
  r=self.v.recognize_coop_recruitment(im);self.assertEqual(r['other_players'],0);self.assertFalse(r['start_enabled'])
 def test_unknown_page_is_not_recruitment(self):
  self.assertIsNone(self.v.recognize_coop_recruitment(Image.new('RGB',(1280,720))))
 def test_decorated_public_lobby_is_passive_only_and_center_overlay_is_rejected(self):
  root=next(pathlib.Path('.').glob('验证/公开自由房双局/free-easy-20261115-002827'))
  for name in ('nav-0031.jpg','nav-0045.jpg'):
   with Image.open(root/name) as source:im=source.convert('RGB')
   result=self.v.recognize_coop_recruitment(im)
   self.assertIsNotNone(result)
   self.assertFalse(result['start_enabled']);self.assertIsNone(result['hit'])
   self.assertEqual(self.v.coop_fast_page(im),'recruitment')
   im.paste('white',(440,245,840,450))
   self.assertIsNone(self.v.recognize_coop_recruitment(im))
 def run_case(self,enabled,others):
  r=make_runner(Options(mode='\u534f\u529b'),[frame(),frame(),frame()]);r.vision.recognize_coop_recruitment=lambda im:dict(start_enabled=enabled,other_players=others,hit=('start',.8,.9,1) if enabled else None)
  ticks=iter([0,0,120,240,360,480]);clock=lambda:next(ticks,600)
  with patch('engine.time.monotonic',clock):
   with self.assertRaises(EndScenario):r.navigate()
  return r
 def test_empty_or_grey_lobby_survives_over_100_seconds_without_click(self):
  for enabled,others in [(False,0),(False,2),(True,0)]:self.assertEqual(self.run_case(enabled,others).presses,[])
 def test_free_room_can_start_with_a_peer_without_waiting_thirty_seconds(self):
  options=Options(mode='协力',room='自由房间')
  r=make_runner(options,[frame(),frame(),frame()])
  r.vision.recognize_coop_recruitment=lambda im:dict(start_enabled=True,other_players=1,hit=('start',.8,.9,1))
  with patch('engine.time.monotonic',return_value=1):
   with self.assertRaises(EndScenario):r.navigate()
  self.assertEqual(r.presses,['start'])
 def test_two_stable_lit_frames_after_wait_start_once(self):
  self.assertEqual(self.run_case(True,2).presses,['start'])
if __name__=='__main__':unittest.main()
