"""Offline settlement navigation gates; no game is contacted."""
import unittest
from unittest.mock import Mock, patch

from engine import Options
from test_navigation import frame, make_runner, prepare
from settlement_popups import drain_settlement_popups


class Screen(dict):
    size = (1280, 720)


class SettlementModeTests(unittest.TestCase):
    def test_shared_stack_helper_never_restarts_deadline_for_next_layer(self):
        first=('奖励A',(640,620));second=('奖励B',(640,620))
        captures=iter([first,second,second]);clock=[0.];clicks=[]
        def wait(seconds):clock[0]+=seconds
        with patch('settlement_popups.settlement_popup_scan',side_effect=lambda image:image):
            with self.assertRaisesRegex(RuntimeError,'弹窗未消失'):
                drain_settlement_popups(first,capture=lambda:next(captures),wait=wait,
                    check=lambda:None,normalize=lambda image:image,click=clicks.append,
                    log=lambda text:None,timeout=.5,clock=lambda:clock[0])
        self.assertEqual(clicks,[(640,620)])

    def test_unlit_popup_has_a_total_deadline(self):
        locked=Screen(frame('演出结算'),popup=('获得报酬',None))
        runner=make_runner(Options(mode='清 CP',song=2,count=1),prepare(2)+[locked,locked])
        runner.device.tap=Mock();clock=[0];seen=[0]
        def scan(image):
            seen[0]+=1
            if seen[0]>1:clock[0]=61
            return image['popup']
        with patch('settlement_popups.settlement_popup_scan',side_effect=scan),patch('engine.time.monotonic',side_effect=lambda:clock[0]):
            with self.assertRaisesRegex(TimeoutError,'一分钟'):
                runner.navigate()
        runner.device.tap.assert_not_called()
        self.assertEqual(runner.done,0)

    def test_layers_are_closed_before_result_count_and_never_start_again(self):
        first = Screen(frame('演出结算', '下一步'), popup=('获得报酬', (640,620)))
        second = Screen(frame('演出结算', '下一步'), popup=('任务报酬', (640,620)))
        images = prepare(2) + [first, first, second, second, frame('演出结算')]
        runner = make_runner(Options(mode='清 CP', song=2, count=1), images)
        capture = runner.frame
        runner.frame = lambda **kwargs: capture()
        runner.device.tap = Mock()
        with patch('settlement_popups.settlement_popup_scan', side_effect=lambda image:image.get('popup')):
            runner.navigate()
        self.assertEqual(runner.done,1)
        self.assertEqual(runner.played,[2])
        self.assertEqual(runner.device.tap.call_count,2)
        self.assertEqual(runner.presses.count('下一步'),0)

    def test_popup_disappearing_before_recheck_does_not_click_behind_it(self):
        popup=Screen(frame('演出结算'),popup=('获得报酬',(640,620)))
        images=prepare(2)+[popup,Screen(frame('演出结算')),frame('演出结算')]
        runner=make_runner(Options(mode='清 CP',song=2,count=1),images)
        capture=runner.frame;runner.frame=lambda **kwargs:capture()
        runner.device.tap=Mock()
        with patch('settlement_popups.settlement_popup_scan',side_effect=lambda image:image.get('popup')):
            runner.navigate()
        runner.device.tap.assert_not_called()
        self.assertEqual(runner.done,1)

    def test_unlit_popup_waits_without_counting_or_clicking(self):
        locked=Screen(frame('演出结算'),popup=('获得报酬',None))
        images=prepare(2)+[locked,frame('演出结算')]
        runner=make_runner(Options(mode='清 CP',song=2,count=1),images)
        runner.device.tap=Mock()
        with patch('settlement_popups.settlement_popup_scan',side_effect=lambda image:image.get('popup')):
            runner.navigate()
        runner.device.tap.assert_not_called()
        self.assertEqual(runner.done,1)
