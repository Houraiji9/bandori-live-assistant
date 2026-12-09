"""Refill speed and recovery in the first public room after a receipt."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image, ImageEnhance

import live_boost_refill as refill
from public_room_entry import PublicRoomEntry
from test_public_room_entry import Harness, LEGEND, VOTE, image
from vision import Vision

ROOT = Path(__file__).parent
MATCH = ROOT / 'tests/fixtures/coop-refill-match-20261125/matching.png'


class MatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision=Vision()
        cls.queued=ImageEnhance.Brightness(image(LEGEND)).enhance(.55)
        cls.queued.paste(image(MATCH),(366,155))

    def test_new_search_text_needs_both_title_and_body(self):
        entry=PublicRoomEntry(Harness(self.vision,[]),None)
        with patch.object(self.vision,'_run_ocr',side_effect=AssertionError('caption should suffice')):
            self.assertTrue(entry.matching(entry._bgr(self.queued)))
            for box in [(419,176,510,209),(554,240,710,273)]:
                unknown=self.queued.copy()
                unknown.paste('white',box)
                self.assertFalse(entry.matching(entry._bgr(unknown)))

    def test_delayed_match_and_unknown_transition_handoff_without_new_tap(self):
        blank = Image.new('RGB',(1280,720),'black')
        vote = image(VOTE)
        h=Harness(self.vision,[self.queued, blank, blank, vote])
        with tempfile.TemporaryDirectory() as folder:
            h.run_directory=Path(folder)
            entry=PublicRoomEntry(h, image(LEGEND))
            times=iter((0., 1., 1., 26., 35., 49.))
            with patch('public_room_entry.time.monotonic',side_effect=lambda:next(times)):
                entry.verify_room_entry('not entered',confirm_point=(1050,650))
            self.assertTrue((h.run_directory/'匹配等待画面.png').is_file())
        self.assertIs(entry.entered_image,vote)
        self.assertEqual(h.device.taps,[])


class RefillFastPathTests(unittest.TestCase):
    def stage(self, name):
        frame=Image.new('RGB',(1280,720),'#606060')
        y=110 if name=='entry' else 52
        frame.paste('white',(332,y,947,720-y))
        root=ROOT/'presets/cn/refill'
        parts=[('entry',355,129)] if name=='entry' else [('star-options',355,77),('star-cancel',518,566)]
        for file,x,y in parts:
            frame.paste(image(root/(file+'.png')),(x,y))
        return np.array(frame)

    def test_known_controls_skip_ocr_but_changed_price_or_quantity_falls_back(self):
        vision=Mock()
        vision._run_ocr.return_value=[]
        self.assertEqual(refill.classify_refill_modal(vision,self.stage('entry'))['kind'],'entry')
        star=self.stage('star')
        self.assertEqual(refill.classify_refill_modal(vision,star)['star100_pt'],(802,355))
        vision._run_ocr.assert_not_called()
        for x,y in [(817,371),(548,374),(815,224),(637,605)]:
            bad=star.copy()
            cv2.rectangle(bad,(x-4,y-6),(x+4,y+6),(255,255,255),-1)
            self.assertIsNone(refill.classify_refill_modal(vision,bad))
        self.assertEqual(vision._run_ocr.call_count,4)

    def test_old_frame_after_tap_requires_current_png(self):
        class Runner:
            def frame_latest(self,**kw):return 'before', 14., True
        r=Runner()
        r.wait=Mock();r.foreground=Mock();r.frame=Mock(return_value='after')
        r.vision=Mock();r._refill_last_input=15.
        with patch('live_boost_refill.time.perf_counter',return_value=15.1):
            self.assertEqual(refill._capture_rgb(r)[0],'after')
        r.frame.assert_called_once_with(fast=False)
