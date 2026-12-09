"""Offline pinned-public-room execution, recorded screenshots, no device access."""
import pathlib,unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image,ImageEnhance
import cv2,numpy as np
from vision import Vision
from public_room_entry import PublicRoomEntry,eligible,recognize_public_room,quick_public_room
from test_navigation import make_runner,Options,EndScenario
ROOT=pathlib.Path(__file__).parent
FREE=next((ROOT/'\u9a8c\u8bc1').rglob('room-free-selected.png'))
LEGEND=next((ROOT/'\u9a8c\u8bc1').rglob('room-legend-selected.png'))
CHIEF=next((ROOT/'\u9a8c\u8bc1').rglob('room-other-with-legend.png'))
VOTE=LEGEND.parent/'nav-0006.jpg'
def image(path):
 with Image.open(path) as im:return im.convert('RGB')
class Device:
 def __init__(self):self.taps=[];self.touches=[]
 def tap(self,x,y,**kwargs):self.taps.append((x,y,kwargs))
 def touch(self,*args):self.touches.append(args)
 def commit(self):pass
 def release(self):pass
class Harness:
 def __init__(self,vision,frames):
  self.vision=vision;self.device=Device();self.frames=iter(frames);self.captures=0;self.waits=[];self.logs=[]
  self.o=Options(mode='\u534f\u529b',room='\u81ea\u7531\u623f\u95f4')
 def wait(self,t=0):self.waits.append(t)
 def foreground(self):pass
 def frame(self,fast=False):self.captures+=1;return next(self.frames)
 def phase(self,text):self.logs.append(text)
 def log(self,text):self.logs.append(text)
class PublicRoomEntryTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.v=Vision();cls.v._run_ocr=lambda a:(_ for _ in ()).throw(AssertionError('recorded free-room path must not OCR'))
 def test_real_four_center_names_and_dim_modal_rejection(self):
  beginner=ROOT/'verification/1.0.1-public-result/public-after-user-replay-live.png'
  for path,expected in [(FREE,'自由房间'),(LEGEND,'传说房间'),(CHIEF,'首席房间'),(beginner,'新手房间')]:
   frame=image(path)
   self.assertEqual(recognize_public_room(self.v,frame),expected)
   self.assertIsNone(recognize_public_room(self.v,ImageEnhance.Brightness(frame).enhance(.55)))
  self.assertIsNone(recognize_public_room(self.v,image(VOTE)))
 def test_selected_free_confirms_once_and_returns_first_vote_frame(self):
  vote=image(VOTE);h=Harness(self.v,[image(FREE),vote]);entry=PublicRoomEntry(h,image(FREE))
  result=entry.run();self.assertIs(result,vote);self.assertEqual(h.captures,2);self.assertEqual(len(h.device.taps),1)
  self.assertEqual(h.device.touches,[])
 def test_locked_cards_can_be_crossed_without_starting_a_locked_room(self):
  evidence=ROOT/'verification/cn-room-roi-alignment'
  legend=image(evidence/'locked-legend-regions.png'); chief=image(evidence/'locked-chief-regions.png')
  beginner=image(ROOT/'verification/1.0.1-public-result/public-after-user-replay-live.png')
  vote=image(VOTE)
  for frame,name in ((legend,'传说房间'),(chief,'首席房间')):
   self.assertEqual(recognize_public_room(self.v,frame),name)
   self.assertIsNone(recognize_public_room(self.v,ImageEnhance.Brightness(frame).enhance(.55)))
   locked=Harness(self.v,[frame]);locked.o.room=name
   with self.assertRaisesRegex(RuntimeError,'综合能力不足'):PublicRoomEntry(locked,frame).run()
   self.assertEqual(locked.device.taps,[])
  route=Harness(self.v,[legend,chief,chief,beginner,beginner,vote]);route.o.room='新手房间'
  self.assertIs(PublicRoomEntry(route,legend).run(),vote)
  self.assertEqual([(x,y) for x,y,_ in route.device.taps],[(300/1280,360/720)]*2+[(1050/1280,650/720)])
 def test_already_entered_during_guard_hands_off_without_click(self):
  vote=image(VOTE);h=Harness(self.v,[vote]);self.assertIs(PublicRoomEntry(h,image(FREE)).run(),vote)
  self.assertEqual(h.captures,1);self.assertEqual(h.device.taps,[])
 def test_wrong_center_taps_left_then_rechecks(self):
  vote=image(VOTE);h=Harness(self.v,[image(CHIEF),image(FREE),image(FREE),vote])
  self.assertIs(PublicRoomEntry(h,image(CHIEF)).run(),vote)
  self.assertEqual(len(h.device.taps),2)
  self.assertEqual(h.device.taps[0][:2],(300/1280,360/720))
  self.assertEqual(h.device.touches,[])
  self.assertIn(1.,h.waits)
 def test_wrong_center_taps_right_then_rechecks(self):
  vote=image(VOTE);h=Harness(self.v,[image(CHIEF),image(LEGEND),image(LEGEND),vote]);h.o.room='传说房间'
  self.assertIs(PublicRoomEntry(h,image(CHIEF)).run(),vote)
  self.assertEqual(h.device.taps[0][:2],(900/1280,360/720))
  self.assertEqual(h.device.touches,[])
  self.assertIn(1.,h.waits)
 def test_legacy_room_ocr_does_not_gate_and_dim_modal_never_confirms(self):
  vote=image(VOTE);h=Harness(self.v,[image(FREE),vote])
  with patch.object(self.v,'recognize_coop_room',side_effect=AssertionError('legacy room OCR forbidden')):
   self.assertIs(PublicRoomEntry(h,image(FREE)).run(),vote)
  self.assertEqual(len(h.device.taps),1)
  dim=ImageEnhance.Brightness(image(FREE)).enhance(.55);h=Harness(self.v,[])
  with self.assertRaises(RuntimeError):PublicRoomEntry(h,dim).run()
  self.assertEqual(h.device.taps,[])
 def test_confirmed_search_survives_over_30_seconds_without_cancel(self):
  vote=image(VOTE);h=Harness(self.v,[image(FREE),image(FREE),vote]);entry=PublicRoomEntry(h,image(FREE))
  entry.matching=lambda a:True
  ticks=iter([0,20,40,60,80,100])
  with patch('public_room_entry.time.monotonic',side_effect=lambda:next(ticks)):
   entry.verify_room_entry('not entered')
  self.assertIs(entry.entered_image,vote);self.assertEqual(h.captures,3)
  self.assertEqual(h.device.taps,[]);self.assertEqual(h.device.touches,[])
 def test_unknown_page_wait_is_bounded_and_never_reconfirms(self):
  h=Harness(self.v,[image(FREE)]);entry=PublicRoomEntry(h,image(FREE));entry.matching=lambda a:False
  ticks=iter([0,20,40])
  with patch('public_room_entry.time.monotonic',side_effect=lambda:next(ticks)):
   with self.assertRaises(RuntimeError):entry.verify_room_entry('not entered')
  self.assertEqual(h.device.taps,[])
 def test_ranked_room_uses_same_selector_private_keeps_own_flow(self):
  vote=image(VOTE);h=Harness(self.v,[image(LEGEND),vote]);h.o.room='传说房间'
  self.assertTrue(eligible(h,image(LEGEND)))
  self.assertIs(PublicRoomEntry(h,image(LEGEND)).run(),vote)
  self.assertEqual(len(h.device.taps),1)
  h.o.room='\u81ea\u7531\u623f\u95f4';h.o.mode='\u8f66\u961f';self.assertFalse(eligible(h,image(FREE)))
 def test_engine_consumes_handoff_vote_without_extra_capture(self):
  vote=image(VOTE);r=make_runner(Options(mode='\u534f\u529b',room='\u81ea\u7531\u623f\u95f4',pick='\u4e0d\u6307\u5b9a\u6b4c\u66f2'),[image(FREE),image(FREE),vote]);r.vision=self.v;r.device=Device()
  with self.assertRaises(EndScenario):r.navigate()
  self.assertEqual(len(r.device.taps),1);self.assertIn('\u4e0d\u6307\u5b9a\u6b4c\u66f2',r.presses)
if __name__=='__main__':unittest.main()
