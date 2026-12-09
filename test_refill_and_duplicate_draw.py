"""Incident regressions using saved title/Lv pixels and offline transaction screens."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from device import DeviceError
from engine import Options, Cancelled
import live_boost_refill as refill
from vision import Vision

ROOT = Path(__file__).parent
FOOTERS = ROOT / 'tests/fixtures/coop-president-20261125'
EXPERT = ROOT / '验证/传说房EXIST实测/legend-exist-20261115063136/nav-0019.jpg'


class DuplicateDrawTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()

    def test_actual_footers_with_recorded_expert_control_and_cache_invalidation(self):
        with Image.open(EXPERT) as source:
            screen = source.convert('RGB')
        level26 = screen.crop((102, 578, 192, 609))
        files = sorted(FOOTERS.glob('*.png'))
        self.assertEqual(len(files), 2)
        for path in files:
            with Image.open(path) as footer:
                screen.paste(footer, (102, 540))
            result = self.vision.recognize_public_draw(screen)
            self.assertEqual((result['song_id'], result['difficulty']), (462, 'expert'))
            self.assertEqual(self.vision._public_draw_diagnostics['level'], 25)
            screen.paste(level26, (102, 578))
            self.assertEqual(self.vision.recognize_public_draw(screen)['song_id'], 389)
            screen.paste('white', (102, 578, 192, 609))
            self.assertIsNone(self.vision.recognize_public_draw(screen))


class SlowRefillTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runner = Mock()
        self.runner.o = Options(mode='协力', auto_refill=True, refill_method='100星石', refill_amount=20)
        self.runner.stop = threading.Event()
        self.runner.run_directory = Path(directory.name)
        self.balance = 2
        self.clock = 0.
        self.stage = 'lobby'
        self.since = 0.
        self.submitted = 0
        self.fail_second = False
        self.runner.wait.side_effect = self.wait
        self.row_taps = 0
        for name, fn in (('_capture_rgb', self.capture), ('_tap_canonical', self.tap),
                         ('read_live_boost_header', self.header), ('classify_refill_modal', self.modal)):
            mock = patch.object(refill, name, side_effect=fn)
            mock.start()
            self.addCleanup(mock.stop)
        clock = patch.object(refill.time, 'monotonic', side_effect=lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def wait(self, seconds=0):
        self.clock += seconds

    def capture(self, runner):
        if self.stage == 'loading' and self.clock-self.since > 29 and not (self.fail_second and self.submitted==2):
            self.balance += 10
            self.stage = 'lobby'
        return self.stage, self.stage

    def header(self, vision, image):
        if image=='lobby' or (image=='loading' and self.clock-self.since < 2):
            return dict(current=self.balance, max=25, plus_point='plus')

    def modal(self, vision, pixels):
        if pixels=='entry':
            return dict(kind='entry', star_pt='stars')
        if pixels=='star':
            return dict(kind='star', star100_pt='row', star100_lit=self.clock-self.since > 5)
        if pixels=='confirm' or (pixels=='loading' and self.clock-self.since < 1):
            return dict(kind='confirm', confirm_pt='pay', confirm_lit=True,
                        text='消耗100个星石回复10个liveboost')

    def tap(self, runner, point):
        if point=='row':
            self.row_taps += 1
        if point=='pay':
            self.submitted += 1
        self.stage = {'plus':'entry','stars':'star','row':'confirm','pay':'loading'}[point]
        self.since = self.clock

    def ledger(self):
        return json.loads((self.runner.run_directory/'补火记录.json').read_text(encoding='utf-8'))

    def test_restart_after_old_pending_blocks_before_any_spend_and_manual_review_unlocks(self):
        from refill_journal import pending_payment, reconcile_payment
        root = self.runner.run_directory
        previous = root / '演出记录' / 'old'
        previous.mkdir(parents=True)
        self.runner.run_directory = previous
        old = refill.RefillRecord(self.runner)
        old.begin('100星石', 1, 10, 2)
        self.runner.run_directory = root / '演出记录' / 'new'
        self.runner.run_directory.mkdir()
        with self.assertRaisesRegex(RuntimeError, '待核对'):
            refill.ensure_live_boost(self.runner, initial_frame='lobby')
        self.assertEqual((self.row_taps, self.submitted), (0, 0))
        review = pending_payment(root)
        reconcile_payment(root, review, False)
        self.assertIsNone(pending_payment(root))
        self.assertIsNone(json.loads(old.path.read_text('utf-8'))['pending'])
        with self.assertRaisesRegex(RuntimeError, '已经变化'):
            reconcile_payment(root, review, False)
        self.assertTrue(refill.ensure_live_boost(self.runner, initial_frame='lobby'))
        self.assertEqual(self.submitted, 2)

    def test_concurrent_spend_is_refused(self):
        from refill_journal import refill_lock
        with refill_lock(self.runner.run_directory):
            with self.assertRaisesRegex(RuntimeError, '另一个任务'):
                refill.ensure_live_boost(self.runner, initial_frame='lobby')
        self.assertEqual(self.submitted, 0)

    def test_price_can_coexist_with_remaining_fifty(self):
        def modal(vision, pixels):
            found = self.modal(vision, pixels)
            if found and found['kind']=='confirm':
                found['text'] += '，回复后剩余50个星石'
            return found
        self.runner.o.refill_amount = 10
        with patch.object(refill, 'classify_refill_modal', side_effect=modal):
            self.assertTrue(refill.ensure_live_boost(self.runner, initial_frame='lobby'))
        self.assertEqual(self.submitted, 1)

    def test_extra_unit_requires_success_receipt_and_repeated_full_read(self):
        self.stage = 'lobby'
        for explicit_success in (False, True):
            with self.subTest(explicit_success=explicit_success):
                modals = iter([{'kind':'done', 'success':explicit_success, 'close_pt':'close'}])
                with patch.object(refill,'classify_refill_modal',side_effect=lambda *args: next(modals,None)), \
                     patch.object(refill,'_tap_canonical'), \
                     patch.object(refill,'read_live_boost_header',return_value={'current':13}) as header:
                    if explicit_success:
                        result = refill._finish_confirmation_and_close(self.runner, method='小火罐', expected=12, timeout=2)
                        self.assertEqual(result['current'],13)
                        self.assertEqual(sum(call.kwargs.get('full_read',False) for call in header.call_args_list),2)
                    else:
                        with self.assertRaisesRegex(RuntimeError,'待核对'):
                            refill._finish_confirmation_and_close(self.runner, method='小火罐', expected=12, timeout=2)

    def test_slow_star_twice_records_only_two_receipts(self):
        self.assertTrue(refill.ensure_live_boost(self.runner, initial_frame='lobby'))
        record = self.ledger()
        self.assertEqual((self.row_taps, self.submitted), (2, 2))
        self.assertEqual((record['boost'], record['stars'], record['pending']), (20, 200, None))
        self.assertEqual([(t['before'],t['after']) for t in record['transactions']], [(2,12),(12,22)])

    def test_timeout_retains_completed_and_unresolved_separately(self):
        self.fail_second = True
        with self.assertRaisesRegex(RuntimeError, '待核对'):
            refill.ensure_live_boost(self.runner, initial_frame='lobby', deadline_seconds=35)
        record = self.ledger()
        self.assertEqual((record['boost'], record['stars'], len(record['transactions'])), (10,100,1))
        self.assertEqual(record['pending']['before'], 12)
        self.balance = 2
        with self.assertRaisesRegex(RuntimeError, '待核对'):
            refill.ensure_live_boost(self.runner, initial_frame='lobby')
        self.assertEqual((self.row_taps, self.submitted), (2, 2))

    def test_cancel_after_submit_keeps_pending(self):
        def cancel(seconds=0):
            if self.submitted:
                self.runner.stop.set()
                raise Cancelled()
            self.clock += seconds
        self.runner.wait.side_effect = cancel
        with self.assertRaises(Cancelled):
            refill.ensure_live_boost(self.runner, initial_frame='lobby')
        self.assertEqual(self.ledger()['stars'], 0)
        self.assertIsNotNone(self.ledger()['pending'])

    def test_unreadable_price_or_unrelated_balance_never_confirms(self):
        self.stage='confirm'
        for txt in ('确认回复', '消耗200个星石，所持数100'):
            with self.subTest(txt=txt), patch.object(refill, 'classify_refill_modal', return_value=dict(
                    kind='confirm', confirm_pt='pay', confirm_lit=True, text=txt)):
                with self.assertRaisesRegex(RuntimeError, '待核对'):
                    refill._finish_confirmation_and_close(self.runner, method='100星石', expected=12, timeout=2)
        self.assertEqual(self.submitted, 0)


class RefillRecordTests(unittest.TestCase):
    def test_counts_item_quantities_across_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = Mock(run_directory=Path(directory))
            for method, units, gain in [('小火罐',4,4),('大火罐',2,20)]:
                record = refill.RefillRecord(runner)
                record.begin(method, units, gain, 1)
                record.confirm(1+gain)
            self.assertEqual((record.data['small_cans'],record.data['large_cans'],record.data['boost']),(4,2,24))

    def test_static_capture_uses_fresh_png_only_for_video_timeout(self):
        runner=Mock()
        runner.frame.side_effect=[DeviceError('等待新视频帧超时'),'fresh PNG',DeviceError('设备已经关闭')]
        self.assertEqual(refill._capture_rgb(runner)[0], 'fresh PNG')
        runner.frame.assert_called_with(fast=False)
        with self.assertRaisesRegex(DeviceError,'设备已经关闭'):
            refill._capture_rgb(runner)
