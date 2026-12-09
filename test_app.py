"""Hidden Tk window tests with a fake runner; never contacts a device."""
import queue
import json
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace, ModuleType
import unittest
from unittest.mock import patch
import app


class Book:
    def __init__(self, *args): pass
    def search(self, text, include_unavailable=False):
        songs=[SimpleNamespace(id=1,title='离线测试曲'),SimpleNamespace(id=783,title='测试 SPECIAL'),SimpleNamespace(id=789,title='挑战适配曲')]
        return [s for s in songs if not text or str(text) in str(s.id) or str(text) in s.title]
    def difficulties(self, song): return ['expert','special']


class AppTests(unittest.TestCase):
    def test_legacy_device_scan_uses_selected_source(self):
        for label, source in [('MuMu 模拟器', 'mumu'), ('安卓手机', 'phone')]:
            with self.subTest(source=source), patch.object(self.ui, 'task') as task, \
                 patch.object(app.Device, 'scan', return_value=[]) as scan:
                self.ui.var['source'].set(label)
                self.ui.scan()
                task.call_args.args[1]()
                scan.assert_called_once_with(app.TRANSPORT, source=source)

    def test_legacy_uppercase_counts_unknowns_and_combo_render(self):
        self.ui.receive_practice_result(dict(round=1,ap=False,streak=0,goal=5,path='result.png',
            counts={'PERFECT':818,'GREAT':None,'GOOD':0,'BAD':0,'MISS':1},MAX_COMBO=532))
        row=self.ui.practice_table.item(self.ui.practice_table.get_children()[-1],'values')
        self.assertEqual(row[4],'818 / — / 0 / 0 / 1')
        self.assertEqual(row[5],'532')

    def test_life_failure_display_never_claims_full_perfect(self):
        self.ui.receive_practice_result(dict(round=1,ap=True,streak=4,goal=5,path='failed.png',counts=None,
            failure='life_depleted',status='round_failed'))
        row=self.ui.practice_table.item(self.ui.practice_table.get_children()[-1],'values')
        self.assertEqual(row[1],'生命耗尽')
        self.assertEqual(row[2],'0')
        self.assertIn('生命耗尽',self.ui.practice_status.get())
        self.ui.finish_practice(dict(status='needs_fix',reason='本局生命耗尽，停止等待修复'))
        self.assertIn('生命耗尽',self.ui.practice_status.get())

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=tk.Tk();self.root.withdraw()
        self.patches=[patch.object(app,'SongBook',Book),patch.object(app,'LOCAL',Path(self.tmp.name)),patch.object(app,'SETTINGS',Path(self.tmp.name)/'settings.json')]
        for p in self.patches:p.start()
        self.ui=app.App(self.root)
        self.ui.device=SimpleNamespace(phone=False,serial='offline')
        self.restart=[]
        self.ui.game=SimpleNamespace(region='cn',set_auto_restart=self.restart.append)
        self.ui.vision=object()
        self.root.update_idletasks()

    def tearDown(self):
        self.ui.stop.set()
        for event in self.root.tk.call('after','info'):
            self.root.after_cancel(event)
        self.root.destroy()
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()

    def drain(self):
        deadline=time.monotonic()+2
        while self.ui.active and time.monotonic()<deadline:
            self.root.update()
            time.sleep(.01)
        self.ui.poll()
        self.assertFalse(self.ui.active)

    def module(self, runner):
        mod=ModuleType('practice_streak');mod.run_streak=runner
        return patch.dict('sys.modules',{'practice_streak':mod})

    def test_default_target_and_original_entry_preserved(self):
        self.assertEqual(self.ui.var['streak_goal'].get(),'5')
        self.assertIn('EXPERT',self.ui.practice_target.get())
        self.assertIn('离线测试曲',self.ui.practice_target.get())
        self.assertEqual(self.ui.startbtn.cget('text'),'开始单首 / 原模式')
        self.assertFalse(self.ui.practice_confirm.get())
        self.ui.var['diff'].set('special')
        self.assertIn('SPECIAL',self.ui.practice_target.get())
        self.ui.var['streak_goal'].set('7')
        self.assertIn('/ 7',self.ui.practice_progress.get())

    def test_start_forces_plain_practice_and_updates_each_round(self):
        captured=[]
        def run(device,book,vision,game,options,stop,log,offset,goal,output,on_result):
            captured.append((options,goal,output))
            for i in range(1,6):
                on_result(dict(round=i,ap=True,streak=i,goal=goal,path=str(output/('%d.png'%i)),status='result'))
            return dict(status='complete',goal=goal)
        self.ui.var['profile'].set('末键 MISS')
        self.ui.var['jitter'].set('12')
        self.ui.flags['auto_restart'].set(True)
        self.ui.flags['third_miss'].set(True)
        self.ui.practice_confirm.set(True)
        with self.module(run):
            self.ui.start_streak()
            self.assertTrue(self.ui.active)
            self.assertIn('disabled',self.ui.streakbtn.state())
            self.drain()
        options,goal,output=captured[0]
        self.assertEqual(goal,5)
        self.assertEqual(options.profile,'AP')
        self.assertEqual(options.mode,app.MODES[0])
        self.assertEqual(options.jitter,0)
        self.assertFalse(options.auto_restart or options.third_miss)
        self.assertTrue(options.streak_confirmed)
        self.assertEqual(self.restart,[False])
        self.assertEqual(len(self.ui.practice_table.get_children()),5)
        self.assertIn('当前连胜 5 / 5',self.ui.practice_progress.get())
        self.assertIn('目标已完成',self.ui.practice_status.get())
        self.assertTrue(str(output).startswith(self.tmp.name))
        self.assertNotIn('disabled',self.ui.streakbtn.state())
        # The normal single-song strategy is not overwritten by practice mode.
        self.assertEqual(self.ui.var['profile'].get(),'末键 MISS')

    def test_non_ap_resets_visible_streak_and_keeps_evidence(self):
        self.ui.receive_practice_result(dict(round=4,ap=False,streak=0,goal=5,path='/offline/round4.png'))
        self.assertIn('当前连胜 0 / 5',self.ui.practice_progress.get())
        self.assertIn('未达全 PERFECT',self.ui.practice_status.get())
        self.assertEqual(self.ui.practice_path.get(),'/offline/round4.png')

    def test_stop_and_error_restore_controls(self):
        def run(*args):
            stop=args[5]
            stop.wait(1)
            return dict(status='stopped')
        with self.module(run):
            self.ui.start_streak()
            self.ui.request_stop()
            self.assertTrue(self.ui.stop.is_set())
            self.drain()
        self.assertIn('已停止',self.ui.practice_status.get())
        self.assertNotIn('disabled',self.ui.startbtn.state())
        def fail(*args): raise RuntimeError('离线测试错误')
        with self.module(fail):
            self.ui.start_streak();self.drain()
        self.assertIn('离线测试错误',self.ui.practice_status.get())
        self.assertNotIn('disabled',self.ui.streakbtn.state())

    def test_reject_wrong_device_goal_and_parallel_start(self):
        calls=[]
        with self.module(lambda *args:calls.append(args)):
            self.ui.game.region='jp';self.ui.start_streak()
            self.ui.game.region='cn';self.ui.var['source'].set('安卓手机');self.ui.start_streak()
            self.ui.var['source'].set('MuMu 模拟器');self.ui.var['streak_goal'].set('0');self.ui.start_streak()
            self.ui.var['streak_goal'].set('5');self.ui.active=True;self.ui.start_streak();self.ui.active=False
        self.assertEqual(calls,[])
        self.assertFalse(self.ui.practice_running)

    def test_running_target_is_frozen(self):
        self.ui.practice_running=True
        before=self.ui.practice_target.get()
        self.ui.var['diff'].set('special')
        self.assertEqual(self.ui.practice_target.get(),before)

    def test_challenge_and_drain_are_explicit_and_report_cp_spent(self):
        calls=[]
        def run(*args,drain=False):
            calls.append((args[4].song,args[4].diff,drain))
            args[10](dict(round=2,ap=True,streak=2,goal=args[8],spent=400,path=str(args[9]/'round2.png')))
            return dict(status='complete',goal=args[8],spent=400,reason='余额不足 200 CP' if drain else '')
        mod=ModuleType('challenge_streak');mod.run_challenge=run
        self.ui.select_id(789)
        self.ui.var['diff'].set('expert')
        self.ui.var['streak_goal'].set('2')
        with patch.dict('sys.modules',{'challenge_streak':mod}):
            for route,drain in [('200 CP 挑战',False),('连续清 CP',True)]:
                self.ui.var['practice_route'].set(route)
                self.assertIn('200 CP',self.ui.practice_notice.get())
                self.assertIn('不设总预算上限',self.ui.practice_notice.get())
                self.ui.start_streak();self.drain()
                self.assertEqual(calls[-1],(789,'expert',drain))
                self.assertEqual(self.ui.practice_spent.get(),'累计支出 400 CP')
                if drain:
                    self.assertIn('disabled',self.ui.goal_field.state())
                    self.assertIn('余额不足',self.ui.practice_status.get())
                else:self.assertIn('当前连胜 2 / 2',self.ui.practice_progress.get())
            # Processing UI events never restarts a finished drain automatically.
            count=len(calls)
            self.root.update();self.ui.poll()
            self.assertEqual(len(calls),count)

    def test_challenge_rejects_unadapted_song_or_difficulty(self):
        self.ui.var['practice_route'].set('200 CP 挑战')
        self.ui.select_id(783);self.ui.var['diff'].set('special')
        self.ui.start_streak()
        self.assertFalse(self.ui.active)
        self.assertFalse(self.ui.practice_running)

    def test_actual_challenge_status_values_and_initial_route_hint(self):
        self.ui.var['practice_route'].set('200 CP 挑战')
        self.assertIn('挑战演出',self.ui.practice_status.get())
        self.assertNotIn('免费',self.ui.practice_status.get())
        self.ui.practice_route_active='200 CP 挑战'
        self.ui.finish_practice(dict(status='goal_reached',goal=5,rounds=5,streak=5,spent=1000,path=self.tmp.name))
        self.assertIn('目标已完成',self.ui.practice_status.get())
        self.assertIn('当前连胜 5 / 5',self.ui.practice_progress.get())
        self.assertEqual(self.ui.practice_spent.get(),'累计支出 1000 CP')
        self.ui.finish_practice(dict(status='insufficient_cp',rounds=5,streak=2,spent=1000))
        self.assertIn('余额不足 200',self.ui.practice_status.get())
        self.ui.finish_practice(dict(status='cancelled',spent=1000))
        self.assertIn('已停止',self.ui.practice_status.get())
        self.assertNotEqual(self.ui.practice_path.get(),self.tmp.name)
        self.ui.finish_practice(dict(status='reconciled',rounds=1,streak=1,goal=5,spent=200))
        self.assertIn('已核对此前一局并停止',self.ui.practice_status.get())
        self.assertIn('目标尚未达成',self.ui.practice_status.get())

    def test_error_recovers_spent_and_keeps_running_target_locked(self):
        ready,proceed=threading.Event(),threading.Event()
        def run(*args,**kwargs):
            output=args[9];output.mkdir(parents=True,exist_ok=True)
            (output/'summary.json').write_text(json.dumps(dict(status='stopped',rounds=0,streak=0,goal=5,spent=200)),encoding='utf-8')
            ready.set();proceed.wait(1)
            raise RuntimeError('扣CP后结算未确认')
        mod=ModuleType('challenge_streak');mod.run_challenge=run
        self.ui.select_id(789);self.ui.var['diff'].set('expert');self.ui.var['practice_route'].set('200 CP 挑战')
        with patch.dict('sys.modules',{'challenge_streak':mod}):
            self.ui.start_streak();self.assertTrue(ready.wait(1))
            original=self.ui.practice_target.get()
            self.ui.select_id(1);self.ui.var['diff'].set('special')
            self.assertEqual(self.ui.practice_target.get(),original)
            proceed.set();self.drain()
        self.assertIn('789',self.ui.practice_target.get())
        self.assertIn('EXPERT',self.ui.practice_target.get())
        self.assertIn('本次目标',self.ui.practice_target.get())
        self.assertEqual(self.ui.practice_spent.get(),'累计支出 200 CP')
        self.assertIn('结算未确认',self.ui.practice_status.get())

    def test_round_evidence_is_png_not_summary_directory(self):
        directory=Path(self.tmp.name)/'evidence';directory.mkdir()
        payload=dict(round=2,ap=True,streak=2,goal=5,spent=400,path=str(directory))
        self.ui.receive_practice_result(payload)
        self.assertIn('没有结果截图',self.ui.practice_path.get())
        png=directory/'round-002-result.png';png.write_bytes(b'offline test')
        self.ui.receive_practice_result(payload)
        self.assertEqual(Path(self.ui.practice_path.get()),png)

    def test_manual_resume_restores_original_directory_and_no_extra_cp(self):
        old=Path(self.tmp.name)/'挑战演出'/'existing-session';old.mkdir(parents=True)
        summary=dict(song=789,difficulty='expert',cost=200,goal=5,drain=False,rounds=2,streak=1,spent=600,status='stopped',pending_round=3,resumable=True,path=str(old))
        (old/'summary.json').write_text(json.dumps(summary),encoding='utf-8')
        calls=[]
        def inspect(path):return dict(summary) if Path(path)==old else None
        def run(*args,drain=False,resume_dir=None):
            calls.append((args[8],args[9],resume_dir,drain))
            args[10](dict(round=3,ap=True,streak=2,goal=5,spent=600,path=str(old/'round-003-result.png')))
            return dict(status='cancelled',goal=5,rounds=3,streak=2,spent=600,path=str(old))
        mod=ModuleType('challenge_streak');mod.inspect_resume=inspect;mod.run_challenge=run
        mod.latest_paid_session=lambda root,serial=None:old
        with patch.dict('sys.modules',{'challenge_streak':mod}):
            self.ui.select_id(789);self.ui.var['diff'].set('expert');self.ui.var['streak_goal'].set('9')
            self.ui.var['practice_route'].set('200 CP 挑战')
            self.assertNotIn('disabled',self.ui.resumebtn.state())
            self.assertEqual(calls,[])  # Discovering a session never starts it.
            self.ui.resume_challenge();self.drain()
            self.assertEqual(calls,[(5,old,old,False)])
            self.assertEqual(self.ui.practice_output,old)
            self.assertEqual(self.ui.practice_spent.get(),'累计支出 600 CP')
            self.assertIn('本轮 3 · 当前连胜 2 / 5',self.ui.practice_progress.get())
            self.assertEqual(list((Path(self.tmp.name)/'挑战演出').iterdir()),[old])

    def test_resume_refuses_wrong_route_or_missing_trusted_pending_round(self):
        calls=[]
        mod=ModuleType('challenge_streak');mod.inspect_resume=lambda path:None
        mod.latest_paid_session=lambda root,serial=None:None
        mod.run_challenge=lambda *args,**kwargs:calls.append(True)
        with patch.dict('sys.modules',{'challenge_streak':mod}):
            self.ui.resume_challenge()
            self.ui.select_id(789);self.ui.var['diff'].set('expert');self.ui.var['practice_route'].set('200 CP 挑战')
            self.ui.resume_challenge()
        self.assertEqual(calls,[])
        self.assertFalse(self.ui.active)

    def test_original_window_never_looks_past_a_newer_paid_goal_or_drain(self):
        import os
        import challenge_streak
        old=Path(self.tmp.name)/'挑战演出'/'old';old.mkdir(parents=True)
        old_summary=dict(song=789,difficulty='expert',cost=200,spent=200,status='stopped')
        (old/'summary.json').write_text(json.dumps(old_summary),encoding='utf-8')
        (old/'round-001-before.json').write_text('{}',encoding='utf-8')
        os.utime(old/'round-001-before.json',(100,100))
        for folder,stamp in [('挑战演出',200),('连续清CP',300)]:
            newer=Path(self.tmp.name)/folder/('new-%d'%stamp);newer.mkdir(parents=True)
            (newer/'summary.json').write_text(json.dumps(dict(song=789,difficulty='expert',cost=200,spent=1000,status='goal_reached')),encoding='utf-8')
            (newer/'round-001-before.json').write_text('{}',encoding='utf-8')
            os.utime(newer/'round-001-before.json',(stamp,stamp))
            os.utime(old/'summary.json',(999,999))
            with patch.object(challenge_streak,'inspect_resume',side_effect=lambda p:old_summary if p==old else None) as inspect:
                self.assertIsNone(self.ui.find_practice_resume())
                inspect.assert_called_once_with(newer)

    def test_legacy_cp_label_and_adapted_song_redirect_preserve_count_semantics(self):
        self.ui.var['mode'].set('旧版通用清 CP');self.ui.mode_changed()
        self.ui.var['count'].set('3')
        options=self.ui.options()
        self.assertEqual(options.mode,'清 CP')
        self.assertEqual(options.count,3)
        self.assertIn('不含 200 CP 余额核查',self.ui.legacy_hint.get())
        self.ui.select_id(789);self.ui.var['diff'].set('expert')
        with patch.object(app,'Runner') as runner:
            self.ui.start()
            runner.assert_not_called()
        self.assertFalse(self.ui.active)
        self.assertEqual(self.ui.var['practice_route'].get(),'200 CP 挑战')
        self.assertEqual(self.ui.var['count'].get(),'3')
        self.assertEqual(self.ui.var['streak_goal'].get(),'5')

    def test_resume_loads_existing_round_png_rows(self):
        from PIL import Image
        old=Path(self.tmp.name)/'挑战演出'/'history';old.mkdir(parents=True)
        summary=dict(song=789,difficulty='expert',cost=200,goal=5,drain=False,rounds=2,streak=0,spent=600,status='stopped',pending_round=3,resumable=True,path=str(old))
        (old/'summary.json').write_text(json.dumps(summary),encoding='utf-8')
        for number,ap,streak in [(1,True,1),(2,False,0)]:
            record=dict(round=number,goal=5,ap=ap,streak=streak,spent=200*number,balance_reconciled=True,balance_before=1200-200*(number-1),balance_after=1200-200*number)
            (old/('round-%03d-result.json'%number)).write_text(json.dumps(record),encoding='utf-8')
            Image.new('RGB',(2,2)).save(old/('round-%03d-result.png'%number))
        mod=ModuleType('challenge_streak');mod.inspect_resume=lambda path:summary
        mod.latest_paid_session=lambda root,serial=None:old
        self.ui.select_id(789);self.ui.var['diff'].set('expert')
        with patch.dict('sys.modules',{'challenge_streak':mod}),patch.object(self.ui,'task'):
            self.ui.var['practice_route'].set('200 CP 挑战')
            self.ui.resume_challenge()
        rows=self.ui.practice_table.get_children()
        self.assertEqual(len(rows),2)
        self.assertEqual(self.ui.practice_table.item(rows[0],'values')[3],'round-001-result.png')
        self.assertEqual(self.ui.practice_table.item(rows[1],'values')[1],'未全 PERFECT')
        self.assertIn('当前连胜 0 / 5',self.ui.practice_progress.get())
        self.assertEqual(self.ui.practice_spent.get(),'累计支出 600 CP')
        self.assertIn('第3局已预记 200 CP',self.ui.practice_accounting.get())

    def test_last_round_accounting_distinguishes_prebooked_from_reconciled(self):
        self.ui.practice_route_active='200 CP 挑战'
        self.ui.receive_practice_result(dict(round=5,goal=5,ap=True,streak=5,spent=1000,path='round-005-result.png',balance_reconciled=False))
        self.assertIn('尚未取得',self.ui.practice_accounting.get())
        self.ui.update_practice_accounting(dict(round=4,balance_reconciled=True,balance_before=1000,balance_after=800))
        self.assertIn('1000 → 800',self.ui.practice_accounting.get())
        self.assertIn('已对账',self.ui.practice_accounting.get())


if __name__=='__main__':unittest.main()
