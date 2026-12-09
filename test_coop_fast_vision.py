import unittest,pathlib
from PIL import Image,ImageEnhance
from vision import Vision
from test_navigation import make_runner,Options,EndScenario
class FastCoopTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.root=next(pathlib.Path('.').rglob('legend-exist-20261115063136'));cls.v=Vision()
 def image(self,n):return Image.open(self.root/n).convert('RGB')
 def test_exact_pages_and_unknown_fallback(self):
  for name,expected in [('nav-0006.jpg','vote'),('nav-0019.jpg','difficulty'),('nav-0020.jpg','download'),('nav-0031.jpg','vote')]:
   self.assertEqual(self.v.coop_fast_page(self.image(name)),expected)
 def test_dim_and_center_modal_never_take_fast_path(self):
  for name in ['nav-0006.jpg','nav-0019.jpg','nav-0031.jpg']:
   im=self.image(name);self.assertIsNone(self.v.coop_fast_page(ImageEnhance.Brightness(im).enhance(.55)))
   for rect in [(400,250,880,480),(580,310,700,390),(700,310,820,390)]:
    modal=im.copy();modal.paste('white',rect);self.assertIsNone(self.v.coop_fast_page(modal))
 def test_different_room_players_and_easy_footer_use_fast_states(self):
  root=next(pathlib.Path('.').rglob('free-easy-20261115T065156'))
  for number,expected in [('0014','vote'),('0015','roulette'),('0016','difficulty'),('0017','download')]:
   im=Image.open(root/('nav-'+number+'.jpg')).convert('RGB')
   self.assertEqual(self.v.coop_fast_page(im),expected)
  im=Image.open(root/'nav-0016.jpg').convert('RGB')
  # Portrait appearance changes must not invalidate bottom-control recognition.
  for x in (110,325,540,755,970):im.paste('blue',(x,110,x+190,325))
  self.assertEqual(self.v.coop_fast_page(im),'difficulty')
 def test_actual_easy_blue_cancel_and_early_loading_frames(self):
  root=next(pathlib.Path('.').rglob('free-easy-20261115T065156'))/'replay-frames'
  for name,expected in [('prep-karma-easy.png','difficulty'),('prep-karma-easy-ready.png','difficulty'),('prep-karma-loading.png','download')]:
   im=Image.open(root/name).convert('RGB')
   self.assertEqual(self.v.coop_fast_page(im),expected)
   modal=im.copy();modal.paste('white',(580,310,700,390))
   self.assertIsNone(self.v.coop_fast_page(modal))
 def test_actual_dialog_does_not_take_fast_path(self):
  im=Image.open(self.root/'boost-zero.png').convert('RGB')
  self.assertIsNone(self.v.coop_fast_page(im))
 def test_template_scope_is_identity_bound(self):
  im=self.image('nav-0019.jpg');v=Vision();calls=[];v._run_ocr=lambda a:calls.append(1) or []
  v._navigation_template_frame=im;v.button(im,['nonexistent']);self.assertEqual(calls,[])
  v.button(im.copy(),['nonexistent']);self.assertEqual(len(calls),1)
if __name__=='__main__':unittest.main()


