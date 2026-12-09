"""Cooperative navigation only; every input is captured by a fake transport."""
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from PIL import Image
from engine import Runner
from vision import Vision


class CoopDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=Path(__file__).resolve().parent/'验证'/'自由房不指定歌曲实测'/'free-easy-20261115T065156'
        cls.vision=Vision()

    def image(self, name):
        with Image.open(self.root/name) as im:
            return im.convert('RGB')

    def runner(self, current):
        device=SimpleNamespace(tap=Mock(),frame_time=None,age=0.)
        def capture(timeout):
            device.frame_time=time.perf_counter()-device.age
            return current
        device.frame_fast=Mock(side_effect=capture)
        r=Runner.__new__(Runner)
        r.device,r.vision=device,self.vision
        r.o=SimpleNamespace(mode='协力',room='自由房间',diff='easy')
        r.wait=Mock()
        r.foreground=Mock()
        r.phase=Mock()
        return r

    def test_real_vote_left_before_historical_tap(self):
        before=self.image('nav-0014.jpg')
        at_touch=self.image('vote-touch-frame-5245.jpg')
        r=self.runner(at_touch)
        hit=self.vision.button(before,['不指定歌曲'],ocr=False)
        self.assertFalse(r.press_coop(before,hit,'pick'))
        r.device.tap.assert_not_called()

    def test_live_vote_can_only_hit_its_observed_button(self):
        before=self.image('replay-frames/vote-before.png')
        r=self.runner(self.image('replay-frames/vote-next.png'))
        hit=self.vision.button(before,['不指定歌曲'],ocr=False)
        self.assertTrue(r.press_coop(before,hit,'pick'))
        r.device.tap.assert_called_once_with(hit[1],hit[2],hold_seconds=.045)
        r.device.age=1.
        self.assertFalse(r.press_coop(before,hit,'pick'))
        self.assertEqual(r.device.tap.call_count,1)

    def test_first_peer_enables_start_but_an_empty_fresh_room_cancels(self):
        recording = (self.root.parents[1] / '公开自由房双局' / 'free-easy-handoff-20261115-0115')
        with Image.open(recording / 'nav-0237.jpg') as image:
            before = image.convert('RGB')
        hit = self.vision.recognize_coop_recruitment(before)['hit']
        r = self.runner(before.copy())
        self.assertTrue(r.press_coop(before, hit, 'coop_recruitment_start'))
        r.device.tap.assert_called_once_with(hit[1], hit[2], hold_seconds=.045)
        after = before.copy()
        with Image.open(recording / 'nav-0100.jpg') as empty:
            # The peer left. The old bright button may persist for one frame.
            after.paste(empty.crop((325,110,515,325)), (325,110))
        r = self.runner(after)
        self.assertFalse(r.press_coop(before, hit, 'coop_recruitment_start'))
        r.device.tap.assert_not_called()

    def test_difficulty_cannot_hit_loading_screen(self):
        before=self.image('nav-0016.jpg')
        r=self.runner(self.image('nav-0017.jpg'))
        hit=self.vision.button(before,['协力EASY'],ocr=False)
        self.assertFalse(r.press_coop(before,hit,'difficulty'))
        r.device.tap.assert_not_called()


    def test_center_dialog_between_observation_and_press_rejects_unchanged_button(self):
        before=self.image('nav-0014.jpg')
        newer=before.copy()
        newer.paste('white',(580,310,700,390))
        r=self.runner(newer)
        hit=self.vision.button(before,['不指定歌曲'],ocr=False)
        self.assertFalse(r.press_coop(before,hit,'pick'))
        r.device.tap.assert_not_called()

    def ready_retry(self,frames,ages):
        before=self.image('replay-frames/prep-karma-easy.png')
        r=self.runner(before);items=iter(zip(frames,ages))
        def capture(timeout):
            image,age=next(items);r.device.frame_time=time.perf_counter()-age
            return image
        r.device.frame_fast.side_effect=capture
        hit=self.vision.button(before,['准备完毕'],ocr=False)
        return r,before,hit

    def test_stale_verified_ready_gets_one_fresh_frame_without_outer_navigation(self):
        image=self.image('replay-frames/prep-karma-easy.png')
        r,before,hit=self.ready_retry([image,image],[1.,0.])
        self.assertTrue(r.press_coop(before,hit,'start'))
        self.assertEqual(r.device.frame_fast.call_count,2)
        r.device.tap.assert_called_once_with(hit[1],hit[2],hold_seconds=.045)
        self.assertEqual((r.last_coop_press['reason'],r.last_coop_press['retries']),('fresh_verified',1))

    def test_same_room_layout_and_same_ready_button_with_changed_short_title_do_not_send(self):
        from pathlib import Path
        before=self.image('replay-frames/prep-karma-easy.png')
        changed=before.copy()
        xv=Path(__file__).parent/'验证/公开自由房双局/free-easy-20261115-002827/round-1-ready-observed.png'
        with Image.open(xv) as other:
            changed.paste(other.convert('RGB').crop((102,540,559,578)),(102,540))
        r,before,hit=self.ready_retry([before,changed],[1.,0.])
        self.assertFalse(r.press_coop(before,hit,'start'))
        r.device.tap.assert_not_called()

    def test_stale_ready_retry_never_clicks_cancel_changed_difficulty_or_loading(self):
        image=self.image('replay-frames/prep-karma-easy.png')
        for name in ('replay-frames/prep-karma-easy-ready.png','nav-0016.jpg','replay-frames/prep-karma-loading.png'):
            r,before,hit=self.ready_retry([image,self.image(name)],[1.,0.])
            self.assertFalse(r.press_coop(before,hit,'start'))
            r.device.tap.assert_not_called()
            self.assertNotEqual(r.last_coop_press['reason'],'frame_age_expired')

    def test_continually_stale_ready_is_bounded_and_distinguished_from_page_change(self):
        image=self.image('replay-frames/prep-karma-easy.png')
        r,before,hit=self.ready_retry([image]*3,[1.]*3)
        self.assertFalse(r.press_coop(before,hit,'start'))
        self.assertLessEqual(r.device.frame_fast.call_count,3)
        r.device.tap.assert_not_called()
        self.assertEqual(r.last_coop_press['reason'],'frame_age_expired')
        self.assertIn('verification_ms',r.last_coop_press)

    def test_short_capture_stall_can_recover_without_a_false_ready_delivery(self):
        from device import DeviceError
        image=self.image('replay-frames/prep-karma-easy.png')
        r,before,hit=self.ready_retry([image],[0.])
        r.device.frame_fast.side_effect=DeviceError('等待新视频帧超时')
        self.assertFalse(r.press_coop(before,hit,'start'))
        self.assertEqual(r.last_coop_press['reason'],'fresh_frame_wait_timeout')
        r.device.tap.assert_not_called()
        def recovered(timeout):r.device.frame_time=time.perf_counter();return image
        r.device.frame_fast.side_effect=recovered
        self.assertTrue(r.press_coop(before,hit,'start'))
        self.assertEqual(r.device.tap.call_count,1)
