"""Offline real CP dialogs and cancellation evidence, no device calls."""
import threading,time,unittest,tempfile,json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PIL import Image
from challenge_streak import ChallengeObserver
from engine import Runner
from live_sync import LivePhaseTracker,LivePhaseUnhealthy
from engine import Options
from engine import Cancelled
from challenge_activity import run_cp_activity
from test_challenge_activity import FakeDevice,FakeObserver,FastStop

ROOT=Path(__file__).parent

class CPFailureGuardTests(unittest.TestCase):
 def test_four_positive_and_nine_negative_real_screens(self):
  base=ChallengeObserver(None)
  detector=lambda image:base.all(image,'loss_failed_title','loss_failed_message','loss_failed_exit','loss_failed_continue')
  positives=[ROOT/'验证/WHAT-AN-EXPLOSION-200CP/第三局-演出中断.png']
  positives += [ROOT/'本地数据/挑战演出'/run/name for run,name in [
   ('20261114-082316-1794673396508660800','round-001-result.png'),
   ('20261114-083836-1794674316858262800','round-004-result.png'),
   ('20261114-090425-1794675865712929900','round-001-result.png')]]
  negatives=[ROOT/'tmp/current-practice'/name for name in ['challenge_initial.png','retry.png','cost.png','team.png','overview1.png','stable_detail1.png','exp.png','points.png','loss-exit.png']]
  for path in positives+negatives:
   with self.subTest(path=path),Image.open(path) as image:
    expected=path in positives
    self.assertEqual(detector(image),expected)
    phase=LivePhaseTracker(object(),Options(),[],None,enabled=False)
    phase.set_failure_detector(detector)
    for stamp in (100.,100.25,100.5):phase._check_failure_frame(image,stamp,stamp+.01)
    if expected:
     with self.assertRaises(LivePhaseUnhealthy):phase.raise_if_unhealthy()
    else:phase.raise_if_unhealthy()

 def make_runner(self,sequence=11,age=.02):
  runner=Runner.__new__(Runner);runner.activity_frame_baseline=10
  runner.device=SimpleNamespace(_frames=threading.Condition(),_latest=Image.new('RGB',(8,8),'red'),_sequence=sequence,_latest_time=time.perf_counter()-age,
   frame=Mock(side_effect=AssertionError('no capture')),frame_fast=Mock(side_effect=AssertionError('no capture')))
  return runner

 def test_only_fresh_new_playback_frame_is_returned(self):
  for sequence,age,status in [(11,.02,'fresh'),(10,.02,'missing'),(11,2,'stale'),(11,-2,'stale')]:
   with self.subTest(sequence=sequence,age=age):
    runner=self.make_runner(sequence,age);e=runner.interruption_frame_evidence()
    self.assertEqual(e['status'],status);self.assertEqual(e['image'] is not None,status=='fresh')
    runner.device.frame.assert_not_called();runner.device.frame_fast.assert_not_called()

 def test_busy_video_lock_never_blocks_cancellation(self):
  runner=self.make_runner();locked=threading.Event();release=threading.Event()
  def holder():
   with runner.device._frames:locked.set();release.wait(2)
  worker=threading.Thread(target=holder);worker.start();locked.wait(1)
  try:
   began=time.perf_counter();e=runner.interruption_frame_evidence()
   self.assertLess(time.perf_counter()-began,.1);self.assertEqual(e['status'],'missing')
  finally:release.set();worker.join()

 def test_frozen_frame_does_not_follow_later_video(self):
  runner=self.make_runner();runner.freeze_interruption_frame()
  runner.device._latest=Image.new('RGB',(8,8),'blue')
  runner.device._sequence+=1
  self.assertEqual(runner.interruption_frame_evidence()['image'].getpixel((0,0)),(255,0,0))

 def test_confirmed_failure_original_frame_precedes_later_shared_video(self):
  runner=self.make_runner();stamp=time.perf_counter()-1
  original=Image.new('RGB',(8,8),'green')
  runner.freeze_interruption_frame(dict(reason='failed',frames=[stamp-.5,stamp-.25,stamp],image=original))
  e=runner.interruption_frame_evidence()
  self.assertEqual(e['source'],'failure_observer');self.assertEqual(e['frame_time'],stamp)
  self.assertEqual(e['image'].getpixel((0,0)),(0,128,0))

 def test_cancel_during_settlement_preserves_actual_menu_capture(self):
  with tempfile.TemporaryDirectory() as folder:
   stop=FastStop();device=FakeDevice(stop);observer=FakeObserver(device)
   kind=observer.kind
   def cancel_on_overview(image):
    if image.info['stage']=='overview':stop.set()
    return kind(image)
   observer.kind=cancel_on_overview
   class FakeRunner:
    def __init__(self,*args):pass
    def run(self):device.stage='overview'
    def interruption_frame_evidence(self):raise AssertionError('settlement must preserve menu')
   with patch('challenge_activity.Runner',FakeRunner):
    result=run_cp_activity(device,SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)]),SimpleNamespace(),SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),SimpleNamespace(region='cn',song=570,diff='hard'),stop,lambda _:None,lambda:0,1,400,folder,observer=observer)
   self.assertTrue(result['pending']);self.assertEqual(result['last_frame']['source'],'settlement')
   self.assertEqual(result['last_frame']['status'],'captured');self.assertTrue(Path(folder,'last.png').exists())

 def test_cancel_saves_playback_frame_and_never_menu_snapshot(self):
  for fresh in (True,False):
   with self.subTest(fresh=fresh),tempfile.TemporaryDirectory() as folder:
    stop=FastStop();device=FakeDevice(stop);observer=FakeObserver(device)
    device._frames=threading.Condition();device._sequence=10
    device._latest=Image.new('RGB',(1280,720),'red');device._latest_time=time.perf_counter()
    class FakeRunner:
     interruption_frame_evidence=Runner.interruption_frame_evidence
     def __init__(self,*args):self.device=device
     def run(self):
      device._sequence+=1;device._latest_time=time.perf_counter()-(0 if fresh else 2)
      raise Cancelled()
    Image.new('RGB',(1280,720),'blue').save(Path(folder,'last.png'))
    with patch('challenge_activity.Runner',FakeRunner):
     result=run_cp_activity(device,SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)]),SimpleNamespace(),SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),SimpleNamespace(region='cn',song=570,diff='hard'),stop,lambda _:None,lambda:0,1,400,folder,observer=observer)
    self.assertEqual(result['status'],'cancelled')
    self.assertEqual(result['last_frame']['status'],'fresh' if fresh else 'stale')
    if fresh:
     with Image.open(Path(folder,'last.png')) as image:self.assertEqual(image.getpixel((0,0)),(255,0,0))
    else:self.assertFalse(Path(folder,'last.png').exists())

 def test_activity_real_runner_failure_wiring_writes_partial_trace(self):
  self._real_failure_case()

 def test_diagnostic_image_error_still_releases_real_runner(self):
  self._real_failure_case(freeze_error=True)

 def _real_failure_case(self,freeze_error=False):
  from songbook import Touch
  with tempfile.TemporaryDirectory() as folder:
   output=Path(folder,'activity');user_root=Path(folder,'user')
   stop=FastStop();device=FakeDevice(stop);observer=FakeObserver(device)
   observer.base=ChallengeObserver(None)
   device.frame_time=10.;device.touch=Mock();device.release=Mock()
   device.frame_fast=lambda **kwargs:device.frame()
   device.start_foreground_guard=Mock();device.wait_foreground_guard=Mock(return_value=True)
   device.stop_foreground_guard=Mock()
   vision=Mock();vision._failed_panel=None
   vision.sync_detector.return_value.feed_at.return_value=10.
   game=SimpleNamespace(package='com.bilibili.star.bili',current_foreground=lambda:'com.bilibili.star.bili')
   events=[Touch(1.,0,'down',3),Touch(1.025,0,'up',3)]
   book=SimpleNamespace(events=lambda *args:events)
   phases=[]
   bind=LivePhaseTracker.bind_clock
   def remember(phase,clock):phases.append(phase);bind(phase,clock)
   with Image.open(ROOT/'验证/WHAT-AN-EXPLOSION-200CP/第三局-演出中断.png') as shot:
    failed=shot.convert('RGB')
   def commit():
    for stamp in (10.4,10.7,11.):phases[0]._check_failure_frame(failed,stamp,stamp+.01)
   device.commit=Mock(side_effect=commit)
   image_error=patch.object(Runner,'freeze_interruption_frame',side_effect=OSError('broken diagnostic image')) if freeze_error else nullcontext()
   with image_error,patch.object(Runner,'wait_button'),patch.object(LivePhaseTracker,'_ensure_observer'),patch.object(LivePhaseTracker,'bind_clock',remember),patch('engine.time.perf_counter',return_value=11.),patch('engine.PlaybackTimerResolution'),patch('runtime_paths.USER_ROOT',user_root):
    with self.assertRaisesRegex(Exception,'未确认'):
     run_cp_activity(device,book,vision,game,Options(song=570,diff='hard',precise_wait=False),stop,lambda _:None,lambda:0,1,400,output,observer=observer)
   summary=json.loads((output/'summary.json').read_text(encoding='utf8'))
   interrupted=summary['interrupted_playback']
   self.assertEqual(interrupted['reason'],'life_failed',summary)
   self.assertEqual(interrupted['submitted_batches'],1);self.assertEqual(interrupted['submitted_events'],1)
   trace_path=Path(interrupted['trace_path']);self.assertTrue(trace_path.is_relative_to(user_root))
   trace=json.loads(trace_path.read_text(encoding='utf8'))
   self.assertEqual(trace['interrupted_playback']['submitted_batches'],1)
   if freeze_error:
    self.assertEqual(summary['last_frame']['status'],'missing')
    self.assertFalse((output/'last.png').exists())
   else:
    self.assertEqual(summary['last_frame']['source'],'failure_observer')
    self.assertEqual(summary['last_frame']['frame_time'],11.)
   paths=[trace_path.parent/trace['failure_guard']['screenshot']]
   if not freeze_error:paths.append(output/'last.png')
   for path in paths:
    with Image.open(path) as image:self.assertEqual(image.tobytes(),failed.tobytes())
   self.assertEqual(device.commit.call_count,1);self.assertEqual(device.touch.call_count,1)
   self.assertEqual([stage for stage,_,_ in device.clicks],['selection','cost','cost','final'])
   device.release.assert_called();device.stop_foreground_guard.assert_called_once()

if __name__=='__main__':unittest.main()

