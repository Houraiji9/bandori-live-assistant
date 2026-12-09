"""The real shortage frame and normal-vs-error stop behavior, without a device."""
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw
from challenge_activity import CPActivityObserver
from challenge_streak import ChallengeObserver
import test_challenge_activity as activity_tests
from ui.model import phase_from_status,Phase

ROOT=Path(__file__).parent/'verification/cp-insufficient-1.0.13'

class InsufficientImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ob=CPActivityObserver.__new__(CPActivityObserver)
        cls.ob.base=ChallengeObserver(None);cls.ob.cost=1600;cls.ob.context=None
    def test_saved_exact_failure_and_initial_entry_are_recognized(self):
        for name in ('点数不足.png','确认前已不足.png'):
            with Image.open(ROOT/name) as image:
                self.assertEqual(self.ob.insufficient_cost(image),dict(message='挑战点数不足',selected_cost=1600,source='game_message'))
    def test_before_message_and_blank_are_not_shortage(self):
        with Image.open(ROOT/'上一局可开.png') as image:self.assertIsNone(self.ob.insufficient_cost(image))
        self.assertIsNone(self.ob.insufficient_cost(Image.new('RGB',(1280,720))))
    def test_wrong_selected_tier_and_changed_song_do_not_claim_shortage(self):
        with Image.open(ROOT/'点数不足.png') as image:
            with patch.object(self.ob,'cost',400):self.assertIsNone(self.ob.insufficient_cost(image))
            with patch.object(self.ob,'context',[object()]),patch.object(self.ob,'identity',return_value=False):
                self.assertIsNone(self.ob.insufficient_cost(image))
    def test_red_color_alone_is_not_the_game_message(self):
        with Image.open(ROOT/'点数不足.png') as image:
            with patch.object(self.ob,'text',return_value='网络连接失败'):
                self.assertIsNone(self.ob.insufficient_cost(image))

class InsufficientRouteTests(unittest.TestCase):
    run_fake=activity_tests.ActivityRouteTests.run_fake
    @staticmethod
    def refuse(dev,ob,after=2,flashes=False):
        original=dev.tap;refused=[False];reads=[0]
        def tap(x,y):
            if dev.stage=='cost' and y>.7 and dev.starts>=after:
                dev.clicks.append((dev.stage,x,y));refused[0]=True
            else:original(x,y)
        def proof(image):
            if refused[0]:
                reads[0]+=1
                if not flashes or reads[0]==1:
                    return dict(message='挑战点数不足',selected_cost=dev.cost,source='game_message')
            return None
        dev.tap=tap;ob.insufficient_cost=proof
    def test_drain_stops_normally_after_two_rounds_without_third_start(self):
        with tempfile.TemporaryDirectory() as folder:
            dev,result=self.run_fake(folder,count=0,cost=1600,drain=True,configure=self.refuse)
            self.assertEqual((result['status'],result['rounds'],dev.starts),('insufficient_cp',2,2))
            self.assertEqual((result['spent'],result['submitted_starts']),(3200,2))
            self.assertEqual(len(result['results']),2)
            self.assertFalse(result['pending']);self.assertFalse(result['start_uncertain'])
            self.assertEqual(phase_from_status('activity',result['status']),Phase.INSUFFICIENT)
            self.assertTrue(Path(folder,'cp-insufficient.png').is_file())
            self.assertTrue(all(x['cost']==1600 for x in result['results']))
    def test_already_open_shortage_finishes_without_any_click(self):
        def configure(dev,ob):
            dev.stage='cost';dev.selected=1600
            ob.insufficient_cost=lambda image:dict(message='挑战点数不足',selected_cost=1600,source='game_message')
        with tempfile.TemporaryDirectory() as folder:
            dev,result=self.run_fake(folder,count=0,cost=1600,drain=True,configure=configure)
            self.assertEqual(result['status'],'insufficient_cp');self.assertEqual(dev.clicks,[])
            self.assertEqual((result['rounds'],result['spent']),(0,0))
    def test_one_transient_message_does_not_hide_a_real_timeout(self):
        def configure(dev,ob):self.refuse(dev,ob,after=0,flashes=True)
        with tempfile.TemporaryDirectory() as folder:
            with patch('challenge_activity.time.monotonic',side_effect=range(10000)):
                with self.assertRaisesRegex(Exception,'未稳定'):
                    self.run_fake(folder,count=0,drain=True,configure=configure)
            result=json.loads(Path(folder,'summary.json').read_text(encoding='utf8'))
            self.assertEqual(result['status'],'stopped');self.assertEqual(result['submitted_starts'],0)
    def test_fixed_count_shortage_is_also_a_normal_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            dev,result=self.run_fake(folder,count=3,configure=self.refuse)
            self.assertEqual((result['status'],result['rounds']),('insufficient_cp',2))

if __name__=='__main__':unittest.main()
