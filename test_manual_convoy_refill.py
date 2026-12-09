"""Convoy refill waits are passive and keep the existing task's round state."""
import threading
import unittest
from unittest.mock import patch

from engine import Cancelled, Options, Runner
from test_navigation import EndScenario, frame, make_runner, prepare


class ManualConvoyRefillTests(unittest.TestCase):
    def test_refill_and_manual_confirmations_send_no_input_then_resume_once(self):
        images = [frame('回复Live Boost', '使用道具', '确定'),
                  frame('回复Live Boost', '继续演出'),
                  frame('继续演出', '确定'), frame('确定'), frame()]
        images += prepare(3, '准备完毕', '匹配歌曲')
        images += [frame('演出结算'), frame('演出结算')]
        runner = make_runner(Options(mode='车队'), images)
        with patch('convoy_return.ConvoyReturn.leave_room') as leave:
            runner.navigate()
        leave.assert_called_once_with()
        self.assertEqual(runner.played, [3])
        self.assertEqual(runner.done, 1)
        self.assertEqual(runner.presses, ['EXPERT', '准备完毕'])

    def test_refill_after_ready_rechecks_and_does_not_play_twice(self):
        images = prepare(3, '准备完毕', '匹配歌曲')[:-1]
        images += [frame('回复Live Boost'), frame('确定')]
        images += prepare(3, '准备完毕', '匹配歌曲') + [frame('演出结算')]
        runner = make_runner(Options(mode='车队'), images)
        with patch('convoy_return.ConvoyReturn.leave_room') as leave:
            runner.navigate()
        leave.assert_called_once_with()
        self.assertEqual(runner.played, [3])
        self.assertEqual(runner.done, 1)
        self.assertEqual(runner.presses.count('准备完毕'), 2)

    def test_unrecognized_closed_dialog_keeps_waiting_without_input(self):
        runner = make_runner(Options(mode='车队'),
                             [frame('体力回复'), frame('继续演出'), frame('确定')])
        with self.assertRaises(EndScenario):
            runner.navigate()
        self.assertEqual(runner.presses, [])
        self.assertEqual(runner.done, 0)

    def test_stop_or_takeover_interrupts_wait_immediately(self):
        runner = make_runner(Options(mode='车队'), [frame('回复LIVE BOOST')])
        runner.stop = threading.Event()
        def wait(seconds=0):
            if seconds:
                runner.stop.set()  # Same event used by Stop / manual takeover.
            Runner.wait(runner, 0)
        runner.wait = wait
        with self.assertRaises(Cancelled):
            runner.navigate()
        self.assertEqual(runner.presses, [])
        self.assertEqual(runner.played, [])

    def test_public_and_ambiguous_consumption_still_stop(self):
        cases = [('协力', frame('回复Live Boost')),
                 ('车队', frame('使用道具', '确定')),
                 ('车队', frame('回复Live Boost', '确认购买')),
                 ('车队', frame('购买星石'))]
        for mode, image in cases:
            with self.subTest(mode=mode, image=image):
                runner = make_runner(Options(mode=mode), [image])
                with self.assertRaisesRegex(RuntimeError, '资源消耗'):
                    runner.navigate()
                self.assertEqual(runner.presses, [])

    def test_entered_live_during_manual_wait_is_not_replayed(self):
        runner = make_runner(Options(mode='车队'),
                             [frame('回复Live Boost'), frame('暂停按钮')])
        with self.assertRaisesRegex(RuntimeError, '交回手动'):
            runner.navigate()
        self.assertEqual(runner.played, [])
        self.assertEqual(runner.done, 0)


if __name__ == '__main__':
    unittest.main()
