"""Cross-song OFFLINE regression: real chart inputs are not live evidence."""
import importlib.util
import math
import copy
import json
from pathlib import Path
import unittest

import drift_sync
from live_sync import _BarTracker,LivePhaseTracker
from engine import Options
from sync_fit import ClockFit

SCRIPT = Path(__file__).parent/'tmp/current-practice/cross_song_sync_report.py'
spec=importlib.util.spec_from_file_location('cross_song_report',SCRIPT)
diagnostic=importlib.util.module_from_spec(spec);spec.loader.exec_module(diagnostic)


@unittest.skipUnless(hasattr(drift_sync,'AdaptivePhaseEvidence'),'Adaptive controller not yet installed')
class CrossSongControllerTests(unittest.TestCase):
    def run_case(self,spacing,scenario):
        return diagnostic.replay(diagnostic.synthetic_chart(spacing),drift_sync.AdaptivePhaseEvidence,scenario)

    def test_no_evidence_wrong_lane_low_quality_stays_zero(self):
        for scenario in ('no_evidence','wrong_lane','low_quality'):
            with self.subTest(scenario=scenario):
                self.assertEqual(self.run_case(.21,scenario)['max_abs'],0.)

    def test_normal_sparse_and_dense_never_correct(self):
        for spacing in (.83,.10,.21):
            with self.subTest(spacing=spacing):
                self.assertEqual(self.run_case(spacing,'normal')['max_abs'],0.)

    def test_late70_sparse_and_dense_has_bounded_recovery(self):
        for spacing in (.83,.10,.21):
            with self.subTest(spacing=spacing):
                result=self.run_case(spacing,'late70')
                self.assertLessEqual(result['max_step'],.0080001)
                self.assertGreater(result['final'],.045)
                self.assertLess(result['tail_mae'],.025)

    def test_slow_drift_not_tempo_specific(self):
        for spacing in (.83,.10):
            with self.subTest(spacing=spacing):
                result=self.run_case(spacing,'slow_drift')
                self.assertLessEqual(result['max_step'],.0080001)
                self.assertGreater(result['final'],.035)
                self.assertLess(result['tail_mae'],.035)

    def test_tempo_changes_preserve_phase_sign(self):
        result=diagnostic.replay(diagnostic.synthetic_chart(variable_tempo=True),drift_sync.AdaptivePhaseEvidence,'late70')
        self.assertGreater(result['final'],.045)
        self.assertLess(result['tail_mae'],.025)
        self.assertLessEqual(result['max_step'],.0080001)

    def test_direction_reversal_requires_fresh_evidence_then_recovers(self):
        for spacing in (.83,.10,.21):
            with self.subTest(spacing=spacing):
                result=self.run_case(spacing,'reverse')
                self.assertGreater(result['peak'],.04)
                self.assertLess(abs(result['final']),.025)
                self.assertLessEqual(result['max_step'],.0080001)

    def test_existing_real_chart_identity_and_normal_observations(self):
        charts=diagnostic.local_charts()
        self.assertTrue({448,570,789}.issubset(charts),'Needs existing local charts; never downloads')
        for song,entry in charts.items():
            with self.subTest(song=song):
                self.assertEqual(len(entry['sha256']),64)
                result=diagnostic.replay(entry['raw'],drift_sync.AdaptivePhaseEvidence,'normal')
                self.assertGreater(result['observations'],100)
                self.assertEqual(result['max_abs'],0.)

    def test_each_real_chart_late_reverse_and_absent_evidence(self):
        for song,entry in diagnostic.local_charts().items():
            for scenario in ('late70','reverse','wrong_lane','low_quality','no_evidence'):
                with self.subTest(song=song,scenario=scenario):
                    result=diagnostic.replay(entry['raw'],drift_sync.AdaptivePhaseEvidence,scenario)
                    self.assertLessEqual(result['max_step'],.0080001)
                    if scenario=='late70':
                        self.assertGreater(result['final'],.045)
                    elif scenario=='reverse':
                        self.assertLess(abs(result['final']),.025)
                    else:
                        self.assertEqual(result['max_abs'],0.)


