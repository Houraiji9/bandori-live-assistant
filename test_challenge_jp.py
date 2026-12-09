"""JP semantic gates and paid route simulation. No live JP coverage implied."""
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from challenge_jp import JPActivityObserver
from challenge_activity import run_cp_activity
from challenge_streak import ChallengeError
from test_challenge_activity import FastStop, FakeDevice, FakeObserver


def token(text,x,y,score=.99):return text,x/1280,y/720,score

class JapaneseObserverTests(unittest.TestCase):
    def observer(self,tokens):
        observer=JPActivityObserver.__new__(JPActivityObserver)
        observer.vision=SimpleNamespace(texts=lambda image:tokens)
        observer.base=SimpleNamespace(rgb=lambda image:None)
        observer.book=None;observer.song=570;observer.diff='hard';observer.level=20
        observer.titles={'song'};observer.expected_notes=10;observer.context=None
        return observer

    def test_only_japanese_challenge_selection_with_explicit_button(self):
        tokens=[token('楽曲選択',140,35),token('チャレンジライブ',340,35),token('決定',1080,645)]
        observer=self.observer(tokens);image=Image.new('RGB',(1280,720))
        observer.vision.recognize_selected_chart=lambda *a,**k:dict(mode='challenge',song_id=570,difficulty='hard',level=20)
        self.assertEqual(observer.kind(image),'selection');self.assertTrue(observer.identity(image,'selection'))
        self.assertEqual(observer.point(image,'selection',0,0),(1080,645))
        observer.vision.recognize_selected_chart=lambda *a,**k:dict(mode='free',song_id=570,difficulty='hard',level=20)
        self.assertFalse(observer.identity(image,'selection'))
        tokens[1]=token('フリーライブ',340,35)
        self.assertEqual(observer.kind(image),'unknown')

    def test_unrelated_or_ambiguous_ok_never_authorizes_start(self):
        image=Image.new('RGB',(1280,720));tokens=[token('OK',1000,640)]
        observer=self.observer(tokens)
        self.assertEqual(observer.kind(image),'unknown')
        with self.assertRaises(ChallengeError):observer.point(image,'final',1130,619)
        tokens[:]=[token('ライブ開始',1000,640),token('ライブ開始',700,640)]
        with self.assertRaises(ChallengeError):observer.point(image,'final',1130,619)

    def test_final_requires_song_diff_level_cost_label_and_explicit_start(self):
        image=Image.new('RGB',(1280,720));tokens=[token('チャレンジライブ',140,35),token('ライブ準備',300,35),token('ライブ開始',1130,619),token('Song',500,555),token('HARD',160,575),token('Lv20',250,600),token('消費チャレンジP',950,560),token('400',1110,560)]
        observer=self.observer(tokens);observer.base.number=lambda *a:400
        self.assertEqual(observer.kind(image),'final');self.assertTrue(observer.identity(image,'final'))
        self.assertEqual(observer.final_cost(image),400)
        tokens[-2]=token('所持チャレンジP',950,560)
        self.assertIsNone(observer.final_cost(image))
        tokens[-3]=token('Lv21',250,600)
        self.assertFalse(observer.identity(image,'final'))

    def test_final_cost_requires_unique_value_adjacent_to_actual_label(self):
        image=Image.new('RGB',(1280,720));tokens=[token('チャレンジライブ',140,35),token('ライブ準備',300,35),token('ライブ開始',1130,650),token('消費CP',900,480)]
        observer=self.observer(tokens);observer.base.number=lambda *a:(_ for _ in ()).throw(AssertionError('must not read CN number box'))
        self.assertIsNone(observer.final_cost(image))
        tokens.append(token('400',1070,560));self.assertIsNone(observer.final_cost(image))
        tokens[-1]=token('800',1070,480);self.assertEqual(observer.final_cost(image),800)
        tokens.append(token('400',1120,480));self.assertIsNone(observer.final_cost(image))

    def test_fifth_tier_uses_actual_radio_center_not_confirm(self):
        image=Image.new('RGB',(1280,720),'white')
        from PIL import ImageDraw
        ImageDraw.Draw(image).rectangle((862,198,890,228),fill=(255,0,128))
        tokens=[token('チャレンジP消費設定',550,75),token('決定',770,620)]
        for i,value in enumerate((100,200,400,800,1600)):tokens.append(token(str(value),520,213+73*i))
        observer=self.observer(tokens);observer.cost=1600
        point=observer.point(image,'cost',876,505);self.assertEqual(point[0],876);self.assertAlmostEqual(point[1],505)
        self.assertEqual(observer.point(image,'cost',770,620),(770,620))

    def test_result_requires_all_labels_matching_note_total_and_identity(self):
        image=Image.new('RGB',(1280,720));tokens=[token('RESULT',150,35),token('Song',500,35),token('HARD',210,35),token('次へ',1080,645)]
        for i,label in enumerate(('PERFECT','GREAT','GOOD','BAD','MISS')):
            tokens.extend([token(label,700,200+60*i),token('10' if i==0 else '0',950,200+60*i)])
        tokens.extend([token('MAX COMBO',700,530),token('10',950,530)])
        observer=self.observer(tokens)
        self.assertTrue(observer.result(image)['ap'])
        observer.expected_notes=11;self.assertIsNone(observer.result(image))
        observer.expected_notes=10;tokens[2]=token('EXPERT',210,35)
        self.assertIsNone(observer.result(image))

    def test_three_visible_tiers_and_selected_marker_not_balance(self):
        image=Image.new('RGB',(1280,720),'white')
        from PIL import ImageDraw
        ImageDraw.Draw(image).rectangle((862,271,890,301),fill=(255,0,128))
        tokens=[token('チャレンジP消費設定',550,75),token('決定',770,620),token('200',520,213),token('400',520,286),token('800',520,359),token('9999',790,145)]
        observer=self.observer(tokens);observer.cost=400
        self.assertEqual(observer.tiers(image),dict(values=[200,400,800],selected=400,rows={200:0,400:1,800:2}))
        self.assertEqual(observer.point(image,'cost',876,286),(876,286))
        ImageDraw.Draw(image).rectangle((862,344,890,374),fill=(255,0,128))
        self.assertIsNone(observer.tiers(image))

    def test_balance_hud_is_masked_before_ocr(self):
        image=Image.new('RGB',(1280,720),'white');observer=self.observer([])
        def texts(picture):
            self.assertEqual(picture.getpixel((1200,145)),(0,0,0))
            self.assertEqual(picture.getpixel((790,145)),(0,0,0))
            self.assertEqual(picture.getpixel((520,210)),(255,255,255))
            return []
        observer.vision.texts=texts;observer.tokens(image)

