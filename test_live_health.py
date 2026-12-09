"""Read-only observer health regression: no hardware, input, or file mutation."""
import json,unittest,threading,time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from PIL import Image
from engine import Options
from sync_fit import ClockFit
from live_sync import LivePhaseTracker,LivePhaseUnhealthy,startup_phase_diagnostic


class HealthTests(unittest.TestCase):
    def make(self):
        raw=[SimpleNamespace(t=1+i*.31,lane=i%7,action='down') for i in range(80)]
        return LivePhaseTracker(object(),Options(),raw,ClockFit(100))
    def test_metadata_missing_and_video_delay_never_abort(self):
        p=self.make()
        for i in range(1000):
            p._record_frame_timing(100+i*.02,{},100+i*.02+.3)
        p.raise_if_unhealthy();data=p.replay_data()
        self.assertLessEqual(len(data['frame_timings']),256)
        self.assertEqual(data['frame_timings_seen'],1000)
        self.assertTrue(all(r['device_pts_us'] is None for r in data['frame_timings']))
        self.assertFalse(data['startup_health']['automatic_abort'] if 'automatic_abort' in data['startup_health'] else False)
    def test_same_frame_timing_preserves_clock_domains(self):
        p=self.make();r=p._record_frame_timing(102,dict(device_pts_us=123456,packet_received=101.99,decoded=102),102.03)
        self.assertAlmostEqual(r['frame_age_ms'],30);self.assertAlmostEqual(r['decode_ms'],10)
        self.assertEqual(r['device_pts_us'],123456);self.assertIsNone(r['processing_finished'])
        p.raise_if_unhealthy()
    def test_disabled_phase_can_watch_failure_without_clock_or_geometry(self):
        device=SimpleNamespace(_frames=threading.Condition(),_latest=Image.new('RGB',(8,8)),_sequence=0,_latest_time=time.perf_counter())
        p=LivePhaseTracker(device,Options(),[],None,enabled=False)
        p.detector.candidates=Mock(side_effect=AssertionError('geometry must remain disabled'))
        p.model.observe=Mock(side_effect=AssertionError('correction must remain disabled'))
        checks=[]
        with p:
            self.assertIsNone(p._thread)
            p.set_failure_detector(lambda image:checks.append(time.perf_counter()) or True)
            deadline=time.perf_counter()+1.7
            while time.perf_counter()<deadline and not p.failure_evidence()['reason']:
                with device._frames:
                    device._sequence+=1;device._latest_time=time.perf_counter()
                time.sleep(.025)
            with self.assertRaises(LivePhaseUnhealthy):p.raise_if_unhealthy()
        p.detector.candidates.assert_not_called();p.model.observe.assert_not_called()
        self.assertEqual(p.correction_seconds(),0.)
        self.assertTrue(all(b-a>=.23 for a,b in zip(checks,checks[1:])))
        data=p.replay_data();self.assertIsNone(data['clock']);self.assertTrue(data['frame_timings'])
        self.assertTrue(all(r['processing_finished'] is not None for r in data['frame_timings']))
    def test_three_fresh_independent_confirmations_raise_and_preserve_image(self):
        p=self.make();p.set_failure_detector(lambda image:True);image=Image.new('RGB',(1280,720))
        p._check_failure_frame(image,100,100.01);p._check_failure_frame(image,100,100.02)
        p._check_failure_frame(image,100.25,100.26);p.raise_if_unhealthy()
        p._check_failure_frame(image,100.5,100.51)
        with self.assertRaises(LivePhaseUnhealthy):p.raise_if_unhealthy()
        proof=p.failure_evidence();self.assertEqual(len(proof['frames']),3);self.assertEqual(proof['image'].size,(1280,720))
        self.assertTrue(p.replay_data()['failure_guard']['reason'])
    def test_stale_single_sparse_or_missing_detector_not_failure(self):
        image=Image.new('RGB',(8,8));p=self.make();p.set_failure_detector(lambda image:True)
        for t in (100,100.25,100.5):p._check_failure_frame(image,t,t+.3)
        p.raise_if_unhealthy()
        for t in (102,103,104):p._check_failure_frame(image,t,t+.01)
        p.raise_if_unhealthy()
        p.set_failure_detector(lambda image:None)
        for t in (105,105.25,105.5):p._check_failure_frame(image,t,t+.01)
        p.raise_if_unhealthy()
    def test_detector_error_and_false_reset_confirmation(self):
        p=self.make();image=Image.new('RGB',(8,8));answers=iter([True,False,True,True])
        p.set_failure_detector(lambda image:next(answers))
        for t in (100,100.25,100.5,100.75):p._check_failure_frame(image,t,t+.01)
        p.raise_if_unhealthy()
        p.set_failure_detector(lambda image:1)
        for t in (101,101.25,101.5):p._check_failure_frame(image,t,t+.01)
        p.raise_if_unhealthy()
    def test_real_586_failure_has_large_diagnostic_but_cannot_causally_abort(self):
        root=Path(__file__).parent/'本地数据'/'校时记录'
        cases=[('20261114-125032-194004-586-special.json',True),
               ('20261114-120400-862081-586-special.json',False),
               ('20261114-105903-905395-789-expert.json',False),
               ('20261114-110242-090935-789-expert.json',False)]
        if not all((root/name).exists() for name,want in cases):self.skipTest('local real replay fixtures unavailable')
        for name,want in cases:
            d=json.loads((root/name).read_text(encoding='utf-8'))
            observations=[(e['lane'],e['crossing']) for e in d['events'] if e['kind']=='observe' and e['quality']>=.9][:128]
            result=startup_phase_diagnostic(d['chart_downs'],observations,ClockFit(**d['clock']))
            self.assertEqual(result['suspected'],want,(name,result))
            self.assertFalse(result.get('automatic_abort',False))
            if want:self.assertGreater(result['offset_ms'],300)


if __name__=='__main__':unittest.main()
