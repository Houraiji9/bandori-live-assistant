"""Offline activity tests. No real device/tool calls, including full paid route."""
import json,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from challenge_activity import CPActivityObserver,run_cp_activity,ChallengeError
ROOT=Path(__file__).parent
class FastStop:
 def __init__(self):self.value=False
 def wait(self,t=0):return self.value
 def set(self):self.value=True
 def is_set(self):return self.value

class FakeDevice:
 phone=False
 def __init__(self,stop,cost=400):self.stage='selection';self.owned=2000;self.selected=200;self.cost=cost;self.starts=0;self.clicks=[];self.stop=stop;self.cancel_on_start=False;self.actual_debit=cost
 def frame(self):
  image=Image.new('RGB',(1280,720));image.info['stage']=self.stage;return image
 def tap(self,x,y):
  self.clicks.append((self.stage,x,y))
  if self.stage=='selection':self.stage='cost'
  elif self.stage=='cost':
   if y<.7:self.selected=self.cost
   else:self.stage='final'
  elif self.stage=='final':
   self.starts+=1;self.owned-=self.actual_debit
   if self.cancel_on_start:self.stop.set()
  elif self.stage=='overview':self.stage='result'
  elif self.stage=='result':self.stage='exp'
  elif self.stage=='exp':self.stage='points'
  elif self.stage=='points':self.stage='selection'
 def release(self):pass

class FakeObserver:
 def __init__(self,device):self.device=device;self.base=SimpleNamespace(rgb=lambda image:None);self.visible=[200,400,800,1600];self.final_value=device.cost
 def kind(self,image):return image.info['stage']
 def identity(self,image,page):return self.kind(image)==page
 def bind_selection(self,image):
  if self.kind(image)!='selection':raise ChallengeError('not selection')
 def tiers(self,image):return {'values':self.visible,'selected':self.device.selected,'rows':{v:i for i,v in enumerate(self.visible)}}
 def balance(self,image,page):raise AssertionError('Balance OCR must never be called')
 def final_cost(self,image):return self.final_value
 def result(self,image):return dict(counts=dict(perfect=10,great=0,good=0,bad=0,miss=0),max_combo=10,ap=True)

