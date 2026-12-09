"""Upstream continuation must load on the release Python and confirm the return destination."""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from convoy_return import ConvoyReturn
from vendor.maabangdream.cooperative_flow import TEMPLATE_POSITIONS


class UpstreamContinuationTests(unittest.TestCase):
    def setUp(self):
        # These fixtures cover the standalone fallback without the personal runtime.
        fallback = patch('original_settlement.bundled_runtime', return_value=None)
        fallback.start()
        self.addCleanup(fallback.stop)
        self.runner = Mock()
        self.runner.vision._prepare.side_effect = np.asarray
        self.runner.vision._to_screen.side_effect = lambda x, y: (x, y)
        self.runner.vision.button.return_value = None
        self.flow = ConvoyReturn(self.runner, Mock())

    def screen(self, name):
        screen = Image.new("RGB", (1280, 720))
        screen.paste(Image.fromarray(self.flow.templates[name]), TEMPLATE_POSITIONS[name])
        return screen

    def test_confirm_repeat_then_observe_lobby(self):
        modal = self.screen("repeat_room_title")
        self.runner.frame.side_effect = [modal, modal, self.screen("room_wait")]
        with patch("vendor.maabangdream.cooperative_flow.time.sleep"):
            self.flow.stay_in_room()
        self.runner.device.tap.assert_called_once_with(768 / 1280, 447 / 720, hold_seconds=.045)
        self.assertEqual(self.runner.frame.call_count, 3)

    def test_reward_overlay_precedes_room_destination_and_is_rechecked(self):
        modal = self.screen('repeat_room_title')
        self.runner.frame.return_value = modal
        popup = ('获得报酬·确定', (640, 620))
        with patch('settlement_popups.settlement_popup_scan', return_value=popup):
            image, pixels = self.flow.capture()
            self.assertEqual(self.flow.destination(image, pixels, ('repeat_room_title',)), 'story')
        self.runner.device.tap.assert_called_once_with(.5, 620/720, hold_seconds=.045)

    def test_changed_reward_overlay_never_clicks_old_point(self):
        self.runner.frame.return_value = self.screen('repeat_room_title')
        with patch('settlement_popups.settlement_popup_scan', side_effect=[('报酬', (640,620)), None]):
            image, pixels = self.flow.capture()
            self.assertEqual(self.flow.destination(image,pixels,('repeat_room_title',)), 'story')
        self.runner.device.tap.assert_not_called()

    def test_reward_without_safe_action_waits_before_room_destination(self):
        image = self.screen('repeat_room_title')
        with patch('settlement_popups.settlement_popup_scan', return_value=('获得报酬',None)):
            self.assertEqual(self.flow.destination(image,np.asarray(image),('repeat_room_title',)), 'story')
        self.runner.device.tap.assert_not_called()

    def test_vanished_confirmation_cannot_send_yes(self):
        self.runner.frame.side_effect = [self.screen("repeat_room_title"), self.screen("live_entry")]
        with self.assertRaisesRegex(RuntimeError, "同房确认框已消失"):
            self.flow.stay_in_room()
        self.runner.device.tap.assert_not_called()

    def test_public_room_does_not_confirm_private_repeat(self):
        self.runner.frame.return_value = self.screen("room_search")
        with self.assertRaisesRegex(RuntimeError, "房间已经结束"):
            self.flow.stay_in_room()
        self.runner.device.tap.assert_not_called()

    def test_leave_declines_real_dialog_then_requires_observed_exit(self):
        from coop_results import CoopResultReader
        from vision import Vision
        self.runner.vision = Vision()
        self.flow = ConvoyReturn(self.runner, CoopResultReader(self.runner.vision, mode="车队"))
        root = Path(__file__).parent / "验证"
        with Image.open(root / "车队不指定歌曲实测/convoy-hard-resume-1794728278218/after-event.png") as im:
            modal = im.convert("RGB")
        self.runner.frame.side_effect = [modal, modal, Image.new("RGB", (1280,720)), self.screen("room_search")]
        self.flow.leave_room()
        self.runner.device.tap.assert_called_once()
        self.assertLess(self.runner.device.tap.call_args.args[0], .5)
        self.assertEqual(self.runner.frame.call_count, 4)
        self.assertIn("已确认退出车队，自动次数已完成", [call.args[0] for call in self.runner.log.call_args_list])

    def test_leave_changed_dialog_cannot_send_no(self):
        self.runner.frame.side_effect = [self.screen("repeat_room_title"), self.screen("live_entry")]
        with self.assertRaisesRegex(RuntimeError, "退队确认框已变化"):
            self.flow.leave_room()
        self.runner.device.tap.assert_not_called()

    def test_leave_advances_actual_settlement_before_declining(self):
        from coop_results import CoopResultReader
        from vision import Vision
        self.runner.vision = Vision()
        self.flow = ConvoyReturn(self.runner, CoopResultReader(self.runner.vision, mode="车队"))
        root = Path(__file__).parent / "验证"
        with Image.open(root / "私人房不指定歌曲实测/private-hard-20261115T072912/nav-0073.jpg") as im:
            current = [im.convert("RGB")]
        with Image.open(root / "车队不指定歌曲实测/convoy-hard-resume-1794728278218/after-event.png") as im:
            modal = im.convert("RGB")
        self.runner.frame.side_effect = lambda **kwargs: current[0]
        self.runner.device._adb.side_effect = lambda *args: current.__setitem__(0, modal)
        def tap(x, y, **kwargs):
            if x < .5:
                current[0] = self.screen("room_search")
        self.runner.device.tap.side_effect = tap
        self.flow.leave_room()
        self.runner.device._adb.assert_called_once_with("shell", "input", "keyevent", "4")
        self.assertEqual(sum(call.args[0] < .5 for call in self.runner.device.tap.call_args_list), 1)

    def test_leave_cannot_claim_success_without_exit(self):
        self.runner.frame.return_value = self.screen("repeat_room_title")
        self.flow.results.group_result.return_value = {"kind":"convoy_repeat"}
        self.flow.results._match.return_value = ("repeat-no", .4, .6, .99)
        with patch("convoy_return.time.monotonic", side_effect=[0, 0, 0, 61]):
            with self.assertRaisesRegex(RuntimeError, "未确认退出车队"):
                self.flow.leave_room()
        self.runner.device.tap.assert_called_once_with(.4,.6,hold_seconds=.045)
        self.assertFalse(any("已确认退出" in call.args[0] for call in self.runner.log.call_args_list))
