import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

from PIL import Image

from challenge_activity import ChallengeError, resume_manual_cp_if_visible
from engine import Cancelled, Options, Runner
from phase_acquisition import CrossingPhase, FrozenPosition, refine_resume_clock
from songbook import Touch, visual_timing_nodes
from sync_fit import ClockFit, remaining_events


class PhaseRecoveryTests(unittest.TestCase):
    geometry={'speed_hps':1.8,'quality':.98,'samples':4}
    nodes=[(t,lane) for t,lane in [(1,0),(1.29,3),(1.61,1),(1.95,6),
                                     (2.18,4),(2.53,2),(2.79,5),(3.17,0)]]

    def test_independent_confirmations_for_both_shift_directions(self):
        for delta in (-.145,.063,.110):
            m=CrossingPhase(self.nodes);clock=ClockFit(500)
            out=[m.observe(clock,lane,500+t+delta,self.geometry) for t,lane in self.nodes]
            self.assertFalse(any(out[:5]))
            self.assertAlmostEqual(next(x.shift for x in out if x),delta,places=8)

    def test_identical_neighboring_pattern_does_not_pick_a_phase(self):
        chord=[(1+i*.10,l) for i in range(28) for l in (0,2,4)]
        m=CrossingPhase(chord)
        for t,l in chord[12:60]:
            self.assertIsNone(m.observe(ClockFit(100),l,100+t-.085,self.geometry))

    def test_suspended_and_duplicate_stale_observations_cannot_cross_confirm(self):
        m=CrossingPhase(self.nodes)
        for t,lane in self.nodes[:4]:
            for _ in range(3):self.assertIsNone(m.observe(ClockFit(5),lane,5+t+.09,self.geometry))
        m.clear()
        for t,lane in self.nodes[4:]:
            self.assertIsNone(m.observe(ClockFit(5),lane,5+t+.09,self.geometry))
        for t,lane in self.nodes:
            self.assertIsNone(m.observe(ClockFit(5),lane,5+t+5,dict(self.geometry,speed_hps=0)))

    def test_visible_chart_positions_do_not_include_hidden_interpolation(self):
        raw=[dict(type='BPM',beat=0,bpm=120),dict(type='Slide',connections=[
            dict(beat=0,lane=0),dict(beat=1,lane=1,hidden=True),
            dict(beat=2,lane=4),dict(beat=3,lane=6)])]
        rows=[(0,0,0,0,3),(.5,1/6,0,0,0),(1.,4/6,0,0,0),(1.5,1,0,0,4)]
        self.assertEqual(visual_timing_nodes(rows,raw),[(0,0),(1.,4),(1.5,6)])
        self.assertEqual(visual_timing_nodes(rows,None),[(0,0),(1.5,6)])
        self.assertEqual(visual_timing_nodes(None,raw),[(0,0),(1.,4),(1.5,6)])

    def test_resume_clips_completed_and_in_flight_gestures_after_confirming_clock(self):
        future=[Touch(2.3,0,'down',1),Touch(2.38,0,'up',1)]
        score=[Touch(1,1,'down',0),Touch(1.8,1,'move',3),Touch(2.25,1,'up',4)]+future
        # At wall 102.089 the candidate says chart 2.089. A confirmed -130ms
        # phase makes it 2.219; the -24ms input delay is applied separately.
        tail=remaining_events(score,ClockFit(99.87),102.089+.024+.01,grace=0)
        self.assertEqual(tail,future)

    def test_refine_honors_exit_and_sends_no_input(self):
        stop=threading.Event()
        device=Mock()
        device.foreground_ok.return_value=True
        device.frame_time=101.
        with patch('time.perf_counter',side_effect=[100.,100.1,101.]),self.assertRaises(Cancelled):
            refine_resume_clock(device,Options(),self.nodes,FrozenPosition(8,lambda f:'left'),stop,lambda m:None)
        device.tap.assert_not_called()
        device.touch.assert_not_called()

    def test_runner_never_dispatches_candidate_clock_when_refinement_fails(self):
        dev=Mock();dev.phone=True
        vision=Mock();vision._failed_panel=None
        events=[Touch(1,0,'down',3),Touch(1.03,0,'up',3)]
        runner=Runner(dev,Mock(),vision,Mock(),Options(live_sync=False),threading.Event(),lambda m:None)
        with patch('phase_acquisition.refine_resume_clock',side_effect=TimeoutError('ambiguous')) as refine:
            with self.assertRaises(TimeoutError):
                runner._play(1,events,resume_from=lambda _:ClockFit(100))
        refine.assert_called_once()
        dev.touch.assert_not_called()
        dev.tap.assert_not_called()

    def test_real_runner_uses_refined_clock_and_each_offset_once(self):
        now=[102.089]
        dev=Mock();dev.phone=True
        vision=Mock();vision._failed_panel=None
        class Book:
            def chart_delay_ms(self,song,diff,region):return 6
        options=Options(live_sync=False,early_sync=False,precise_wait=False,delay_ms=-24)
        runner=Runner(dev,Book(),vision,Mock(),options,threading.Event(),lambda m:None,lambda:10)
        runner.wait=lambda seconds=0:now.__setitem__(0,now[0]+seconds)
        events=[Touch(1,0,'down',0),Touch(2.2,0,'up',0),
                Touch(2.3,1,'down',4),Touch(2.35,1,'up',4)]
        sent=[]
        dev.commit.side_effect=lambda:sent.append(now[0])
        with patch('engine.time.perf_counter',side_effect=lambda:now[0]),patch(
                'phase_acquisition.refine_resume_clock',return_value=ClockFit(99.87)):
            runner._play(1,events,resume_from=lambda _:ClockFit(100.))
        self.assertEqual([c.args[1] for c in dev.touch.call_args_list],[1,1])
        self.assertAlmostEqual(sent[0],99.87+2.3-.024+.006-.010)
        self.assertAlmostEqual(sent[1],99.87+2.35-.024+.006-.010)


class ManualCPEntryTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base=Path(self.folder.name)
        self.frame=Image.new('RGB',(1280,720),'gray')
        self.frame.save(self.base/'last.png')
        self.runner=Mock()
        self.runner.device.phone=False
        self.runner.device.serial='emu'
        self.runner.o=Options(song=39,diff='hard',region='cn')
        self.runner.frame.return_value=self.frame
        self.summary={'pending':True,'activity':'cp_challenge','song':39,'difficulty':'hard','serial':'emu',
                      'interrupted_playback':{'reason':'life_failed','failure_chart_seconds':36.4}}
        self.modal=Mock()
        self.modal.all.return_value=True
        patches=[patch('challenge_activity.ChallengeObserver',return_value=self.modal),
                 patch('challenge_streak.latest_paid_session',return_value=self.base)]
        for item in patches:item.start();self.addCleanup(item.stop)
    def save(self):
        (self.base/'summary.json').write_text(json.dumps(self.summary),encoding='utf8')

    def test_matching_failure_only_arms_manual_recovery(self):
        self.save()
        self.assertTrue(resume_manual_cp_if_visible(self.runner,self.base))
        self.assertEqual(self.runner.play.call_args.args,(39,))
        checkpoint=self.runner.play.call_args.kwargs['resume_from']([])
        self.assertIsInstance(checkpoint,FrozenPosition)
        self.assertEqual(checkpoint.seconds,36.4)
        self.runner.device.tap.assert_not_called()
        self.runner.device.touch.assert_not_called()

    def test_changed_frozen_notes_or_wrong_song_rejected_without_input(self):
        for wrong_song in (True,False):
            self.summary['song']=40 if wrong_song else 39
            if not wrong_song:self.runner.frame.return_value=Image.new('RGB',self.frame.size,'white')
            self.save()
            with self.assertRaises(ChallengeError):resume_manual_cp_if_visible(self.runner,self.base)
        self.runner.play.assert_not_called()
        self.runner.device.tap.assert_not_called()

    def test_ordinary_single_song_keeps_its_normal_entry(self):
        self.modal.all.return_value=False
        self.assertFalse(resume_manual_cp_if_visible(self.runner,self.base))
        self.runner.play.assert_not_called()

if __name__=='__main__':unittest.main()

