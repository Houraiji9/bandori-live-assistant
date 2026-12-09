"""Navigation handoff with recorded post-ready download/black images; no devices."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from engine import Options
from vision import Vision as RealVision
from test_navigation import EndScenario, Vision, frame, make_runner


ROOT = Path(__file__).resolve().parent
CAPTURE = ROOT / '验证/公开自由房双局/free-easy-photogate-20261115-0056/ready-transition-replay'


class HandoffVision(Vision):
    def __init__(self, real):
        self.real = real

    def _prepare(self, image):
        return self.real._prepare(image) if not isinstance(image, dict) else image

    def button(self, image, names, ocr=True):
        if isinstance(image, dict):
            return super().button(image, names, ocr)
        return self.real.button(image, names, ocr=False)

    def cooperative_pause(self, image):
        if isinstance(image, dict):return super().button(image, ["协力暂停", "暂停"], False)
        return self.real.cooperative_pause(image)

    def coop_fast_page(self, image):
        return None if isinstance(image, dict) else self.real.coop_fast_page(image)

    def recognize_public_draw(self, image):
        return image.get('preparation') if isinstance(image, dict) else None

    def texts(self, image):
        return image.get('words', ()) if isinstance(image, dict) else ()


class PublicHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.real = RealVision()

    def runner(self, frames):
        clock = [0.]
        clock_patch = patch('engine.time.monotonic', side_effect=lambda: clock[0])
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        runner = make_runner(Options(mode='协力', region='cn', room='自由房间',
                                     diff='easy', count=1), [])
        runner.wait = lambda seconds=0: clock.__setitem__(0, clock[0]+seconds)
        runner.vision = HandoffVision(self.real)
        runner.book = SimpleNamespace(search=lambda text: [SimpleNamespace(id=184, title='ON YOUR MARK')],
                                      difficulties=lambda sid: ['easy'])
        runner.device.frame_fast = lambda: None
        images = iter(frames)

        def capture(*args, **kwargs):
            try:
                return next(images)
            except StopIteration:
                raise EndScenario()

        runner.frame = capture
        runner.press_coop = lambda before, hit, context: (runner.presses.append(hit[0]) or True)
        runner.press_public_control = lambda context, sid: (runner.presses.append('准备完毕') or True)
        return runner

    def prepared(self):
        prepared = frame('协力难度界面', '准备完毕', song=184)
        prepared['preparation'] = dict(song_id=184, difficulty='easy', level=9, score=.99)
        return prepared

    def test_verified_ready_and_loading_without_pause_do_not_start(self):
        for name in ('first-download.png', 'first-black.png'):
            with self.subTest(image=name), Image.open(CAPTURE / name) as image:
                runner = self.runner([self.prepared(), image.copy()])
                with self.assertRaises(EndScenario):
                    runner.navigate()
                self.assertEqual(runner.played, [])
                self.assertEqual(runner.presses, ['准备完毕'])

    def test_pause_starts_detection_even_if_download_and_black_were_never_seen(self):
        source = ROOT / 'verification/coop-pause-replay/free-easy-photogate-20261115-0056-first-pause.png'
        with Image.open(source) as pause:
            runner = self.runner([self.prepared(), pause.copy()])
            with self.assertRaises(EndScenario):
                runner.navigate()
            self.assertEqual(runner.played, [184])
            self.assertEqual(runner.presses, ['准备完毕'])

    def test_unread_title_then_success_keeps_route_state_until_pause(self):
        source = ROOT / 'verification/coop-pause-replay/free-easy-photogate-20261115-0056-first-pause.png'
        with Image.open(source) as pause:
            frames = [frame('协力难度界面', '准备完毕'), self.prepared(), pause.copy()]
            runner = self.runner(frames)
            with self.assertRaises(EndScenario):
                runner.navigate()
            self.assertEqual(runner.played, [184])

    def test_pause_misses_wait_one_second_and_stop_at_300(self):
        with Image.open(CAPTURE / 'first-black.png') as image:
            runner = self.runner([self.prepared()] + [image.copy()] * 305)
            waits=[];wait=runner.wait
            runner.wait=lambda seconds=0:(waits.append(seconds),wait(seconds))[-1]
            with self.assertRaisesRegex(RuntimeError, '300秒'):
                runner.navigate()
            self.assertEqual(runner.played, [])
            self.assertEqual(waits.count(1.),300)
            self.assertIsNone(runner._prepared_public_score)

    def test_unread_public_title_stops_at_15_seconds_without_old_score(self):
        unknown=frame('协力难度界面','准备完毕')
        runner=self.runner([unknown]*40)
        runner._prepared_public_score=('old',)
        with self.assertRaisesRegex(RuntimeError,'15秒'):
            runner.navigate()
        self.assertEqual(runner.played,[])
        self.assertEqual(runner.presses,[])
        self.assertIsNone(runner._prepared_public_score)

    def test_unread_title_polls_every_half_second(self):
        import time
        unknown=frame('协力难度界面','准备完毕')
        runner=self.runner([unknown]*4)
        calls=[]
        runner.vision.recognize_public_draw=lambda image:(calls.append(time.monotonic()) or None)
        with self.assertRaises(EndScenario):runner.navigate()
        self.assertEqual(len(calls),4)
        self.assertTrue(all(abs(b-a-.5)<1e-8 for a,b in zip(calls,calls[1:])))

    def test_ocr_result_crossing_deadline_is_rejected_before_ready(self):
        for duration in (15.,15.01):
            with self.subTest(duration=duration):
                prepared=self.prepared()
                runner=self.runner([prepared])
                runner._prepared_public_score=('old',)
                def recognize(image):
                    runner.wait(duration)
                    return prepared['preparation']
                runner.vision.recognize_public_draw=recognize
                with self.assertRaisesRegex(RuntimeError,'15秒'):runner.navigate()
                self.assertEqual(runner.presses,[])
                self.assertEqual(runner.played,[])
                self.assertIsNone(runner._prepared_public_score)

    def test_successful_identity_does_not_delay_next_ready_attempt(self):
        import time
        runner=self.runner([self.prepared(),self.prepared()])
        attempts=[]
        def ready(context,sid):
            attempts.append(time.monotonic())
            return False
        runner.press_public_control=ready
        with self.assertRaises(EndScenario):runner.navigate()
        self.assertEqual(len(attempts),2)
        self.assertLess(attempts[1]-attempts[0],.5)
        self.assertFalse(any('准备页已读清' in message for message in runner.logs))

    def test_cancel_during_one_second_pause_wait_never_plays(self):
        with Image.open(CAPTURE / 'first-black.png') as image:
            runner=self.runner([self.prepared(), image.copy()])
            wait=runner.wait
            def cancel(seconds=0):
                if seconds==1.:raise EndScenario()
                wait(seconds)
            runner.wait=cancel
            with self.assertRaises(EndScenario):runner.navigate()
            self.assertEqual(runner.played,[])

    def test_same_download_without_verified_ready_cannot_start_play(self):
        with Image.open(CAPTURE / 'first-download.png') as image:
            runner = self.runner([image.copy()])
            with self.assertRaises(EndScenario):
                runner.navigate()
            self.assertEqual(runner.played, [])
            self.assertEqual(runner.presses, [])


if __name__ == '__main__':
    unittest.main()