class ActivityRouteTests(unittest.TestCase):
 def test_settlement_overlays_wait_then_clear_layers_without_another_cp_start(self):
  with tempfile.TemporaryDirectory() as folder:
   stop=FastStop()
   class OverlayDevice(FakeDevice):
    def __init__(self):
     super().__init__(stop,400);self.overlays=[];self.popup_clicks=[]
    def frame(self):
     image=super().frame()
     if self.overlays:
      image.info['popup']=self.overlays[0]
      if self.overlays[0][1] is None:self.overlays.pop(0)
     return image
    def tap(self,x,y):
     if self.overlays:
      self.popup_clicks.append((self.overlays.pop(0)[0],x,y));return
     super().tap(x,y)
   device=OverlayDevice();observer=FakeObserver(device);scanned=[]
   class FakeRunner:
    def __init__(self,*args):pass
    def run(self):
     device.stage='overview'
     device.overlays=[('获得报酬',None),('获得报酬',(640,620)),('任务报酬',(640,620))]
   def scan(image):
    scanned.append(image.info['stage']);return image.info.get('popup')
   vision=SimpleNamespace(_prepare=lambda image:image,_to_screen=lambda x,y:(x,y))
   with patch('challenge_activity.Runner',FakeRunner),patch('settlement_popups.settlement_popup_scan',side_effect=scan):
    result=run_cp_activity(device,SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)]),vision,SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),SimpleNamespace(region='cn',song=570,diff='hard'),stop,lambda x:None,lambda:0,1,400,folder,observer=observer)
   self.assertEqual(device.popup_clicks,[('获得报酬',.5,620/720),('任务报酬',.5,620/720)])
   self.assertEqual(device.starts,1);self.assertEqual(result['spent'],400)
   self.assertEqual(result['return_status'],'selection_ready')
   self.assertFalse(set(scanned)&{'cost','final'})

 def test_each_snapshot_is_compiled_before_any_cp_navigation_and_passed_to_runner(self):
  with tempfile.TemporaryDirectory() as folder:
   stop=FastStop();device=FakeDevice(stop,400);observer=FakeObserver(device);snapshots=[];used=[]
   class Snapshot:
    def __init__(self):self.compiled=False
    def events(self,*args):
     self.compiled=True;return [SimpleNamespace(finger=0)]
   class Book:
    def playback_snapshot(self,*args):
     self.assert_stage=device.stage
     if device.stage!='selection':raise AssertionError('Snapshot created after navigation')
     snapshot=Snapshot();snapshots.append(snapshot);return snapshot
    def events(self,*args):raise AssertionError('Mutable outer book must not be compiled')
   original=device.tap
   def tap(x,y):
    if device.stage=='selection':self.assertTrue(snapshots[-1].compiled)
    original(x,y)
   device.tap=tap
   class FakeRunner:
    def __init__(self,dev,book,*args):used.append(book)
    def run(self):device.stage='overview'
   options=SimpleNamespace(region='cn',song=570,diff='hard')
   with patch('challenge_activity.Runner',FakeRunner):
    result=run_cp_activity(device,Book(),None,SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),options,stop,lambda x:None,lambda:0,2,400,folder,observer=observer)
   self.assertEqual(result['rounds'],2);self.assertEqual(used,snapshots)

 def test_invalid_first_snapshot_refuses_before_any_cp_click(self):
  with tempfile.TemporaryDirectory() as folder:
   stop=FastStop();device=FakeDevice(stop,400);observer=FakeObserver(device)
   class Book:
    def playback_snapshot(self,*args):return SimpleNamespace(events=lambda *args:[])
    def events(self,*args):return [SimpleNamespace(finger=0)]
   with self.assertRaises(ChallengeError):
    run_cp_activity(device,Book(),None,SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),SimpleNamespace(region='cn',song=570,diff='hard'),stop,lambda x:None,lambda:0,1,400,folder,observer=observer)
   self.assertEqual(device.clicks,[]);self.assertEqual(device.starts,0)

 def test_stop_after_second_matching_result_keeps_verified_round(self):
  with tempfile.TemporaryDirectory() as folder:
   def configure(dev,observer):
    original=observer.result;calls=[0]
    def result(image):
     proof=original(image);calls[0]+=1
     if calls[0]==2:dev.stop.set()
     return proof
    observer.result=result
   dev,result=self.run_fake(folder,configure=configure)
   self.assertEqual(result['status'],'cancelled');self.assertEqual(result['rounds'],1)
   self.assertEqual(len(result['results']),1);self.assertFalse(result['pending'])
   self.assertEqual(dev.starts,1)
   self.assertTrue(Path(folder,'round-001-result.json').is_file())

 def test_stop_after_only_first_result_keeps_pending_without_claiming_verified_round(self):
  with tempfile.TemporaryDirectory() as folder:
   def configure(dev,observer):
    original=observer.result
    def result(image):dev.stop.set();return original(image)
    observer.result=result
   dev,result=self.run_fake(folder,configure=configure)
   self.assertEqual(result['status'],'cancelled');self.assertEqual(result['rounds'],0)
   self.assertTrue(result['pending']);self.assertEqual(dev.starts,1)
   self.assertFalse(Path(folder,'round-001-result.json').is_file())
 def test_result_return_can_skip_exp_without_duplicate_start_or_unknown_click(self):
  with tempfile.TemporaryDirectory() as folder:
   def configure(dev,ob):
    original=dev.tap
    def tap(x,y):
     page=dev.stage;original(x,y)
     if page=='result':dev.stage='points'
    dev.tap=tap
   dev,result=self.run_fake(folder,count=2,configure=configure)
   self.assertEqual(result['status'],'done');self.assertEqual(dev.starts,2)
   self.assertEqual(result['return_status'],'selection_ready');self.assertFalse(result['pending'])
   self.assertFalse(any(page=='exp' for page,x,y in dev.clicks))

 def test_finite_verified_result_remains_done_if_return_page_is_unexpected(self):
  with tempfile.TemporaryDirectory() as folder:
   seen=[]
   def configure(dev,ob):
    seen.append(dev);original=dev.tap
    def tap(x,y):
     page=dev.stage;original(x,y)
     if page=='points':dev.stage='final'
    dev.tap=tap
   dev,result=self.run_fake(folder,configure=configure)
   self.assertEqual(result['status'],'done');self.assertEqual(result['rounds'],1)
   self.assertEqual(result['return_status'],'stopped');self.assertFalse(result['pending'])
   self.assertEqual(dev.starts,1)
   self.assertIn('实际 final',result['reason'])

 def test_continuous_verified_result_stops_before_next_start_on_bad_return(self):
  with tempfile.TemporaryDirectory() as folder:
   seen=[]
   def configure(dev,ob):
    seen.append(dev);original=dev.tap
    def tap(x,y):
     page=dev.stage;original(x,y)
     if page=='points':dev.stage='final'
    dev.tap=tap
   with self.assertRaises(ChallengeError):self.run_fake(folder,count=0,drain=True,configure=configure)
   result=json.loads(Path(folder,'summary.json').read_text(encoding='utf8'))
   self.assertEqual(result['status'],'stopped');self.assertEqual(result['rounds'],1)
   self.assertFalse(result['pending']);self.assertEqual(seen[0].starts,1)

 def test_paid_results_use_only_each_completed_runner_micro_evidence(self):
  with tempfile.TemporaryDirectory() as folder:
   stop=FastStop();device=FakeDevice(stop,400);observer=FakeObserver(device)
   options=SimpleNamespace(region='cn',song=570,diff='hard')
   evidence={'plan_id':'completed-first','applied':True,'offset_count':2}
   stale={'plan_id':'stale-book-plan','applied':True,'offset_count':999}
   book=SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)],micro_execution=stale)
   created=[]
   class CompletedRunner:
    def __init__(self,*args):self.completed_micro=None;created.append(self)
    def run(self):
     self.completed_micro=evidence if len(created)==1 else None
     device.stage='overview'
   with patch('challenge_activity.Runner',CompletedRunner):
    result=run_cp_activity(device,book,None,SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),options,stop,lambda x:None,lambda:0,2,400,folder,observer=observer)
   self.assertEqual(result['status'],'done');self.assertEqual(result['spent'],800)
   first,second=result['results'];self.assertEqual(first['micro'],evidence);self.assertNotIn('micro',second)
   evidence['offset_count']=100
   self.assertEqual(first['micro']['offset_count'],2)
   saved=json.loads(Path(folder,'round-001-result.json').read_text(encoding='utf-8'))
   self.assertEqual(saved['micro']['plan_id'],'completed-first')
   saved_second=json.loads(Path(folder,'round-002-result.json').read_text(encoding='utf-8'))
   self.assertNotIn('micro',saved_second)

 def run_fake(self,folder,count=1,cost=400,configure=None,drain=False,log=lambda _:None):
  stop=FastStop();device=FakeDevice(stop,cost);observer=FakeObserver(device)
  if configure:configure(device,observer)
  options=SimpleNamespace(region='cn',song=570,diff='hard')
  class FakeRunner:
   def __init__(self,*a):pass
   def run(self):device.stage='overview'
  with patch('challenge_activity.Runner',FakeRunner):
   result=run_cp_activity(device,SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)]),None,SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),options,stop,log,lambda:0,count,cost,folder,observer=observer,drain=drain)
  return device,result
 def test_returned_selection_is_handed_directly_to_next_round_and_status_updates(self):
  bound=[];logs=[]
  def observe(device,observer):
   bind=observer.bind_selection
   def record(image):
    bound.append(device.starts)
    bind(image)
   observer.bind_selection=record
  with tempfile.TemporaryDirectory() as folder:
   device,result=self.run_fake(folder,count=2,configure=observe,log=logs.append)
  self.assertEqual((device.starts,result['rounds']),(2,2))
  self.assertEqual(bound,[0,1,2])
  self.assertEqual(logs.count('活动准备 · 已回到选曲页，准备下一局'),1)
  self.assertLess(logs.index('活动返回 · 判定已记录，返回选曲页'),
                  logs.index('活动准备 · 已回到选曲页，准备下一局'))

 def test_cp_return_does_not_treat_loop_count_as_same_song_proof(self):
  seen=[]
  def configure(device,observer):
   seen.append(device)
   identity=observer.identity
   # A recognized song-list layout can contain a different selected song.
   observer.identity=lambda image,page: identity(image,page) and not (device.starts and page=='selection')
  with tempfile.TemporaryDirectory() as folder:
   with patch('challenge_activity.time.monotonic',side_effect=range(10000)),self.assertRaises(ChallengeError):
    self.run_fake(folder,count=2,configure=configure)
   summary=json.loads(Path(folder,'summary.json').read_text(encoding='utf8'))
   self.assertEqual((seen[0].starts,summary['rounds']),(1,1))
   self.assertNotEqual(summary.get('return_status'),'selection_ready')
   self.assertNotIn('balance',summary)

 def test_song_list_already_back_before_result_next_keeps_two_rounds(self):
  def configure(device,observer):
   read=observer.result
   samples=[]
   def result(image):
    proof=read(image)
    samples.append(proof)
    if len(samples)==2:
     # The result was verified, but the game moved before the next capture.
     device.stage='selection'
    return proof
   observer.result=result
  with tempfile.TemporaryDirectory() as folder:
   device,result=self.run_fake(folder,count=2,configure=configure)
  self.assertEqual((result['status'],result['rounds'],device.starts),('done',2,2))
 def test_selected_400_two_ordinary_rounds_without_balance_reads(self):
  with tempfile.TemporaryDirectory() as d:
   device,result=self.run_fake(d,count=2)
   self.assertEqual(result['spent'],800);self.assertNotIn('balance',result);self.assertEqual(device.starts,2)
   self.assertEqual((result['submitted_starts'],result['gameplay_completed'],result['rounds']),(2,2,2))
   self.assertEqual(result['status'],'done');self.assertFalse(result['pending'])
   self.assertTrue(all(r['cost']==400 and r['accounting']=='not_requested' and 'balance_reconciled' not in r for r in result['results']))
   self.assertTrue(Path(d,'round-001-selection.png').is_file());self.assertTrue(Path(d,'round-001-cost.png').is_file())
   self.assertEqual(json.loads(Path(d,'round-001-cost.json').read_text(encoding='utf-8'))['tiers']['selected'],400)
 def test_all_four_explicit_tiers(self):
  for cost in (200,400,800,1600):
   with tempfile.TemporaryDirectory() as d:
    dev,result=self.run_fake(d,cost=cost)
    self.assertEqual(result['spent'],cost);self.assertEqual(dev.starts,1)
 def test_unseen_tier_and_wrong_final_never_start(self):
  for configure in (lambda dev,ob:setattr(ob,'final_value',800),):
   with tempfile.TemporaryDirectory() as d:
    seen=[]
    def setup(dev,ob):seen.append(dev);configure(dev,ob)
    with self.assertRaises(ChallengeError):self.run_fake(d,configure=setup)
    self.assertEqual(seen[0].starts,0);self.assertEqual(json.loads(Path(d,'summary.json').read_text(encoding='utf-8'))['spent'],0)
 def test_cancel_after_submit_still_accounts_start(self):
  with tempfile.TemporaryDirectory() as d:
   dev,result=self.run_fake(d,configure=lambda dev,ob:setattr(dev,'cancel_on_start',True))
   self.assertEqual(dev.starts,1);self.assertEqual(result['spent'],400);self.assertTrue(result['pending']);self.assertEqual(result['status'],'cancelled')
   self.assertEqual(result['last_frame']['source'],'final_confirmation')
   self.assertEqual(result['last_frame']['status'],'captured')
   self.assertTrue(Path(d,'last.png').exists())
 def test_unconfirmed_nonperfect_result_cannot_continue_or_be_confirmed(self):
  with tempfile.TemporaryDirectory() as d:
   seen=[]
   def setup(dev,ob):
    seen.append(dev);ob.result=lambda image:dict(counts=dict(perfect=9,great=1,good=0,bad=0,miss=0),max_combo=10,ap=None,notes=None,observed_total=10,result_verified=False)
   with self.assertRaisesRegex(ChallengeError,'官方判定总数'):self.run_fake(d,count=2,configure=setup)
   self.assertEqual(seen[0].starts,1)
   record=json.loads(Path(d,'round-001-result.json').read_text(encoding='utf-8'))
   self.assertIsNone(record['ap']);self.assertIsNone(record['notes']);self.assertFalse(record['result_verified'])
 def test_legacy_balance_argument_is_ignored_and_never_read(self):
  with tempfile.TemporaryDirectory() as d:
   stop=FastStop();dev=FakeDevice(stop)
   class Runner:
    def __init__(self,*a):pass
    def run(self):dev.stage='overview'
   with patch('challenge_activity.Runner',Runner):
    result=run_cp_activity(dev,SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)]),None,SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),SimpleNamespace(region='cn',song=570,diff='expert'),stop,lambda x:None,lambda:0,1,400,d,observer=FakeObserver(dev),authorized_balance=1600)
   self.assertEqual(result['rounds'],1);self.assertNotIn('balance',result)

 def test_lost_submit_ack_is_uncertain_never_retried(self):
  with tempfile.TemporaryDirectory() as d:
   seen=[]
   def setup(dev,ob):
    seen.append(dev);original=dev.tap
    def failed(x,y):
     was_final=dev.stage=='final';original(x,y)
     if was_final:raise OSError('lost acknowledgement')
    dev.tap=failed
   with self.assertRaisesRegex(ChallengeError,'可能已消费'):self.run_fake(d,configure=setup)
   result=json.loads(Path(d,'summary.json').read_text(encoding='utf-8'))
   self.assertTrue(result['start_uncertain']);self.assertEqual(seen[0].starts,1)

 def test_game_readiness_not_actual_debit_controls_next_round(self):
  with tempfile.TemporaryDirectory() as d:
   dev,result=self.run_fake(d,count=2,configure=lambda dev,ob:setattr(dev,'actual_debit',800))
   self.assertEqual(dev.starts,2);self.assertEqual(result['rounds'],2);self.assertNotIn('balance',result)
 def test_game_unavailable_tier_stops_without_paid_start(self):
  with tempfile.TemporaryDirectory() as d:
   dev,result=self.run_fake(d,configure=lambda dev,ob:setattr(ob,'visible',[200,800,1600]))
   self.assertEqual(dev.starts,0);self.assertEqual(result['status'],'selected_tier_unavailable')
 def test_no_game_result_after_submitted_start_does_not_claim_completion(self):
  with tempfile.TemporaryDirectory() as d:
   seen=[]
   def setup(dev,ob):
    seen.append(dev)
    ob.result=lambda image:None
   with self.assertRaises(ChallengeError):self.run_fake(d,count=2,configure=setup)
   summary=json.loads(Path(d,'summary.json').read_text(encoding='utf8'))
   self.assertEqual(summary['submitted_starts'],1);self.assertEqual(summary['rounds'],0)
   self.assertEqual(seen[0].starts,1)
 def test_drain_waits_for_ready_then_stops_when_game_tier_unavailable(self):
  with tempfile.TemporaryDirectory() as d:
   def setup(dev,ob):
    normal=ob.tiers
    def visible(image):
     return normal(image) if dev.starts<2 else {'values':[200,800,1600],'selected':200,'rows':{200:0,800:1,1600:2}}
    ob.tiers=visible
   dev,result=self.run_fake(d,count=0,drain=True,configure=setup)
   self.assertEqual(dev.starts,2);self.assertEqual(result['rounds'],2)
   self.assertEqual(result['status'],'selected_tier_unavailable');self.assertNotIn('balance',result)
 def test_submitted_but_no_playing_signal_is_distinct_from_completed_result(self):
  with tempfile.TemporaryDirectory() as d:
   dev,result=self.run_fake(d,configure=lambda dev,ob:setattr(dev,'cancel_on_start',True))
   self.assertEqual((result['submitted_starts'],result['gameplay_started'],result['gameplay_completed'],result['rounds']),(1,0,0,0))
   self.assertTrue(result['pending']);self.assertNotIn('balance',result)
 def test_observed_gameplay_failure_preserves_start_without_claiming_result(self):
  with tempfile.TemporaryDirectory() as d:
   stop=FastStop();dev=FakeDevice(stop);ob=FakeObserver(dev)
   class FailedRunner:
    def __init__(self,*args):self.log=args[6]
    def run(self):self.log('正在演奏 · #570');raise ChallengeError('simulated gameplay failure')
   with patch('challenge_activity.Runner',FailedRunner),self.assertRaisesRegex(ChallengeError,'simulated gameplay failure'):
    run_cp_activity(dev,SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)]),None,SimpleNamespace(current_foreground=lambda:'com.bilibili.star.bili'),SimpleNamespace(region='cn',song=570,diff='expert'),stop,lambda x:None,lambda:0,2,400,d,observer=ob)
   result=json.loads(Path(d,'summary.json').read_text(encoding='utf8'))
   self.assertEqual((result['submitted_starts'],result['gameplay_started'],result['gameplay_completed'],result['rounds']),(1,1,0,0));self.assertEqual(dev.starts,1)
 def test_no_implicit_infinite_or_missing_cost(self):
  with tempfile.TemporaryDirectory() as d:
   stop=FastStop();dev=FakeDevice(stop)
   for count in (0,-1):
    with self.assertRaises(ChallengeError):run_cp_activity(dev,None,None,None,SimpleNamespace(region='cn'),stop,None,None,count,400,d,observer=FakeObserver(dev))
   self.assertEqual(dev.starts,0)

