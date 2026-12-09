import tempfile,threading,unittest
import numpy as np
import cv2
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from PIL import Image
from engine import Options
from practice_streak import run_streak,PracticeReader
from vision import Vision

class Device:
    phone=False
    def __init__(self,results):self.results=results;self.index=-1;self.state='prepared';self.taps=[]
    def frame(self):return Image.new('RGB',(1280,720))
    def tap(self,x,y):
        self.taps.append(x)
        if x==1:self.state='playing';self.index+=1
        elif x==2:self.state='detail'
        elif x==3:self.state='prepared'
    def release(self):pass

class Reader:
    device=None
    def __init__(self,vision):pass
    def bind_target(self,frame):pass
    def same_target(self,frame,result=False):return True
    def stable_panel(self,frame):return np.zeros((10,10),dtype='uint8')
    def prepared_target(self,frame,book,options):return self.device.state=='prepared'
    def hit(self,frame,name):
        expected={'start':('prepared',1),'next':('overview',2),'again':('detail',3)}
        pair=expected.get(name)
        return (name,pair[1],.5,1.) if pair and self.device.state==pair[0] else None
    def result(self,frame):
        return {'ap':self.device.results[self.device.index],'counts':None} if self.device.state=='detail' else None

class Runner:
    def __init__(self,device,*args):self.device=device
    def run(self):self.device.state='overview'

class Game:
    package='test'
    def current_foreground(self):return 'test'

class StreakTest(unittest.TestCase):
    def test_late_reward_is_cleared_before_claim_and_fresh_again(self):
        class PopupDevice(Device):
            def __init__(self):super().__init__([True,True]);self.popup=None;self.closed=[]
            def frame(self):
                image=super().frame()
                if self.popup:image.info['popup']=self.popup
                return image
            def tap(self,x,y):
                if self.popup:
                    self.closed.append(self.popup[0]);self.popup=None;return
                super().tap(x,y)
        device=PopupDevice()
        class LateReader(Reader):
            result_reads=0
            def result(self,image):
                result=super().result(image)
                if result:
                    self.result_reads+=1
                    if self.result_reads==4:device.popup=('计数前奖励',(640,620))
                return result
        LateReader.device=device
        def recorded(payload):
            self.assertIsNone(device.popup)
            if payload['round']==1:device.popup=('再次排练前奖励',(640,620))
        vision=SimpleNamespace(_prepare=lambda image:image,_to_screen=lambda x,y:(x,y))
        with tempfile.TemporaryDirectory() as folder,patch('practice_streak.PracticeReader',LateReader),patch('practice_streak.Runner',Runner),patch('settlement_popups.settlement_popup_scan',side_effect=lambda image:image.info.get('popup')):
            result=run_streak(device,None,vision,Game(),Options(settle=0),threading.Event(),lambda text:None,lambda:0,2,folder,recorded)
        self.assertEqual(result['status'],'complete')
        self.assertEqual(device.closed,['计数前奖励','再次排练前奖励'])
        self.assertEqual(device.taps.count(1),2);self.assertEqual(device.taps.count(3),1)

    def test_non_ap_stops_acceptance_before_another_start(self):
        device=Device([True,False,True,True]);Reader.device=device
        stop=threading.Event();events=[];options=Options(settle=0)
        with tempfile.TemporaryDirectory() as td,patch('practice_streak.PracticeReader',Reader),patch('practice_streak.Runner',Runner):
            result=run_streak(device,None,None,Game(),options,stop,lambda s:None,lambda:0,2,td,events.append)
            self.assertEqual(result['status'],'needs_fix')
            self.assertEqual([e['streak'] for e in events],[1,0])
            self.assertEqual(device.state,'detail')
            self.assertEqual(len(list(Path(td).glob('round_*.png'))),2)
            self.assertEqual(device.taps.count(3),1)
    def test_changed_target_blocks_before_start(self):
        device=Device([True]);Reader.device=device
        class ChangedReader(Reader):
            def same_target(self,frame,result=False):return False
        with tempfile.TemporaryDirectory() as td,patch('practice_streak.PracticeReader',ChangedReader):
            with self.assertRaises(RuntimeError):
                run_streak(device,None,None,Game(),Options(),threading.Event(),lambda s:None,lambda:0,1,td,None)
        self.assertFalse(device.taps)
    def test_invalid_mode_fails_before_tap(self):
        device=Device([True]);options=Options(region='jp')
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):run_streak(device,None,None,Game(),options,threading.Event(),print,lambda:0,1,td,None)
        self.assertFalse(device.taps)
    def test_real_authorized_result_if_available(self):
        root=Path(__file__).parent/'tmp/783-ap/round01'
        if not (root/'result.png').exists():self.skipTest('Local real capture not distributed')
        with tempfile.TemporaryDirectory() as td:
            v=Vision(Path(td),'cn',Path(td)/'custom');r=PracticeReader(v)
            r.bind_target(Image.open(root/'practice.png'))
            self.assertTrue(r.same_target(Image.open(root/'practice.png')))
            self.assertTrue(r.same_target(Image.open(root/'overview.png'),True))
            self.assertTrue(r.same_target(Image.open(root/'result.png'),True))
            proof=r.result(Image.open(root/'result.png'))
            self.assertTrue(proof['ap'])
            self.assertEqual(proof['counts'],dict(perfect=819,great=0,good=0,bad=0,miss=0))
            self.assertEqual(proof['max_combo'],819)
            self.assertIsNone(r.result(Image.open(root/'overview.png')))
            self.assertTrue(r.hit(Image.open(root/'practice.png'),'start'))
            ordinary=np.array(Image.open(root/'result.png').convert('RGB'))
            ordinary[486:548,760:1120]=255
            self.assertIsNone(r.result(ordinary))
            changed=np.array(Image.open(root/'practice.png').convert('RGB'))
            changed[540:578,215:970]=255
            cv2.putText(changed,'ANOTHER SONG',(225,568),cv2.FONT_HERSHEY_SIMPLEX,.8,(40,40,40),2)
            self.assertFalse(r.same_target(changed))

    def test_partial_non_ap_keeps_proved_counts_and_unknowns(self):
        path=Path(__file__).parent/'tmp/783-ap/round01/result.png'
        if not path.exists():self.skipTest('Local capture unavailable')
        with tempfile.TemporaryDirectory() as td:
            reader=PracticeReader(Vision(Path(td),'cn',Path(td)/'custom'))
            image=np.array(Image.open(path).convert('RGB'))
            image[430:478,950:1170]=255  # Remove AP badge only.
            image[320:354,846:930]=255  # Unreadable GREAT is not zero.
            image[400:434,846:930]=255  # Unreadable BAD is not zero.
            image[440:474,846:930]=255
            cv2.putText(image,'0001',(849,466),cv2.FONT_HERSHEY_SIMPLEX,.6,(60,60,60),1)
            with patch.object(reader.numbers,'number',side_effect=[818,None,0,None,1,532]):
                proof=reader.result(image)
            self.assertFalse(proof['ap'])
            self.assertEqual(proof['counts'],dict(perfect=818,great=None,good=0,bad=None,miss=1))
            self.assertEqual(proof['max_combo'],532)

    def test_ap_unknown_perfect_and_combo_are_not_filled_with_zero(self):
        path=Path(__file__).parent/'tmp/783-ap/round01/result.png'
        if not path.exists():self.skipTest('Local capture unavailable')
        with tempfile.TemporaryDirectory() as td:
            reader=PracticeReader(Vision(Path(td),'cn',Path(td)/'custom'))
            with patch.object(reader.numbers,'number',return_value=None):
                proof=reader.result(Image.open(path))
            self.assertTrue(proof['ap'])  # Explicit badge plus four proved zero glyphs.
            self.assertIsNone(proof['counts']['perfect'])
            self.assertIsNone(proof['max_combo'])
            self.assertEqual(proof['counts']['miss'],0)