class CrossingMotionTests(unittest.TestCase):
    def test_different_note_speeds_predict_same_target(self):
        for speed in (.6,2.,5.):
            tracker=_BarTracker(.821);outputs=[]
            hit=101.
            for i in range(20):
                stamp=hit-.20+i*.01
                y=.821+speed*(stamp-hit)
                if y>0:outputs.extend(tracker.feed([(2,y)],stamp))
            self.assertTrue(outputs,'No supported crossing at speed %s'%speed)
            self.assertTrue(all(abs(stamp-hit)<.008 for lane,stamp in outputs))

    def test_static_reverse_or_interrupted_motion_emits_nothing(self):
        for mode in ('static','reverse','interrupted'):
            tracker=_BarTracker(.821);outputs=[]
            for i in range(8):
                stamp=100+i*(.25 if mode=='interrupted' else .02)
                y=.75 if mode=='static' else .77-i*.01 if mode=='reverse' else .4+i*.04
                outputs.extend(tracker.feed([(2,y)],stamp))
            self.assertEqual(outputs,[],mode)

    def test_opt_in_geometry_keeps_legacy_predictions_identical(self):
        legacy=_BarTracker(.821);detailed=_BarTracker(.821)
        seen=[]
        for i in range(15):
            stamp=100+i*.01;y=.52+i*.025
            old=legacy.feed([(2,y)],stamp)
            new=detailed.feed([(2,y)],stamp,with_quality=True)
            self.assertEqual(old,[(lane,crossing) for lane,crossing,geometry in new])
            for lane,crossing,geometry in new:
                self.assertGreaterEqual(geometry['quality'],.95)
                self.assertLessEqual(geometry['quality'],1.)
                self.assertLess(geometry['fit_error_h'],.008)
                self.assertGreaterEqual(geometry['samples'],3)
                self.assertAlmostEqual(geometry['speed_hps'],2.5)
                self.assertGreaterEqual(geometry['fit_rms_h'],0.)
                seen.append(geometry)
        self.assertTrue(seen)


class CompleteReplayTests(unittest.TestCase):
    def collector(self,limit=20000,kind='adaptive'):
        raw=diagnostic.synthetic_chart()
        clock=ClockFit(100.,1.0001)
        tracker=LivePhaseTracker(object(),Options(),raw,clock,enabled=False,replay_limit=limit)
        if kind=='adaptive':tracker.model=drift_sync.AdaptivePhaseEvidence(raw,clock)
        elif kind=='early':
            from early_sync import EarlyPhaseEvidence,APReference
            reference=APReference(.008,.002,-.004,.020,12,(),source='offline unit fixture',proof='synthetic only')
            tracker.model=EarlyPhaseEvidence(raw,clock,reference)
        for index,event in enumerate(raw):
            if index==100:tracker._suspend(clock.wall(event.t),'offline video interruption fixture')
            crossing=clock.wall(event.t)+.008+(.07 if event.t>=10 else 0.)
            tracker._observe(event.lane,crossing,{'quality':.96,'fit_error_h':.003,'fit_rms_h':.002,'speed_hps':2.,'samples':5,'span_seconds':.06})
        return tracker

    def test_adaptive_replays_full_precision_and_suspension_exactly(self):
        tracker=self.collector()
        record=json.loads(json.dumps(tracker.replay_data(),allow_nan=False))
        self.assertFalse(record['truncated'])
        self.assertEqual(record['clock'],dict(zero=100.,scale=1.0001))
        self.assertTrue(any(e['kind']=='suspend' for e in record['events']))
        self.assertTrue(any(e.get('quality')==.96 for e in record['events']))
        result=diagnostic.replay_record(record)
        self.assertTrue(result['identical'])
        self.assertEqual(result['mismatches'],[])
        self.assertEqual(result['final_correction'],tracker.correction_seconds())

    def test_original_and_reference_based_models_replay(self):
        for kind in ('original','early'):
            with self.subTest(kind=kind):
                record=json.loads(json.dumps(self.collector(kind=kind).replay_data(),allow_nan=False))
                self.assertTrue(diagnostic.replay_record(record)['identical'])

    def test_truncation_is_bounded_and_never_claimed_complete(self):
        record=self.collector(limit=3).replay_data()
        self.assertEqual(len(record['events']),3)
        self.assertTrue(record['truncated'])
        self.assertGreater(record['dropped_events'],100)
        with self.assertRaises(ValueError):diagnostic.replay_record(record)
        self.assertFalse(diagnostic.replay_record(record,allow_truncated=True)['identical'])

    def test_snapshot_is_deep_copy_and_mismatch_detected(self):
        tracker=self.collector();record=tracker.replay_data()
        record['events'][0]['correction_after']=.1
        result=diagnostic.replay_record(record)
        self.assertFalse(result['identical'])
        self.assertEqual(len(result['mismatches']),1)
        self.assertEqual(tracker.replay_data()['events'][0]['correction_after'],0.)

    def test_source_chart_and_arbitrary_import_tamper_rejected(self):
        record=self.collector().replay_data()
        for part in ('source','chart','import'):
            data=copy.deepcopy(record)
            if part=='source':data['controller']['source_sha256']='0'*64
            elif part=='chart':data['chart_downs'][0]['t']+=1
            else:data['controller']['module']='os'
            with self.subTest(part=part),self.assertRaises(ValueError):diagnostic.replay_record(data)


if __name__=='__main__':unittest.main()
