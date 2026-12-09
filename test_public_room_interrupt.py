import unittest
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from PIL import Image
from public_room_interrupt import PublicRoomInterrupt,interrupt_control,_template,INTERRUPT_ROI,OK_ROI,BUTTON_CANDIDATES
class Vision:
 def _prepare(self,im):return np.asarray(im.convert('RGB'))
 def _to_screen(self,x,y):return x,y

def popup():
 a=np.full((720,1280,3),255,dtype=np.uint8)
 for name,(x,y) in [('public-interrupt-return.png',(520,350)),('public-interrupt-ok.png',(594,503))]:
  r=_template(name);h,w=r.shape;a[y:y+h,x:x+w]=r[:,:,None]
 return Image.fromarray(a)
class Tests(unittest.TestCase):
 def test_each_observed_candidate_requires_interrupt_anchor(self):
  for name in BUTTON_CANDIDATES:
   a=np.full((720,1280,3),255,dtype=np.uint8)
   r=_template(name);h,w=r.shape;a[503:503+h,594:594+w]=r[:,:,None]
   self.assertIsNone(interrupt_control(Vision(),Image.fromarray(a)))
   r=_template('public-interrupt-return.png');h,w=r.shape;a[350:350+h,520:520+w]=r[:,:,None]
   self.assertIsNotNone(interrupt_control(Vision(),Image.fromarray(a)),name)
 def test_cold_start_and_post_vote_return_keep_room_and_count(self):
  from test_navigation import make_runner,Options,frame,EndScenario
  for images in ([frame('interrupted')],[frame('选曲方式','不指定歌曲'),frame('interrupted')]):
   r=make_runner(Options(mode='协力',region='cn',room='新手房间',count=1),images)
   def dismiss(handler,runner,image):return 'interrupted' in image['buttons']
   with patch.object(PublicRoomInterrupt,'dismiss',dismiss):
    with self.assertRaises(EndScenario):r.navigate()
   self.assertEqual(r.o.room,'新手房间');self.assertEqual(r.done,0);self.assertEqual(r.played,[])
 def test_positive_and_unrelated_confirm(self):
  v=Vision();im=popup();hit=interrupt_control(v,im);self.assertIsNotNone(hit)
  a=np.array(im);a[312:384,426:841]=255
  self.assertIsNone(interrupt_control(v,Image.fromarray(a)))
  a=np.array(im);a[500:550,580:700]=255
  self.assertIsNone(interrupt_control(v,Image.fromarray(a)))
  self.assertIsNone(interrupt_control(v,Image.new('RGB',(800,600))))
 def test_fresh_recheck_and_five_seconds(self):
  taps=[];waits=[];v=Vision();r=SimpleNamespace(vision=v,device=SimpleNamespace(tap=lambda *a,**k:taps.append(a)),frame=lambda:popup(),foreground=lambda:None,wait=lambda t=0:waits.append(t),log=lambda s:None)
  h=PublicRoomInterrupt()
  with patch('public_room_interrupt.time.monotonic',side_effect=[0,1,5]):
   self.assertTrue(h.dismiss(r,popup()));self.assertFalse(h.dismiss(r,popup()))
   r.frame=lambda:Image.new('RGB',(1280,720),'white')
   self.assertFalse(h.dismiss(r,popup()))
  self.assertEqual(len(taps),1);self.assertIn(1.,waits)

 def test_network_error_and_room_disband_modals_dismiss_while_spend_and_match_wait_denied(self):
  from pathlib import Path
  from PIL import ImageDraw
  from vision import Vision as RealVision
  from test_fast_coop_bailout import _synthetic_modal, _cn_font
  real_v = RealVision()
  def single_modal(title, lines, btn, pink=False):
   a = np.full((720, 1280, 3), 24, dtype=np.uint8)
   a[204:515, 332:948] = (252, 252, 252)
   a[266:269, 384:916] = (238, 60, 115)
   a[415:483, 520:760] = (245, 58, 112) if pink else (242, 242, 244)
   im = Image.fromarray(a)
   d = ImageDraw.Draw(im)
   d.text((400, 230), title, font=_cn_font(26), fill=(80, 80, 80))
   for idx, line in enumerate(lines):
    d.text((400, 305 + idx * 32), line, font=_cn_font(22), fill=(65, 65, 65))
   d.text((612, 433), btn, font=_cn_font(28), fill=(255, 255, 255) if pink else (75, 75, 75))
   return im
  # Single-button disband / network error (white or pink button) -> returns center button point
  pt1 = interrupt_control(real_v, single_modal('连接错误', ['由于网络异常，房间已解散。', '将返回房间选择界面。'], '确定', pink=False))
  self.assertIsNotNone(pt1); self.assertTrue(520 <= pt1[0] <= 760 and 410 <= pt1[1] <= 490)
  pt2 = interrupt_control(real_v, single_modal('提示', ['因其他玩家断开连接，房间已解散。'], '返回', pink=True))
  self.assertIsNotNone(pt2)
  # Network error retry modal -> clicks right-hand [重试], never [取消]/[返回标题]
  pt3 = interrupt_control(real_v, _synthetic_modal('错误', ['连接失败。'], '取消', '重试', modal_y0=132, modal_y1=586, btn_y=526))
  self.assertIsNotNone(pt3); self.assertGreater(pt3[0], 640)
  pt4 = interrupt_control(real_v, _synthetic_modal('通信错误', ['无法与服务器连接。'], '返回标题', '重试'))
  self.assertIsNotNone(pt4); self.assertGreater(pt4[0], 640)
  # Network error retry modal with '是否重试？' must STILL click [重试] (Grok 4.7 P2-8 catch!)
  pt5 = interrupt_control(real_v, _synthetic_modal('错误', ['连接失败，是否重试？'], '取消', '重试'))
  self.assertIsNotNone(pt5); self.assertGreater(pt5[0], 640)
  # Yes/no question on non-retry modal with '是否' + [确定] remains strictly DENIED
  self.assertIsNone(interrupt_control(real_v, single_modal('提示', ['网络异常，是否返回房间选择界面？'], '确定')))
  # Matchmaking wait, boost/spend, solo-continue, abort-confirm, and unknown notice -> strictly DENIED
  for denied in (
   single_modal('匹配中', ['正在寻找房间...'], '取消'),
   _synthetic_modal('恢复LIVE BOOST', ['是否消耗100星石回复体力？'], '取消', '确定'),
   _synthetic_modal('连接错误', ['通信已中断。是否继续演出？', '※本次演出将变为单人演出※'], '中断', '继续'),
   _synthetic_modal('中断', ['确认中断当前演出返回主页吗？'], '取消', '中断'),
   single_modal('活动通知', ['今日维护公告已发布。'], '确定'),
  ):
   self.assertIsNone(interrupt_control(real_v, denied))
  # Real captured boost-zero modal must also remain strictly DENIED
  boost_zero = Path(__file__).parent / '验证/传说房EXIST实测/legend-exist-20261115063136/boost-zero.png'
  if boost_zero.is_file():
   with Image.open(boost_zero) as bz:
    self.assertIsNone(interrupt_control(real_v, bz.convert('RGB')))

 def test_stacked_second_teammate_exit_popup_bypasses_five_second_cooldown(self):
  from PIL import ImageDraw
  from vision import Vision as RealVision
  from test_fast_coop_bailout import _cn_font
  real_v = RealVision()
  def exit_modal(player_name):
   a = np.full((720, 1280, 3), 80, dtype=np.uint8)
   a[132:592, 336:948] = (252, 252, 252)
   a[196:199, 384:916] = (238, 60, 115)
   a[490:558, 520:760] = (242, 242, 244)
   im = Image.fromarray(a)
   d = ImageDraw.Draw(im)
   d.text((400, 155), '错误', font=_cn_font(26), fill=(80, 80, 80))
   d.text((460, 315), f'由于{player_name}退出房间。', font=_cn_font(22), fill=(65, 65, 65))
   d.text((510, 350), '将返回房间选择界面。', font=_cn_font(22), fill=(65, 65, 65))
   d.text((612, 506), '确定', font=_cn_font(28), fill=(75, 75, 75))
   return im

  m1 = exit_modal('一二三')
  m2 = exit_modal('四弦六弦七弦')
  blank_transition = Image.new('RGB', (1280, 720), (15, 15, 15))
  frames = [m1]
  taps = []
  r = SimpleNamespace(
   vision=real_v,
   device=SimpleNamespace(tap=lambda *a, **k: taps.append(a)),
   frame=lambda: frames[0],
   foreground=lambda: None,
   wait=lambda t=0: None,
   log=lambda s: None,
  )
  h = PublicRoomInterrupt()
  with patch('public_room_interrupt.time.monotonic', side_effect=[0.0, 1.0, 1.3, 2.2, 3.9]):
   self.assertTrue(h.dismiss(r, m1))
   # Transition gap frame 1.0s later must NOT erase stacked-modal baseline!
   self.assertFalse(h.dismiss(r, blank_transition))
   # Different stacked popup 1.3s later MUST still bypass 5s cooldown and dismiss immediately!
   frames[0] = m2
   self.assertTrue(h.dismiss(r, m2))
   # Same popup m2 0.9s after entry (before 1.5s post-wait settle) stays throttled even with force=True!
   self.assertFalse(h.dismiss(r, m2, force=True))
   # Identical stacked popup forced after >=1.5s post-wait settle (1.3 + 1.0 + 1.5 = 3.8s) IS dismissed!
   self.assertTrue(h.dismiss(r, m2, force=True))
  self.assertEqual(len(taps), 3)

 def test_public_room_entry_hands_off_stacked_error_modal_instead_of_crashing(self):
  from vision import Vision as RealVision
  from public_room_entry import PublicRoomEntry
  from engine import Options
  from PIL import ImageDraw
  from test_fast_coop_bailout import _cn_font
  real_v = RealVision()
  a = np.full((720, 1280, 3), 80, dtype=np.uint8)
  a[132:592, 336:948] = (252, 252, 252)
  a[196:199, 384:916] = (238, 60, 115)
  a[490:558, 520:760] = (242, 242, 244)
  im = Image.fromarray(a)
  d = ImageDraw.Draw(im)
  d.text((400, 155), '错误', font=_cn_font(26), fill=(80, 80, 80))
  d.text((460, 315), '由于四弦六弦七弦退出房间。', font=_cn_font(22), fill=(65, 65, 65))
  d.text((510, 350), '将返回房间选择界面。', font=_cn_font(22), fill=(65, 65, 65))
  d.text((612, 506), '确定', font=_cn_font(28), fill=(75, 75, 75))

  logs = []
  r = SimpleNamespace(
   o=Options(mode='协力', region='cn', room='传说房间'),
   vision=real_v,
   device=SimpleNamespace(tap=lambda *a, **k: None),
   frame=lambda fast=False: im,
   foreground=lambda: None,
   wait=lambda t=0: None,
   log=logs.append,
   phase=lambda s: None,
  )
  entry = PublicRoomEntry(r, im)
  handed = entry.run()
  self.assertIs(handed, im)
  self.assertTrue(entry.interrupted)
  self.assertTrue(any('游戏中断提示' in m for m in logs))

 def test_network_retry_modal_retries_fast_then_resumes_five_second_throttle_when_cleared(self):
  import public_room_interrupt as pri
  from vision import Vision as RealVision
  from test_fast_coop_bailout import _synthetic_modal
  real_v = RealVision()
  retry_img = _synthetic_modal('错误', ['连接失败。'], '取消', '重试', modal_y0=132, modal_y1=586, btn_y=526)
  clear_img = Image.new('RGB', (1280, 720), (30, 30, 30))
  frames = [retry_img]
  taps = []
  r = SimpleNamespace(
   vision=real_v,
   device=SimpleNamespace(tap=lambda *a, **k: taps.append(a)),
   frame=lambda: frames[0],
   foreground=lambda: None,
   wait=lambda t=0: None,
   log=lambda s: None,
  )
  h = PublicRoomInterrupt()
  ocr_calls = [0]
  orig_detect = pri._interrupt_control_with_label
  def counting_detect(vision, image):
   ocr_calls[0] += 1
   return orig_detect(vision, image)

  # t=0.0: tap #1 (settle=1.0)
  # t=2.0: <1.5s after settle -> throttled (no detect call)
  # t=2.6: >=1.5s after settle -> retry_ready bypasses 5s throttle -> tap #2 (settle=3.6)
  # t=5.2: >=1.5s after settle -> tap #3 (settle=6.2)
  # t=7.8: modal gone -> retry_ready checks once, returns False, stamps last_check=7.8
  # t=8.0: 0.2s later -> throttled (must NOT spam detect every frame!)
  # t=11.5: >=5.0s after settle 6.2 -> expires last_dismiss_label back to ''
  with patch.object(pri, '_interrupt_control_with_label', side_effect=counting_detect), \
       patch('public_room_interrupt.time.monotonic', side_effect=[0.0, 2.0, 2.6, 5.2, 7.8, 8.0, 11.5]):
   self.assertTrue(h.dismiss(r, retry_img))
   self.assertEqual(h.last_dismiss_label, '网络错误重试')
   self.assertFalse(h.dismiss(r, retry_img))
   self.assertTrue(h.dismiss(r, retry_img))
   self.assertTrue(h.dismiss(r, retry_img))
   frames[0] = clear_img
   before_clear = ocr_calls[0]
   self.assertFalse(h.dismiss(r, clear_img))
   after_clear = ocr_calls[0]
   self.assertEqual(after_clear, before_clear + 1)
   # Next frame 0.2s later must NOT invoke _interrupt_control_with_label again!
   self.assertFalse(h.dismiss(r, clear_img))
   self.assertEqual(ocr_calls[0], after_clear)
   # After 5s from last settle, last_dismiss_label expires cleanly.
   self.assertFalse(h.dismiss(r, clear_img))
   self.assertEqual(h.last_dismiss_label, '')
  self.assertEqual(len(taps), 3)

if __name__=='__main__':unittest.main()
