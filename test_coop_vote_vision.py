"""Observed multiplayer voting/preparation evidence, without device access."""
from pathlib import Path
import unittest
from PIL import Image
from vision import Vision
from selection import selected_song_on_list
from types import SimpleNamespace
from test_navigation import Options,make_runner,EndScenario


class ObservedCoopVoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=Path(__file__).parent/'验证'/'传说房EXIST实测'/'legend-exist-20261115063136'
        cls.vision=Vision()

    def image(self,name):
        with Image.open(self.root/name) as image:return image.convert('RGB')

    def test_generic_pink_row_reader_without_song_specific_template(self):
        vision=self.vision
        template=vision.buttons.pop('选中歌曲325')
        try:
            result=selected_song_on_list(self.image('nav-0007.jpg'),vision,[325,672])
            self.assertEqual(result[0],325)
            self.assertGreater(result[1],.92)
        finally:vision.buttons['选中歌曲325']=template

    def test_band_disagreement_and_unknown_title_do_not_confirm(self):
        vision=Vision()
        for words in ([('EXIST',.5,.4,.99),('wrong band',.5,.7,.99)],
                      [('UNKNOWN SONG',.5,.4,.99),('RAISE A SUILEN',.5,.7,.99)]):
            vision._coop_vote_cache=None
            vision._run_ocr=lambda image,words=words:words
            self.assertIsNone(vision.recognize_coop_vote(self.image('nav-0007.jpg')))

    def test_non_voting_screen_never_reads_a_song_row(self):
        vision=Vision()
        vision._run_ocr=lambda image: (_ for _ in ()).throw(AssertionError('unexpected OCR'))
        self.assertIsNone(vision.recognize_coop_vote(self.image('room-legend-selected.png')))

    def test_observed_expert_marker_is_bottom_personal_difficulty(self):
        vision=self.vision;image=self.image('nav-0019.jpg')
        self.assertIsNotNone(vision.button(image,['协力expert已选中'],ocr=False))
        # Leave all player EXPERT badges intact while removing our own control.
        image.paste('white',(820,540,895,610))
        self.assertIsNone(vision.button(image,['协力expert已选中'],ocr=False))

    def test_preparation_title_and_level_are_read_from_own_bottom_panel(self):
        vision=self.vision;image=self.image('nav-0019.jpg')
        result=vision.recognize_coop_preparation(image)
        self.assertEqual((result['song_id'],result['difficulty'],result['level']),(672,'expert',26))
        # Teammate cards may change; they are outside identity OCR and its cache.
        image.paste('black',(100,10,1180,525))
        original=vision._run_ocr
        vision._run_ocr=lambda image: (_ for _ in ()).throw(AssertionError('cached panel must not OCR again'))
        try:self.assertEqual(vision.recognize_coop_preparation(image),result)
        finally:vision._run_ocr=original

    def test_preparation_unknown_title_or_wrong_level_is_rejected(self):
        vision=Vision()
        vision._coop_title_templates=None  # Exercise deliberately conflicting OCR.
        vision._read_coop_japanese_title=lambda image:None
        vision._read_coop_short_title=lambda image:None
        for words in ([('HOWLING AMBITION',.3,.3,.99),('Lv.25',.1,.8,.99)],
                      [('UNKNOWN',.3,.3,.99),('Lv.26',.1,.8,.99)]):
            vision._coop_preparation_cache=None
            vision._run_ocr=lambda image,words=words:words
            self.assertIsNone(vision.recognize_coop_preparation(self.image('nav-0019.jpg')))

    def test_real_short_japanese_title_is_exactly_identified_with_level(self):
        path=self.root.parent.parent/'自由房不指定歌曲实测'/'free-easy-20261115T065156'/'nav-0016.jpg'
        with Image.open(path) as image:image=image.convert('RGB')
        result=self.vision.recognize_coop_preparation(image)
        self.assertEqual((result['song_id'],result['difficulty'],result['level']),(14,'expert',26))
        self.assertGreater(result['score'],.96)
        image.paste('white',(102,540,559,578))
        self.assertIsNone(self.vision.recognize_coop_preparation(image))

    def replay_image(self,name):
        path=self.root.parent.parent/'自由房不指定歌曲实测'/'free-easy-20261115T065156'/'replay-frames'/name
        with Image.open(path) as image:return image.convert('RGB')

    def test_real_easy_and_already_ready_frames_keep_id14_and_lv6(self):
        for name,already_ready in (('prep-karma-easy.png',False),('prep-karma-easy-ready.png',True)):
            image=self.replay_image(name)
            result=self.vision.recognize_coop_preparation(image)
            self.assertEqual((result['song_id'],result['difficulty'],result['level']),(14,'easy',6))
            self.assertEqual(bool(self.vision.button(image,['协力本方已准备'],ocr=False)),already_ready)
        self.assertIsNone(self.vision.recognize_coop_preparation(self.replay_image('prep-karma-loading.png')))

    def test_real_ready_frame_can_resume_without_clicking_cancel(self):
        image=self.replay_image('prep-karma-easy-ready.png')
        vision=self.vision;vision.recognize_coop_preparation(image)
        runner=make_runner(Options(mode='协力',diff='easy'),[image,self.replay_image('frame-007290.jpg')])
        runner.vision=vision
        runner.book=SimpleNamespace(search=lambda text:[SimpleNamespace(id=1,title='test'),SimpleNamespace(id=14,title='カルマ')],
                                    difficulties=lambda sid:['easy','expert'])
        with self.assertRaises(EndScenario):runner.navigate()
        self.assertEqual(runner.presses,[])
        self.assertEqual(runner.played,[14])

    def test_wrong_hue_or_multiple_selected_controls_are_rejected(self):
        image=self.replay_image('prep-karma-easy.png')
        wrong=image.copy();wrong.paste((255,0,0),(580,549,624,585))
        self.assertIsNone(self.vision.coop_personal_difficulty(wrong))
        multiple=image.copy();multiple.paste((0,255,0),(664,549,708,585))
        self.assertIsNone(self.vision.coop_personal_difficulty(multiple))

    def test_confident_title_and_level_fast_path_needs_no_text_detection(self):
        vision=Vision()
        vision._run_ocr=lambda image: (_ for _ in ()).throw(AssertionError('full detection must not run'))
        for image,sid in ((self.replay_image('prep-karma-easy.png'),14),(self.image('nav-0019.jpg'),672)):
            self.assertEqual(vision.recognize_coop_preparation(image)['song_id'],sid)

    def test_confident_wrong_level_cannot_fall_back_to_guessing(self):
        vision=Vision()
        vision._read_coop_japanese_title=lambda image:('HOWLING AMBITION',.99)
        vision._read_coop_level_line=lambda image:(25,.99)
        vision._run_ocr=lambda image: (_ for _ in ()).throw(AssertionError('conflicting level must reject'))
        self.assertIsNone(vision.recognize_coop_preparation(self.image('nav-0019.jpg')))

    def hard_run_images(self,start=10):
        root=self.root.parent.parent/'传说房不指定歌曲实测'/'legend-hard-20261115T072220'
        images=[]
        for index in range(start,22):
            with Image.open(root/('nav-%04d.jpg'%index)) as image:images.append(image.convert('RGB'))
        return images

    def hard_runner(self,images,vision):
        # Identity still uses production cropped recognizers. These captured
        # screens contain no dialogs; avoid unrelated full-screen OCR here.
        vision.texts=lambda image:[]
        runner=make_runner(Options(mode='协力',diff='hard'),images);runner.vision=vision
        runner.book=SimpleNamespace(search=lambda text:[SimpleNamespace(id=1,title='test'),SimpleNamespace(id=49,title='天体観測')],
                                    difficulties=lambda sid:['easy','normal','hard','expert'])
        return runner

    def test_real_hard_ready_disabled_controls_keep_song_through_loading(self):
        for start,expected_clicks in ((10,['准备完毕']),(12,[])):
            images=self.hard_run_images(start);runner=self.hard_runner(images,Vision())
            with self.assertRaises(EndScenario):runner.navigate()
            self.assertEqual(runner.presses,expected_clicks)
            self.assertEqual(runner.played,[49])

    def test_locked_title_survives_transient_reader_failure_only_when_visually_same(self):
        images=self.hard_run_images();unreadable=images[1]
        class TransientVision(Vision):
            def recognize_coop_preparation(self,image):
                return None if image is unreadable else super().recognize_coop_preparation(image)
        runner=self.hard_runner(images,TransientVision())
        with self.assertRaises(EndScenario):runner.navigate()
        self.assertEqual(runner.played,[49])
        self.assertTrue(any('保留同一曲目和难度' in line for line in runner.logs))
        # Same cancel control and HARD circle cannot preserve a changed title.
        changed=unreadable.copy();changed.paste('white',(102,540,559,609))
        class ChangedVision(Vision):
            def recognize_coop_preparation(self,image):
                return None if image is changed else super().recognize_coop_preparation(image)
        runner=self.hard_runner([images[0],changed,images[-1]],ChangedVision())
        with self.assertRaises(RuntimeError):runner.navigate()
        self.assertEqual(runner.played,[])

    def test_formal_convoy_uses_real_private_preparation_and_track(self):
        root=self.root.parent.parent/'私人房不指定歌曲实测'/'private-hard-20261115T072912'
        vision=Vision();vision.texts=lambda image:[]
        images=[]
        for index in (40,41,42,52):
            with Image.open(root/('nav-%04d.jpg'%index)) as image:images.append(image.convert('RGB'))
        runner=make_runner(Options(mode='车队',diff='hard',auto_song=True),images)
        runner.vision=vision
        runner.book=SimpleNamespace(search=lambda text:[SimpleNamespace(id=1,title='test'),SimpleNamespace(id=453,title='Dear Gleam')],
                                    difficulties=lambda sid:['easy','normal','hard','expert'])
        with self.assertRaises(EndScenario):runner.navigate()
        self.assertEqual(runner.played,[453])
        self.assertTrue(any('车队房间实际歌曲' in line for line in runner.logs))
        self.assertFalse(any('协力房间实际歌曲' in line for line in runner.logs))

    def test_all_four_personal_difficulty_controls_are_narrowly_matched(self):
        image=self.image('nav-0019.jpg')
        for name in ('EASY','NORMAL','HARD','EXPERT'):
            hit=self.vision.button(image,['协力'+name],ocr=False)
            self.assertIsNotNone(hit)
            self.assertTrue(.44<hit[1]<.70 and .81<hit[2]<.85)

    def test_real_expert_page_requests_easy_before_any_ready_click(self):
        image=self.image('nav-0019.jpg');vision=self.vision
        for difficulty in ('easy','normal','hard','expert'):
            runner=make_runner(Options(mode='协力',diff=difficulty,song=325),[image])
            runner.vision=vision
            runner.book=SimpleNamespace(search=lambda text:[SimpleNamespace(id=325,title='EXIST'),SimpleNamespace(id=672,title='HOWLING AMBITION')],
                                        difficulties=lambda sid:['easy','normal','hard','expert'])
            with self.assertRaises(EndScenario):runner.navigate()
            self.assertEqual(runner.presses,['准备完毕'] if difficulty=='expert' else ['协力'+difficulty.upper()])
            self.assertEqual(runner.played,[])


if __name__=='__main__':unittest.main()
