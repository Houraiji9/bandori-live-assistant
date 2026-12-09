"""Pure-model and existing AP-evidence tests; no Android or input actions."""
from pathlib import Path
import unittest
import threading
import time
import tempfile
import json
import statistics
from unittest.mock import Mock
from PIL import Image

from early_sync import APReference,EarlyPhaseEvidence,EarlySyncObserver,load_ap_reference,load_builtin_reference,BUILTIN_PRESET
from engine import Options
from songbook import Touch
from sync_fit import ClockFit

AP_SAMPLES=[(4.8,21.8),(10.,-4.3),(14.,15.8),(18.547,21.3),(23.047,28.2),
            (27.074,10.5),(31.179,34.),(35.6,34.8),(39.705,30.5)]
BAD_SAMPLES=[(4.8,-18.2),(9.2,-2.3),(13.4,-38.5),(17.5,1.6),(21.626,-27.4),
             (25.811,-37.1),(30.074,-11.6),(34.337,-29.),(38.442,-53.6)]


class EarlySyncTests(unittest.TestCase):
    def setUp(self):
        self.options=Options(song=789,diff='expert',delay_ms=-12)
        self.reference=APReference.from_samples(AP_SAMPLES,self.options,
            source='real AP log 08:29:06 early samples',proof='880P max880')
        self.clock=ClockFit(100)
        self.raw=[Touch(4+i*.4,0,'down',i%3) for i in range(45)]

    def feed(self,model,residuals):
        for event,residual in zip(self.raw,residuals):
            model.observe(int(event.lane),self.clock.wall(event.t)+residual)

    def test_real_distribution_preserves_ap_bias_instead_of_zeroing_it(self):
        self.assertAlmostEqual(self.reference.center,.0218)
        self.assertAlmostEqual(self.reference.mad,.0087)
        self.assertLess(self.reference.lower,.0218)
        self.assertGreater(self.reference.upper,.0305)
        model=EarlyPhaseEvidence(self.raw,self.clock,self.reference)
        self.feed(model,[.022+(i%3-1)*.002 for i in range(45)])
        self.assertEqual(model.correction,0)
        self.assertIsNone(model.target)
        self.assertEqual(self.clock.zero,100)

    def test_independent_batches_then_bounded_advance_for_late_initial_clock(self):
        model=EarlyPhaseEvidence(self.raw,self.clock,self.reference)
        self.feed(model,[-.0182]*12)
        self.assertEqual(model.correction,0)
        self.assertIsNotNone(model.pending)
        for event in self.raw[12:]:
            before=model.correction
            model.observe(int(event.lane),self.clock.wall(event.t)-.0182)
            self.assertLessEqual(abs(model.correction-before),.004000001)
        self.assertAlmostEqual(model.target,-.040)
        self.assertAlmostEqual(model.correction,-.040)
        self.assertEqual(self.clock.zero,100)

    def test_repeated_same_onset_or_one_chord_cannot_manufacture_evidence(self):
        model=EarlyPhaseEvidence(self.raw,self.clock,self.reference)
        for _ in range(50):model.observe(0,103.9818)
        self.assertLessEqual(len(model.used),1)
        self.assertEqual(model.correction,0)
        chord=[Touch(4,0,'down',lane) for lane in range(7)]
        model=EarlyPhaseEvidence(chord,self.clock,self.reference)
        for event in chord:model.observe(event.lane,103.9818)
        self.assertEqual(model.correction,0)

    def test_noise_ambiguity_and_insufficient_early_data_leave_rise_intact(self):
        model=EarlyPhaseEvidence(self.raw,self.clock,self.reference)
        self.feed(model,[(-.060 if i%2 else .060) for i in range(45)])
        self.assertEqual(model.correction,0)
        repeated=[Touch(4+i*.08,0,'down',0) for i in range(40)]
        model=EarlyPhaseEvidence(repeated,self.clock,self.reference)
        for event in repeated:model.observe(0,self.clock.wall(event.t)+.040)
        self.assertEqual(model.correction,0)

    def test_video_discontinuity_freezes_existing_amount_not_stale_target(self):
        model=EarlyPhaseEvidence(self.raw,self.clock,self.reference)
        self.feed(model,[-.0182]*20)
        self.assertLess(model.correction,0)
        before=model.correction
        model.suspend(112,'transport delay changed')
        for event in self.raw[25:]:model.observe(int(event.lane),self.clock.wall(event.t)-.0182)
        self.assertEqual(model.correction,before)

    def test_observer_disabled_or_mismatched_reference_never_calls_device(self):
        device=Mock()
        with EarlySyncObserver(device,self.options,self.raw,self.clock,self.reference) as observer:
            self.assertEqual(observer.correction_seconds(),0)
        device.assert_not_called()
        self.assertEqual(device.mock_calls,[])
        wrong=Options(song=789,diff='expert',delay_ms=0)
        with EarlySyncObserver(device,wrong,self.raw,self.clock,self.reference,enabled=True) as observer:
            self.assertFalse(observer.enabled)
            self.assertIsNotNone(observer.diagnostics()['error'])
            self.assertEqual(observer.correction_seconds(),0)

    def test_existing_real_ap_log_and_result_can_load_reference(self):
        root=Path(__file__).parent
        log=root/'tmp/current-practice/window-082702.log'
        result=root/'本地数据/挑战演出/20261114-082706-1794673626862145500/round-001-result.json'
        if not log.exists() or not result.exists():self.skipTest('existing local AP evidence absent')
        reference=load_ap_reference(log,result,self.options)
        self.assertAlmostEqual(reference.center,.0218)
        self.assertEqual(reference.samples,9)
        self.assertIn('sha256=',reference.source)

    def test_enabled_observer_reads_only_existing_snapshot_no_capture_or_touch(self):
        device=Mock()
        device._frames=threading.Condition()
        device._latest=Image.new('RGB',(1280,720))
        device._sequence=1
        device._latest_time=time.perf_counter()
        device._latest_diagnostics={}
        device.foreground_ok.return_value=True
        for name in ('frame','frame_fast','touch','commit','tap','_adb','open','scan'):
            getattr(device,name).side_effect=AssertionError('forbidden device action')
        with EarlySyncObserver(device,self.options,self.raw,self.clock,self.reference,enabled=True) as observer:
            end=time.perf_counter()+.5
            while observer.diagnostics()['processed_frames']==0 and time.perf_counter()<end:
                threading.Event().wait(.01)
        self.assertGreaterEqual(observer.diagnostics()['processed_frames'],1)
        for name in ('frame','frame_fast','touch','commit','tap','_adb','open','scan'):
            getattr(device,name).assert_not_called()

    def builtin_options(self):
        return Options(song=789,diff='expert',region='cn',profile='AP',center=.5,gap=.1154,
            touch_y=.821,detect_y=.795,sensitivity=.3,delay_ms=-24,tap_hold_ms=45,
            slide_settle_ms=16,slide_head_hold_ms=12,slide_release_ms=22,jitter=0,
            live_sync=True,precise_wait=True)

    def test_builtin_portable_three_separate_ap_runs_and_equal_run_statistics(self):
        options=self.builtin_options()
        # Copy only the JSON, with none of the referenced historic files.
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'portable.json'
            path.write_bytes(BUILTIN_PRESET.read_bytes())
            reference=load_builtin_reference(options,frame_size=(1280,720),backend='minitouch',
                refresh_hz=1e9/8333333,preset_path=path)
        self.assertIsNotNone(reference)
        self.assertEqual(reference.run_count,3)
        self.assertEqual(reference.samples,18)
        self.assertAlmostEqual(reference.center,.0034)
        self.assertAlmostEqual(reference.mad,.01315)
        self.assertAlmostEqual(reference.lower,-.0229)
        self.assertAlmostEqual(reference.upper,.0310)
        self.assertFalse(reference.source.startswith('G:'))

    def test_builtin_unknown_refresh_size_backend_or_any_parameter_mismatch_is_disabled(self):
        from dataclasses import replace
        options=self.builtin_options()
        for args in ({},dict(frame_size=(1280,720),backend='minitouch',refresh_hz=60),
                     dict(frame_size=(1920,1080),backend='minitouch',refresh_hz=120),
                     dict(frame_size=(1280,720),backend='scrcpy',refresh_hz=120)):
            self.assertIsNone(load_builtin_reference(options,**args))
        for key,value in [('delay_ms',-12),('tap_hold_ms',25),('slide_settle_ms',0),
                ('slide_head_hold_ms',0),('slide_release_ms',4),('live_sync',False),
                ('precise_wait',False),('song',788),('touch_y',.82),('detect_y',.79),('jitter',1)]:
            self.assertIsNone(load_builtin_reference(replace(options,**{key:value}),
                frame_size=(1280,720),backend='minitouch',refresh_hz=120))

    def test_builtin_preserves_each_ap_run_center_and_flags_minus35_outside_band(self):
        options=self.builtin_options()
        reference=load_builtin_reference(options,frame_size=(1280,720),backend='minitouch',refresh_hz=120)
        payload=json.loads(BUILTIN_PRESET.read_text(encoding='utf-8'))
        for run in payload['calibration']['runs']:
            values=[r/1000 for t,r in run['samples_ms'] if 4<=t<=30]
            center=statistics.median(values)
            model=EarlyPhaseEvidence(self.raw,self.clock,reference)
            self.feed(model,[center]*45)
            self.assertEqual(model.correction,0)
        model=EarlyPhaseEvidence(self.raw,self.clock,reference)
        self.feed(model,[-.035]*45)
        self.assertAlmostEqual(model.target,-.0384)
        self.assertAlmostEqual(model.correction,-.0384)

    def test_builtin_tampering_and_runtime_reconfiguration_are_rejected(self):
        options=self.builtin_options()
        reference=load_builtin_reference(options,frame_size=(1280,720),backend='minitouch',refresh_hz=120)
        from dataclasses import replace
        observer=EarlySyncObserver(Mock(),replace(options,slide_release_ms=4),self.raw,self.clock,reference,enabled=True)
        self.assertFalse(observer.enabled)
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'bad.json'
            payload=json.loads(BUILTIN_PRESET.read_text(encoding='utf-8'))
            payload['calibration']['runs'][0]['counts']['miss']=1
            path.write_text(json.dumps(payload),encoding='utf-8')
            self.assertIsNone(load_builtin_reference(options,frame_size=(1280,720),backend='minitouch',
                refresh_hz=120,preset_path=path))


if __name__=='__main__':unittest.main()
