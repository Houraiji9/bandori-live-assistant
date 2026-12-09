"""Offline screenshots and fake transports only: never connects to Android."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
import json
from PIL import Image

import challenge_streak as module
from engine import Options

ROOT=Path(__file__).parent
SCREENS=ROOT/'tmp'/'current-practice'


class FakeStop:
    def __init__(self):self.stopped=False;self.now=0.
    def wait(self,seconds=0):self.now+=max(seconds,.001);return self.stopped


class ScreenshotDevice:
    phone=False
    def __init__(self,stop):
        self.stop=stop;self.state='selection';self.taps=[];self.rounds=0;self.retry_reads=0
        self.images={state:Image.open(SCREENS/name).convert('RGB') for state,name in {
            'selection':'challenge_initial.png','cost':'cost.png','final':'team.png',
            'overview':'overview1.png','result':'stable_detail1.png','exp':'exp.png',
            'points':'points.png','retry':'retry.png'}.items()}
    def frame(self):
        if self.state=='retry':
            self.retry_reads+=1
            if self.retry_reads==3:self.stop.stopped=True
        return self.images[self.state].copy()
    def tap(self,x,y):
        self.taps.append((self.state,round(x*1280),round(y*720)))
        if self.state in ('selection','retry'):self.state='cost'
        elif self.state=='cost':self.state='final'
        elif self.state=='final':self.state='overview';self.rounds+=1
        else:self.state={'overview':'result','result':'exp','exp':'points','points':'retry'}[self.state]
    def release(self):pass


class LossDevice(ScreenshotDevice):
    def __init__(self,stop,stop_after_second_start=False):
        super().__init__(stop)
        self.stop_after_second_start=stop_after_second_start
        self.images.update({state:Image.open(SCREENS/name).convert('RGB') for state,name in {
            'failed':'third-read.png','loss_confirm':'loss-exit.png','black':'loss-return.png',
            'home':'loss-home.png','menu':'tolive.png','after_selection':'retry.png'}.items()})
    def frame(self):
        image=self.images[self.state].copy()
        if self.state=='black':self.state='home'
        return image
    def tap(self,x,y):
        self.taps.append((self.state,round(x*1280),round(y*720)))
        if self.state in ('selection','after_selection'):self.state='cost'
        elif self.state=='cost':self.state='final'
        elif self.state=='final':
            self.state='failed';self.rounds+=1
            if self.stop_after_second_start and self.rounds==2:self.stop.stopped=True
        else:self.state={'failed':'loss_confirm','loss_confirm':'black','home':'menu','menu':'after_selection'}[self.state]


class ChallengeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.observer=module.ChallengeObserver(None)

    def test_real_screens_and_ocr(self):
        for name,expected,balance in [('challenge_initial.png','selection',94862),
                ('retry.png','selection',94662),('cost.png','cost',94862),
                ('team.png','final',None),('overview1.png','overview',None),
                ('stable_detail1.png','result',None),('exp.png','exp',None),('points.png','points',None)]:
            image=Image.open(SCREENS/name).convert('RGB')
            self.assertEqual(self.observer.page(image),expected)
            self.assertEqual(self.observer.balance(image,expected),balance)
        proof=self.observer.result(Image.open(SCREENS/'stable_detail1.png').convert('RGB'))
        self.assertEqual(proof,{'counts':{'perfect':879,'great':0,'good':0,'bad':0,'miss':1},
                                'max_combo':580,'ap':False})

    def test_real_failure_dialogs_and_black_transition_are_distinct(self):
        for name,expected in [('third-read.png','life_failed'),('loss-exit.png','loss_confirm'),
                              ('loss-return.png','unknown'),('loss-home.png','loss_home'),('tolive.png','loss_menu')]:
            image=Image.open(SCREENS/name).convert('RGB')
            self.assertEqual(self.observer.page(image),expected)
        image=Image.open(SCREENS/'third-read.png').convert('RGB')
        image.paste('white',(460,300,821,380))
        self.assertEqual(self.observer.page(image),'unknown')

    def run_loss(self,drain=False,after_balance=94662,stop_after_second=False,alter=None):
        stop=FakeStop();device=LossDevice(stop,stop_after_second)
        if alter:alter(device)
        game=Mock();game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        callbacks=[]
        with tempfile.TemporaryDirectory() as output,patch.object(module,'Runner'),\
             patch.object(module.time,'monotonic',side_effect=lambda:stop.now),\
             patch.object(module.ChallengeObserver,'balance',side_effect=lambda image,page:94862 if device.rounds==0 else after_balance):
            try:
                summary=module.run_challenge(device,Mock(),Mock(),game,Options(song=789,diff='expert'),
                    stop,lambda x:None,lambda:0,5,output,callbacks.append,drain=drain)
            except module.ChallengeError:
                summary=json.loads((Path(output)/'summary.json').read_text(encoding='utf-8'))
            record=json.loads((Path(output)/'round-001-result.json').read_text(encoding='utf-8'))
        return summary,record,device,callbacks

    def test_goal_failure_free_exit_and_needs_fix_never_starts_second_round(self):
        summary,record,device,callbacks=self.run_loss()
        self.assertEqual(summary['status'],'needs_fix')
        self.assertEqual((summary['rounds'],summary['streak'],summary['spent']),(1,0,200))
        self.assertIsNone(record['counts'])
        self.assertEqual(record['status'],'round_failed')
        self.assertTrue(record['balance_reconciled'])
        self.assertEqual([x[0] for x in device.taps],['selection','cost','final','failed','loss_confirm','home','menu'])
        self.assertIn(('failed',510,448),device.taps)
        self.assertNotIn(('failed',770,448),device.taps)
        self.assertEqual(len(callbacks),1)

    def test_only_independent_drain_can_continue_after_verified_failure(self):
        summary,record,device,_=self.run_loss(drain=True,stop_after_second=True)
        self.assertEqual(summary['status'],'cancelled')
        self.assertEqual((summary['rounds'],summary['streak'],summary['spent']),(1,0,400))
        self.assertEqual(sum(state=='final' for state,_,_ in device.taps),2)
        self.assertTrue(record['balance_reconciled'])

    def test_wrong_cp_delta_or_wrong_return_song_stops_drain_before_second_cost(self):
        for after,alter in [(94661,None),(94662,lambda d:d.images.__setitem__('after_selection',Image.open(SCREENS/'closed.png').convert('RGB')))]:
            summary,record,device,_=self.run_loss(drain=True,after_balance=after,alter=alter)
            self.assertEqual(summary['status'],'stopped')
            self.assertEqual(summary['spent'],200)
            self.assertEqual(sum(state=='final' for state,_,_ in device.taps),1)

    def test_changed_refund_warning_is_never_confirmed(self):
        def alter(device):device.images['loss_confirm'].paste('white',(439,302,840,389))
        summary,_,device,_=self.run_loss(alter=alter)
        self.assertEqual(summary['status'],'needs_fix')
        self.assertNotIn('loss_confirm',[state for state,_,_ in device.taps])
        self.assertEqual(summary['spent'],200)

    def test_existing_failure_without_this_tasks_paid_start_never_clicks(self):
        stop=FakeStop();device=LossDevice(stop);device.state='failed'
        game=Mock();game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        with tempfile.TemporaryDirectory() as output:
            with self.assertRaises(module.ChallengeError):
                module.run_challenge(device,Mock(),Mock(),game,Options(song=789,diff='expert'),
                    stop,lambda x:None,lambda:0,5,output,None,drain=True)
            summary=json.loads((Path(output)/'summary.json').read_text(encoding='utf-8'))
        self.assertEqual(device.taps,[])
        self.assertEqual(summary['spent'],0)

    def test_goal_two_aps_then_non_ap_resets_streak_and_stops_before_fourth_payment(self):
        stop=FakeStop();device=ScreenshotDevice(stop)
        device.frame=lambda:device.images[device.state].copy()
        game=Mock();game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        ap={'counts':{'perfect':880,'great':0,'good':0,'bad':0,'miss':0},'max_combo':880,'ap':True}
        nonap={'counts':{'perfect':879,'great':0,'good':0,'bad':0,'miss':1},'max_combo':580,'ap':False}
        with tempfile.TemporaryDirectory() as output,patch.object(module,'Runner'),\
             patch.object(module.ChallengeObserver,'result',side_effect=lambda image:ap if device.rounds<3 else nonap),\
             patch.object(module.ChallengeObserver,'balance',side_effect=lambda image,page:94862-200*device.rounds):
            summary=module.run_challenge(device,Mock(),Mock(),game,Options(song=789,diff='expert'),
                stop,lambda x:None,lambda:0,5,output,None)
        self.assertEqual((summary['status'],summary['rounds'],summary['streak'],summary['spent']),('needs_fix',3,0,600))
        self.assertEqual(sum(state=='final' for state,_,_ in device.taps),3)
        self.assertEqual(sum(state=='points' for state,_,_ in device.taps),2)

    def test_goal_non_ap_stops_on_detail_without_retry_or_second_payment(self):
        stop=FakeStop();device=ScreenshotDevice(stop);game=Mock()
        game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        callbacks=[]
        with tempfile.TemporaryDirectory() as output, \
             patch.object(module,'Runner') as runner, \
             patch.object(module.time,'monotonic',side_effect=lambda:stop.now):
            summary=module.run_challenge(device,Mock(),Mock(),game,
                Options(song=789,diff='expert'),stop,lambda x:None,lambda:0,5,output,callbacks.append)
            self.assertEqual(summary['status'],'needs_fix')
            self.assertEqual(summary['rounds'],1)
            self.assertEqual(summary['spent'],200)
            self.assertEqual(summary['balance'],94862)
            self.assertEqual(summary['streak'],0)
            self.assertEqual([p[0] for p in device.taps],
                ['selection','cost','final','overview'])
            self.assertEqual(runner.return_value.run.call_count,1)
            self.assertFalse(callbacks[0]['ap'])
            self.assertTrue((Path(output)/'round-001-result.png').is_file())
            self.assertEqual(callbacks[0]['path'],str((Path(output)/'round-001-result.png').resolve()))
            self.assertEqual(summary['path'],str(Path(output).resolve()))

    def test_insufficient_balance_never_taps(self):
        stop=FakeStop();device=ScreenshotDevice(stop);game=Mock()
        game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        with tempfile.TemporaryDirectory() as output, \
             patch.object(module.ChallengeObserver,'balance',return_value=199):
            summary=module.run_challenge(device,Mock(),Mock(),game,
                Options(song=789,diff='expert'),stop,lambda x:None,lambda:0,5,output,None,drain=True)
        self.assertEqual(summary['status'],'insufficient_cp')
        self.assertEqual(device.taps,[])

    def test_defaults_or_wrong_combo_never_count_ap(self):
        image=Image.open(SCREENS/'stable_detail1.png').convert('RGB')
        with patch.object(self.observer,'number',side_effect=[0,0,0,0,0]):
            self.assertIsNone(self.observer.result(image))
        with patch.object(self.observer,'number',side_effect=[880,0,0,0,0,879]):
            self.assertFalse(self.observer.result(image)['ap'])

    def test_actual_ap_four_zero_glyph_regression(self):
        image=Image.open(SCREENS/'r4read.png').convert('RGB')
        proof=self.observer.result(image)
        self.assertEqual(proof,{'counts':{'perfect':880,'great':0,'good':0,'bad':0,'miss':0},
                                'max_combo':880,'ap':True})
        box=self.observer.manifest['result_count_boxes']['miss']
        self.observer.number(image,box)
        self.assertTrue(self.observer.zero_proof(image,'miss',box))
        blank=image.copy()
        blank.paste((255,255,255),tuple(box))
        self.assertFalse(self.observer.zero_proof(blank,'miss',box))
        one=Image.open(SCREENS/'stable_detail1.png').convert('RGB')
        self.assertFalse(self.observer.zero_proof(one,'miss',box))

    def pending_session(self,output,goal=1):
        output=Path(output)
        Image.open(SCREENS/'team.png').save(output/'round-001-before.png')
        Image.open(SCREENS/'r4read.png').save(output/'stopped.png')
        (output/'round-001-before.json').write_text(json.dumps({'balance':94262,'cost':200,
            'verified':['challenge','song789','expert','200cp','start']}),encoding='utf-8')
        (output/'summary.json').write_text(json.dumps({'song':789,'difficulty':'expert','cost':200,
            'goal':goal,'drain':False,'rounds':0,'streak':0,'spent':200,'balance':94262,
            'status':'stopped','path':str(output)}),encoding='utf-8')

    def test_resume_real_ap_counts_once_without_start_or_spend(self):
        stop=FakeStop();device=ScreenshotDevice(stop);device.state='result'
        device.images['result']=Image.open(SCREENS/'r4read.png').convert('RGB')
        game=Mock();game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        callbacks=[]
        with tempfile.TemporaryDirectory() as output,patch.object(module,'Runner') as runner:
            self.pending_session(output)
            self.assertEqual(module.inspect_resume(output)['pending_round'],1)
            device.frame=lambda:device.images[device.state].copy()
            with patch.object(module.ChallengeObserver,'balance',return_value=94062):
                summary=module.run_challenge(device,Mock(),Mock(),game,Options(song=789,diff='expert'),
                    stop,lambda x:None,lambda:0,1,output,callbacks.append,resume_dir=output)
            self.assertEqual(summary['status'],'goal_reached')
            self.assertEqual((summary['rounds'],summary['streak'],summary['spent']),(1,1,200))
            self.assertEqual([state for state,_,_ in device.taps],['result','exp','points'])
            runner.assert_not_called()
            self.assertEqual(len(callbacks),1)
            self.assertIsNone(module.inspect_resume(output))
            with self.assertRaises(module.ChallengeError):
                module.run_challenge(device,Mock(),Mock(),game,Options(song=789,diff='expert'),
                    stop,lambda x:None,lambda:0,1,output,None,resume_dir=output)

    def test_goal_five_resume_first_ap_only_reconciles_and_returns_without_new_start(self):
        stop=FakeStop();device=ScreenshotDevice(stop);device.state='result'
        device.images['result']=Image.open(SCREENS/'r4read.png').convert('RGB')
        device.frame=lambda:device.images[device.state].copy()
        game=Mock();game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        with tempfile.TemporaryDirectory() as output,patch.object(module,'Runner') as runner:
            self.pending_session(output,goal=5)
            with patch.object(module.ChallengeObserver,'balance',return_value=94062):
                summary=module.run_challenge(device,Mock(),Mock(),game,Options(song=789,diff='expert'),
                    stop,lambda x:None,lambda:0,5,output,None,resume_dir=output)
            self.assertEqual((summary['status'],summary['rounds'],summary['streak'],summary['spent']),('reconciled',1,1,200))
            self.assertEqual([state for state,_,_ in device.taps],['result','exp','points'])
            runner.assert_not_called()
            self.assertIsNone(module.inspect_resume(output))

    def test_resume_mismatched_current_result_never_clicks(self):
        stop=FakeStop();device=ScreenshotDevice(stop);device.state='result'
        game=Mock();game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        with tempfile.TemporaryDirectory() as output:
            self.pending_session(output)
            saved=(Path(output)/'stopped.png').read_bytes()
            with self.assertRaises(module.ChallengeError):
                module.run_challenge(device,Mock(),Mock(),game,Options(song=789,diff='expert'),
                    stop,lambda x:None,lambda:0,1,output,None,resume_dir=output)
            self.assertEqual(device.taps,[])
            self.assertEqual((Path(output)/'stopped.png').read_bytes(),saved)

    def test_resumed_non_ap_is_needs_fix_and_never_starts_next_round(self):
        stop=FakeStop();device=ScreenshotDevice(stop);device.state='result'
        device.frame=lambda:device.images[device.state].copy()
        game=Mock();game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        with tempfile.TemporaryDirectory() as output,patch.object(module,'Runner') as runner:
            self.pending_session(output,goal=5)
            Image.open(SCREENS/'stable_detail1.png').save(Path(output)/'stopped.png')
            with patch.object(module.ChallengeObserver,'balance',return_value=94062):
                summary=module.run_challenge(device,Mock(),Mock(),game,Options(song=789,diff='expert'),
                    stop,lambda x:None,lambda:0,5,output,None,resume_dir=output)
            self.assertEqual((summary['status'],summary['rounds'],summary['streak'],summary['spent']),('needs_fix',1,0,200))
            self.assertEqual([state for state,_,_ in device.taps],['result','exp','points'])
            runner.assert_not_called()

    def test_stop_immediately_after_paid_start_keeps_spent(self):
        stop=FakeStop();device=ScreenshotDevice(stop);game=Mock()
        game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        original_tap=device.tap
        def tap(x,y):
            paid=device.state=='final'
            original_tap(x,y)
            if paid:stop.stopped=True
        device.tap=tap
        with tempfile.TemporaryDirectory() as output,patch.object(module,'Runner') as runner:
            summary=module.run_challenge(device,Mock(),Mock(),game,
                Options(song=789,diff='expert'),stop,lambda x:None,lambda:0,5,output,None)
        self.assertEqual(summary['status'],'cancelled')
        self.assertEqual(summary['spent'],200)
        self.assertEqual(summary['rounds'],0)
        runner.assert_not_called()

    def test_five_synthetic_aps_stop_on_detail_without_retry(self):
        stop=FakeStop();device=ScreenshotDevice(stop);game=Mock()
        game.package=module.PACKAGE;game.current_foreground.return_value=module.PACKAGE
        # Synthetic accounting/proof fixture tests the stop policy only; the
        # separate real screenshot test above validates actual non-AP OCR.
        device.frame=lambda:device.images[device.state].copy()
        proof={'counts':{'perfect':880,'great':0,'good':0,'bad':0,'miss':0},
               'max_combo':880,'ap':True}
        with tempfile.TemporaryDirectory() as output,patch.object(module,'Runner'), \
             patch.object(module.ChallengeObserver,'balance',side_effect=lambda *a:94862-200*device.rounds), \
             patch.object(module.ChallengeObserver,'result',return_value=proof), \
             patch.object(module.time,'monotonic',side_effect=lambda:stop.now):
            summary=module.run_challenge(device,Mock(),Mock(),game,
                Options(song=789,diff='expert'),stop,lambda x:None,lambda:0,5,output,None)
        self.assertEqual(summary['status'],'goal_reached')
        self.assertEqual(summary['streak'],5)
        self.assertEqual(summary['spent'],1000)
        self.assertEqual(device.state,'result')
        self.assertEqual(sum(state=='result' for state,_,_ in device.taps),4)


if __name__=='__main__':unittest.main()