class RealEasyRehearsalRegression(unittest.TestCase):
    def test_recorded_easy_overview_advances_once_and_reads_196_ap(self):
        root=next(Path(__file__).parent.rglob('gate-rehearsal-1794732783693'))
        prepared=Image.open(root/'prepared.png').convert('RGB')
        overview=Image.open(root/'last.png').convert('RGB')
        detail=Image.open(root/'actual-judgments.png').convert('RGB')
        with tempfile.TemporaryDirectory() as td:
            reader=PracticeReader(Vision(Path(td),'cn',Path(td)/'custom'))
            reader.bind_target(prepared)
            self.assertTrue(reader.same_target(overview,True))
            self.assertTrue(reader.same_target(detail,True))
            self.assertIsNotNone(reader.hit(overview,'next'))
            self.assertIsNone(reader.result(overview))
            proof=reader.result(detail)
            self.assertEqual(proof['counts'],dict(perfect=196,great=0,good=0,bad=0,miss=0))
            self.assertEqual(proof['max_combo'],196);self.assertTrue(proof['ap'])
            wrong=np.array(overview);wrong[18:59,215:970]=255
            cv2.putText(wrong,'ANOTHER SONG',(225,49),cv2.FONT_HERSHEY_SIMPLEX,.8,(40,40,40),2)
            self.assertFalse(reader.same_target(wrong,True))
            old=Path(__file__).parent/'tmp/783-ap/round01/result.png'
            if old.exists():
                wrong=np.array(overview);wrong[26:56,108:207]=np.array(Image.open(old).convert('RGB'))[26:56,108:207]
                self.assertFalse(reader.same_target(wrong,True))
            class RecordedDevice:
                phone=False
                def __init__(self):self.state='prepared';self.starts=0;self.nexts=0;self.retries=0
                def frame(self):return {'prepared':prepared,'playing':overview,'overview':overview,'detail':detail}[self.state].copy()
                def tap(self,x,y):
                    if self.state=='prepared':self.starts+=1;self.state='playing'
                    elif self.state=='overview':self.nexts+=1;self.state='detail'
                    elif self.state=='detail':self.retries+=1
                def release(self):pass
            class FastStop:
                def wait(self,t=0):return False
                def is_set(self):return False
            device=RecordedDevice();options=Options(song=359,diff='easy',settle=0);options.streak_confirmed=True
            observed=[];ticks=[0.]
            def now():ticks[0]+=.3;return ticks[0]
            with patch('practice_streak.PracticeReader',return_value=reader),patch('practice_streak.Runner',Runner),patch('practice_streak.time.monotonic',side_effect=now):
                result=run_streak(device,None,None,Game(),options,FastStop(),lambda s:None,lambda:0,1,td,observed.append)
            self.assertEqual(result['status'],'complete');self.assertEqual(result['rounds'],1)
            self.assertEqual((device.starts,device.nexts,device.retries),(1,1,0))
            self.assertEqual(observed[0]['counts']['perfect'],196)

if __name__=='__main__':unittest.main()
