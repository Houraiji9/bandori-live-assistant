import tempfile
import unittest
from pathlib import Path
import numpy as np
from PIL import Image
from vision import Vision, NoteDetector

class VisionTest(unittest.TestCase):
    def test_life_zero_detector_requires_title_message_and_all_buttons(self):
        panel=Path(__file__).parent/'presets/cn/failed/live-failed.png'
        with Image.open(panel) as crop:
            frame=Image.new('RGB',(1280,720),'#273344')
            frame.paste(crop,(194,204))
        self.assertTrue(self.v.play_failed(frame))
        self.assertTrue(self.v.play_failed(frame.resize((960,540))))
        for box in [(213,226,387,270),(438,314,841,396),(260,416,1021,486)]:
            altered=frame.copy()
            altered.paste('white',box)
            self.assertFalse(self.v.play_failed(altered))

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.v=Vision(Path(self.tmp.name)/'missing','cn',Path(self.tmp.name)/'custom')
        self.v.texts=lambda image: []
        self.rng=np.random.default_rng(42)
        self.im=np.zeros((240,400,3),dtype=np.uint8)
        self.im[80:120,150:230]=self.rng.integers(0,256,(40,80,3),dtype=np.uint8)
    def tearDown(self):self.tmp.cleanup()
    def test_button_record_and_match(self):
        self.v.record_button(self.im,'开始演出',(.375,1/3,.575,.5))
        name,x,y,score=self.v.button(self.im,['开始演出'])
        self.assertEqual(name,'开始演出');self.assertAlmostEqual(x,.475,places=2)
        self.assertAlmostEqual(y,100/240,places=2);self.assertGreater(score,.99)
        self.assertIsNone(self.v.button(np.zeros_like(self.im),['开始演出']))
    def test_song_record_and_match(self):
        self.v.record_song(self.im,123,(.375,1/3,.575,.5))
        self.assertEqual(self.v.song(self.im)[0],123)
    def test_ocr_fallback(self):
        self.v.texts=lambda image:[('确定',.6,.7,.96)]
        self.assertEqual(self.v.button(self.im,['ok']),('ok',.6,.7,.96))
    def test_static_does_not_trigger_then_moving_note(self):
        d=NoteDetector([.5],.7,.5)
        frame=np.zeros((200,300,3),dtype=np.uint8)
        frame[137:143,145:155]=80
        for _ in range(20):self.assertFalse(d.feed(frame))
        first=frame.copy();first[135:141,145:155]=255
        second=frame.copy();second[139:145,145:155]=255
        self.assertFalse(d.feed(first));self.assertTrue(d.feed(second))
        self.assertFalse(d.feed(second))
    def test_flash_and_static_initial_note_do_not_trigger(self):
        d=NoteDetector([.5],.7,.5)
        frame=np.zeros((200,300,3),dtype=np.uint8)
        for _ in range(7):self.assertFalse(d.feed(frame))
        flash=np.full_like(frame,255)
        for _ in range(10):self.assertFalse(d.feed(flash))
    def test_scaled_button_fast_path(self):
        self.v.record_button(self.im,'mybutton',(.375,1/3,.575,.5))
        enlarged=Image.fromarray(self.im).resize((800,480))
        self.assertEqual(self.v.button(enlarged,['mybutton'],ocr=False)[0],'mybutton')
    def test_pause_never_uses_ocr(self):
        def forbidden(image):raise AssertionError('OCR must not run')
        self.v.texts=forbidden
        self.assertIsNone(self.v.button(np.zeros((720,1280,3),dtype=np.uint8),['pause']))
    def test_same_frame_ocr_cached(self):
        import vision
        original=Vision._run_ocr
        calls=[]
        Vision._run_ocr=lambda self,image: calls.append(1) or [('ok',.5,.5,.99)]
        try:
            v=Vision(Path(self.tmp.name)/'missing','cn',Path(self.tmp.name)/'other')
            self.assertEqual(v.texts(self.im),v.texts(self.im.copy()))
            self.assertEqual(len(calls),1)
        finally:Vision._run_ocr=original
    def test_letterbox_proposal_and_coordinate_mapping(self):
        im=np.zeros((720,1600,3),dtype=np.uint8)
        im[:,160:1440]=100
        box=self.v.detect_content_box(im)
        self.assertEqual(box,(.1,0.,.9,1.))
        self.v.calibrate_content(box)
        self.assertEqual(self.v._to_screen(.5,.5),(.5,.5))
        self.assertIsNone(self.v.detect_content_box(np.zeros_like(im)))
    def test_multiple_song_titles_refused(self):
        self.v._titles={'alpha':{1},'bravo':{2}}
        self.v.texts=lambda image:[('alpha',.3,.4,.99),('bravo',.3,.6,.99)]
        self.assertIsNone(self.v.song(self.im))
    def test_repeated_button_labels_refused(self):
        self.v.texts=lambda image:[('ROOM',.2,.4,.99),('ROOM',.8,.4,.99)]
        self.assertIsNone(self.v.button(self.im,['ROOM']))
    def test_different_button_names_obey_priority(self):
        self.v.texts=lambda image:[('ROOM',.2,.4,.99),('确定',.8,.4,.99)]
        self.assertEqual(self.v.button(self.im,['ok','ROOM'])[0],'ok')
        self.assertEqual(self.v.button(self.im,['ROOM','ok'])[0],'ROOM')
    def test_engine_pause_names_have_templates(self):
        for name in ('暂停按钮','协力暂停','组曲暂停'):
            self.assertIn(name,self.v.available_buttons)
    def test_authorized_practice_captures_when_available(self):
        root=Path(__file__).parent/'tmp/practice'
        samples=[('排练现状.png',['暂停按钮']),('排练暂停.png',['中断','继续']),
                 ('演出模式页.png',['排练开始']),('选歌界面.png',['演出入口'])]
        if not all((root/f).exists() for f,_ in samples):
            self.skipTest('Local authorized captures are not distributed')
        for filename,names in samples:
            hit=self.v.button(root/filename,names,ocr=False)
            self.assertIsNotNone(hit,filename)
            self.assertEqual(hit[0],names[0])
    def test_sync_perspective_bar_predicts_judgment(self):
        from vision import SyncDetector
        import cv2
        detector=SyncDetector([.2692],.821)
        target=None
        for i in range(5):
            stamp=100+i*.03;yn=.65+1.1*i*.03
            frame=np.zeros((720,1280,3),dtype=np.uint8)
            factor=(yn-.035)/(.821-.035)
            cx=round((.5+(.2692-.5)*factor)*1280)
            cy=round(yn*720);half=round(80*factor)
            cv2.rectangle(frame,(cx-half,cy-2),(cx+half,cy+2),(0,255,255),-1)
            predicted=detector.feed_at(frame,stamp)
            if predicted is not None:target=predicted;break
        self.assertIsNotNone(target)
        self.assertAlmostEqual(target,100+(.821-.65)/1.1,delta=.006)
    def test_sync_static_and_flash_do_not_trigger(self):
        from vision import SyncDetector
        frame=np.zeros((720,1280,3),dtype=np.uint8)
        frame[490:495,500:650]=(0,255,255)
        detector=SyncDetector([.5],.821)
        for i in range(8):self.assertIsNone(detector.feed_at(frame,100+i*.03))
        for i in range(8):self.assertIsNone(detector.feed_at(np.full_like(frame,255),101+i*.03))
    def test_sync_fast_notes_with_duplicate_decoded_frames(self):
        from vision import SyncDetector
        import cv2
        detector=SyncDetector([.3846],.821)
        hit=None
        for i,yn in enumerate((.4,.55,.7)):
            frame=np.zeros((720,1280,3),dtype=np.uint8)
            factor=(yn-.035)/(.821-.035)
            cx=round((.5+(.3846-.5)*factor)*1280)
            cy=round(yn*720);half=round(80*factor)
            cv2.rectangle(frame,(cx-half,cy-2),(cx+half,cy+2),(0,255,255),-1)
            for repeat in range(3):
                result=detector.feed_at(frame,100+i*.03+repeat*.005)
                if result is not None:hit=result
        self.assertIsNotNone(hit)
        self.assertAlmostEqual(hit,100+(.821-.4)/5,delta=.006)
    def test_recorded_first_note_crossing_when_available(self):
        from vision import SyncDetector
        path=Path(__file__).parent/'tmp/practice/sync_2.npz'
        if not path.exists():self.skipTest('Authorized local video is not distributed')
        data=np.load(path);times=data['times'];detector=SyncDetector([.3846],.821)
        prediction=None;emitted=None
        for frame,stamp in zip(data['frames'],times):
            prediction=detector.feed_at(frame,float(stamp))
            if prediction is not None:
                emitted=float(stamp-times[0]);prediction-=times[0];break
        self.assertIsNotNone(prediction)
        self.assertGreaterEqual(prediction,4.860)
        self.assertLessEqual(prediction,4.891)
        self.assertLess(emitted,prediction)
    def test_cached_strip_pixels_match_every_original_integer_interval(self):
        from vision import SyncDetector
        detector = SyncDetector([.035, .5, .965], .821)
        for width, height in ((641, 359), (1280, 720), (320, 181)):
            strips = detector._lane_strips(width, height)
            self.assertIs(strips, detector._lane_strips(width, height))
            for endpoint, (rows, centers, widths, columns, valid) in zip(detector.lanes, strips):
                for index, row in enumerate(rows):
                    factor = (int(row)/height-.035)/(.821-.035)
                    center = round((.5+(endpoint-.5)*factor)*width)
                    radius = max(4, round(width*.032*factor))
                    expected = range(max(0, center-radius), min(width, center+radius+1))
                    self.assertEqual(centers[index], center)
                    self.assertEqual(widths[index], len(expected))
                    self.assertEqual(list(columns[index][valid[index]]), list(expected))

    def test_sync_sensitivity_changes_dim_bar_detection(self):
        from vision import SyncDetector
        frame=np.zeros((720,1280,3),dtype=np.uint8)
        frame[430:435,590:690]=(0,175,175)
        self.assertEqual(SyncDetector([.5],.821,sensitivity=0).candidates(frame),[])
        self.assertTrue(SyncDetector([.5],.821,sensitivity=1).candidates(frame))
    def test_sync_detect_y_changes_observation_band(self):
        from vision import SyncDetector
        default=SyncDetector([.5],.821,detect_y=.795)
        earlier=SyncDetector([.5],.821,detect_y=.65)
        self.assertAlmostEqual(default.observation_band[0],.821*.55)
        self.assertLess(earlier.observation_band[0],default.observation_band[0])
        delayed=SyncDetector([.5],.821,detect_y=.95)
        normal_hit=late_hit=None
        for i in range(5):
            yn=.65+1.1*i*.03
            frame=np.zeros((720,1280,3),dtype=np.uint8)
            frame[round(yn*720)-2:round(yn*720)+3,570:710]=(0,255,255)
            n=default.feed_at(frame,100+i*.03)
            l=delayed.feed_at(frame,100+i*.03)
            if n is not None:normal_hit=n
            if l is not None:late_hit=l
        self.assertIsNotNone(normal_hit)
        self.assertIsNone(late_hit)
    def test_bad_crop(self):
        with self.assertRaises(ValueError):self.v.record_button(self.im,'../bad',(0,0,1,1))

if __name__=='__main__':unittest.main()
