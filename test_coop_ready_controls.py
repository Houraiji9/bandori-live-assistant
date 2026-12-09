"""Preparation controls from real recordings plus bounded frame sequences."""
from pathlib import Path
import unittest
from PIL import Image
from coop_ready_controls import (
    difficulty_action, performance_3d_action, ReadyClickVerifier,
)


class FakeVision:
    def __init__(self, hits): self.hits = hits
    def button(self, frame, names, ocr=True):
        assert ocr is False
        return next((self.hits[n] for n in names if n in self.hits), None)


HIT = ('control', 600, 570, .99)


class ReadyControlsTests(unittest.TestCase):
    def test_session_attempt_and_visible_cross_round_correction(self):
        from coop_ready_controls import should_attempt_difficulty
        self.assertTrue(should_attempt_difficulty(False,None,'expert'))
        self.assertFalse(should_attempt_difficulty(True,None,'expert'))
        self.assertFalse(should_attempt_difficulty(True,'expert','expert'))
        self.assertTrue(should_attempt_difficulty(True,'hard','expert'))

    def test_original_first_round_three_taps(self):
        v=FakeVision({'协力难度界面':HIT,'协力HARD':HIT})
        a=difficulty_action(v,None,'hard')
        self.assertEqual((a.status,a.taps,a.interval),('select',3,.05))

    def test_no_generic_difficulty_or_off_page_click(self):
        self.assertEqual(difficulty_action(FakeVision({'HARD':HIT}),None,'hard').taps,0)
        self.assertEqual(difficulty_action(FakeVision({'协力难度界面':HIT}),None,'hard').status,'unavailable')

    def test_3d_only_explicit_on_and_no_cut_in_guess(self):
        for name in ('3D演奏','3D演奏2'):
            self.assertEqual(performance_3d_action(FakeVision({'协力难度界面':HIT,name:HIT}),None).status,'turn_off')
        for hits,status in [({'3doff':HIT},'off'),({'3D Cut in模式':HIT},'unknown'),
                            ({'3doff':HIT,'3D演奏':HIT},'ambiguous')]:
            a=performance_3d_action(FakeVision({'协力难度界面':HIT,**hits}),None)
            self.assertEqual((a.status,a.taps),(status,0))

    def test_ready_visible_retries_only_exact_current_page(self):
        c=ReadyClickVerifier();v=FakeVision({'准备完毕':HIT,'协力难度界面':HIT})
        self.assertEqual(c.observe(v,None,0).status,'not_clicked')
        c.mark_clicked()
        self.assertEqual(c.observe(v,None,0).status,'retry')
        self.assertEqual(c.observe(FakeVision({'准备完毕':HIT}),None,.1).status,'waiting')

    def test_verified_click_accepts_first_missing_sample_and_throttles_rechecks(self):
        c=ReadyClickVerifier();c.mark_clicked();v=FakeVision({})
        self.assertEqual([c.observe(v,None,t).status for t in (0,.01,.1,.2)],
                         ['delivered','waiting_sample','delivered','delivered'])

    def test_ready_reappearance_resets_absence(self):
        c=ReadyClickVerifier();c.mark_clicked()
        absent=FakeVision({});visible=FakeVision({'准备完毕':HIT,'协力难度界面':HIT})
        self.assertEqual([c.observe(v,None,t).status for v,t in
                         [(absent,0),(absent,.1),(visible,.2),(absent,.3),(absent,.4),(absent,.5)]],
                         ['delivered','delivered','retry','delivered','delivered','delivered'])

    def test_real_recorded_footer_cut_in_is_not_performance_3d(self):
        from vision import Vision
        root=Path(__file__).parent/'tests/fixtures/coop_ready_footer'
        v=Vision()
        for n in (258,259,260,267,268,269):
            with self.subTest(frame=n):
                with Image.open(root/('ready-%04d.png'%n)) as src:
                    frame=Image.new('RGB',(1280,720),'white');frame.paste(src.convert('RGB'),(0,530))
                self.assertEqual(performance_3d_action(v,frame).status,'unknown')
                # The first sample is the click animation before Cancel is
                # identifiable. Later cancel controls must prevent selection.
                if n != 258:
                    self.assertEqual(difficulty_action(v,frame,'easy').status,'already_ready')


if __name__=='__main__':unittest.main()
