import itertools
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
from skill_records import describe, evaluate, identify, run_recorded_round


class SkillRecordTests(unittest.TestCase):
    def test_all_tied_for_first_are_best(self):
        orders = [list(o)+[3] for o in itertools.permutations(range(1,6))]
        scores = {'>'.join(map(str,o)):1000 if i<2 else 900 for i,o in enumerate(orders)}
        for idx in (0,1,2):
            record = {'slots':orders[idx]}
            evaluate(record,scores)
            self.assertEqual(record['status'], 'best' if idx<2 else 'other')
            self.assertEqual(record['rank'], 1 if idx<2 else 3)
            self.assertIn('并列最佳' if idx<2 else '非最佳',describe(record))
            self.assertEqual(len(record['best_orders']),2)

    def test_no_evidence_stays_unknown(self):
        img = np.zeros((26,199),dtype=np.uint8)
        ref = (None,None,None,None,np.arange(1,6),np.zeros((5,img.size),dtype=np.float32))
        self.assertIsNone(identify([img]*6,ref))
        record=dict(status='unknown', slots=[2,4,5,3,None,3],reason='技能窗口未读全')
        evaluate(record,{})
        self.assertIn('？',describe(record))
        self.assertNotIn('best_score',record)

    def test_missing_reference_does_not_retry_or_swallow_game_failure(self):
        runner=Mock();runner.o=SimpleNamespace(region='cn')
        from unittest.mock import patch
        with patch('skill_records.SkillRecorder',side_effect=FileNotFoundError('没有对照')):
            self.assertEqual(run_recorded_round(runner)['status'],'unknown')
            runner.run.assert_called_once()
            runner.run.side_effect=RuntimeError('演出中止')
            with self.assertRaisesRegex(RuntimeError,'演出中止'):
                run_recorded_round(runner)
            self.assertEqual(runner.run.call_count,2)
