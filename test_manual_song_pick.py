"""Tests for CN public Coop manual song pick popup, auto-learn templates, and 15s restart."""
import io
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import engine
from engine import Cancelled, Options, Runner
from qt_shell import MainWindow
from qt_song_pick_dialog import ManualSongPickDialog, build_song_catalog, filter_manual_song_catalog
from ui.model import Difficulty, Phase, Song
from ui.sample_backend import SampleBackend
from ui_runs import RunsMixin
from vision import Vision

ROOT = Path(__file__).resolve().parent


def _screen_with_title_crop(index=1):
    image = Image.new('RGB', (1280, 720), 'white')
    with Image.open(ROOT / f'tests/fixtures/coop-short-title-20261115/title-{index}.png') as crop:
        image.paste(crop.convert('RGB'), (102, 540))
    return image


def _synthetic_title_screen(text, lv_text='Lv.26'):
    img = Image.new('RGB', (1280, 720), (246, 246, 248))
    draw = ImageDraw.Draw(img)
    font = None
    for path in (r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\simhei.ttf'):
        if Path(path).is_file():
            font = ImageFont.truetype(path, 22)
            break
    if font is None:
        font = ImageFont.load_default()
    draw.text((112, 545), text, fill=(45, 45, 48), font=font)
    draw.text((112, 582), lv_text, fill=(65, 65, 70), font=font)
    return img


class VisionManualPickTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v = Vision()

    def setUp(self):
        self.v.reset_public_draw()
        self.v._public_ad_templates = {}

    def test_bind_manual_tolerates_h264_jitter_and_rejects_changed_title(self):
        screen = _screen_with_title_crop(1)
        with patch.object(self.v, 'coop_personal_difficulty', return_value='expert'):
            bound = self.v.bind_manual_public_draw(screen, 595, difficulty='expert', learn=False)
            self.assertEqual(bound['song_id'], 595)
            self.assertFalse(bound['learned'])
            with patch.object(self.v, '_public_draw_read_title', side_effect=AssertionError('OCR must not run')):
                res = self.v.recognize_public_draw(screen)
                self.assertEqual(res['song_id'], 595)
                self.assertEqual(self.v._public_draw_diagnostics['stage'], 'confirmed_manual')

                # Simulate minor H.264 +-2 RGB compression jitter + 1px wobble on the same title.
                arr = np.asarray(screen, dtype=np.int16).copy()
                arr[540:578, 102:559] = np.clip(arr[540:578, 102:559] + 2, 0, 255)
                arr[540:578, 103:559] = arr[540:578, 102:558]
                jittered = Image.fromarray(arr.astype(np.uint8))
                self.assertTrue(self.v.public_draw_same_title(jittered, self.v.public_draw_title_signature(screen)))
                res_jitter = self.v.recognize_public_draw(jittered)
                self.assertEqual(res_jitter['song_id'], 595)
                self.assertEqual(self.v._public_draw_diagnostics['stage'], 'confirmed_manual')

            # Different song title must not match the manual binding.
            other = _synthetic_title_screen('Completely Different Song Title')
            self.assertFalse(self.v.public_draw_same_title(other, self.v.public_draw_title_signature(screen)))
            with patch.object(self.v, '_public_draw_read_title', return_value=[]):
                self.assertIsNone(self.v.recognize_public_draw(other))

            # reset_public_draw clears manual binding.
            self.v.reset_public_draw()
            with patch.object(self.v, '_public_draw_read_title', return_value=[]):
                self.assertIsNone(self.v.recognize_public_draw(screen))

    def test_auto_learn_persists_across_vision_instances_and_respects_lv_guard(self):
        screen = _screen_with_title_crop(1)
        with tempfile.TemporaryDirectory() as tmp:
            v1 = Vision()
            v1._public_ad_templates = {}
            v1.enable_coop_title_cache(tmp)
            # Song #595 EXPERT level in catalog: check actual playLevel.
            entry_595 = v1._catalog['595']
            exp_lv = entry_595['difficulty']['3']['playLevel']

            # Contradicting observed Lv: binds for THIS round, refuses to persist to disk cache.
            with patch.object(v1, '_read_coop_level_line', return_value=(exp_lv + 5, 0.99)), \
                    patch.object(v1, 'coop_personal_difficulty', return_value='expert'):
                bound_bad = v1.bind_manual_public_draw(screen, 595, difficulty='expert', learn=True)
                self.assertEqual(bound_bad['song_id'], 595)
                self.assertFalse(bound_bad['learned'])
                self.assertEqual(list(Path(tmp).glob('*.png')), [])

            # Matching observed Lv on the ON-SCREEN difficulty (even if configured diff differs): persists to disk cache via UTF-8 iTXt.
            normal_lv = entry_595['difficulty']['1']['playLevel']
            with patch.object(v1, '_read_coop_level_line', return_value=(normal_lv, 0.99)), \
                    patch.object(v1, 'coop_personal_difficulty', return_value='normal'):
                bound_screen = v1.bind_manual_public_draw(screen, 595, difficulty='expert', learn=True)
                self.assertTrue(bound_screen['learned'])
                self.assertEqual(len(list(Path(tmp).glob('*.png'))), 1)

            # Matching observed Lv on expert as well:
            with patch.object(v1, '_read_coop_level_line', return_value=(exp_lv, 0.99)), \
                    patch.object(v1, 'coop_personal_difficulty', return_value='expert'):
                bound_ok = v1.bind_manual_public_draw(screen, 595, difficulty='expert', learn=True)
                self.assertTrue(bound_ok['learned'])
                self.assertEqual(len(list(Path(tmp).glob('*.png'))), 1)

            # Brand-new Vision instance with opted-in cache recognizes automatically WITHOUT OCR!
            v2 = Vision()
            v2._public_ad_templates = {}
            v2.enable_coop_title_cache(tmp)
            with patch.object(v2, 'coop_personal_difficulty', return_value='expert'), \
                    patch.object(v2, '_read_coop_level_line', return_value=(exp_lv, 0.99)), \
                    patch.object(v2, '_public_draw_read_title', side_effect=AssertionError('learned template should bypass OCR')):
                res = v2.recognize_public_draw(screen)
                self.assertIsNotNone(res)
                self.assertEqual(res['song_id'], 595)
                self.assertEqual(v2._public_draw_diagnostics['stage'], 'confirmed_learned_template')

            # Offline Vision WITHOUT enable_coop_title_cache never loads user templates.
            v3 = Vision()
            v3._public_ad_templates = {}
            with patch.object(v3, 'coop_personal_difficulty', return_value='expert'), \
                    patch.object(v3, '_public_draw_read_title', return_value=[]):
                self.assertIsNone(v3.recognize_public_draw(screen))

    def test_manual_candidates_returns_png_and_ranks_true_song(self):
        screen = _screen_with_title_crop(1)
        self.v._public_draw_diagnostics = {
            'stage': 'weak_fuzzy_title',
            'difficulty': 'expert',
            'level': self.v._catalog['595']['difficulty']['3']['playLevel'],
            'reads': [{'text': '僕は...', 'confidence': 0.80, 'candidates': [595]}],
            'top_two': [],
        }
        info = self.v.public_draw_manual_candidates(screen, difficulty='expert', limit=10)
        self.assertIsNotNone(info)
        self.assertGreater(len(info['crop_png']), 100)
        with Image.open(io.BytesIO(info['crop_png'])) as parsed:
            self.assertGreater(parsed.width, 400)
            self.assertGreater(parsed.height, 50)
        ids = [c['song_id'] for c in info['candidates']]
        self.assertIn(595, ids[:3])


class _FakeBook:
    public_downloads = False

    def __init__(self):
        self._songs = [SimpleNamespace(id=595, title='「僕は...」')]

    def search(self, _q=''):
        return list(self._songs)

    def difficulties(self, _sid):
        return ['easy', 'normal', 'hard', 'expert']

    def has_chart(self, _sid, _diff):
        return True

    def chart_path(self, _sid, _diff):
        return None


class _FakeVision:
    def __init__(self, frame):
        self._frame = frame
        self._bound = None
        self._public_draw_diagnostics = {'stage': 'title_ocr'}
        self.page = 'difficulty'
        self.auto_song_id = None

    def _prepare(self, image):
        return np.asarray(image)

    def coop_fast_page(self, _frame):
        return self.page

    def button(self, _frame, names, ocr=True):
        if self.page == 'difficulty':
            for n in ('协力难度界面', '协力准备完毕', '准备完毕'):
                if n in names:
                    return (n, 0.85, 0.85, 1.0)
        if self.page == 'room':
            for n in ('房间列表', '选择房间'):
                if n in names:
                    return (n, 0.5, 0.5, 1.0)
        return None

    def texts(self, _frame):
        return []

    def cooperative_pause(self, _frame):
        return ('协力暂停', 0.9, 0.1, 1.0) if self.page == 'playing' else None

    def coop_personal_difficulty(self, _frame):
        return 'expert'

    def public_draw_title_signature(self, frame):
        return np.asarray(frame)[540:578, 102:559, 0].copy()

    def public_draw_same_title(self, frame, sig):
        return bool(sig is not None and np.array_equal(self.public_draw_title_signature(frame), sig))

    def bind_manual_public_draw(self, frame, song_id, *, difficulty=None, learn=True):
        self._bound = (self.public_draw_title_signature(frame), int(song_id))
        return {'song_id': int(song_id), 'learned': bool(learn)}

    def reset_public_draw(self):
        self._bound = None

    def recognize_public_draw(self, frame):
        if self._bound is not None and self.public_draw_same_title(frame, self._bound[0]):
            return {'song_id': self._bound[1], 'score': 1.0, 'difficulty': 'expert'}
        if self.auto_song_id is not None:
            return {'song_id': self.auto_song_id, 'score': 1.0, 'difficulty': 'expert'}
        return None


class EngineManualPickFlowTests(unittest.TestCase):
    def _make_coop_runner(self, vision, frames):
        clock = [100.0]

        def fake_mono():
            return clock[0]

        frame_iter = iter(frames)
        last = [frames[-1]]

        def next_frame(*_args, **_kwargs):
            try:
                last[0] = next(frame_iter)
            except StopIteration:
                pass
            return last[0]

        device = SimpleNamespace(
            serial='mock',
            frame=Mock(side_effect=next_frame),
            frame_fast=Mock(side_effect=next_frame),
            frame_latest=Mock(side_effect=lambda timeout=0.1: (next_frame(), 0.0)),
            tap=Mock(),
            release=Mock(),
        )
        game = SimpleNamespace(
            package='com.bilibili.star.bili',
            current_foreground=Mock(return_value='com.bilibili.star.bili'),
            restart=Mock(),
            set_auto_restart=Mock(),
        )
        opt = Options(mode='协力', region='cn', room='常规房间', pick='不指定歌曲', diff='expert', count=1)
        stop = threading.Event()
        logs = []
        runner = Runner(device, _FakeBook(), vision, game, opt, stop, logs.append)
        runner.room_status = Mock()
        runner.phase = Mock()
        runner._save_unread_footer = Mock()
        runner.prepare_public_score = Mock()
        runner.wait = Mock(side_effect=lambda sec=0: (
            (_ for _ in ()).throw(Cancelled()) if stop.is_set() else clock.__setitem__(0, clock[0] + max(0.0, float(sec or 0.0)))
        ))
        return runner, clock, logs, stop

    def test_manual_pick_binds_and_readies_same_iteration(self):
        img = _screen_with_title_crop(1)
        vision = _FakeVision(img)
        runner, clock, logs, stop = self._make_coop_runner(vision, [img])

        requested = []
        cancelled = []
        decision = [None]

        def req(frame, diff, timeout):
            requested.append((diff, timeout))
            return 'tok-1'

        def poll(tok):
            return decision[0] if tok == 'tok-1' else None

        def cancel(tok, reason=''):
            cancelled.append((tok, reason))

        runner.request_manual_song_pick = req
        runner.poll_manual_song_pick = poll
        runner.cancel_manual_song_pick = cancel

        def on_tap(*_args, **_kwargs):
            # Ready clicked! Switch to playing, then stop after play is called.
            vision.page = 'playing'

        runner.device.tap.side_effect = on_tap
        played = []

        def fake_play(sid):
            played.append(sid)
            stop.set()
            raise Cancelled()

        runner.play = fake_play

        # Wait advances clock; once requested, user picks song 595 after 1 tick.
        orig_wait = runner.wait.side_effect

        def step_wait(sec=0):
            orig_wait(sec)
            if requested and decision[0] is None:
                decision[0] = ('pick', 595)

        runner.wait.side_effect = step_wait

        with patch.object(engine.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch('public_room_interrupt.PublicRoomInterrupt.dismiss', return_value=False), \
                patch('coop_ready_controls.performance_3d_action', return_value=SimpleNamespace(status='ok')):
            with self.assertRaises(Cancelled):
                runner.navigate()

        self.assertEqual(requested, [('expert', 15.0)])
        self.assertEqual(played, [595])
        runner.game.restart.assert_not_called()
        self.assertTrue(any(tok == 'tok-1' for tok, _ in cancelled))
        self.assertTrue(any('已手动定位本局曲目 · #595' in m for m in logs))

    def test_timeout_15s_forces_game_restart_skipping_fast_bailout(self):
        img = _screen_with_title_crop(1)
        vision = _FakeVision(img)
        runner, clock, logs, stop = self._make_coop_runner(vision, [img])

        cancelled = []
        runner.request_manual_song_pick = Mock(return_value='tok-timeout')
        runner.poll_manual_song_pick = Mock(return_value=None)
        runner.cancel_manual_song_pick = Mock(side_effect=lambda tok, reason='': cancelled.append((tok, reason)))
        runner.game.restart.side_effect = lambda: stop.set()

        with patch.object(engine.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch('public_room_interrupt.PublicRoomInterrupt.dismiss', return_value=False), \
                patch('coop_bailout.fast_coop_bailout', side_effect=AssertionError('force_restart must skip fast_coop_bailout')), \
                patch('recovery_navigation.load_startup_templates'):
            with self.assertRaises(Cancelled):
                runner.navigate()

        runner.request_manual_song_pick.assert_called_once()
        runner.game.restart.assert_called_once()
        self.assertTrue(any(tok == 'tok-timeout' for tok, _ in cancelled))
        self.assertTrue(any('15 秒未定位' in m for m in logs))

    def test_manual_restart_button_immediately_restarts_even_on_blank_frame(self):
        img = _screen_with_title_crop(1)
        vision = _FakeVision(img)
        runner, clock, logs, stop = self._make_coop_runner(vision, [img])

        decision = [None]
        requested = []

        def req(_frame, _diff, _timeout):
            requested.append(True)
            # Simulate a loading/blank transition right after popup opens, and user clicks restart.
            vision.page = None
            decision[0] = ('restart', None)
            return 'tok-restart'

        runner.request_manual_song_pick = req
        runner.poll_manual_song_pick = lambda tok: decision[0] if tok == 'tok-restart' else None
        runner.cancel_manual_song_pick = Mock()
        runner.game.restart.side_effect = lambda: stop.set()

        with patch.object(engine.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch('public_room_interrupt.PublicRoomInterrupt.dismiss', return_value=False), \
                patch('coop_bailout.fast_coop_bailout', side_effect=AssertionError('must force restart')), \
                patch('recovery_navigation.load_startup_templates'):
            with self.assertRaises(Cancelled):
                runner.navigate()

        runner.game.restart.assert_called_once()
        self.assertLess(clock[0], 110.0)  # Immediately restarted well before 15s!

    def test_changed_footer_title_rejects_stale_manual_pick(self):
        img1 = _screen_with_title_crop(1)
        img2 = _synthetic_title_screen('Brand New Song After Switch')
        vision = _FakeVision(img1)
        runner, clock, logs, stop = self._make_coop_runner(vision, [img1])

        requested = []
        decision = [None]

        def req(_frame, _diff, _timeout):
            requested.append(True)
            # Footer switches to a different song right as user clicks confirm!
            runner.device.frame.side_effect = lambda *_a, **_kw: img2
            runner.device.frame_fast.side_effect = lambda *_a, **_kw: img2
            decision[0] = ('pick', 595)
            return 'tok-stale'

        runner.request_manual_song_pick = req
        runner.poll_manual_song_pick = lambda tok: decision[0] if tok == 'tok-stale' else None
        runner.cancel_manual_song_pick = Mock()
        orig_wait = runner.wait.side_effect

        def step_wait(sec=0):
            orig_wait(sec)
            if any('准备页曲名画面已变化' in m for m in logs):
                stop.set()

        runner.wait.side_effect = step_wait

        with patch.object(engine.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch('public_room_interrupt.PublicRoomInterrupt.dismiss', return_value=False):
            with self.assertRaises(Cancelled):
                runner.navigate()

        self.assertIsNone(vision._bound)
        runner.device.tap.assert_not_called()
        self.assertTrue(any('准备页曲名画面已变化' in m for m in logs))

    def test_auto_ocr_success_or_room_leave_cancels_open_popup(self):
        img = _screen_with_title_crop(1)
        vision = _FakeVision(img)
        runner, clock, logs, stop = self._make_coop_runner(vision, [img])

        cancelled = []

        def req(_frame, _diff, _timeout):
            vision.page = 'room'
            return 'tok-leave'

        runner.request_manual_song_pick = req
        runner.poll_manual_song_pick = Mock(return_value=None)
        runner.cancel_manual_song_pick = Mock(side_effect=lambda tok, reason='': (
            cancelled.append((tok, reason)),
            stop.set(),
        ))

        with patch.object(engine.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch('public_room_interrupt.PublicRoomInterrupt.dismiss', return_value=False):
            with self.assertRaises(Cancelled):
                runner.navigate()

        self.assertEqual(len(cancelled), 1)
        self.assertEqual(cancelled[0][0], 'tok-leave')

    def test_auto_ocr_recovery_while_popup_open_cancels_popup_and_continues(self):
        img = _screen_with_title_crop(1)
        vision = _FakeVision(img)
        runner, clock, logs, stop = self._make_coop_runner(vision, [img])

        cancelled = []

        def req(_frame, _diff, _timeout):
            vision.auto_song_id = 595
            return 'tok-auto'

        runner.request_manual_song_pick = req
        runner.poll_manual_song_pick = Mock(return_value=None)
        runner.cancel_manual_song_pick = Mock(side_effect=lambda tok, reason='': cancelled.append((tok, reason)))
        runner.device.tap.side_effect = lambda *_a, **_kw: stop.set()

        with patch.object(engine.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch('public_room_interrupt.PublicRoomInterrupt.dismiss', return_value=False), \
                patch('coop_ready_controls.performance_3d_action', return_value=SimpleNamespace(status='ok')):
            with self.assertRaises(Cancelled):
                runner.navigate()

        self.assertTrue(any(tok == 'tok-auto' and '后台已自动识别' in reason for tok, reason in cancelled))
        runner.game.restart.assert_not_called()


class FuzzySearchAndDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _sample_catalog(self):
        backend = SimpleNamespace(
            book=SimpleNamespace(
                _metadata={
                    '125': {
                        'musicTitle': ['天下トーイツA to Z☆', 'Tenka Toitsu A to Z☆', None, '天下统一 A to Z☆'],
                        'bandId': 4,
                        'difficulty': {'3': {'playLevel': 26}},
                    },
                    '526': {
                        'musicTitle': ['燦々', None, None, '燦々'],
                        'bandId': 21,
                        'difficulty': {'3': {'playLevel': 28}},
                    },
                    '595': {
                        'musicTitle': ['「僕は...」', None, None, '「我是……」'],
                        'bandId': 18,
                        'difficulty': {'3': {'playLevel': 25}},
                    },
                },
                _bands={
                    '4': {'bandName': ['Pastel*Palettes', None, None, 'Pastel*Palettes']},
                    '18': {'bandName': ['MyGO!!!!!', None, None, 'MyGO!!!!!']},
                    '21': {'bandName': ['Morfonica', None, None, 'Morfonica']},
                },
            )
        )
        return backend, build_song_catalog(backend)

    def test_fuzzy_search_matches_id_jp_cn_kana_band_level_and_subsequence(self):
        _, catalog = self._sample_catalog()
        # ID search
        res = filter_manual_song_catalog(catalog, '526', difficulty='expert')
        self.assertEqual(res[0]['song_id'], 526)
        # Japanese / Chinese mixed search & subsequence
        res = filter_manual_song_catalog(catalog, '天atoz', difficulty='expert')
        self.assertEqual(res[0]['song_id'], 125)
        # Hiragana -> Katakana kana equivalence
        res = filter_manual_song_catalog(catalog, 'とーいつ', difficulty='expert')
        self.assertEqual(res[0]['song_id'], 125)
        # Level + band token combination
        res = filter_manual_song_catalog(catalog, '28 morfonica', difficulty='expert')
        self.assertEqual(res[0]['song_id'], 526)
        # Empty query shows candidates + same-level fallback
        res = filter_manual_song_catalog(
            catalog, '', difficulty='expert', observed_level=28,
            candidates=[{'song_id': 595, 'title': '「我是……」', 'level': 25, 'reason': 'OCR候选'}],
        )
        self.assertEqual([r['song_id'] for r in res], [595, 526])

    def test_dialog_end_to_end_via_mainwindow_and_escape_does_not_stop_run(self):
        backend = SampleBackend()
        backend.submit_manual_song_pick = Mock(return_value=True)
        backend.abort_manual_song_pick = Mock(return_value=True)
        backend.stop = Mock()
        window = MainWindow(backend)
        try:
            window.show()
            window.store.run.phase = Phase.WAITING
            self.app.processEvents()

            buf = io.BytesIO()
            Image.new('RGB', (457, 69), (245, 245, 245)).save(buf, format='PNG')
            payload = {
                'action': 'open',
                'token': 'pick-ui-1',
                'crop_png': buf.getvalue(),
                'ocr_texts': ['燦勺'],
                'difficulty': 'expert',
                'level': 28,
                'stage': 'weak_fuzzy_title',
                'candidates': [{'song_id': 1, 'title': 'Yes! BanG_Dream!', 'band': "Poppin'Party", 'level': 20, 'reason': 'OCR候选'}],
                'timeout_sec': 15.0,
            }
            backend.emit('manual_song_pick', payload)
            window.pump()
            self.app.processEvents()

            # PNG payload must NOT leak onto Store.
            self.assertFalse(hasattr(window.store, 'manual_song_pick'))
            dlg = window._manual_song_dialog
            self.assertIsInstance(dlg, ManualSongPickDialog)
            self.assertTrue(dlg.isVisible())
            self.assertFalse(dlg.crop_label.pixmap().isNull())

            # Pressing Escape inside the dialog clears search and MUST NOT trigger global backend.stop()!
            dlg.search_edit.setText('test')
            QTest.keyClick(dlg.search_edit, Qt.Key.Key_Escape)
            self.app.processEvents()
            self.assertEqual(dlg.search_edit.text(), '')
            backend.stop.assert_not_called()

            # Pressing Enter confirms the selected song.
            QTest.keyClick(dlg.search_edit, Qt.Key.Key_Return)
            self.app.processEvents()
            backend.submit_manual_song_pick.assert_called_once_with('pick-ui-1', 1)
            self.assertFalse(dlg.isVisible())

            # Re-open and click immediate restart button.
            payload2 = dict(payload, token='pick-ui-2')
            backend.emit('manual_song_pick', payload2)
            window.pump()
            self.app.processEvents()
            self.assertTrue(dlg.isVisible())
            QTest.mouseClick(dlg.restart_btn, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            backend.abort_manual_song_pick.assert_called_once_with('pick-ui-2')
            self.assertFalse(dlg.isVisible())

            # Re-open and verify backend close event hides dialog cleanly.
            payload3 = dict(payload, token='pick-ui-3')
            backend.emit('manual_song_pick', payload3)
            window.pump()
            self.app.processEvents()
            self.assertTrue(dlg.isVisible())
            # X-button close must be ignored while countdown is active.
            dlg.close()
            self.app.processEvents()
            self.assertTrue(dlg.isVisible())
            # After deadline expires, double-click / confirm_selected must NOT submit.
            dlg._deadline = 0.0
            dlg._tick()
            self.assertFalse(dlg.confirm_selected())
            backend.submit_manual_song_pick.assert_called_once()
            backend.emit('manual_song_pick', {'action': 'close', 'token': 'pick-ui-3', 'reason': '后台已自动识别'})
            window.pump()
            self.app.processEvents()
            self.assertFalse(dlg.isVisible())

            # Empty candidates + same-level filler must NOT pre-select row 0 or enable Enter.
            payload4 = dict(payload, token='pick-ui-4', candidates=[], level=20, difficulty='expert')
            backend.emit('manual_song_pick', payload4)
            window.pump()
            self.app.processEvents()
            self.assertEqual(dlg.song_list.currentRow(), -1)
            self.assertFalse(dlg.confirm_btn.isEnabled())
            QTest.keyClick(dlg.search_edit, Qt.Key.Key_Return)
            self.app.processEvents()
            backend.submit_manual_song_pick.assert_called_once()
            backend.emit('manual_song_pick', {'action': 'close', 'token': 'pick-ui-4', 'reason': 'cleanup'})
            window.pump()
            self.app.processEvents()
        finally:
            window.close()
            QTest.qWait(65)
            window.deleteLater()
            self.app.processEvents()


class RunsMixinManualPickStateTests(unittest.TestCase):
    def test_submit_abort_cancel_and_token_validation(self):
        class _Host(RunsMixin):
            def __init__(self):
                self.emitted = []
                self.vision = SimpleNamespace(
                    public_draw_manual_candidates=lambda frame, book=None, difficulty=None: {
                        'crop_png': b'PNGDATA',
                        'ocr_texts': ['abc'],
                        'difficulty': difficulty or 'expert',
                        'level': 27,
                        'stage': 'title_ocr',
                        'candidates': [{'song_id': 42, 'title': 'Demo', 'level': 27, 'reason': 'OCR候选'}],
                    }
                )
                self.book = None
                self.init_runs()

            def emit(self, topic, value):
                self.emitted.append((topic, value))

        host = _Host()
        tok = host._request_manual_song_pick(object(), 'expert', 15.0)
        self.assertTrue(tok and tok.startswith('pick-'))
        self.assertEqual(host.emitted[-1][0], 'manual_song_pick')
        self.assertEqual(host.emitted[-1][1]['action'], 'open')

        # Wrong token & invalid song id rejected.
        self.assertFalse(host.submit_manual_song_pick('wrong-tok', 42))
        self.assertFalse(host.submit_manual_song_pick(tok, -1))
        self.assertFalse(host.submit_manual_song_pick(tok, 'not-an-int'))

        # Valid submit succeeds once, second submit/abort rejected.
        self.assertTrue(host.submit_manual_song_pick(tok, 42))
        self.assertEqual(host._poll_manual_song_pick(tok), ('pick', 42))
        self.assertFalse(host.submit_manual_song_pick(tok, 99))
        self.assertFalse(host.abort_manual_song_pick(tok))

        # Cancel emits close event and clears state.
        host._cancel_manual_song_pick(tok, 'done')
        self.assertEqual(host.emitted[-1][1]['action'], 'close')
        self.assertIsNone(host._poll_manual_song_pick(tok))

        # Abort path.
        tok2 = host._request_manual_song_pick(object(), 'expert', 15.0)
        self.assertTrue(host.abort_manual_song_pick(tok2))
        self.assertEqual(host._poll_manual_song_pick(tok2), ('restart', None))


if __name__ == '__main__':
    unittest.main()