class ActualCostEvidenceTest(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  book=SimpleNamespace(_metadata={'789':{'musicTitle':['WHAT AN EXPLOSION'],'difficulty':{'3':{'playLevel':28}}}},_online_charts={})
  cls.ob=CPActivityObserver(None,book,789,'expert',400)
 def test_real_cost_page_all_visible_tiers_and_selected_radio(self):
  with Image.open(ROOT/'tmp/current-practice/cost.png') as image:
   result=self.ob.tiers(image.convert('RGB'))
  self.assertIsNotNone(result);self.assertEqual(result['values'],[200,400,800,1600]);self.assertEqual(result['selected'],200)
 def test_unknown_official_count_never_confirms_even_nonperfect_shape(self):
  ob=self.ob
  for perfect,great in ((10,0),(9,1)):
   values=iter([perfect,great,0,0,0,10])
   with patch.object(ob,'kind',return_value='result'),patch.object(ob,'identity',return_value=True),patch.object(ob,'expected_notes',None),patch.object(ob.base,'number',side_effect=lambda *a:next(values)):
    result=ob.result(Image.new('RGB',(1280,720)))
   self.assertIsNone(result['ap']);self.assertIsNone(result['notes']);self.assertFalse(result['result_verified']);self.assertEqual(result['observed_total'],10)

 def test_real_final_cost_200_does_not_become_selected_400(self):
  with Image.open(ROOT/'tmp/current-practice/team.png') as image:value=self.ob.final_cost(image.convert('RGB'))
  self.assertEqual(value,200);self.assertNotEqual(value,self.ob.cost)
class CrossSongActualEvidenceTest(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  from app import DATA,OVERLAY
  from songbook import SongBook
  from vision import Vision
  cls.book=SongBook(DATA,OVERLAY);cls.vision=Vision(DATA,'cn')
 def test_other_current_activity_songs_selection_cost_final_identity(self):
  for sid in (448,570):
   root=ROOT/'验证/另外两首CP'/str(sid);ob=CPActivityObserver(self.vision,self.book,sid,'expert',200)
   with Image.open(root/'selection.png') as image:ob.bind_selection(image.convert('RGB'))
   for name,page in [('200cp.png','cost'),('final.png','final'),('details.png','result')]:
    with Image.open(root/name) as image:
     picture=image.convert('RGB');self.assertEqual(ob.kind(picture),page);self.assertTrue(ob.identity(picture,page))
   with Image.open(ROOT/'tmp/current-practice/team.png') as image:self.assertFalse(ob.identity(image.convert('RGB'),'final'))
 def test_new_other_song_paid_session_blocks_old_789_recovery(self):
  from challenge_streak import latest_paid_session
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);old=root/'挑战演出/old';new=root/'活动演出/new'
   old.mkdir(parents=True);new.mkdir(parents=True)
   (old/'summary.json').write_text(json.dumps(dict(song=789,difficulty='expert',cost=200,spent=200)),encoding='utf-8')
   (new/'summary.json').write_text(json.dumps(dict(song=570,difficulty='hard',cost=400,spent=400)),encoding='utf-8')
   import os
   os.utime(old/'summary.json',ns=(1000,1000));os.utime(new/'summary.json',ns=(2000,2000))
   self.assertEqual(latest_paid_session(root).resolve(),new.resolve())

if __name__=='__main__':unittest.main()

