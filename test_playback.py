"""Deterministic playback/cancellation checks, with no Android process."""
import threading
import ctypes
import ast
from pathlib import Path
import unittest
from unittest.mock import Mock,patch
from engine import Options, Runner, Cancelled, playing_events, PlaybackTimerResolution
from songbook import Touch
from songbook import compile_bestdori

class PlaybackTests(unittest.TestCase):
    def setUp(self):
        trace_writer = patch.object(Runner,'save_clock_trace')
        trace_writer.start()
        self.addCleanup(trace_writer.stop)
        registry=patch.object(PlaybackTimerResolution,'_unreleased',None)
        registry.start()
        self.addCleanup(registry.stop)

    def test_upstream_only_for_matching_offline_AP_and_reuses_chart(self):
        import tempfile
        from engine import ssm_schedule
        class Book:
            def upstream_chart_path(self,sid,diff):
                return chart if (sid,diff)==(128,'special') else None
        with tempfile.TemporaryDirectory() as directory:
            chart=Path(directory)/'128.ssmc'
            chart.write_bytes(b'chart stub')
            options=Options(song=128,diff='special',gesture_engine='SSM')
            event=Touch(1.,2,'down',3.)
            with patch('ssm_upstream.compile_ssmc',return_value=[event]) as compile_plan:
                self.assertEqual(ssm_schedule(Book(),128,options,'AP'),(event,))
                self.assertEqual(ssm_schedule(Book(),128,options,'AP'),(event,))
                self.assertIsNone(ssm_schedule(Book(),684,options,'AP'))
                self.assertIsNone(ssm_schedule(Book(),128,options,'末键 MISS'))
                self.assertIsNone(ssm_schedule(Book(),128,Options(diff='special'),'AP'))
                self.assertEqual(compile_plan.call_count,1)
                chart.write_bytes(b'changed chart data')
                ssm_schedule(Book(),128,options,'AP')
                self.assertEqual(compile_plan.call_count,2)

    def test_outward_flick_must_fit_calibrated_geometry(self):
        from engine import check_horizontal_reach
        for edge in (-1.2,7.2):
            events=[Touch(1.,0,'move',edge)]
            check_horizontal_reach(events,.5,.1154)
            with self.assertRaisesRegex(ValueError,'横向手势超出屏幕'):
                check_horizontal_reach(events,.5,.16)
        check_horizontal_reach([Touch(1.,0,'down',6)],.5,.16)

    def test_verified_failure_releases_before_saving_and_stops_sender(self):
        from live_sync import LivePhaseUnhealthy, LivePhaseTracker
        from PIL import Image
        class Vision:
            _failed_panel=object()
            def play_failed(self,frame):return True
            def sync_detector(self,*args,**kwargs):
                detector=Mock()
                detector.feed_at.return_value=10.
                return detector
        dev=Mock(frame_time=10.)
        runner=Runner(dev,Mock(),Vision(),Mock(),Options(),threading.Event(),lambda msg:None)
        history=[]
        dev.release.side_effect=lambda:history.append('release')
        runner.save_clock_trace.side_effect=lambda *args:history.append('evidence')
        picture=Image.new('RGB',(10,10))
        def plant_failure(phase,clock):
            phase.model.clock=clock
            for stamp in (11.,11.3,11.6):phase._check_failure_frame(picture,stamp,stamp+.01)
        with patch.object(LivePhaseTracker,'bind_clock',plant_failure), patch.object(LivePhaseTracker,'_ensure_observer'), patch('engine.time.perf_counter',return_value=10.):
            with self.assertRaises(LivePhaseUnhealthy):
                runner._play(1,[Touch(1,0,'down',3),Touch(1.025,0,'up',3)])
        dev.touch.assert_not_called()
        self.assertEqual(history,['release','evidence'])

    def test_simultaneous_and_cancel(self):
        ev=[Touch(1,0,'down',0),Touch(1,1,'down',6),Touch(1.01,0,'up',0),Touch(1.01,1,'up',6)]
        device,book,vision,game=Mock(),Mock(),Mock(),Mock()
        game.current_foreground.return_value=game.package='test'
        device.phone=True;device.frame_time=1;book.events.return_value=ev
        vision.sync_detector.return_value.feed_at.return_value=1.0
        stop=threading.Event()
        runner=Runner(device,book,vision,game,Options(),stop,lambda s:None)
        with patch('engine.time.perf_counter',return_value=2), patch('engine.PlaybackTimerResolution'):
            runner.run()
        self.assertEqual(device.touch.call_count,4);self.assertEqual(device.commit.call_count,2)
        stop.set()
        with self.assertRaises(Cancelled):runner.run()
        self.assertEqual(device.touch.call_count,4);self.assertTrue(device.release.called)

    def test_activity_interrupt_records_only_committed_batches(self):
        events = [Touch(1., 0, 'down', 3), Touch(1.03, 0, 'up', 3)]
        for stop_before_first in (True, False):
            with self.subTest(stop_before_first=stop_before_first):
                stop = threading.Event()
                device, vision = Mock(frame_time=10., _frames=None), Mock()
                vision._failed_panel = None
                vision.sync_detector.return_value.feed_at.return_value = 10.
                log = []
                runner = Runner(device, Mock(), vision, Mock(), Options(), stop, log.append)
                runner.activity_frame_baseline = 1
                if stop_before_first:
                    def detect_then_stop(*args):
                        stop.set()
                        return 10.
                    vision.sync_detector.return_value.feed_at.side_effect = detect_then_stop
                else:
                    device.commit.side_effect = stop.set
                with patch('engine.time.perf_counter', return_value=11.):
                    with self.assertRaises(Cancelled):
                        runner._play(1, events)
                record = runner.interrupted_playback
                self.assertEqual(record['reason'], 'Cancelled')
                self.assertEqual(record['submitted_batches'], int(not stop_before_first))
                self.assertEqual(record['submitted_events'], int(not stop_before_first))
                self.assertEqual(record['last_chart_seconds'], None if stop_before_first else 1.)
                self.assertEqual(record['last_commit_qpc'], None if stop_before_first else 11.)
                self.assertEqual(any(m.startswith('正在演奏') for m in log), not stop_before_first)

    def test_last_gesture_miss_does_not_leave_contact(self):
        e=[Touch(0,0,'down',2),Touch(.1,0,'up',2),Touch(.2,0,'down',4),Touch(.3,0,'up',4)]
        self.assertEqual([v.action for v in playing_events(e,'末键 MISS',0)],['down','up'])
    def test_bad_chart(self):
        self.assertRaises(ValueError,playing_events,[Touch(0,0,'down',0)],'AP',0)

    def test_offset_on_first_note_does_not_shift_later_notes_or_visual_reference(self):
        raw = [Touch(1,0,'down',0),Touch(1.02,0,'up',0),Touch(2,0,'down',4),Touch(2.02,0,'up',4)]
        class Overlay:
            def timing_reference_events(self, song, diff):
                return raw
        adjusted = [Touch(1.04,0,'down',0),Touch(1.06,0,'up',0)] + raw[2:]
        device, vision = Mock(), Mock()
        device.frame_time = 100.
        vision.sync_detector.return_value.feed_at.return_value = 100.
        runner = Runner(device,Overlay(),vision,Mock(),Options(),threading.Event(),lambda text:None)
        now, sent = [99.95], []
        runner.wait = lambda seconds=0: now.__setitem__(0, now[0]+max(0,seconds))
        device.touch.side_effect = lambda *args: sent.append(now[0])
        with patch('engine.time.perf_counter',side_effect=lambda:now[0]):
            runner._play(1,adjusted)
        self.assertAlmostEqual(sent[0],100.04)
        self.assertAlmostEqual(sent[2],101.0)

    def test_micro_source_and_touches_stay_frozen_when_disabled_during_startup(self):
        import json
        import tempfile
        from types import SimpleNamespace
        from ui.micro import MicroPlan, NoteOffset
        from ui_micro import MicroSongBook, _chart_source
        raw = [{'type':'BPM','beat':0,'bpm':60}, {'type':'Single','beat':1,'lane':1},
               {'type':'Single','beat':2,'lane':3}]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'expert.json'
            path.write_text(json.dumps(raw))
            base = SimpleNamespace(_online_charts={(123,'expert'):path}, _charts={},
                                   events=lambda *args:compile_bestdori(raw),
                                   upstream_chart_path=lambda *args:Path(folder)/'unexpected-ssm-source')
            plan = MicroPlan('p','plan',123,'expert',2,[NoteOffset(1,1.5)])
            digest = _chart_source(base,123,'expert')[2]
            for profile in ('AP','末键 MISS','FC · 较多 GREAT'):
                with self.subTest(profile=profile):
                    enabled = [True]
                    book = MicroSongBook(base,plan,digest,enabled=lambda:enabled[0])
                    device,vision,game = Mock(),Mock(),Mock()
                    game.current_foreground.return_value=game.package='test'
                    device.phone=False;device.frame_time=100.
                    vision.sync_detector.return_value.feed_at.return_value=100.
                    runner=Runner(device,book,vision,game,Options(song=123,gesture_engine='SSM',profile=profile),
                                  threading.Event(),lambda text:None)
                    runner.wait_button=lambda *args:enabled.__setitem__(0,False)
                    now=[99.95];sent=[]
                    runner.wait=lambda seconds=0:now.__setitem__(0,now[0]+max(0,seconds))
                    device.touch.side_effect=lambda *args:sent.append(now[0])
                    with patch('engine.time.perf_counter',side_effect=lambda:now[0]),patch('engine.PlaybackTimerResolution'):
                        runner.run()
                    self.assertAlmostEqual(sent[0],100.025)
                    self.assertEqual(len(sent),4)
                    self.assertEqual(runner.completed_micro['plan_id'],'p')
                    self.assertTrue(runner.completed_micro['full_schedule'])
                    self.assertIs(runner.book,book)
                    self.assertIs(book.playback_snapshot(123,'expert'),base)

    def test_song_delay_uses_actual_chart_and_is_sampled_once(self):
        class Book:
            def chart_delay_ms(self, song, difficulty, region):
                looked_up.append((song,difficulty,region))
                return 18
        looked_up=[]
        device,vision=Mock(),Mock()
        device.frame_time=100.
        vision.sync_detector.return_value.feed_at.return_value=100.
        options=Options(song=789,diff='special',region='cn',delay_ms=-5)
        runner=Runner(device,Book(),vision,Mock(),options,threading.Event(),lambda text:None)
        now=[99.9];sent=[]
        runner.wait=lambda seconds=0:now.__setitem__(0,now[0]+max(0,seconds))
        device.touch.side_effect=lambda *args:sent.append(now[0])
        with patch('engine.time.perf_counter',side_effect=lambda:now[0]):
            runner._play(128,[Touch(1,0,'down',1),Touch(1.025,0,'up',1)])
        self.assertEqual(looked_up,[(128,'special','cn')])
        self.assertAlmostEqual(sent[0],100.013)
        self.assertAlmostEqual(sent[1],100.038)
        self.assertEqual(options.delay_ms,-5)

    def test_qpc_schedule_preserves_sub_tick_spacing(self):
        ev = [Touch(1,0,'down',3), Touch(1.0015,0,'up',3)]
        device,book,vision,game = Mock(),Mock(),Mock(),Mock()
        device.frame_time = 100.0
        vision.sync_detector.return_value.feed_at.return_value = 100.0
        runner = Runner(device,book,vision,game,Options(),threading.Event(),lambda s:None)
        now, sent = [99.99], []
        def wait(seconds=0):
            if runner.stop.is_set(): raise Cancelled()
            now[0] += max(0,seconds)
        runner.wait = wait
        device.touch.side_effect = lambda *args: sent.append((now[0],args[0]))
        with patch('engine.time.perf_counter',side_effect=lambda:now[0]), \
             patch('engine.time.monotonic',side_effect=AssertionError('coarse playback clock')):
            runner._play(1,ev)
        self.assertEqual([item[1] for item in sent], ['down','up'])
        self.assertAlmostEqual(sent[0][0],100.0,places=8)
        self.assertAlmostEqual(sent[1][0]-sent[0][0],.0015,places=8)

    def test_optional_hold_ap_and_fc_keep_calibration_while_miss_uses_default(self):
        raw=compile_bestdori([{'type':'BPM','beat':0,'bpm':120},
                             {'type':'Single','beat':2,'lane':3}])
        for profile,hold,expected in [('AP',25,.025),('AP',45,.045),
                                      ('FC · 少量 GREAT',45,.045),('末键 MISS · 少量 GREAT',45,.025)]:
            device,book,vision,game=Mock(),Mock(),Mock(),Mock()
            device.frame_time=100
            vision.sync_detector.return_value.feed_at.return_value=100
            options=Options(profile=profile,tap_hold_ms=hold)
            options.validate()
            runner=Runner(device,book,vision,game,options,threading.Event(),lambda x:None)
            now=[99.90];sent=[]
            runner.wait=lambda seconds=0:now.__setitem__(0,now[0]+max(0,seconds))
            device.touch.side_effect=lambda *args:sent.append((now[0],args[0]))
            with patch('engine.time.perf_counter',side_effect=lambda:now[0]):
                if '末键' in profile:
                    # Add a second note so 末键 MISS still leaves one tap to measure.
                    raw_two=compile_bestdori([{'type':'BPM','beat':0,'bpm':120},
                                              {'type':'Single','beat':2,'lane':3},
                                              {'type':'Single','beat':4,'lane':1}])
                    runner._play(1,raw_two)
                else:
                    runner._play(1,raw)
            self.assertAlmostEqual(sent[1][0]-sent[0][0],expected,places=8)

    def test_slide_settle_setting_applies_to_ap_and_fc_and_default_off(self):
        raw=compile_bestdori([{'type':'BPM','beat':0,'bpm':120},
            {'type':'Slide','connections':[{'beat':2,'lane':0},{'beat':3,'lane':6}]}])
        for profile,settle in [('AP',0),('AP',16),('FC · 少量 GREAT',16),('末键 MISS',16)]:
            device,book,vision,game=Mock(),Mock(),Mock(),Mock()
            device.frame_time=100
            vision.sync_detector.return_value.feed_at.return_value=100
            options=Options(profile=profile,slide_settle_ms=settle)
            options.validate()
            runner=Runner(device,book,vision,game,options,threading.Event(),lambda x:None)
            now=[99.99]
            runner.wait=lambda seconds=0:now.__setitem__(0,now[0]+max(0,seconds))
            with patch('engine.time.perf_counter',side_effect=lambda:now[0]), \
                 patch('engine.retime_gestures',wraps=__import__('songbook').retime_gestures) as retime:
                runner._play(1,raw)
            self.assertEqual(retime.call_count,int((profile=='AP' or profile.startswith('FC')) and settle>0))

    def test_slide_head_hold_applies_to_ap_and_fc_and_keeps_live_sync_option(self):
        raw=compile_bestdori([{'type':'BPM','beat':0,'bpm':120},
            {'type':'Slide','connections':[{'beat':2,'lane':6},{'beat':2.1,'lane':5}]}])
        for profile,hold in [('AP',0),('AP',12),('FC · 少量 GREAT',12),('末键 MISS',12)]:
            device,book,vision,game=Mock(),Mock(),Mock(),Mock()
            device.frame_time=100
            vision.sync_detector.return_value.feed_at.return_value=100
            options=Options(profile=profile,slide_head_hold_ms=hold,live_sync=True)
            options.validate()
            runner=Runner(device,book,vision,game,options,threading.Event(),lambda x:None)
            now=[99.99]
            runner.wait=lambda seconds=0:now.__setitem__(0,now[0]+max(0,seconds))
            tracker=Mock();tracker.__enter__=Mock(return_value=tracker);tracker.__exit__=Mock(return_value=False)
            tracker.correction_seconds.return_value=0
            tracker.replay_data.return_value={'events':[]}
            tracker.diagnostics.return_value={'correction_seconds':0,'processed_frames':0,
                'matches':0,'baseline':None,'reason':'test','error':None,'observations':[]}
            fc_ap = profile=='AP' or profile.startswith('FC')
            with patch('engine.time.perf_counter',side_effect=lambda:now[0]), \
                 patch('engine.retime_gestures',wraps=__import__('songbook').retime_gestures) as retime, \
                 patch('drift_sync.AdaptiveDriftTracker',return_value=tracker) as live:
                runner._play(1,raw)
            self.assertEqual(retime.call_count,int(fc_ap and hold>0))
            self.assertTrue(live.call_args.args[1].live_sync)
            if retime.called:self.assertEqual(retime.call_args.kwargs['slide_head_hold_ms'],12)

    def test_slide_release_applies_to_ap_and_fc_and_default_four(self):
        raw=compile_bestdori([{'type':'BPM','beat':0,'bpm':120},
            {'type':'Slide','connections':[{'beat':2,'lane':4},{'beat':2.4,'lane':6}]}])
        for profile,release in [('AP',4),('AP',22),('FC · 少量 GREAT',22),('末键 MISS',22)]:
            device,book,vision,game=Mock(),Mock(),Mock(),Mock()
            device.frame_time=100;vision.sync_detector.return_value.feed_at.return_value=100
            options=Options(profile=profile,slide_release_ms=release)
            options.validate()
            runner=Runner(device,book,vision,game,options,threading.Event(),lambda x:None)
            now=[99.99]
            runner.wait=lambda seconds=0:now.__setitem__(0,now[0]+max(0,seconds))
            with patch('engine.time.perf_counter',side_effect=lambda:now[0]), \
                 patch('engine.retime_gestures',wraps=__import__('songbook').retime_gestures) as retime:
                runner._play(1,raw)
            self.assertEqual(retime.call_count,int((profile=='AP' or profile.startswith('FC')) and release!=4))
            if retime.called:self.assertEqual(retime.call_args.kwargs['slide_release_ms'],22)

    def test_windows_timer_request_is_balanced_and_idempotent(self):
        library = Mock()
        library.timeBeginPeriod.return_value = 0
        library.timeEndPeriod.return_value = 0
        with patch('engine.sys.platform','win32'), \
             patch.object(ctypes,'WinDLL',return_value=library,create=True):
            timer = PlaybackTimerResolution()
            with timer:
                self.assertTrue(timer.active)
            timer.__exit__(None,None,None)
        library.timeBeginPeriod.assert_called_once_with(1)
        library.timeEndPeriod.assert_called_once_with(1)

    def test_timer_failure_and_non_windows_are_supported(self):
        library = Mock()
        library.timeBeginPeriod.return_value = 1
        with patch('engine.sys.platform','win32'), \
             patch.object(ctypes,'WinDLL',return_value=library,create=True):
            with PlaybackTimerResolution() as timer:
                self.assertFalse(timer.active)
        library.timeEndPeriod.assert_not_called()
        with patch('engine.sys.platform','linux'), \
             patch.object(ctypes,'WinDLL',create=True) as load:
            with PlaybackTimerResolution() as timer:
                self.assertFalse(timer.active)
            load.assert_not_called()
        with patch('engine.sys.platform','win32'), \
             patch.object(ctypes,'WinDLL',side_effect=OSError('unavailable'),create=True):
            with PlaybackTimerResolution() as timer:
                self.assertFalse(timer.active)

    def test_real_play_path_releases_timer_on_success_cancel_and_exception(self):
        for failure in (None,Cancelled(),RuntimeError('synthetic failure')):
            library = Mock()
            library.timeBeginPeriod.return_value = library.timeEndPeriod.return_value = 0
            device,book,vision,game = Mock(),Mock(),Mock(),Mock()
            runner = Runner(device,book,vision,game,Options(),threading.Event(),lambda s:None)
            runner._play = Mock(side_effect=failure)
            with patch('engine.sys.platform','win32'), \
                 patch.object(ctypes,'WinDLL',return_value=library,create=True):
                if failure is None:
                    runner.play(1)
                else:
                    with self.assertRaises(type(failure)):
                        runner.play(1)
            library.timeBeginPeriod.assert_called_once_with(1)
            library.timeEndPeriod.assert_called_once_with(1)
            device.stop_foreground_guard.assert_called_once()
            device.release.assert_called_once()

    def test_cancellation_before_play_never_requests_timer(self):
        stop = threading.Event(); stop.set()
        runner = Runner(Mock(),Mock(),Mock(),Mock(),Options(),stop,lambda s:None)
        with patch('engine.PlaybackTimerResolution') as timer:
            with self.assertRaises(Cancelled): runner.play(1)
            timer.assert_not_called()

    def test_timer_release_return_codes_and_exceptions_retry_bounded(self):
        for outcomes, expected_active in (([1,0],False), ([OSError('failure'),0],False),
                ([1,1],True), ([OSError('failure'),OSError('again')],True)):
            PlaybackTimerResolution._unreleased=None  # Independent failure fixture.
            library = Mock()
            library.timeBeginPeriod.return_value = 0
            library.timeEndPeriod.side_effect = outcomes
            reports = []
            timer = PlaybackTimerResolution(warn=reports.append)
            original = RuntimeError('original playback failure')
            with patch('engine.sys.platform','win32'), \
                 patch.object(ctypes,'WinDLL',return_value=library,create=True):
                try:
                    with timer:
                        raise original
                except RuntimeError as caught:
                    self.assertIs(caught, original)
            self.assertEqual(timer.active, expected_active)
            self.assertEqual(timer.release_failed, expected_active)
            self.assertEqual(timer.release_attempts, 2)
            self.assertEqual(library.timeEndPeriod.call_count, 2)
            self.assertEqual(len(reports), 1)
            timer.__exit__(None,None,None)
            self.assertEqual(library.timeEndPeriod.call_count, 2)
            self.assertEqual(len(reports), 1)

    def test_release_warning_failure_does_not_mask_original_error(self):
        library = Mock()
        library.timeBeginPeriod.return_value = 0
        library.timeEndPeriod.return_value = 1
        warn = Mock(side_effect=ValueError('logging failed'))
        original = Cancelled()
        with patch('engine.sys.platform','win32'), \
             patch.object(ctypes,'WinDLL',return_value=library,create=True):
            try:
                with PlaybackTimerResolution(warn=warn) as timer:
                    raise original
            except Cancelled as caught:
                self.assertIs(caught, original)
        self.assertTrue(timer.active)
        warn.assert_called_once()

    def test_unreleased_timer_blocks_new_begin_and_can_be_recovered(self):
        original,new=Mock(),Mock()
        original.timeBeginPeriod.return_value=0
        original.timeEndPeriod.side_effect=[1,1,1,1]
        new.timeBeginPeriod.return_value=new.timeEndPeriod.return_value=0
        messages=[]
        with patch('engine.sys.platform','win32'), \
             patch.object(ctypes,'WinDLL',return_value=original,create=True):
            with PlaybackTimerResolution(warn=messages.append) as first:pass
        self.assertTrue(first.active)
        with patch('engine.sys.platform','win32'), \
             patch.object(ctypes,'WinDLL',return_value=new,create=True) as load:
            with PlaybackTimerResolution(warn=messages.append) as blocked:
                self.assertTrue(blocked.blocked_by_unreleased)
                self.assertFalse(blocked.active)
            load.assert_not_called()
        original.timeBeginPeriod.assert_called_once_with(1)
        self.assertEqual(original.timeEndPeriod.call_count,4)
        self.assertTrue(first.active)
        original.timeEndPeriod.side_effect=None
        original.timeEndPeriod.return_value=0
        with patch('engine.sys.platform','win32'), \
             patch.object(ctypes,'WinDLL',return_value=new,create=True):
            with PlaybackTimerResolution(warn=messages.append) as recovered:
                self.assertTrue(recovered.active)
        self.assertFalse(first.active)
        self.assertIsNone(PlaybackTimerResolution._unreleased)
        new.timeBeginPeriod.assert_called_once_with(1)
        new.timeEndPeriod.assert_called_once_with(1)
        self.assertTrue(any('避免累加' in message for message in messages))

    def test_trial_calls_formal_runner_without_global_clock_or_timer_patches(self):
        path = Path(__file__).parent/'tmp'/'783-ap'/'trial.py'
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        calls = [node for node in ast.walk(tree) if isinstance(node,ast.Call)]
        self.assertTrue(any(isinstance(c.func,ast.Name) and c.func.id=='Runner' for c in calls))
        self.assertTrue(any(isinstance(c.func,ast.Attribute) and c.func.attr=='run' for c in calls))
        for node in ast.walk(tree):
            if isinstance(node,(ast.Import,ast.ImportFrom)):
                self.assertNotIn('atexit',[alias.name for alias in node.names])
            if isinstance(node,ast.Assign):
                self.assertFalse(any(isinstance(target,ast.Attribute) and
                    isinstance(target.value,ast.Name) and target.value.id=='time'
                    for target in node.targets))
        self.assertFalse(any(isinstance(c.func,ast.Attribute) and
            c.func.attr in ('timeBeginPeriod','timeEndPeriod','register') for c in calls))
        self.assertTrue(any(isinstance(node,ast.Constant) and node.value=='--production'
                            for node in ast.walk(tree)))

if __name__=='__main__':unittest.main()