class JapaneseRouteTests(unittest.TestCase):
    def run_route(self,folder,configure=None,count=2,direct_result=False):
        stop=FastStop();device=FakeDevice(stop,400);observer=FakeObserver(device)
        if configure:configure(device,observer,stop)
        options=SimpleNamespace(region='jp',song=570,diff='hard')
        class Playback:
            def __init__(self,*a):self.completed_micro={'plan_id':'jp-completed','applied':True}
            def run(self):device.stage='result' if direct_result else 'overview'
        with patch('challenge_activity.Runner',Playback),patch('challenge_jp.JPActivityObserver',return_value=observer) as factory:
            result=run_cp_activity(device,SimpleNamespace(events=lambda *a:[SimpleNamespace(finger=0)]),None,SimpleNamespace(current_foreground=lambda:'jp.co.craftegg.band'),options,stop,lambda x:None,lambda:0,count,400,folder)
            factory.assert_called_once()
        return device,result

    def test_jp_two_rounds_use_same_paid_gates_and_completed_micro(self):
        with tempfile.TemporaryDirectory() as folder:
            device,result=self.run_route(folder)
            self.assertEqual(device.starts,2);self.assertEqual(result['rounds'],2)
            self.assertEqual(result['spent'],800);self.assertFalse(result['pending'])
            self.assertEqual(result['results'][0]['micro']['plan_id'],'jp-completed')
            self.assertNotIn('balance',result)

    def test_jp_result_may_arrive_without_cn_rewards_overview(self):
        with tempfile.TemporaryDirectory() as folder:
            device,result=self.run_route(folder,direct_result=True)
            self.assertEqual(result['rounds'],2);self.assertEqual(device.starts,2)
            self.assertFalse(any(page=='overview' for page,x,y in device.clicks))

    def test_jp_cancel_after_start_never_retries(self):
        with tempfile.TemporaryDirectory() as folder:
            device,result=self.run_route(folder,lambda d,o,s:setattr(d,'cancel_on_start',True))
            self.assertEqual(device.starts,1);self.assertEqual(result['status'],'cancelled')
            self.assertTrue(result['pending'])

    def test_jp_unexpected_return_never_starts_again(self):
        with tempfile.TemporaryDirectory() as folder:
            devices=[]
            def configure(device,observer,stop):
                devices.append(device);original=device.tap
                def tap(x,y):
                    page=device.stage;original(x,y)
                    if page=='points':device.stage='final'
                device.tap=tap
            with self.assertRaises(ChallengeError):self.run_route(folder,configure)
            self.assertEqual(devices[0].starts,1)
            self.assertEqual(json.loads(__import__('pathlib').Path(folder,'summary.json').read_text('utf-8'))['status'],'stopped')

class JapaneseEntryTests(unittest.TestCase):
    def test_formal_backend_allows_jp_activity_but_preserves_cn_legacy_gate(self):
        from test_ui_runs import Host
        with tempfile.TemporaryDirectory() as folder:
            host=Host(folder);host.region='jp';host.game.region='jp'
            host._ready(host.selected_chart,paid=True,activity=True)
            with self.assertRaises(ValueError):host._ready(host.selected_chart,paid=True)
            host.device.phone=True
            with self.assertRaises(ValueError):host._ready(host.selected_chart,paid=True,activity=True)
            host._run_log_queue.join()

if __name__=='__main__':unittest.main()
