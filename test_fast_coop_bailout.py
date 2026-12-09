"""Regression tests for zero-restart CN coop bailout (desktop pause -> offline abort -> online retry)."""
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import coop_bailout
from coop_bailout import (
    CoopTeammateBailout,
    classify_bailout_modal,
    coop_startup_action,
    fast_coop_bailout,
)
from engine import Cancelled, Options
from test_navigation import frame as nav_frame, make_runner
from vision import Vision


ROOT = Path(__file__).resolve().parent


def _cn_font(size=24):
    for candidate in (
        r'C:\Windows\Fonts\msyh.ttc',
        r'C:\Windows\Fonts\msyhbd.ttc',
        r'C:\Windows\Fonts\simhei.ttf',
    ):
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _synthetic_modal(title, lines, left_btn, right_btn, *, modal_y0=204, modal_y1=515, btn_y=449):
    arr = np.full((720, 1280, 3), 24, dtype=np.uint8)
    arr[modal_y0:modal_y1, 332:948] = (252, 252, 252)
    arr[modal_y0 + 62:modal_y0 + 65, 384:916] = (238, 60, 115)
    # Left white pill + right pink pill
    arr[btn_y - 34:btn_y + 34, 389:627] = (242, 242, 244)
    arr[btn_y - 34:btn_y + 34, 651:889] = (245, 58, 112)
    img = Image.fromarray(arr)
    draw = ImageDraw.Draw(img)
    f_title = _cn_font(26)
    f_body = _cn_font(22)
    f_btn = _cn_font(28)
    draw.text((400, modal_y0 + 26), title, font=f_title, fill=(80, 80, 80))
    for i, line in enumerate(lines):
        draw.text((430, modal_y0 + 106 + i * 32), line, font=f_body, fill=(65, 65, 65))
    draw.text((482, btn_y - 16), left_btn, font=f_btn, fill=(75, 75, 75))
    draw.text((742, btn_y - 16), right_btn, font=f_btn, fill=(255, 255, 255))
    return img


def _synthetic_home_screen():
    vendor = ROOT / 'vendor/maabangdream/images'
    arr = np.full((720, 1280, 3), 180, dtype=np.uint8)
    live = np.asarray(Image.open(vendor / 'home_live.png').convert('RGB'))
    marker = np.asarray(Image.open(vendor / 'home_marker.png').convert('RGB'))
    lh, lw = live.shape[:2]
    mh, mw = marker.shape[:2]
    arr[600:600 + lh, 1100:1100 + lw] = live
    arr[615:615 + mh, 785:785 + mw] = marker
    return Image.fromarray(arr)


class FastCoopBailoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.disconnect_img = _synthetic_modal(
            '连接错误',
            ['通信已中断。是否继续演出？', '※本次演出将变为单人演出※'],
            '中断', '继续',
        )
        cls.abort_confirm_img = _synthetic_modal(
            '中断',
            ['确认中断当前演出返回主页吗？', '※中断当前演出的话，将不会获得演出报酬。'],
            '取消', '中断',
        )
        cls.conn_failed_img = _synthetic_modal(
            '错误',
            ['连接失败。'],
            '取消', '重试',
            modal_y0=132, modal_y1=586, btn_y=526,
        )
        cls.pause_menu_img = _synthetic_modal(
            '演出暂停了',
            ['已暂停当前演出'],
            '返回', '继续',
        )
        cls.home_img = _synthetic_home_screen()

    def test_classify_bailout_modal_and_home_startup_action(self):
        kind1, pt1 = classify_bailout_modal(self.vision, self.disconnect_img)
        self.assertEqual(kind1, 'disconnect_prompt')
        self.assertIsNotNone(pt1)
        self.assertLess(pt1[0], 640)

        kind2, pt2 = classify_bailout_modal(self.vision, self.abort_confirm_img)
        self.assertEqual(kind2, 'abort_confirm')
        self.assertIsNotNone(pt2)
        self.assertGreater(pt2[0], 620)

        kind3, pt3 = classify_bailout_modal(self.vision, self.conn_failed_img)
        self.assertEqual(kind3, 'conn_failed')
        self.assertIsNotNone(pt3)
        self.assertGreater(pt3[0], 620)

        kind4, pt4 = classify_bailout_modal(self.vision, self.pause_menu_img)
        self.assertEqual(kind4, 'pause_menu')
        self.assertIsNotNone(pt4)

        self.assertEqual(classify_bailout_modal(self.vision, self.home_img), (None, None))
        hit = coop_startup_action(self.vision, self.home_img)
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0], '恢复大厅演出')

    def test_fast_coop_bailout_end_to_end_sequence_without_restart(self):
        from device import DeviceError

        adb_cmds = []
        taps = []
        mumu_restored = []
        reconnected = []
        wifi_down = [False]
        frames = iter([
            self.disconnect_img,
            self.abort_confirm_img,
            self.conn_failed_img,
            self.home_img,
        ])

        class FakeDevice:
            adb = 'adb.exe'
            serial = '127.0.0.1:16384'
            data_root = Path('dummy')
            _size = (1280, 720)
            touch_backend = 'scrcpy'

            def _adb(self, *args, timeout=8):
                adb_cmds.append(args)
                if wifi_down[0]:
                    raise DeviceError('device offline (MuMu wlan0 disabled)')
                if 'svc wifi disable' in str(args):
                    # Simulate MuMu 12: disabling wlan0 immediately drops host ADB TCP!
                    wifi_down[0] = True
                return b''

            def tap(self, sx, sy, hold_seconds=0):
                if wifi_down[0]:
                    raise DeviceError('scrcpy disconnected while wlan0 disabled')
                taps.append((round(sx * 1280), round(sy * 720)))

        class FakeGame:
            package = 'com.bilibili.star.bili'

            def __init__(self):
                self.launched = 0
                self.restarted = 0

            def launch(self):
                self.launched += 1

            def restart(self):
                self.restarted += 1

            def current_foreground(self):
                if wifi_down[0]:
                    raise DeviceError('ADB disconnected while wlan0 disabled')
                return self.package

        home_img = self.home_img

        class FakeRunner:
            def __init__(self, vision):
                self.vision = vision
                self.device = FakeDevice()
                self.game = FakeGame()
                self.stop = threading.Event()
                self.logs = []

            def wait(self, s=0):
                if self.stop.is_set():
                    raise Cancelled()

            def log(self, m):
                self.logs.append(m)

            def frame_latest(self, *, timeout=0.15, allow_cached_after=None):
                return next(frames, home_img), 1.0, True

            def frame(self, fast=False):
                return next(frames, home_img)

        def fake_reconnect(dev, log=None, **kwargs):
            wifi_down[0] = False
            reconnected.append(True)

        runner = FakeRunner(self.vision)
        with patch.object(coop_bailout, '_wait_wifi_validated', return_value=True), \
             patch.object(coop_bailout, '_find_mumu_manager_and_vmindex', return_value=('MuMuManager.exe', '0')), \
             patch.object(coop_bailout, '_mumu_restore_wifi', side_effect=lambda m, i: mumu_restored.append((m, i)) or True), \
             patch.object(coop_bailout, '_reconnect_device_after_wifi', side_effect=fake_reconnect), \
             patch.object(coop_bailout.time, 'monotonic', side_effect=[float(i) for i in range(1, 80)]):
            ok = fast_coop_bailout(runner)

        self.assertTrue(ok)
        self.assertEqual(runner.game.launched, 1)
        self.assertEqual(runner.game.restarted, 0)
        self.assertEqual(mumu_restored, [('MuMuManager.exe', '0')])
        self.assertEqual(reconnected, [True])
        atomic = [str(cmd) for cmd in adb_cmds if 'svc wifi disable' in str(cmd)]
        self.assertEqual(len(atomic), 1)
        script = atomic[0]
        self.assertIn('Active default network:', script)
        self.assertIn('network: none', script)
        self.assertIn('grep -c', script)
        self.assertIn('tr "A-Z" "a-z"', script)
        self.assertIn('while [ $i -lt 10 ]', script)
        self.assertIn('com.bilibili.star.bili', script)
        self.assertIn('input tap', script)
        self.assertIn('svc wifi enable', script)
        # P0-1 guard: token/PID cancellation + immediate pre-tap offline re-verification.
        self.assertIn('/data/local/tmp/bandori_bailout_', script)
        self.assertIn('net2=', script)
        # Host taps: 1) left [中断] on disconnect_prompt, 2) right [重试] on conn_failed
        self.assertEqual(len(taps), 2)
        self.assertLess(taps[0][0], 640)
        self.assertGreater(taps[1][0], 640)

    def test_cancelled_or_unconfirmed_offline_always_restores_wifi_and_never_restarts_on_stop(self):
        from device import DeviceError

        # Case 1: User presses Stop right after atomic script starts -> still restores WiFi & raises Cancelled.
        mumu_restored = []
        reconnected = []
        runner = Mock(vision=self.vision, stop=threading.Event())
        runner.device._size = (1280, 720)
        runner.device.serial = '127.0.0.1:16384'
        runner.game.package = 'com.bilibili.star.bili'
        runner.game.current_foreground.return_value = 'com.bilibili.star.bili'
        runner.frame_latest.return_value = (self.abort_confirm_img, 1.0, True)
        runner.frame.return_value = self.abort_confirm_img

        def wait(seconds=0):
            if runner.stop.is_set():
                raise Cancelled()

        def adb(*args, **kwargs):
            if 'svc wifi disable' in str(args):
                runner.stop.set()
            return b''

        runner.wait.side_effect = wait
        runner.device._adb.side_effect = adb
        with patch.object(coop_bailout, '_find_mumu_manager_and_vmindex', return_value=('MuMuManager.exe', '0')), \
             patch.object(coop_bailout, '_mumu_restore_wifi', side_effect=lambda m, i: mumu_restored.append(True) or True), \
             patch.object(coop_bailout, '_reconnect_device_after_wifi', side_effect=lambda d, log=None, **kw: reconnected.append(True) or (_ for _ in ()).throw(DeviceError())):
            with self.assertRaises(Cancelled):
                fast_coop_bailout(runner)
        self.assertEqual(mumu_restored, [True])
        self.assertEqual(reconnected, [True])

        # Case 1b: _reconnect_device_after_wifi aborts immediately when stop_event is already set.
        stop_ev = threading.Event()
        stop_ev.set()
        dev_stop = Mock(adb='adb.exe', serial='127.0.0.1:16384', data_root=Path('dummy'), touch_backend='scrcpy', _minitouch=None, _mumu_sdk=None)
        self.assertFalse(coop_bailout._reconnect_device_after_wifi(dev_stop, stop_event=stop_ev))
        dev_stop.close.assert_called_once()
        dev_stop.open.assert_not_called()

        # Case 2: If in-Android offline guard did not tap and abort_confirm remains after reconnect -> cleanly returns False.
        runner2 = Mock(vision=self.vision, stop=threading.Event())
        runner2.device._size = (1280, 720)
        runner2.device.serial = '127.0.0.1:16384'
        runner2.game.package = 'com.bilibili.star.bili'
        runner2.game.current_foreground.return_value = 'com.bilibili.star.bili'
        runner2.frame_latest.return_value = (self.abort_confirm_img, 1.0, True)
        runner2.frame.return_value = self.abort_confirm_img
        runner2.wait.return_value = None
        runner2.device._adb.return_value = b''
        with patch.object(coop_bailout, '_find_mumu_manager_and_vmindex', return_value=(None, None)), \
             patch.object(coop_bailout, '_reconnect_device_after_wifi'), \
             patch.object(coop_bailout, '_wait_wifi_validated', return_value=True), \
             patch.object(coop_bailout.time, 'monotonic', side_effect=[float(i) for i in range(1, 80)]):
            self.assertFalse(fast_coop_bailout(runner2))

    def test_offline_signal_must_be_unambiguous(self):
        for raw, expected in ((b'', False), (b'Active default network: 100', False),
                              (b'Active default network: none\nActive default network: 7', False),
                              (b'Active default network: NULL\r\n', True)):
            device = Mock()
            device._adb.return_value = raw
            self.assertEqual(coop_bailout._explicitly_offline(device), expected)

    def test_stop_before_return_sends_no_input(self):
        runner = Mock(vision=self.vision, stop=threading.Event())
        runner.wait.side_effect = Cancelled()
        with self.assertRaises(Cancelled):
            fast_coop_bailout(runner)
        runner.device._adb.assert_not_called()
        runner.device.tap.assert_not_called()

    def test_engine_uses_fast_bailout_skipping_restart_and_falls_back_on_failure(self):
        opts = Options(mode='协力', region='cn', count=1, coop_bailout=True)
        frames = (
            [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停')]
            + [nav_frame('恢复大厅演出'), nav_frame('协力演出')]
            + [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停'), nav_frame('演出结算', '下一步')]
        )
        r = make_runner(opts, frames)
        r.game.restart = Mock()
        r.game.set_auto_restart = Mock()
        r.play = Mock(side_effect=[CoopTeammateBailout('仅 4/5 人'), None])

        with patch.object(coop_bailout, 'fast_coop_bailout', return_value=True) as mock_fast:
            r.navigate()
        mock_fast.assert_called_once()
        r.game.restart.assert_not_called()
        self.assertEqual(r.done, 1)
        self.assertIn('恢复大厅演出', r.presses)

    def test_classify_bailout_modal_safety_and_coop_startup_allow_retry_flag(self):
        def single_centered_modal(title, lines, btn, *, btn_x0=520, btn_x1=760):
            arr = np.full((720, 1280, 3), 24, dtype=np.uint8)
            arr[204:515, 332:948] = (252, 252, 252)
            arr[266:269, 384:916] = (238, 60, 115)
            arr[415:483, btn_x0:btn_x1] = (242, 242, 244)
            im = Image.fromarray(arr)
            d = ImageDraw.Draw(im)
            d.text((400, 230), title, font=_cn_font(26), fill=(80, 80, 80))
            for idx, line in enumerate(lines):
                d.text((410, 305 + idx * 32), line, font=_cn_font(22), fill=(65, 65, 65))
            d.text(((btn_x0 + btn_x1) // 2 - 28, 433), btn, font=_cn_font(28), fill=(75, 75, 75))
            return im

        timeout_retry = _synthetic_modal('通信错误', ['连接超时，无法与服务器连接。'], '返回标题', '重试')
        kind_t, pt_t = classify_bailout_modal(self.vision, timeout_retry)
        self.assertEqual(kind_t, 'conn_failed')
        self.assertIsNotNone(pt_t)
        self.assertGreater(pt_t[0], 640)

        # Network modal mentioning '请恢复网络后重试' must NOT be false-blocked by stamina denylist!
        recover_net_retry = _synthetic_modal('通信错误', ['连接失败，请恢复网络后重试。'], '取消', '重试')
        kind_rn, pt_rn = classify_bailout_modal(self.vision, recover_net_retry)
        self.assertEqual(kind_rn, 'conn_failed')
        self.assertIsNotNone(pt_rn)
        self.assertGreater(pt_rn[0], 640)

        return_notice = single_centered_modal('连接错误', ['由于网络异常，将返回主页。'], '确定')
        kind_r, pt_r = classify_bailout_modal(self.vision, return_notice)
        self.assertEqual(kind_r, 'return_notice')
        self.assertIsNotNone(pt_r)
        self.assertTrue(540 <= pt_r[0] <= 740)

        # Denied modals: spend/boost/shop, matchmaking, yes/no question, non-abort return-home, off-center single button.
        for denied in (
            _synthetic_modal('恢复LIVE BOOST', ['是否消耗100星石回复体力？'], '取消', '重试'),
            _synthetic_modal('付费道具', ['网络异常时请确认礼包兑换。'], '取消', '重试'),
            single_centered_modal('匹配中', ['正在寻找房间...'], '确定'),
            single_centered_modal('提示', ['网络异常，是否返回主页？'], '确定'),
            _synthetic_modal('提示', ['确认返回主页吗？'], '取消', '确定'),
            single_centered_modal('连接错误', ['将返回主页。'], '确定', btn_x0=389, btn_x1=627),
        ):
            self.assertEqual(classify_bailout_modal(self.vision, denied), (None, None))

        # Lobby-landing checks keep allow_retry=False so conn_failed/return_notice are NEVER mistaken for Home!
        self.assertIsNone(coop_startup_action(self.vision, timeout_retry, allow_retry=False))
        self.assertIsNone(coop_startup_action(self.vision, return_notice, allow_retry=False))
        retry_hit = coop_startup_action(self.vision, timeout_retry, allow_retry=True)
        self.assertIsNotNone(retry_hit)
        self.assertEqual(retry_hit[0], '恢复网络重试')
        notice_hit = coop_startup_action(self.vision, return_notice, allow_retry=True)
        self.assertIsNotNone(notice_hit)
        self.assertEqual(notice_hit[0], '恢复返回确认')

        # P0-2: _parse_connectivity_status must NEVER treat NOT_VALIDATED or NetworkRequest lines as validated!
        self.assertEqual(
            coop_bailout._parse_connectivity_status(
                'Active default network: 100\n'
                'NetworkRequest [ REQUEST id=1, [ Capabilities: INTERNET&VALIDATED ] ]\n'
                'NetworkAgentInfo{ ni{type: WIFI, state: CONNECTING} NOT_VALIDATED }\n'
            ),
            (True, False, False),
        )
        self.assertEqual(
            coop_bailout._parse_connectivity_status(
                'Active default network: none\n'
                'NetworkAgentInfo{ ni{type: WIFI, state: CONNECTED/CONNECTED} VALIDATED }\n'
            ),
            (False, False, False),
        )
        self.assertEqual(
            coop_bailout._parse_connectivity_status(
                'Active default network: 100\n'
                'NetworkAgentInfo{ ni{type: WIFI[], state: CONNECTED/CONNECTED} Capabilities: INTERNET&VALIDATED }\n'
            ),
            (True, True, True),
        )

        # _wait_wifi_validated must succeed with timeout=3.0 when CN network only reports WIFI CONNECTED.
        wifi_dev = Mock()
        wifi_dev._adb.return_value = b'Active default network: 100\nWIFI CONNECTED\n'
        ticks = [0.0, 0.1, 0.2, 0.8, 1.5, 1.6, 2.0]
        with patch.object(coop_bailout.time, 'monotonic', side_effect=ticks), \
             patch.object(coop_bailout.time, 'sleep', return_value=None):
            self.assertTrue(coop_bailout._wait_wifi_validated(wifi_dev, timeout=3.0))

    def test_fast_coop_bailout_survives_six_consecutive_network_retries_and_return_notice(self):
        arr = np.full((720, 1280, 3), 24, dtype=np.uint8)
        arr[204:515, 332:948] = (252, 252, 252)
        arr[266:269, 384:916] = (238, 60, 115)
        arr[415:483, 520:760] = (242, 242, 244)
        return_notice_img = Image.fromarray(arr)
        d = ImageDraw.Draw(return_notice_img)
        d.text((400, 230), '连接错误', font=_cn_font(26), fill=(80, 80, 80))
        d.text((410, 315), '由于网络异常，将返回主页。', font=_cn_font(22), fill=(65, 65, 65))
        d.text((612, 433), '确定', font=_cn_font(28), fill=(75, 75, 75))

        timeout_retry_img = _synthetic_modal('通信错误', ['连接超时，请重试。'], '返回标题', '重试')
        net_err_retry_img = _synthetic_modal('网络异常', ['无法与服务器连接。'], '取消', '重试')

        # Already on conn_failed in Step 2 -> Step 4 gets 6 retry modals + 1 return_notice -> Home!
        step4_frames = [
            self.conn_failed_img,      # Step 2 detects already_conn_failed
            self.conn_failed_img,      # retry 1
            timeout_retry_img,         # retry 2
            net_err_retry_img,         # retry 3 (offline check triggers WiFi re-enable)
            self.conn_failed_img,      # retry 4
            timeout_retry_img,         # retry 5 (proves old cap of 4 is lifted!)
            net_err_retry_img,         # retry 6
            return_notice_img,         # post-retry single-button return notice
            self.home_img,             # landed in Home!
        ]
        frame_iter = iter(step4_frames)
        taps = []
        adb_cmds = []
        offline_seq = iter([False, False, True, False, False, False, False])
        wifi_wait_calls = []

        class FakeDevice:
            adb = 'adb.exe'
            serial = '127.0.0.1:16384'
            data_root = Path('dummy')
            _size = (1280, 720)
            touch_backend = 'scrcpy'

            def _adb(self, *args, timeout=8):
                adb_cmds.append(args)
                return b''

            def tap(self, sx, sy, hold_seconds=0):
                taps.append((round(sx * 1280), round(sy * 720)))

        class FakeGame:
            package = 'com.bilibili.star.bili'
            launched = 0
            restarted = 0

            def launch(self):
                self.launched += 1

            def restart(self):
                self.restarted += 1

            def current_foreground(self):
                return self.package

        home_img = self.home_img

        class FakeRunner:
            def __init__(self, vision):
                self.vision = vision
                self.device = FakeDevice()
                self.game = FakeGame()
                self.stop = threading.Event()
                self.logs = []

            def wait(self, s=0):
                if self.stop.is_set():
                    raise Cancelled()

            def log(self, m):
                self.logs.append(m)

            def frame_latest(self, *, timeout=0.15, allow_cached_after=None):
                return next(frame_iter, home_img), 1.0, True

            def frame(self, fast=False):
                return next(frame_iter, home_img)

        def fake_wait_wifi(dev, *, timeout=10.0, stop_event=None):
            wifi_wait_calls.append(timeout)
            # First initial wait returns False (simulating CN captive-portal timeout) -> must STILL retry!
            return len(wifi_wait_calls) > 1

        clock = {'t': 0.0}

        def fake_monotonic():
            clock['t'] += 1.0
            return clock['t']

        runner = FakeRunner(self.vision)
        with patch.object(coop_bailout, '_wait_wifi_validated', side_effect=fake_wait_wifi), \
             patch.object(coop_bailout, '_explicitly_offline', side_effect=lambda d: next(offline_seq, False)), \
             patch.object(coop_bailout.time, 'monotonic', side_effect=fake_monotonic):
            ok = fast_coop_bailout(runner)

        self.assertTrue(ok)
        self.assertEqual(runner.game.restarted, 0)
        # 6 [重试] taps (right side > 640) + 1 centered [确定] tap (540..740)
        self.assertEqual(len(taps), 7)
        for pt in taps[:6]:
            self.assertGreater(pt[0], 640)
        self.assertTrue(540 <= taps[6][0] <= 740)
        self.assertEqual(wifi_wait_calls, [10.0, 3.0, 5.0])
        # Initial timeout re-nudge + retry-3 offline re-nudge = 2 wifi enable commands
        wifi_enables = [c for c in adb_cmds if 'svc wifi enable' in str(c)]
        self.assertEqual(len(wifi_enables), 2)
        self.assertTrue(any('第 6 次' in m for m in runner.logs))
        self.assertTrue(any('返回确认弹窗' in m for m in runner.logs))


class CoopSkillBailoutTests(unittest.TestCase):
    STARTS = (10.0, 22.0, 34.0, 46.0, 58.0, 70.0)

    def _make_monitor(self, starts=STARTS, last_note_t=90.0):
        from coop_bailout import CoopSkillBailoutMonitor
        from coop_skill_count import CoopSkillCounter

        logs = []
        schedule = SimpleNamespace(key=(306, 'expert'), starts=tuple(starts), source='本地谱面' if starts else '无技能时刻表')
        counter = CoopSkillCounter(schedule, (0.0, 0.0, 1.0, 1.0), logs.append)
        monitor = CoopSkillBailoutMonitor(counter, last_note_t=last_note_t, log=logs.append)
        return monitor, counter, logs

    def _feed_slot(self, counter, slot_idx, *, banner='发动', glow=False, present=True):
        start = self.STARTS[slot_idx]
        # Neutral frame before slot start
        counter.samples.append((start - 0.8, False, False))
        counter.samples.append((start - 0.3, False, False))
        for j in range(1, 29):
            t = round(start + j * 0.2, 3)
            b = banner if (present and 1 <= j <= 6) else False
            g = glow if (present and 1 <= j <= 10) else False
            counter.samples.append((t, b, g))

    def test_six_of_six_passes_immediately_at_encore_and_keeps_observing(self):
        monitor, counter, logs = self._make_monitor()
        for idx in range(5):
            self._feed_slot(counter, idx, banner='发动')
        img = Image.new('RGB', (16, 16), (30, 30, 30))
        counter.next_sample = 70.0

        with patch('coop_skill_count.skill_signals', return_value=('返场', True)):
            self.assertIsNone(monitor.observe(img, 70.20, 100.20))
            self.assertIsNone(monitor.decision)
            # Second encore frame >= 0.16s later confirms Slot 6 and passes immediately (well before 73.0s deadline).
            self.assertIsNone(monitor.observe(img, 70.40, 100.40))

        self.assertEqual(monitor.decision, 'pass')
        self.assertIsNone(monitor.reason)
        self.assertFalse(monitor.awaiting_decision)
        self.assertTrue(any('已累计 6/6 个技能' in m for m in logs))

        # Skill counter must keep observing subsequent frames even after bailout monitor passes.
        before = len(counter.samples)
        with patch('coop_skill_count.skill_signals', return_value=(False, True)):
            self.assertIsNone(monitor.observe(img, 71.0, 101.0))
        self.assertEqual(len(counter.samples), before + 1)

    def test_missing_earlier_skill_bails_out_immediately_at_encore(self):
        monitor, counter, logs = self._make_monitor()
        for idx in range(5):
            self._feed_slot(counter, idx, banner='发动', present=(idx != 2))  # Slot 3 missing
        img = Image.new('RGB', (16, 16), (90, 20, 20))
        counter.next_sample = 70.0

        with patch('coop_skill_count.skill_signals', return_value=('返场', True)):
            self.assertIsNone(monitor.observe(img, 70.20, 100.20))
            reason = monitor.observe(img, 70.40, 100.40)

        self.assertIsNotNone(reason)
        self.assertIn('5/6', reason)
        self.assertIn('第 3 技能', reason)
        self.assertEqual(monitor.decision, 'bailout')
        self.assertIsNotNone(monitor.evidence_image)

    def test_missing_encore_skill_bails_out_at_confirm_deadline(self):
        monitor, counter, _ = self._make_monitor(last_note_t=90.0)
        for idx in range(5):
            self._feed_slot(counter, idx, banner='发动')
        counter.samples.append((69.4, False, False))
        img = Image.new('RGB', (16, 16), (40, 40, 40))
        counter.next_sample = 70.0

        with patch('coop_skill_count.skill_signals', return_value=(False, False)):
            for step in range(1, 15):
                t = round(70.0 + step * 0.2, 3)
                self.assertIsNone(monitor.observe(img, t, 100.0 + t))
                self.assertIsNone(monitor.decision)
            reason = monitor.observe(img, 73.0, 173.0)

        self.assertIsNotNone(reason)
        self.assertIn('5/6', reason)
        self.assertIn('第 6 技能', reason)
        self.assertEqual(monitor.decision, 'bailout')
        self.assertIsNotNone(monitor.evidence_image)

    def test_short_tail_clamps_confirm_deadline_before_last_note(self):
        starts = (10.0, 22.0, 34.0, 46.0, 58.0, 85.0)
        m1, _, _ = self._make_monitor(starts=starts, last_note_t=87.5)
        self.assertAlmostEqual(m1.confirm_deadline, 86.7, places=3)

        m2, _, _ = self._make_monitor(starts=starts, last_note_t=86.5)
        self.assertAlmostEqual(m2.confirm_deadline, 86.1, places=3)

        # Ultra-short tail (last_note_t - 0.4 <= starts[5]) still clamps <= last_note_t.
        m3, _, _ = self._make_monitor(starts=starts, last_note_t=85.3)
        self.assertAlmostEqual(m3.confirm_deadline, 85.3, places=3)

        # 1.0s short Encore tail with 4 dense clean samples still confirms Slot 6 missing.
        m4, c4, _ = self._make_monitor(starts=starts, last_note_t=86.4)
        self.assertAlmostEqual(m4.confirm_deadline, 86.0, places=3)
        for idx in range(5):
            self._feed_slot(c4, idx, banner='发动')
        c4.samples.append((84.5, False, False))
        img = Image.new('RGB', (16, 16), (40, 40, 40))
        c4.next_sample = 85.0
        with patch('coop_skill_count.skill_signals', return_value=(False, False)):
            for t in (85.2, 85.4, 85.6, 85.8):
                self.assertIsNone(m4.observe(img, t, 100.0 + t))
            reason = m4.observe(img, 86.0, 186.0)
        self.assertIsNotNone(reason)
        self.assertIn('第 6 技能', reason)

    def test_gold_score_frame_glow_counts_toward_six_skills(self):
        monitor, counter, _ = self._make_monitor()
        for idx in range(4):
            self._feed_slot(counter, idx, banner='发动')
        # Slot 5 confirmed by gold score-frame glow alone (no banner)
        self._feed_slot(counter, 4, banner=False, glow=True, present=True)
        # Slot 6 confirmed by gold score-frame glow alone
        counter.samples.append((69.3, False, False))
        img = Image.new('RGB', (16, 16), (50, 50, 50))
        counter.next_sample = 70.0

        with patch('coop_skill_count.skill_signals', return_value=(False, True)):
            self.assertIsNone(monitor.observe(img, 70.20, 100.20))
            self.assertIsNone(monitor.observe(img, 70.40, 100.40))

        self.assertEqual(monitor.decision, 'pass')

    def test_zero_visible_feedback_passes_safely_with_warning(self):
        monitor, counter, logs = self._make_monitor()
        for idx in range(5):
            self._feed_slot(counter, idx, present=False)
        counter.samples.append((69.5, False, False))
        img = Image.new('RGB', (16, 16), (10, 10, 10))
        counter.next_sample = 70.0

        with patch('coop_skill_count.skill_signals', return_value=(False, False)):
            for step in range(1, 16):
                t = round(70.0 + step * 0.2, 3)
                self.assertIsNone(monitor.observe(img, t, 100.0 + t))

        self.assertEqual(monitor.decision, 'pass')
        self.assertTrue(any('请确认游戏内已开启技能弹窗显示' in m for m in logs))

    def test_no_schedule_fallback_encore_and_deadline(self):
        img = Image.new('RGB', (16, 16), (20, 20, 20))

        # 5 banners including encore without schedule -> safe PASS (cannot verify gold-glow slots without schedule),
        # and if the 6-skill schedule arrives asynchronously later, scheduled check re-evaluates!
        m_miss, c_miss, logs_miss = self._make_monitor(starts=(), last_note_t=90.0)
        for idx, base in enumerate((10.0, 22.0, 34.0, 46.0)):
            c_miss.samples.append((base - 0.5, False, False))
            c_miss.samples.extend([(base, '发动', False), (base + 0.2, '发动', False)])
            for k in range(1, 12):
                c_miss.samples.append((base + 0.4 + k * 0.2, False, False))
        # Slot 5 (58.0) has clean full coverage with zero feedback
        c_miss.samples.append((57.5, False, False))
        for j in range(1, 29):
            c_miss.samples.append((round(58.0 + j * 0.2, 3), False, False))
        c_miss.next_sample = 70.0
        with patch('coop_skill_count.skill_signals', return_value=('返场', False)):
            self.assertIsNone(m_miss.observe(img, 70.20, 170.20))
            self.assertIsNone(m_miss.observe(img, 70.40, 170.40))
        self.assertEqual(m_miss.decision, 'pass')
        self.assertTrue(any('避免误跳' in m for m in logs_miss))
        # Now Bestdori schedule finishes loading asynchronously -> re-evaluates & catches confirmed missing Slot 5!
        c_miss.schedule.starts = self.STARTS
        with patch('coop_skill_count.skill_signals', return_value=('返场', False)):
            reason = m_miss.observe(img, 70.60, 170.60)
        self.assertIsNotNone(reason)
        self.assertIn('第 5 技能', reason)

        # 6 banners including encore -> pass immediately when encore confirms
        m_ok, c_ok, _ = self._make_monitor(starts=(), last_note_t=90.0)
        for base in (10.0, 22.0, 34.0, 46.0, 58.0):
            c_ok.samples.extend([(base, '发动', False), (base + 0.2, '发动', False)])
            for k in range(1, 12):
                c_ok.samples.append((base + 0.4 + k * 0.2, False, False))
        c_ok.next_sample = 70.0
        with patch('coop_skill_count.skill_signals', return_value=('返场', False)):
            self.assertIsNone(m_ok.observe(img, 70.20, 170.20))
            self.assertIsNone(m_ok.observe(img, 70.40, 170.40))
        self.assertEqual(m_ok.decision, 'pass')

        # 0 banners at deadline -> safe pass with warning
        m_zero, c_zero, logs_zero = self._make_monitor(starts=(), last_note_t=90.0)
        c_zero.next_sample = 88.0
        with patch('coop_skill_count.skill_signals', return_value=(False, False)):
            self.assertIsNone(m_zero.observe(img, 89.0, 189.0))
        self.assertEqual(m_zero.decision, 'pass')
        self.assertTrue(any('请确认游戏内已开启技能弹窗显示' in m for m in logs_zero))

    def test_skill_count_completely_overrides_legacy_bar_and_sss_rules(self):
        from test_1_0_21_features import _synthetic_coop_bar_frame

        # 1) Legacy 2-player non-SSS score bar STILL PASSES when 6/6 skills fired.
        m_pass, c_pass, _ = self._make_monitor()
        for idx in range(5):
            self._feed_slot(c_pass, idx, banner='发动')
        c_pass.next_sample = 70.0
        bad_bar_img = _synthetic_coop_bar_frame(include_colors=('R', 'B'), fill_to=120, label='B')
        with patch('coop_skill_count.skill_signals', return_value=('返场', True)):
            self.assertIsNone(m_pass.observe(bad_bar_img, 70.20, 170.20))
            self.assertIsNone(m_pass.observe(bad_bar_img, 70.40, 170.40))
        self.assertEqual(m_pass.decision, 'pass')

        # 2) Legacy 5-player SSS score bar STILL BAILS OUT when only 5/6 skills fired.
        m_bail, c_bail, _ = self._make_monitor()
        for idx in range(5):
            self._feed_slot(c_bail, idx, banner='发动', present=(idx != 1))  # Slot 2 missing
        c_bail.next_sample = 70.0
        sss_bar_img = _synthetic_coop_bar_frame(include_colors=('R', 'B', 'O', 'G', 'P'), fill_to=400, label='SSS')
        with patch('coop_skill_count.skill_signals', return_value=('返场', True)):
            self.assertIsNone(m_bail.observe(sss_bar_img, 70.20, 170.20))
            reason = m_bail.observe(sss_bar_img, 70.40, 170.40)
        self.assertIsNotNone(reason)
        self.assertEqual(m_bail.decision, 'bailout')
        self.assertIn('第 2 技能', reason)

    def test_manual_bailout_interrupts_playback_even_with_auto_bailout_off_and_no_5x_cap(self):
        from engine import Runner
        from songbook import Touch
        # 1) Runner._play immediately raises CoopTeammateBailout('手动主动跳车') when consume_manual_bailout triggers,
        #    even when coop_bailout=False!
        opts = Options(mode='协力', region='cn', room='传说房间', diff='expert', coop_bailout=False)
        raw = [Touch(1.0, 0, 'down', 0), Touch(1.025, 0, 'up', 0), Touch(20.0, 0, 'down', 1), Touch(20.025, 0, 'up', 1)]
        dev = SimpleNamespace(
            phone=False, touch_backend='minitouch', _size=(1280, 720), frame_time=0.0,
            _frames=threading.Lock(), _latest=Image.new('RGB', (1280, 720)), _sequence=1,
            _latest_time=0.0, _latest_diagnostics={},
            public_opening_plane=lambda: np.zeros((4, 7), dtype=np.uint8),
            frame=lambda fresh=False: Image.new('RGB', (1280, 720)),
            frame_fast=lambda timeout=2: Image.new('RGB', (1280, 720)),
            touch=lambda *a: None, commit=lambda: None, release=lambda: None,
        )
        book = SimpleNamespace(events=lambda sid, diff: raw)
        vision = SimpleNamespace(_failed_panel=None)
        game = SimpleNamespace(package='com.bilibili.star.bili')
        runner = Runner(dev, book, vision, game, opts, threading.Event(), lambda m: None)
        calls = [False, True]
        runner.consume_manual_bailout = lambda: calls.pop(0) if calls else False
        with patch('public_opening.detect_lane', return_value=None), \
             patch.object(Runner, 'wait', return_value=None):
            with self.assertRaises(CoopTeammateBailout) as ctx:
                runner._play(306, raw)
        self.assertIn('手动主动跳车', str(ctx.exception))

        # 2) Six consecutive manual bailouts in navigate() do NOT hit the 5-auto-bailout limit and still finish!
        opts2 = Options(mode='协力', region='cn', count=1, coop_bailout=False)
        frames = []
        for _ in range(6):
            frames += [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停'),
                       nav_frame('恢复大厅演出'), nav_frame('协力演出')]
        frames += [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停'),
                   nav_frame('演出结算', '下一步')]
        r = make_runner(opts2, frames)
        r.game.restart = Mock()
        r.game.set_auto_restart = Mock()
        r.play = Mock(side_effect=[CoopTeammateBailout('手动主动跳车')] * 6 + [None])
        with patch.object(coop_bailout, 'fast_coop_bailout', return_value=True) as mock_fast:
            r.navigate()
        self.assertEqual(mock_fast.call_count, 6)
        r.game.restart.assert_not_called()
        self.assertEqual(r.done, 1)

    def test_coop_bailout_play_submits_real_touch_schedule_without_shadowing(self):
        from engine import Runner
        from songbook import Touch
        opts = Options(mode='协力', region='cn', room='传说房间', diff='expert', coop_bailout=True, precise_wait=False)
        raw = [
            Touch(1.0, 0, 'down', 0), Touch(1.025, 0, 'up', 0),
            Touch(20.0, 1, 'down', 1), Touch(20.025, 1, 'up', 1),
        ]
        sent = []
        dev = SimpleNamespace(
            phone=False, touch_backend='minitouch', _size=(1280, 720), frame_time=0.0,
            _frames=threading.Lock(), _latest=Image.new('RGB', (1280, 720)), _sequence=1,
            _latest_time=0.0, _latest_diagnostics={},
            public_opening_plane=lambda: np.zeros((4, 7), dtype=np.uint8),
            frame=lambda fresh=False: Image.new('RGB', (1280, 720)),
            frame_fast=lambda timeout=2: Image.new('RGB', (1280, 720)),
            touch=lambda action, finger, x, y: sent.append((action, finger)),
            commit=lambda: None, release=lambda: None,
        )
        book = SimpleNamespace(events=lambda sid, diff: raw)
        vision = SimpleNamespace(_failed_panel=None)
        game = SimpleNamespace(package='com.bilibili.star.bili')
        logs = []
        runner = Runner(dev, book, vision, game, opts, threading.Event(), logs.append)
        with patch('public_opening.detect_lane', return_value=(0, 200, 100)), \
             patch.object(Runner, 'wait', return_value=None), \
             patch('engine.time.perf_counter', side_effect=[0.0] * 10 + [25.0] * 100):
            runner._play(325, raw)
        self.assertEqual(len(sent), 4)
        self.assertTrue(any('协力跳车保体力已启用' in m for m in logs))

    def test_cross_signal_banner_plus_glow_counts_as_activated_preventing_false_bailout(self):
        # Exact reproduction of #306 Slot 1: 1 banner frame + 1 gold glow frame + neutral_before=True.
        monitor, counter, logs = self._make_monitor()
        start = self.STARTS[0]
        counter.samples.append((start - 0.5, False, False))
        counter.samples.append((start + 0.4, '发动', True))
        for j in range(3, 29):
            counter.samples.append((round(start + j * 0.2, 3), False, False))
        for idx in range(1, 5):
            self._feed_slot(counter, idx, banner='发动')
        img = Image.new('RGB', (16, 16), (30, 30, 30))
        counter.next_sample = 70.0
        with patch('coop_skill_count.skill_signals', return_value=('返场', True)):
            self.assertIsNone(monitor.observe(img, 70.20, 170.20))
            self.assertIsNone(monitor.observe(img, 70.40, 170.40))
        self.assertEqual(monitor.decision, 'pass')
        self.assertTrue(any('6/6' in m for m in logs))

    def test_uncertain_or_sparse_slot_never_false_bails_high_score_room(self):
        # Slot 1 has sparse video frames ('采样不足') and Slot 2 has 1 glow frame ('反馈不足以确认'),
        # neither is proven missing ('覆盖完整，未见发动反馈') -> MUST NOT false-bail!
        monitor, counter, logs = self._make_monitor()
        counter.samples.append((self.STARTS[0] - 0.5, False, False))
        counter.samples.append((self.STARTS[0] + 0.4, False, False))  # sparse -> 采样不足
        counter.samples.append((self.STARTS[1] - 0.5, False, False))
        counter.samples.append((self.STARTS[1] + 0.4, False, True))   # 1 glow -> 反馈不足以确认
        for idx in range(2, 5):
            self._feed_slot(counter, idx, banner='发动')
        img = Image.new('RGB', (16, 16), (30, 30, 30))
        counter.next_sample = 70.0
        with patch('coop_skill_count.skill_signals', return_value=('返场', True)):
            self.assertIsNone(monitor.observe(img, 70.20, 170.20))
            self.assertIsNone(monitor.observe(img, 70.40, 170.40))
        self.assertEqual(monitor.decision, 'pass')
        self.assertTrue(any('避免高分局误跳' in m for m in logs))

    def test_sparse_encore_window_never_false_bails(self):
        monitor, counter, logs = self._make_monitor(last_note_t=90.0)
        for idx in range(5):
            self._feed_slot(counter, idx, banner='发动')
        # Video froze during Slot 6 (only 2 samples across 3 seconds) -> NOT proven missing!
        counter.samples.append((69.4, False, False))
        img = Image.new('RGB', (16, 16), (30, 30, 30))
        counter.next_sample = 70.0
        with patch('coop_skill_count.skill_signals', return_value=(False, False)):
            self.assertIsNone(monitor.observe(img, 70.5, 170.5))
            self.assertIsNone(monitor.observe(img, 73.0, 173.0))
        self.assertEqual(monitor.decision, 'pass')
        self.assertTrue(any('避免误跳' in m for m in logs))

    def test_pulsing_gold_glow_detected_on_real_capture(self):
        from coop_skill_count import skill_signals
        sample = ROOT / 'verification/20261115-0956-CP现场/ruler-health-frame.png'
        if not sample.is_file():
            self.skipTest('sample capture absent')
        with Image.open(sample) as im:
            sig = skill_signals(im.convert('RGB'), (0.0, 0.0, 1.0, 1.0))
        self.assertEqual(sig, (False, True))


if __name__ == '__main__':
    unittest.main()
