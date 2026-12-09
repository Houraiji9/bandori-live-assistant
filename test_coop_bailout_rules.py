"""Tests for 3-rule CN coop bailout (少技能 / 未达到指定分数 / 少人) & UI checkboxes."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtWidgets import QApplication

from coop_bailout import (
    CoopSkillBailoutMonitor,
    analyze_coop_player_spans,
    read_coop_score,
)
from coop_line_recognition import RecognitionOnly
from engine import Options
from qt_session_pages import PerformPage
from ui.model import DeviceInfo, Store

ROOT = Path(__file__).resolve().parent


def _synthetic_hud_bar(widths, score_text='15234567'):
    """Render a clean 1280x720 top-left score HUD with exact player color widths (R,B,O,G,P)."""
    arr = np.full((720, 1280, 3), 24, dtype=np.uint8)
    # White outer score box + rims
    arr[25:63, 25:470] = (232, 232, 234)
    arr[62:105, 35:255] = (224, 224, 228)
    # Dark bar track inside arr[33:55, 62:468]
    arr[33:55, 62:468] = (55, 55, 60)
    palette = {
        'R': (235, 72, 110),
        'B': (70, 130, 235),
        'O': (238, 150, 52),
        'G': (72, 195, 110),
        'P': (175, 85, 225),
    }
    x = 62
    for key in ('R', 'B', 'O', 'G', 'P'):
        w = int(widths.get(key, 0))
        if w > 0:
            x_end = min(468, x + w)
            arr[33:55, x:x_end] = palette[key]
            x = x_end
    img = Image.fromarray(arr)
    draw = ImageDraw.Draw(img)
    font = None
    for p in (r'C:\Windows\Fonts\arialbd.ttf', r'C:\Windows\Fonts\msyhbd.ttc', r'C:\Windows\Fonts\arial.ttf'):
        if Path(p).is_file():
            font = ImageFont.truetype(p, 26)
            break
    if font is None:
        font = ImageFont.load_default()
    draw.text((52, 68), score_text, fill=(215, 50, 95), font=font)
    return img


class _FakeCounter:
    def __init__(self, starts, statuses=None):
        self.schedule = SimpleNamespace(starts=tuple(starts))
        self._statuses = list(statuses or ['看见技能发动横幅'] * 5 + ['看见技能返场横幅'])
        self.samples = []

    def observe(self, _pic, _t):
        pass

    def _slots(self, _starts, count):
        return [{'start': self.schedule.starts[i], 'status': self._statuses[i]} for i in range(count)]

    def _end(self, i, starts):
        return min(starts[i] + 5.8, starts[i + 1] - 0.30) if i < 5 else starts[i] + 5.8


class BailoutThreeRulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ocr = RecognitionOnly()
        cls.app = QApplication.instance() or QApplication([])

    def test_real_fixtures_score_ocr_and_healthy_5_player_spans(self):
        p170 = ROOT / 'tests/fixtures/coop-bailout-20261120/跳车保体力-170-004.png'
        p606 = ROOT / 'tests/fixtures/coop-bailout-20261120/跳车保体力-606-004.png'
        for path, expected_score in ((p170, 14204917), (p606, 12509472)):
            with Image.open(path) as im:
                rgb = im.convert('RGB')
            score = read_coop_score(rgb, ocr=self.ocr)
            self.assertIsNotNone(score)
            self.assertEqual(score[0], expected_score)
            spans = analyze_coop_player_spans(rgb)
            self.assertIsNotNone(spans)
            self.assertEqual(spans['missing'], ())
            self.assertGreater(min(spans['spans'].values()), 45.0)

    def test_short_rule_catches_sliver_player_even_when_all_6_skills_fired(self):
        # Reproduces the live #706 case: 6/6 skills fired, 5 colors present, but 5P purple is only 8px!
        starts = (25.2, 35.4, 45.5, 55.6, 86.2, 96.0)
        counter = _FakeCounter(starts)
        sliver_img = _synthetic_hud_bar({'R': 99, 'B': 97, 'O': 96, 'G': 93, 'P': 8}, '13660579')
        logs = []
        mon = CoopSkillBailoutMonitor(
            counter, last_note_t=108.0, log=logs.append,
            check_skill=True, check_short=True, check_score=False,
        )
        # Skill check passes at Encore (96.5s), but decision MUST remain pending until short check runs!
        self.assertIsNone(mon.observe(sliver_img, 96.4, 1.0))
        self.assertIsNone(mon.decision)
        hit = None
        for t in (96.7, 97.0, 97.3, 97.6):
            hit = mon.observe(sliver_img, t, t)
            if hit is not None:
                break
        self.assertIsNotNone(hit)
        self.assertEqual(mon.decision, 'bailout')
        self.assertIn('5P紫', hit)

    def test_short_rule_catches_missing_color_and_passes_healthy_room(self):
        starts = (15.0, 30.0, 45.0, 60.0, 75.0, 90.0)
        missing_img = _synthetic_hud_bar({'R': 95, 'B': 95, 'O': 95, 'G': 95, 'P': 0}, '13200000')
        mon = CoopSkillBailoutMonitor(
            _FakeCounter(starts), last_note_t=105.0,
            check_skill=False, check_short=True, check_score=False,
        )
        hit = None
        for t in (90.4, 90.7, 91.0, 91.3):
            hit = mon.observe(missing_img, t, t)
            if hit is not None:
                break
        self.assertIsNotNone(hit)
        self.assertIn('缺少 5P紫', hit)

        # Healthy 5-player room (even with one weaker player at 55px vs 85px) must PASS!
        healthy_img = _synthetic_hud_bar({'R': 88, 'B': 85, 'O': 55, 'G': 86, 'P': 82}, '16400000')
        mon2 = CoopSkillBailoutMonitor(
            _FakeCounter(starts), last_note_t=105.0,
            check_skill=True, check_short=True, check_score=False,
        )
        for t in (90.4, 90.7, 91.0, 91.3):
            self.assertIsNone(mon2.observe(healthy_img, t, t))
        self.assertEqual(mon2.decision, 'pass')

    def test_rank_white_occlusion_over_missing_slot_never_false_bails(self):
        # Simulate white SSS text completely covering a narrow G slot between O and P.
        img = _synthetic_hud_bar({'R': 90, 'B': 90, 'O': 90, 'G': 0, 'P': 0}, '15500000')
        arr = np.asarray(img).copy()
        # White rank-text glare covering G's slot (x=332..365), then normal P after it (366..450)
        arr[33:55, 332:366] = (225, 225, 228)
        arr[33:55, 366:450] = (175, 85, 225)
        occluded = Image.fromarray(arr)
        info = analyze_coop_player_spans(occluded)
        self.assertIsNotNone(info)
        self.assertIn('G', info['missing'])
        self.assertNotIn('G', info['confirmed_missing'])
        starts = (15.0, 30.0, 45.0, 60.0, 75.0, 90.0)
        mon = CoopSkillBailoutMonitor(
            _FakeCounter(starts), last_note_t=105.0,
            check_skill=False, check_short=True, check_score=False,
        )
        for t in (90.4, 90.7, 91.0, 91.3, 91.6):
            self.assertIsNone(mon.observe(occluded, t, t))
        self.assertEqual(mon.decision, 'pass')

    def test_score_rule_bails_below_threshold_passes_above_and_ignores_single_ocr_glitch(self):
        starts = (15.0, 30.0, 45.0, 60.0, 75.0, 90.0)
        # Below 1500万 (15,000,000) near song end -> BAILOUT at deadline (103.5s)
        low_frames = [
            _synthetic_hud_bar({'R': 80, 'B': 80, 'O': 80, 'G': 80, 'P': 80}, '13520100'),
            _synthetic_hud_bar({'R': 80, 'B': 80, 'O': 80, 'G': 80, 'P': 80}, '13660579'),
            _synthetic_hud_bar({'R': 80, 'B': 80, 'O': 80, 'G': 80, 'P': 80}, '13810200'),
        ]
        mon = CoopSkillBailoutMonitor(
            _FakeCounter(starts), last_note_t=105.0,
            check_skill=False, check_short=False, check_score=True, min_score=15000000,
            score_ocr=self.ocr,
        )
        # Before score window (~100.3s), should not decide.
        self.assertIsNone(mon.observe(low_frames[0], 95.0, 95.0))
        self.assertIsNone(mon.decision)
        self.assertIsNone(mon.observe(low_frames[0], 101.0, 101.0))
        self.assertIsNone(mon.observe(low_frames[1], 102.0, 102.0))
        hit = mon.observe(low_frames[2], 103.6, 103.6)
        self.assertIsNotNone(hit)
        self.assertEqual(mon.decision, 'bailout')
        self.assertIn('曲末分数未达标', hit)

        # Above 1500万 -> PASS early without waiting for deadline!
        high_frames = [
            _synthetic_hud_bar({'R': 80, 'B': 80, 'O': 80, 'G': 80, 'P': 80}, '15120000'),
            _synthetic_hud_bar({'R': 80, 'B': 80, 'O': 80, 'G': 80, 'P': 80}, '15450000'),
        ]
        mon2 = CoopSkillBailoutMonitor(
            _FakeCounter(starts), last_note_t=105.0,
            check_skill=False, check_short=False, check_score=True, min_score=15000000,
            score_ocr=self.ocr,
        )
        self.assertIsNone(mon2.observe(high_frames[0], 101.0, 101.0))
        self.assertIsNone(mon2.observe(high_frames[1], 101.5, 101.5))
        self.assertEqual(mon2.decision, 'pass')

        # Single OCR glitch dropping digits must NOT cause false bailout when real score >= threshold.
        fake_ocr = Mock(side_effect=[
            ([('15100000', 0.99)], 0.0),
            ([('1510', 0.99)], 0.0),       # glitch!
            ([('15350000', 0.99)], 0.0),
        ])
        mon3 = CoopSkillBailoutMonitor(
            _FakeCounter(starts), last_note_t=105.0,
            check_skill=False, check_short=False, check_score=True, min_score=15000000,
            score_ocr=fake_ocr,
        )
        for t in (101.0, 101.4, 101.8):
            self.assertIsNone(mon3.observe(high_frames[0], t, t))
        self.assertEqual(mon3.decision, 'pass')

    def test_options_validation_and_ui_checkboxes(self):
        # Turning on bailout with all 3 checkboxes off must fail validation.
        opt = Options(
            mode='协力', region='cn', coop_bailout=True,
            coop_bailout_skill=False, coop_bailout_score=False, coop_bailout_short=False,
        )
        with self.assertRaises(ValueError):
            opt.validate()
        # Out-of-range min score fails validation.
        with self.assertRaises(ValueError):
            Options(mode='协力', region='cn', coop_bailout_min_score=50).validate()

        # PerformPage UI wires all 3 checkboxes + spinbox & validates at least one rule checked.
        store = Store()
        store.device.status = 'connected'
        store.device.region = 'cn'
        store.device.device = DeviceInfo('emu', 'MuMu', 'emulator', '1280×720', '已连接')
        backend = Mock()
        page = PerformPage(SimpleNamespace(store=store, backend=backend, go=Mock()))
        try:
            page.select_mode('coop')
            page.controls['coop_diff'].setCurrentText('EXPERT')
            page.controls['coop_bailout'].setChecked(True)
            page.controls['coop_bailout_skill'].setChecked(False)
            page.controls['coop_bailout_short'].setChecked(False)
            page.controls['coop_bailout_score'].setChecked(False)
            page.refresh()
            self.assertTrue(any('至少勾选一项' in w for w in page.warnings()))

            page.controls['coop_bailout_score'].setChecked(True)
            page.controls['coop_bailout_min_score'].setValue(1600)
            page.refresh()
            self.assertFalse(page.warnings())
            page.start_run()
            sent = backend.start_perform.call_args.args[1]
            self.assertTrue(sent['coop_bailout'])
            self.assertFalse(sent['coop_bailout_skill'])
            self.assertFalse(sent['coop_bailout_short'])
            self.assertTrue(sent['coop_bailout_score'])
            self.assertEqual(sent['coop_bailout_min_score'], 1600)
        finally:
            page.close()
            page.deleteLater()


if __name__ == '__main__':
    unittest.main()
