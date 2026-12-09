"""Production bridge tests with fake transports only; never connects a game."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch,Mock

DESIGN=Path(__file__).resolve().parent.parent/'前端重构'
PRODUCTION=Path(__file__).resolve().parent
sys.path.insert(0,str(PRODUCTION if (PRODUCTION/'ui').is_dir() else DESIGN))
from ui.backend import Backend
from ui.model import Song,Difficulty,ChartRef,Phase,RunState
import ui_runs as module


def chart(sid=789):
    return ChartRef(Song(sid,'曲目%d'%sid,'测试乐队',[Difficulty('expert',28,880,True)]),'expert')


class Host(module.RunsMixin,Backend):
    def __init__(self,root):
        Backend.__init__(self)
        self.device=SimpleNamespace(phone=False,release=lambda:None)
        self.book=SimpleNamespace(difficulties=lambda sid:['expert'])
        self.vision=object()
        self.game=SimpleNamespace(region='cn',package='com.bilibili.star.bili',current_foreground=lambda:'com.bilibili.star.bili')
        self.selected_chart=chart();self.settings={};self.output_root=Path(root)
        self.region='cn';self.source='MuMu 模拟器';self.device_busy=False
        self.init_runs()
    @property
    def active(self):return self.run_active or self.device_busy
    def runs_chart_info(self,sid,diff):return chart(sid)


def record(directory,number=1,ap=True,spent=200):
    data=dict(round=number,goal=5,ap=ap,streak=number if ap else 0,spent=spent,cost=200,
        counts=dict(perfect=880 if ap else 879,great=0,good=0,bad=0,miss=0 if ap else 1),
        max_combo=880 if ap else 500,path=str((directory/('round-%03d-result.png'%number)).resolve()),balance_reconciled=False)
    (directory/('round-%03d-result.json'%number)).write_text(json.dumps(data),encoding='utf-8')
    return data


class RunsTests(unittest.TestCase):
    def test_refill_counts_survive_performance_success_failure_and_stop(self):
        from live_boost_refill import RefillRecord
        for outcome in ('done','error','cancelled'):
            runner=Mock(done=1)
            def run():
                record=RefillRecord(runner)
                record.begin('100星石',1,10,2)
                record.confirm(12)
                if outcome!='done':
                    record.begin('小火罐',2,2,1)
                    raise module.Cancelled() if outcome=='cancelled' else RuntimeError('超时')
            runner.run.side_effect=run
            with patch.object(module,'Runner',return_value=runner):
                self.h.start_perform('coop',dict(coop_diff='EXPERT',count=1,auto_refill=True))
                self.wait()
            summary=self.h._read_json(runner.run_directory/'summary.json')
            self.assertEqual(summary['status'],outcome)
            self.assertEqual((summary['refill']['boost'],summary['refill']['stars']),(10,100))
            self.assertEqual(summary['refill']['pending'] is not None,outcome!='done')

    def test_room_draws_propagate_from_navigation_without_changing_the_vote(self):
        from test_navigation import make_runner, frame, prepare
        self.h.selected_chart = chart(1)
        self.h._songs = {sid: chart(sid).song for sid in (1, 2, 3)}
        images = []
        for sid in (3, 2):
            images += [frame('协力私人招募') for _ in range(3)]
            images += [frame('选歌界面','协力投票界面','协力投票确定')]
            images += prepare(sid, '准备完毕', '匹配歌曲')
            images += [frame('演出结算','返回房间'), frame(), frame()]
        def runner(device, book, vision, game, options, stop, log, offset):
            replay = make_runner(options, images)
            replay._last_live_status = None
            replay.log = log
            replay.run = replay.navigate
            return replay
        with patch.object(module, 'Runner', side_effect=runner), patch('convoy_return.ConvoyReturn.leave_room'):
            self.h.start_perform('convoy',dict(count=2,convoy_diff='EXPERT',auto_song=True,pick='直接点确定'))
            self.wait()
        states = [value for topic, value in self.events() if topic == 'run']
        self.assertIsNone(states[0].live_chart)
        actual = [s.live_chart.song.id if s.live_chart else None for s in states]
        self.assertNotIn(1, actual)
        self.assertIn(None, actual[actual.index(3)+1:actual.index(2)])
        self.assertEqual(states[-1].live_chart.song.title, '曲目2')
        self.assertEqual((states[-1].phase,states[-1].round),(Phase.DONE,2))
        self.assertEqual(self.h.selected_chart.song.id, 1)

    def test_real_draw_is_visible_before_chart_error_and_keeps_reason(self):
        from test_navigation import Options, make_runner, frame
        self.h.selected_chart = chart(1)
        self.h._songs = {sid: chart(sid).song for sid in (1, 3)}
        replay = make_runner(Options(mode='协力', region='cn',song=1), [frame('匹配歌曲','EXPERT',song=3)])
        replay.stop = self.h._run_stop
        replay.book.public_downloads = True
        replay.book.search = lambda text, **kwargs: list(self.h._songs.values())
        replay._last_live_status = None
        replay.run = replay.navigate
        replay.book.ensure_available_chart = Mock(side_effect=ValueError('本局谱面下载失败'))
        with patch.object(module,'Runner',return_value=replay):
            self.h.start_perform('coop',dict(count=1,coop_diff='EXPERT',coop_pick='当前谱面'))
            self.wait()
        states=[value for topic,value in self.events() if topic=='run']
        self.assertTrue(any(s.live_status=='recognized' and s.live_chart.song.id==3 for s in states))
        self.assertEqual((states[-1].live_status,states[-1].reason),('failed','本局谱面下载失败'))
        self.assertEqual(states[-1].live_chart.song.id,3)
        self.assertEqual(replay.played,[])

    def test_coop_explicit_difficulty_overrides_selected_special_chart(self):
        selected=chart();selected.diff='special';self.h.selected_chart=selected
        self.h.book.difficulties=lambda sid:['special','hard']
        with patch.object(module,'Runner') as runner:
            runner.return_value.done=0
            self.h.start_perform('coop',dict(count=1,coop_diff='HARD'))
            self.wait()
            option=runner.call_args.args[4]
            self.assertEqual(option.diff,'hard')
            self.assertEqual(self.h.selected_chart.diff,'special')
            self.assertNotIn('diff',self.h.settings)

    def test_desktop_keeps_free_room_easy_when_last_chart_is_expert(self):
        from ui_backend import DesktopBackend
        self.h.runs_options=DesktopBackend.runs_options.__get__(self.h)
        self.h.selected_chart=chart(325)
        with patch.object(module,'Runner') as runner:
            self.h.start_perform('coop',dict(count=1,room='自由房间',coop_diff='EASY',coop_pick='不指定歌曲'))
            self.wait()
            option=runner.call_args.args[4]
            self.assertEqual((option.mode,option.room,option.diff,option.pick),('协力','自由房间','easy','不指定歌曲'))
            self.assertEqual(self.h.selected_chart.diff,'expert')

    def test_convoy_hard_uses_draw_even_with_an_unavailable_special_selected(self):
        selected=chart();selected.diff='special';self.h.selected_chart=selected
        with patch.object(module,'Runner') as runner:
            runner.return_value.done=1
            self.h.start_perform('convoy',dict(count=1,convoy_diff='HARD',auto_song=True,pick='不指定歌曲'))
            self.wait()
            option=runner.call_args.args[4]
            self.assertEqual((option.mode,option.diff,option.auto_song,option.pick),('车队','hard',True,'不指定歌曲'))
            self.assertEqual(self.h.selected_chart.diff,'special')

    def test_coop_missing_or_special_difficulty_never_launches(self):
        for value in ('','SPECIAL'):
            with patch.object(module,'Runner') as runner:
                self.h.start_perform('coop',dict(coop_diff=value))
                runner.assert_not_called()
                self.assertFalse(self.h.run_active)

    def test_coop_current_chart_vote_and_room_draw_are_separate_options(self):
        self.h.selected_chart=chart(325)
        with patch.object(module,'Runner') as runner:
            runner.return_value.done=2
            self.h.start_perform('coop',dict(count=2,coop_diff='EXPERT',coop_pick='当前谱面',room='传说房间'))
            self.wait()
            option=runner.call_args.args[4]
            self.assertEqual((option.song,option.diff,option.pick,option.count,option.room),(325,'expert','指定歌曲',2,'传说房间'))
            self.assertEqual(self.h.settings,{})

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.h=Host(self.tmp.name)
        self.h.refresh_sessions=lambda:None  # Keep each run test independent of index workers.
    def tearDown(self):
        self.h.stop()
        if self.h._run_thread:self.h._run_thread.join(3)
        self.h._run_log_queue.join();self.tmp.cleanup()
    def events(self):
        out=[]
        while not self.h.events.empty():out.append(self.h.events.get_nowait())
        return out
    def wait(self):
        self.h._run_thread.join(3);self.assertFalse(self.h.run_active)
    def test_activity_dispatch_explicit_tier_target_and_dynamic_ledger(self):
        self.h.selected_chart=chart(570);received=[]
        activity_phases = [
            (Phase.READING, '读取结算 · 正在读取本局判定'),
            (Phase.WAITING, '活动返回 · 判定已记录，返回选曲页'),
            (Phase.PREPARING, '活动准备 · 已回到选曲页，准备下一局'),
        ]
        def run(device,book,vision,game,options,stop,log,offset,count,cost,directory,callback,**kw):
            received.append((options.song,options.diff,count,cost,kw))
            for _, message in activity_phases:
                log(message)
            data=record(directory);data.update(cost=400,spent=400,balance_before=2000,balance_after=1600,balance_reconciled=True)
            (directory/'round-001-result.json').write_text(json.dumps(data),encoding='utf-8')
            summary=dict(song=570,difficulty='expert',activity='cp_challenge',status='done',rounds=1,cost=400,spent=400,balance=1600,results=[data])
            (directory/'summary.json').write_text(json.dumps(summary),encoding='utf-8');callback(data);return summary
        with patch('challenge_activity.run_cp_activity',side_effect=run):
            self.h.start_activity('cp_challenge',400,1,True);self.wait()
        self.assertEqual(received,[(570,'expert',1,400,{'drain':False})])
        events=self.events()
        messages={message for _,message in activity_phases}
        observed=[(value.phase,value.detail) for topic,value in events
                  if topic=='run' and value.detail in messages and value.phase.active]
        for state in activity_phases:
            self.assertIn(state,observed)
        ledgers=[value for topic,value in events if topic=='cp']
        self.assertTrue(any(ledger.cost==400 and ledger.spent==400 and ledger.verified_spent==400 for ledger in ledgers))
        self.assertEqual(self.h._run_state.phase,Phase.DONE)
    def test_uncertain_spent_is_published_as_unknown_not_initial_zero(self):
        from ui.pages.cp_drain import ledger_caption
        ledger=self.h._ledger(dict(cost=400,spent=0,start_uncertain=True,balance=2000),[],dict(route='activity'))
        self.assertIsNone(ledger.spent);self.assertIsNone(ledger.balance_latest);self.assertEqual(ledger.pending_round,1)
        self.assertIn('未知',ledger_caption(ledger));self.assertNotIn('已花费 0',ledger_caption(ledger))

    def test_old_unknown_session_does_not_require_balance_ack_for_new_explicit_start(self):
        old=Path(self.tmp.name)/'活动演出'/'old';old.mkdir(parents=True)
        path=old/'summary.json';path.write_text(json.dumps(dict(song=570,difficulty='expert',cost=400,spent=0,start_uncertain=True)),encoding='utf8');before=path.read_bytes()
        received=[]
        def run(*args,**kw):
            received.append(kw);return dict(status='done',activity='cp_challenge',cost=400,spent=0,rounds=0,accounting='not_requested')
        with patch.object(self.h,'_guard_activity_pending',side_effect=AssertionError('No accounting guard'),create=True),patch('challenge_activity.run_cp_activity',side_effect=run):
            self.h.start_activity('cp_challenge',400,1);self.wait()
        self.assertEqual(received,[dict(drain=False)]);self.assertEqual(path.read_bytes(),before)
        self.assertFalse((self.h._run_directory/'new-authorization.json').exists())

    def test_history_refresh_preserves_results_without_pending_or_resume_scans(self):
        old=Path(self.tmp.name)/'活动演出'/'pending';old.mkdir(parents=True)
        summary=dict(song=789,difficulty='expert',cost=200,spent=200,pending=True,start_uncertain=False,activity='cp_challenge',status='stopped')
        (old/'summary.json').write_text(json.dumps(summary),encoding='utf8')
        data=record(old);data.update(balance_before=2000,balance_after=1800,balance_reconciled=True)
        (old/'round-001-result.json').write_text(json.dumps(data),encoding='utf8')
        before={p.name:p.read_bytes() for p in old.iterdir()}
        done=threading.Event();original=self.h._publish
        def publish(topic,value):
            original(topic,value)
            if topic=='resumable':done.set()
        self.h._publish=publish
        # Poison historical paid inspection helpers: listing must only read saved results.
        with patch.object(self.h,'_latest_paid_session',side_effect=AssertionError('No paid scan')),patch.object(module,'inspect_resume',side_effect=AssertionError('No resume scan')):
            module.RunsMixin.refresh_sessions(self.h);self.assertTrue(done.wait(2))
        events=self.events();self.assertFalse(any(k=='activity_pending' for k,_ in events))
        sessions=[v for k,v in events if k=='sessions'][-1]
        self.assertEqual(len(sessions),1);row=sessions[0].rounds[0]
        self.assertEqual((row.perfect,row.max_combo),(880,880))
        self.assertEqual((row.balance_before,row.balance_after,row.reconciled),(2000,1800,True))
        self.assertEqual({p.name:p.read_bytes() for p in old.iterdir()},before)
        self.assertFalse(hasattr(module.RunsMixin,'_guard_activity_pending'))
        self.assertFalse(hasattr(module.RunsMixin,'_pending_activity_from_disk'))

    def test_activity_without_accounting_never_publishes_balance_or_verified_spend(self):
        ledger=self.h._ledger(dict(accounting='not_requested',cost=400,spent=800,submitted_starts=2,rounds=2),[],dict(route='activity'))
        self.assertIsNone(ledger.balance_start);self.assertIsNone(ledger.balance_latest)
        self.assertIsNone(ledger.spent);self.assertEqual(ledger.verified_rounds,0)
        self.assertEqual(ledger.started_rounds,2);self.assertIsNone(ledger.pending_round)
    def test_activity_continuous_uses_same_dispatcher_without_balance_guard(self):
        with patch.object(self.h,'_guard_activity_pending',side_effect=AssertionError('Unexpected accounting'),create=True) as guard,patch('challenge_activity.run_cp_activity',return_value=dict(status='selected_tier_unavailable',accounting='not_requested',cost=400,spent=0,submitted_starts=0,rounds=0)) as run:
            self.h.start_activity('cp_challenge',400,0,drain=True);self.wait()
        guard.assert_not_called();self.assertTrue(run.call_args.kwargs['drain']);self.assertEqual(self.h._run_state.phase,Phase.STOPPED)

    def test_activity_starts_no_periodic_accounting_monitor(self):
        names=[];thread_class=threading.Thread
        def thread(*args,**kwargs):
            names.append(kwargs.get('name',''));return thread_class(*args,**kwargs)
        with patch.object(module.threading,'Thread',side_effect=thread),patch('challenge_activity.run_cp_activity',return_value=dict(status='done',accounting='not_requested',cost=400,spent=0,submitted_starts=0,rounds=0)):
            self.h.start_activity('cp_challenge',400,1);self.wait()
        self.assertIn('ui-production-run',names);self.assertNotIn('ui-cp-readonly-monitor',names)

    def test_activity_no_default_cost_no_unconfirmed_infinite(self):
        for cost,count,confirmed in [(None,1,True),(True,1,True),(400,0,True),(400,1,False)]:
            self.h.start_activity('cp_challenge',cost,count,confirmed)
            self.assertIsNone(self.h._run_thread);self.assertFalse(self.h.run_active)

    def test_challenge_ap_cannot_bypass_pending_activity_ledger_but_free_practice_can(self):
        old=Path(self.tmp.name)/'活动演出'/'pending';old.mkdir(parents=True)
        path=old/'summary.json'
        with patch.object(module,'run_challenge') as paid,patch.object(module,'run_streak',return_value=dict(status='goal_reached',rounds=0,streak=0,goal=1)) as free:
            for values in (dict(spent=400,pending=True,start_uncertain=False),dict(spent=0,pending=False,start_uncertain=True)):
                with self.subTest(values=values):
                    path.write_text(json.dumps(dict(song=570,difficulty='expert',cost=400,activity='cp_challenge',**values)),encoding='utf-8');before=path.read_bytes()
                    self.h.start_ap_streak('challenge',1,True)
                    self.assertIsNone(self.h._run_thread);self.assertFalse(self.h.run_active);paid.assert_not_called()
                    states=[value for topic,value in self.events() if topic=='run'];self.assertIn('演出控制',states[-1].reason);self.assertEqual(path.read_bytes(),before)
                    self.h.start_cp_drain(True);self.assertIsNone(self.h._run_thread);paid.assert_not_called()
            self.h.start_ap_streak('practice',1,True);self.wait();free.assert_called_once();paid.assert_not_called()
            self.assertEqual(path.read_bytes(),before)

    def test_retired_paid_ap_entry_never_invokes_balance_or_runner(self):
        with patch.object(self.h,'_guard_activity_pending',side_effect=AssertionError('No balance guard'),create=True) as guard,patch.object(module,'run_challenge') as paid:
            self.h.start_ap_streak('challenge',1,True)
        guard.assert_not_called();paid.assert_not_called();self.assertIsNone(self.h._run_thread)

    def test_paid_dispatch_freezes_chart_and_uses_micro_book(self):
        received=[];micro=object();entered=threading.Event();go=threading.Event()
        self.h.micro_book_for_run=lambda option:micro
        def run(*args,**kwargs):
            received.append((args[1],args[4],kwargs));entered.set();go.wait(1)
            directory=args[10];data=record(directory)
            summary=dict(status='done',rounds=1,streak=0,goal=0,cost=200,spent=200,accounting='not_requested',submitted_starts=1)
            (directory/'summary.json').write_text(json.dumps(summary),encoding='utf-8')
            args[11](data);data['counts']['perfect']=0
            return summary
        with patch('challenge_activity.run_cp_activity',side_effect=run):
            self.h.start_activity('cp_challenge',200,1);self.assertTrue(entered.wait(1))
            self.h.selected_chart=chart(1);go.set();self.wait()
        self.assertIs(received[0][0],micro)
        self.assertEqual(received[0][1].song,789)
        self.assertEqual(received[0][1].profile,'AP')
        rows=[value for topic,value in self.events() if topic=='round']
        self.assertEqual((rows[0].song_id,rows[0].perfect),(789,880))
        self.assertEqual(self.h.run_chart.song.id,789)
        self.assertEqual(self.h._run_state.phase,Phase.DONE)

    def test_stop_stays_active_until_worker_releases_and_blocks_parallel_actions(self):
        entered=threading.Event();released=[]
        self.h.device.release=lambda:released.append(True)
        def run(*args):entered.set();args[5].wait(1);raise module.Cancelled()
        with patch.object(module,'run_streak',side_effect=run) as runner:
            self.h.start_ap_streak('practice',2,False);self.assertTrue(entered.wait(1))
            self.h.start_ap_streak('practice',2,False)
            self.assertEqual(runner.call_count,1)
            self.h.stop();self.wait()
        self.assertTrue(released)
        self.assertEqual(self.h._run_state.phase,Phase.STOPPED)
        self.h.device_busy=True
        self.h.start_ap_streak('practice',2,False)
        self.assertFalse(self.h.run_active)

    def test_retired_drain_and_generic_challenge_never_start_old_paid_runner(self):
        with patch.object(module,'run_challenge') as run,patch.object(module,'Runner') as runner:
            self.h.start_cp_drain(False);self.h.start_cp_drain(True)
            self.h.start_perform('challenge',{'count':3})
            run.assert_not_called();runner.assert_not_called();self.assertIsNone(self.h._run_thread)

    def test_unknown_counts_are_none_and_ledger_requires_actual_reconciliation(self):
        d=Path(self.tmp.name);meta=self.h._metadata(chart(),'challenge','ap',5)
        r=self.h._round(dict(round=1,counts={'PERFECT':879,'MISS':1},ap=False),meta,d)
        self.assertIsNone(r.good);self.assertIsNone(r.max_combo)
        ledger=self.h._ledger(dict(spent=400,balance=1000),[r],meta)
        self.assertEqual((ledger.started_rounds,ledger.verified_rounds,ledger.pending_round),(2,0,2))
        r.reconciled=True;r.balance_before=1400;r.balance_after=1200
        ledger=self.h._ledger(dict(spent=400,balance=1000),[r],meta)
        self.assertEqual(ledger.verified_spent,200)
        with self.assertRaises(ValueError):self.h._ledger({},[],meta)

    def test_retired_resume_preserves_historical_files_without_new_paid_run(self):
        directory=Path(self.tmp.name)/'挑战演出'/'old';directory.mkdir(parents=True)
        summary=dict(path=str(directory),song=789,difficulty='expert',goal=5,drain=False,rounds=0,streak=0,spent=200,status='stopped')
        path=directory/'summary.json';path.write_text(json.dumps(summary),encoding='utf8');before=path.read_bytes()
        with patch.object(module,'inspect_resume',return_value=summary),patch.object(module,'run_challenge') as paid:
            self.h.resume_pending();paid.assert_not_called()
        self.assertIsNone(self.h._run_thread);self.assertEqual(path.read_bytes(),before)

    def test_stale_async_history_cannot_overwrite_a_new_run(self):
        directory=Path(self.tmp.name)/'挑战演出'/'history';directory.mkdir(parents=True)
        (directory/'summary.json').write_text(json.dumps(dict(song=789,difficulty='expert',cost=200,spent=200,rounds=1,status='goal_reached')),encoding='utf-8')
        record(directory)
        entered,read_on,run_on=threading.Event(),threading.Event(),threading.Event()
        def info(sid,diff):entered.set();read_on.wait(1);return chart(sid)
        self.h.runs_chart_info=info
        self.h.load_run_history(directory);self.assertTrue(entered.wait(1))
        def run(*args):run_on.wait(1);return dict(status='stopped',rounds=0,streak=0)
        with patch.object(module,'run_streak',side_effect=run):
            self.h.start_ap_streak('practice',2,False)
            self.events();read_on.set();time.sleep(.08)
            self.assertFalse(any(topic in ('rounds','cp','run') for topic,value in self.events()))
            run_on.set();self.wait()

    def test_history_metadata_backfills_catalog_without_changing_selection(self):
        d=Path(self.tmp.name);record(d)
        current=self.h.selected_chart
        meta=self.h._history_meta(d,dict(song=789,difficulty='expert',cost=200))
        self.assertEqual((meta['title'],meta['level'],meta['notes']),('曲目789',28,880))
        self.assertIs(self.h.selected_chart,current)

    def test_offset_and_typed_float_options_and_disk_logs(self):
        self.h.settings={'tap_hold_ms':'25.5','precise_wait':'true'}
        option=self.h.runs_options({'count':'2'})
        self.assertEqual((option.tap_hold_ms,option.count,option.precise_wait),(25.5,2,True))
        self.h.adjust_offset(900);self.assertEqual(self.h._run_offset,500)
        self.h.reset_offset();self.assertEqual(self.h._run_offset,0)
        def run(*args):args[6]('offline production log');return dict(status='complete',rounds=0,streak=0)
        with patch.object(module,'run_streak',side_effect=run):
            self.h.start_ap_streak('practice',1,False);self.wait()
        self.h._run_log_queue.join()
        self.assertIn('offline production log',(self.h._run_directory/'run.log').read_text(encoding='utf-8'))

    def test_ordinary_practice_non_ap_still_runs_exact_count(self):
        from test_practice_streak import Device,Reader,Runner
        class Stop:
            now=0
            def wait(self,seconds=0):self.now+=max(seconds,.001);return False
        stop=Stop();device=Device([False,True,True]);Reader.device=device
        self.h.run_active=True;self.h._run_chart=chart();self.h._run_directory=Path(self.tmp.name)
        self.h._run_state=RunState(kind='perform',mode='practice',route='perform')
        with patch.object(module,'PracticeReader',Reader),patch.object(module,'Runner',Runner),patch.object(module.time,'monotonic',side_effect=lambda:stop.now):
            summary=self.h._practice_count(device,self.h.book,None,SimpleNamespace(package='test',current_foreground=lambda:'test'),
                module.Options(song=789,count=2,profile='FC · 少量 GREAT',settle=0),stop,Path(self.tmp.name))
        self.h.run_active=False
        self.assertEqual((summary['status'],summary['rounds']),('done',2))
        self.assertEqual([r['ap'] for r in summary['results']],[False,True])
        self.assertEqual(device.index,1)
        self.assertEqual(device.taps.count(3),1)

    def test_ordinary_practice_dispatch_preserves_count_and_judgment(self):
        with patch.object(self.h,'_practice_count',return_value=dict(status='done',rounds=2)) as normal,patch.object(module,'run_streak') as ap:
            self.h.start_perform('practice',dict(count=2,judgment='FC · 少量 GREAT'))
            self.wait()
        ap.assert_not_called()
        option=normal.call_args.args[4]
        self.assertEqual((option.count,option.profile),(2,'FC · 少量 GREAT'))
        self.assertEqual(self.h._run_state.phase,Phase.DONE)

    def paid_session(self,name,spent,stamp,serial=None):
        path=Path(self.tmp.name)/('连续清CP' if 'drain' in name else '挑战演出')/name
        path.mkdir(parents=True)
        summary=dict(song=789,difficulty='expert',cost=200,spent=spent,rounds=spent//200,
            goal=5,streak=5 if spent>=1000 else 0,status='goal_reached' if spent>=1000 else 'stopped',path=str(path),drain='drain' in name)
        (path/'summary.json').write_text(json.dumps(summary),encoding='utf-8')
        if serial:(path/'ui-session.json').write_text(json.dumps(dict(song=789,difficulty='expert',route='challenge',kind='ap',serial=serial)),encoding='utf-8')
        before=path/'round-001-before.json';before.write_text(json.dumps(dict(cost=200)),encoding='utf-8')
        os.utime(before,(stamp,stamp));os.utime(path/'summary.json',(stamp,stamp))
        return path,summary

    def test_newer_paid_goal_or_drain_blocks_old_pending_even_if_old_json_touched(self):
        old,pending=self.paid_session('old',200,100)
        for name in ('new-goal','new-drain'):
            newer,_=self.paid_session(name,1000,200 if name=='new-goal' else 300)
            os.utime(old/'summary.json',(999,999))
            with patch.object(module,'inspect_resume',side_effect=lambda p:pending if p==old else None) as inspect,patch.object(module,'run_challenge') as run:
                self.h.resume_pending()
                run.assert_not_called()
                inspect.assert_called_once_with(newer)

    def test_new_zero_spent_does_not_invalidate_old_and_other_serial_is_excluded(self):
        self.h.device.serial='device-A'
        old,_=self.paid_session('old',200,100)
        self.paid_session('zero',0,300)
        self.paid_session('other-device',1000,400,serial='device-B')
        self.assertEqual(self.h._latest_paid_session(),old)

    def test_history_clock_uses_png_not_reconciled_json_timestamp(self):
        directory=Path(self.tmp.name);data=record(directory)
        png=Path(data['path']);png.write_bytes(b'png fixture')
        os.utime(png,(1234567890,1234567890))
        os.utime(directory/'round-001-result.json',(1700000000,1700000000))
        row=self.h._records(directory,self.h._metadata(chart(),'challenge','ap',5),{})[0]
        self.assertEqual(row.time,time.strftime('%H:%M:%S',time.localtime(1234567890)))
        png.unlink()
        row=self.h._records(directory,self.h._metadata(chart(),'challenge','ap',5),{})[0]
        self.assertEqual(row.time,'—')

    def test_explicit_old_displayed_path_cannot_resume_a_different_latest_session(self):
        old,_=self.paid_session('old',200,100)
        self.paid_session('latest',200,200)
        with patch.object(module,'inspect_resume') as inspect,patch.object(module,'run_challenge') as run:
            self.h.resume_pending(old)
            inspect.assert_not_called();run.assert_not_called()
        self.assertIsNone(self.h._run_directory)

    def test_retired_resume_never_prepares_or_substitutes_live_plan(self):
        old,pending=self.paid_session('old',200,100);pending['drain']=False
        self.h.micro_book_for_run=Mock()
        with patch.object(module,'inspect_resume',return_value=pending),patch.object(module,'run_challenge') as run:
            self.h.resume_pending(old);run.assert_not_called()
        self.h.micro_book_for_run.assert_not_called();self.assertIsNone(self.h._run_directory)

    def test_stop_also_cancels_device_worker_even_before_run_initialization(self):
        bare=module.RunsMixin();bare.cancel_event=threading.Event()
        bare.stop()
        self.assertTrue(bare.cancel_event.is_set())
        self.h.cancel_event=threading.Event();self.h.stop()
        self.assertTrue(self.h.cancel_event.is_set())

    def test_live_refill_updates_run_state_and_sessions_during_active_run(self):
        from live_boost_refill import RefillRecord
        mid_begin = threading.Event()
        mid_confirm = threading.Event()
        allow_confirm = threading.Event()
        allow_finish = threading.Event()
        runner = Mock(done=1)

        def run():
            rec = RefillRecord(runner)
            rec.begin('100星石', 1, 10, 2)
            mid_begin.set()
            assert allow_confirm.wait(5)
            rec.confirm(12)
            mid_confirm.set()
            assert allow_finish.wait(5)

        runner.run.side_effect = run
        with patch.object(module, 'Runner', return_value=runner):
            self.h.start_perform('coop', dict(coop_diff='EXPERT', count=1, auto_refill=True))
            self.assertTrue(mid_begin.wait(5))
            # While the task is STILL running, pending refill is already visible on RunState!
            self.assertTrue(self.h.run_active)
            self.assertIsNotNone(self.h._run_state.refill)
            self.assertEqual(self.h._run_state.refill['boost'], 0)
            self.assertIsNotNone(self.h._run_state.refill['pending'])
            allow_confirm.set()
            self.assertTrue(mid_confirm.wait(5))
            # Confirmed refill is immediately visible on RunState BEFORE task completion!
            self.assertTrue(self.h.run_active)
            self.assertEqual(self.h._run_state.refill['boost'], 10)
            self.assertEqual(self.h._run_state.refill['stars'], 100)
            self.assertIsNone(self.h._run_state.refill['pending'])
            self.assertEqual(len(self.h._run_state.refill['transactions']), 1)
            allow_finish.set()
            self.wait()
        # Trigger real refresh_sessions() and verify Session carries refill + transactions.
        done = threading.Event()
        original = self.h._publish
        def publish(topic, value):
            original(topic, value)
            if topic == 'resumable':
                done.set()
        self.h._publish = publish
        module.RunsMixin.refresh_sessions(self.h)
        self.assertTrue(done.wait(3))
        sessions = [v for t, v in self.events() if t == 'sessions' and v]
        self.assertTrue(sessions)
        latest = sessions[-1][0]
        self.assertIn('补 10 火', latest.title)
        self.assertIsNotNone(latest.refill)
        self.assertEqual(latest.refill['stars'], 100)
        self.assertEqual(len(latest.refill['transactions']), 1)

    def test_manual_bailout_guards_and_single_consumption(self):
        # Idle -> rejected
        self.assertFalse(self.h.trigger_manual_bailout())

        entered_playing = threading.Event()
        consumed = []
        runner = Mock(done=0)

        def run():
            # Initially waiting in room -> manual bailout rejected
            self.h._room_status('waiting', '等待匹配', None, 'expert')
            entered_playing.set()
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if runner.consume_manual_bailout():
                    consumed.append(True)
                    return
                time.sleep(0.01)

        runner.run.side_effect = run
        with patch.object(module, 'Runner', return_value=runner):
            self.h.start_perform('coop', dict(coop_diff='EXPERT', count=1, coop_bailout=False))
            self.assertTrue(entered_playing.wait(5))
            # In waiting state -> rejected
            self.assertFalse(self.h.trigger_manual_bailout())
            # Transition to playing -> accepted and consumed once!
            self.h._room_status('playing', '正在演奏', 306, 'expert')
            self.assertTrue(self.h.trigger_manual_bailout())
            self.wait()
        self.assertEqual(consumed, [True])
        self.assertFalse(self.h._run_state.manual_bailout_pending)

        # Pending manual bailout cleared on entering settlement ('reading') logs cleanly!
        self.h.run_active = True
        self.h._run_stop.clear()
        self.h._run_state = RunState(kind='perform', mode='coop', phase=Phase.PLAYING, live_status='playing', manual_bailout_pending=True)
        self.h._run_manual_bailout.set()
        self.h._room_status('reading', '本曲触控已结束，等待读取结算', 306, 'expert')
        self.h.run_active = False
        self.assertFalse(self.h._run_manual_bailout.is_set())
        self.assertFalse(self.h._run_state.manual_bailout_pending)
        logs = [v.text for t, v in self.events() if t == 'log']
        self.assertTrue(any('本曲已进入结算，刚才的主动跳车未执行' in m for m in logs))


if __name__=='__main__':unittest.main()
