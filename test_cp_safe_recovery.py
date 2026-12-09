"""CP restart is permitted only before submission or after verified settlement."""
import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from challenge_activity import run_cp_activity,ChallengeError
from test_challenge_activity import FakeDevice,FakeObserver,FastStop


class CPSafeRecoveryTests(unittest.TestCase):
    def run_case(self,folder,region='cn',failure='initial',enabled=True,count=1):
        stop=FastStop();dev=FakeDevice(stop,400);observer=FakeObserver(dev)
        package={'cn':'com.bilibili.star.bili','jp':'jp.co.craftegg.band'}[region]
        state={'closed':failure=='initial','closed_once':False}
        def launch():state['closed']=False;dev.stage='selection'
        game=SimpleNamespace(current_foreground=lambda:'launcher' if state['closed'] else package,
                             recovery_surface=lambda:'launcher_closed' if state['closed'] else 'game',
                             launch=Mock(side_effect=launch),restart=Mock(side_effect=launch))
        original=dev.tap
        def tap(x,y):
            page=dev.stage;original(x,y)
            if failure=='settled' and page=='result' and not state['closed_once']:
                state['closed']=state['closed_once']=True
            if failure=='uncertain' and page=='final':raise OSError('input acknowledgment lost')
        dev.tap=tap
        class FakeRunner:
            def __init__(self,*a):pass
            def run(self):
                if failure=='pending':
                    state['closed']=True;raise ChallengeError('game closed during play')
                dev.stage='overview'
        vision=SimpleNamespace(button=lambda *a,**k:None)
        options=SimpleNamespace(region=region,song=570,diff='hard',auto_restart=enabled)
        book=SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)])
        self.dev,self.game=dev,game
        with patch('challenge_activity.Runner',FakeRunner):
            return run_cp_activity(dev,book,vision,game,options,stop,lambda _:None,lambda:0,count,400,folder,observer=observer)

    def test_cn_jp_initial_closed_launches_once_without_extra_start(self):
        for region in ('cn','jp'):
            with tempfile.TemporaryDirectory() as folder:
                result=self.run_case(folder,region)
                self.game.launch.assert_called_once();self.game.restart.assert_not_called()
                self.assertEqual((result['rounds'],self.dev.starts),(1,1))
                self.assertEqual(result['recoveries'],1)

    def test_settled_closed_return_preserves_first_round(self):
        with tempfile.TemporaryDirectory() as folder:
            result=self.run_case(folder,failure='settled',count=2)
            self.assertEqual((result['rounds'],self.dev.starts,result['spent']),(2,2,800))
            self.assertEqual([r['round'] for r in result['results']],[1,2])
            self.game.launch.assert_called_once()

    def test_pending_and_uncertain_starts_never_restart_or_resubmit(self):
        for failure in ('pending','uncertain'):
            with tempfile.TemporaryDirectory() as folder:
                with self.assertRaisesRegex(ChallengeError,'未知|未确认'):
                    self.run_case(folder,failure=failure)
                result=json.loads(Path(folder,'summary.json').read_text('utf8'))
                self.assertTrue(result['pending'] or result['start_uncertain'])
                self.assertEqual(self.dev.starts,1);self.assertEqual(result['rounds'],0)
                self.game.launch.assert_not_called();self.game.restart.assert_not_called()

    def test_disabled_does_not_launch(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ChallengeError):self.run_case(folder,enabled=False)
            self.game.launch.assert_not_called();self.assertEqual(self.dev.starts,0)


if __name__=='__main__':unittest.main()
