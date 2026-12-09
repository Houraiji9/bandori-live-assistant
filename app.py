"""Windows desktop entry point. Runtime data stays in this directory."""
import json
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
from PIL import ImageTk
from device import Device, resolve_mumu_target
from engine import Options, Runner, Cancelled, MODES, ROOMS, JUDGMENTS
from game_control import GameControl
from songbook import SongBook
from updates import update_catalog, download_chart, import_chart
from vision import Vision

HERE=Path(__file__).resolve().parent
from runtime_paths import RESOURCE_ROOT, USER_ROOT
DATA=RESOURCE_ROOT
TRANSPORT=HERE/'vendor'
LOCAL=USER_ROOT
OVERLAY=LOCAL/'曲库'
SETTINGS=LOCAL/'settings.json'
FONTS=('Microsoft YaHei UI',10)

class App:
    def __init__(self,root):
        self.root=root
        root.title('邦多利 · 自用演出助手')
        root.geometry('1020x930');root.minsize(820,760)
        root.option_add('*Font',FONTS)
        self.style=ttk.Style(root);self.style.theme_use('clam')
        self.messages=queue.Queue()
        self.device=None;self.vision=None;self.game=None;self.active=False;self.closing=False
        self.practice_running=False;self.practice_output=None;self.practice_route_active=None
        self.practice_target_active=None;self.practice_goal_active=5
        self.practice_summary_read_at=0.0
        self.stop=threading.Event();self.offset=0;self.preview_id=None
        self.book=SongBook(DATA,OVERLAY)
        try: saved=json.loads(SETTINGS.read_text('utf-8'))
        except (OSError,ValueError):saved={}
        defaults=dict(mode=MODES[0],diff='expert',region='cn',room='传说房间',count='1',source='MuMu 模拟器',
            serial='',query='',profile='AP',center='.5',gap='.1154',detect_y='.795',touch_y='.821',sensitivity='.3',
            delay_ms='0',tap_hold_ms='25',slide_settle_ms='0',slide_head_hold_ms='0',slide_release_ms='4',jitter='0',speed='高能',theme='浅色',pick='不指定歌曲',song='1',mining_queue='',backend='scrcpy',streak_goal='5',practice_route='免费单人排练')
        self.var={k:tk.StringVar(value=str(saved.get(k,v))) for k,v in defaults.items()}
        if self.var['mode'].get()=='清 CP':self.var['mode'].set('旧版通用清 CP')
        self.flags={k:tk.BooleanVar(value=bool(saved.get(k,default))) for k,default in [('auto_restart',False),('auto_song',True),('third_miss',False),('live_sync',False),('precise_wait',False),('early_sync',False)]}
        self.status=tk.StringVar(value='未连接')
        self.song_label=tk.StringVar(value='未选择谱面')
        self.keys=tk.StringVar(value='实时偏移  0 ms')
        self.practice_target=tk.StringVar(value='未选择曲目')
        self.practice_status=tk.StringVar(value='待开始 · 请先进入国服无料单人排练')
        self.practice_progress=tk.StringVar(value='本轮 0 · 当前连胜 0 / '+self.var['streak_goal'].get())
        self.practice_path=tk.StringVar(value='尚无本轮证据')
        self.practice_spent=tk.StringVar(value='累计支出 0 CP')
        self.practice_accounting=tk.StringVar(value='支出口径：免费单人排练，不计 CP')
        self.practice_notice=tk.StringVar(value='免费单人排练，不消耗 CP。达到目标连胜后停止。')
        self.practice_value=tk.DoubleVar(value=0)
        self.practice_confirm=tk.BooleanVar(value=False)
        self.legacy_hint=tk.StringVar(value='')
        self.roots=ttk.Frame(root,padding=14);self.roots.pack(fill='both',expand=True)
        bar=ttk.Frame(self.roots);bar.pack(fill='x')
        ttk.Label(bar,text='自用演出助手',font=('Microsoft YaHei UI',18,'bold')).pack(side='left')
        ttk.Label(bar,textvariable=self.status).pack(side='right')
        self.tabs=ttk.Notebook(self.roots);self.tabs.pack(fill='both',expand=True,pady=(12,7))
        self.main=self.page('演出'); self.cal=self.page('校准与画面'); self.lib=self.page('曲库'); self.settings=self.page('设置')
        self.create_main();self.create_preview();self.create_library();self.create_settings()
        footer=ttk.Frame(self.roots);footer.pack(fill='x')
        self.startbtn=ttk.Button(footer,text='开始单首 / 原模式',command=self.start);self.startbtn.pack(side='left',ipady=3)
        ttk.Button(footer,text='停止  Esc',command=self.request_stop).pack(side='left',padx=6,ipady=3)
        ttk.Label(footer,textvariable=self.keys).pack(side='right')
        for txt,n in [('归零',0),('+10 ms',10),('−10 ms',-10)]:
            ttk.Button(footer,text=txt,command=lambda n=n:self.change_offset(n)).pack(side='right',padx=2)
        root.bind('<Escape>',lambda e:self.request_stop())
        for key,n in [('Left',-10),('Right',10),('Down',0)]:
            root.bind('<'+key+'>',lambda e,n=n:self.change_offset(n) if self.active else None)
        root.protocol('WM_DELETE_WINDOW',self.close)
        for key in ('song','diff'):
            self.var[key].trace_add('write',lambda *args:self.update_practice_target())
        self.var['practice_route'].trace_add('write',lambda *args:self.update_practice_route())
        self.var['streak_goal'].trace_add('write',lambda *args:self.update_practice_goal())
        self.apply_theme();self.search();self.select_id(self.var['song'].get());self.draw_logs('就绪。请扫描并连接目标设备。')
        root.after(40,self.poll)
    def page(self,title):
        frame=ttk.Frame(self.tabs,padding=10);self.tabs.add(frame,text=title);return frame
    def combo(self,parent,label,key,values,row,col,width=13):
        frame=ttk.Frame(parent);frame.grid(row=row,column=col,sticky='ew',padx=4,pady=3)
        ttk.Label(frame,text=label).pack(anchor='w')
        widget=ttk.Combobox(frame,textvariable=self.var[key],values=values,state='readonly',width=width)
        widget.pack(fill='x');return widget
    def entry(self,parent,label,key,row,col,width=11):
        f=ttk.Frame(parent);f.grid(row=row,column=col,sticky='ew',padx=4,pady=3)
        ttk.Label(f,text=label).pack(anchor='w')
        e=ttk.Entry(f,textvariable=self.var[key],width=width);e.pack(fill='x');return e
    def group(self,parent,title):
        f=ttk.LabelFrame(parent,text=title,padding=6);f.pack(fill='x',pady=(0,6));return f
    def create_main(self):
        self.main_canvas=tk.Canvas(self.main,highlightthickness=0,height=1,width=1)
        scroll=ttk.Scrollbar(self.main,orient='vertical',command=self.main_canvas.yview)
        scroll.pack(side='right',fill='y');self.main_canvas.pack(side='left',fill='both',expand=True)
        self.main_canvas.configure(yscrollcommand=scroll.set)
        self.main_body=ttk.Frame(self.main_canvas)
        window=self.main_canvas.create_window((0,0),window=self.main_body,anchor='nw')
        self.main_body.bind('<Configure>',lambda e:self.main_canvas.configure(scrollregion=self.main_canvas.bbox('all')))
        self.main_canvas.bind('<Configure>',lambda e:self.main_canvas.itemconfigure(window,width=e.width))
        f=self.group(self.main_body,'设备')
        self.combo(f,'连接方式','source',['MuMu 模拟器','安卓手机'],0,0)
        self.serial=self.entry(f,'ADB 设备','serial',0,1,22)
        self.combo(f,'目标区服','region',['cn','jp'],0,2,6)
        for i,(title,fn) in enumerate([('扫描',self.scan),('连接',self.connect),('断开',self.disconnect),('切换 / 启动区服',self.switch)],3):
            ttk.Button(f,text=title,command=fn).grid(row=0,column=i,sticky='s',padx=3,pady=3)
        self.create_streak_controls()
        f=self.group(self.main_body,'演出')
        mode_labels=tuple('旧版通用清 CP' if mode=='清 CP' else mode for mode in MODES)
        self.combo(f,'模式','mode',mode_labels,0,0).bind('<<ComboboxSelected>>',lambda e:self.mode_changed())
        self.combo(f,'难度','diff',['easy','normal','hard','expert','special'],0,1)
        self.count_field=self.entry(f,'自动首数（0 为连续）','count',0,2)
        self.mode_changed()
        self.combo(f,'判定策略','profile',JUDGMENTS,0,3,19)
        self.combo(f,'协力房间','room',ROOMS,1,0)
        self.combo(f,'车队选歌 / 5v5','pick',['不指定歌曲','直接点确定','单人匹配','车队模式'],1,1)
        self.combo(f,'导航速度','speed',['高能','摸鱼'],1,2)
        for i,(k,s) in enumerate([('auto_song','车队自由识别'),('third_miss','组曲第三首末键 MISS'),('auto_restart','挖矿 / 清 CP / 组曲异常重启')]):
            ttk.Checkbutton(f,text=s,variable=self.flags[k]).grid(row=2,column=i,columnspan=1,sticky='w',padx=3,pady=4)
        ttk.Label(f,textvariable=self.legacy_hint,wraplength=880).grid(row=3,column=0,columnspan=4,sticky='w',padx=4)
        row=ttk.Frame(self.main_body);row.pack(fill='x',pady=4)
        ttk.Label(row,text='所选谱面（下次开始使用）：').pack(side='left')
        ttk.Label(row,textvariable=self.song_label).pack(side='left')
        ttk.Button(row,text='从画面识别歌曲',command=self.recognize).pack(side='right')
        ttk.Button(row,text='手动选曲',command=lambda:self.tabs.select(self.lib)).pack(side='right',padx=4)
        box=ttk.LabelFrame(self.main_body,text='运行记录',padding=3);box.pack(fill='both',expand=True)
        self.logs=tk.Text(box,height=5,state='disabled',wrap='word',font=FONTS);self.logs.pack(fill='both',expand=True)
    def create_streak_controls(self):
        f=self.group(self.main_body,'连续演出 · 全 PERFECT 目标 / 清 CP')
        route=ttk.Frame(f);route.pack(fill='x')
        ttk.Label(route,text='连续模式').pack(side='left',padx=(0,6))
        self.route_field=ttk.Combobox(route,textvariable=self.var['practice_route'],values=('免费单人排练','200 CP 挑战','连续清 CP'),state='readonly',width=24)
        self.route_field.pack(side='left')
        ttk.Label(route,textvariable=self.practice_spent,font=('Microsoft YaHei UI',11,'bold')).pack(side='right')
        ttk.Label(f,textvariable=self.practice_notice,wraplength=880).pack(anchor='w',pady=(3,0))
        ttk.Label(f,textvariable=self.practice_accounting,wraplength=880).pack(anchor='w',pady=(2,0))
        ttk.Label(f,textvariable=self.practice_target,font=('Microsoft YaHei UI',13,'bold')).pack(anchor='w')
        row=ttk.Frame(f);row.pack(fill='x',pady=3)
        ttk.Label(row,textvariable=self.practice_progress,font=('Microsoft YaHei UI',17,'bold')).pack(side='left')
        ttk.Label(row,text='目标连胜').pack(side='left',padx=(20,4))
        self.goal_field=ttk.Spinbox(row,from_=1,to=1000,width=5,textvariable=self.var['streak_goal']);self.goal_field.pack(side='left')
        self.streakbtn=ttk.Button(row,text='开始连续排练',command=self.start_streak);self.streakbtn.pack(side='right',ipady=5,padx=4)
        self.resumebtn=ttk.Button(row,text='继续上次结算',command=self.resume_challenge);self.resumebtn.pack(side='right',ipady=5,padx=4)
        ttk.Button(row,text='停止连续演出',command=self.request_stop).pack(side='right',ipady=5,padx=4)
        self.practice_bar=ttk.Progressbar(f,variable=self.practice_value,maximum=5);self.practice_bar.pack(fill='x',pady=3)
        ttk.Label(f,textvariable=self.practice_status,wraplength=880).pack(anchor='w')
        ttk.Checkbutton(f,text='已确认游戏中曲目与难度一致（识别失败时使用）',variable=self.practice_confirm).pack(anchor='w',pady=2)
        self.practice_table=ttk.Treeview(f,columns=('round','result','streak','path','counts','combo'),displaycolumns=('round','result','streak','counts','combo','path'),show='headings',height=3)
        for key,title,width in [('round','轮次',50),('result','本轮结果',100),('streak','连续全P',85),('path','结果截图',170),('counts','P / GREAT / GOOD / BAD / MISS',230),('combo','最高连击',72)]:
            self.practice_table.heading(key,text=title);self.practice_table.column(key,width=width,stretch=key=='path')
        self.practice_table.pack(fill='x',pady=3)
        evidence=ttk.Frame(f);evidence.pack(fill='x')
        ttk.Label(evidence,textvariable=self.practice_path,wraplength=700).pack(side='left',fill='x',expand=True)
        ttk.Button(evidence,text='打开证据目录',command=self.open_practice_evidence).pack(side='right')
        self.update_practice_goal()
        self.update_practice_route()

    def update_practice_route(self,reset_progress=True):
        if self.practice_running:return
        route=self.var['practice_route'].get()
        if route=='200 CP 挑战':
            self.practice_notice.set('每局消耗 200 CP，不设总预算上限。达标或出现非 AP 即停。修正后重新验收。仅适配国服 MuMu #789 EXPERT。')
            self.streakbtn.configure(text='开始 200 CP 挑战')
            self.goal_field.state(['!disabled'])
        elif route=='连续清 CP':
            self.practice_notice.set('每局消耗 200 CP，不设总预算上限；持续至余额不足 200 CP。每次必须手动点击开始。仅适配国服 MuMu #789 EXPERT。')
            self.streakbtn.configure(text='开始连续清 CP')
            self.goal_field.state(['disabled'])
        else:
            self.practice_notice.set('免费单人排练，不消耗 CP。达标或出现非 AP 即停。国服 MuMu。')
            self.streakbtn.configure(text='开始连续排练')
            self.goal_field.state(['!disabled'])
        self.practice_confirm.set(False)
        self.refresh_resume_button()
        if reset_progress:
            self.update_practice_goal()
            self.practice_accounting.set('支出口径：免费单人排练，不计 CP' if route=='免费单人排练' else '支出口径：每次开始预记 200 CP；返回选曲页后以余额减少 200 CP 核对，最后一局可能尚未对账')
            self.practice_status.set('待开始 · 请先进入国服无料单人排练' if route=='免费单人排练' else '待开始 · 请进入国服挑战演出 #789 EXPERT；每局消耗 200 CP')

    def update_practice_target(self):
        if self.practice_running:return
        self.practice_target.set('所选 · '+self.song_label.get()+'  /  '+self.var['diff'].get().upper())
        self.practice_confirm.set(False)
        self.refresh_resume_button()

    def update_practice_goal(self):
        if self.practice_running:return
        value=self.var['streak_goal'].get()
        self.practice_progress.set('本轮 0 · 连续清 CP' if self.var['practice_route'].get()=='连续清 CP' else '本轮 0 · 当前连胜 0 / '+value)
        try:self.practice_bar.configure(maximum=max(1,int(value)))
        except (ValueError,AttributeError):pass

    def request_stop(self):
        self.stop.set()
        if self.practice_running:self.practice_status.set('正在停止 · 等待当前触点安全释放')

    def open_practice_evidence(self):
        if self.practice_output and self.practice_output.is_dir():
            os.startfile(str(self.practice_output))
        else:self.draw_logs('尚无证据目录；开始连续排练后自动保存每轮结果。')

    def find_practice_resume(self):
        """Only backend-validated pending rounds in this app's local output."""
        try:
            from challenge_streak import inspect_resume,latest_paid_session
            directory=latest_paid_session(LOCAL,serial=getattr(self.device,'serial',None))
            if directory is not None:
                result=inspect_resume(directory)
                if result and not result.get('drain') and result.get('song')==789 and result.get('difficulty')=='expert':
                    return directory,result
        except (ImportError,OSError,ValueError,TypeError):pass
        return None

    def refresh_resume_button(self):
        ready=(not self.active and self.device is not None and self.game is not None and self.vision is not None
               and self.var['practice_route'].get()=='200 CP 挑战' and self.var['song'].get()=='789'
               and self.var['diff'].get()=='expert' and self.var['region'].get()=='cn'
               and self.var['source'].get()=='MuMu 模拟器' and not self.device.phone and self.game.region=='cn')
        self.resumebtn.state(['!disabled'] if ready and self.find_practice_resume() is not None else ['disabled'])

    def resume_challenge(self):
        """Manual-only continuation; never creates a new task/output directory."""
        if self.active:return self.draw_logs('当前操作尚未结束，请先停止或等待。')
        if self.var['practice_route'].get()!='200 CP 挑战' or self.var['song'].get()!='789' or self.var['diff'].get()!='expert':
            return self.draw_logs('继续上次结算仅用于明确选择的 200 CP 挑战 · #789 EXPERT。')
        found=self.find_practice_resume()
        if not found:return self.draw_logs('没有找到本机可信且尚未计数的已扣 CP 轮次，未启动恢复。')
        directory,summary=found
        self.start_streak(resume_dir=directory,resume_summary=summary)

    def receive_practice_result(self,result):
        round_number=int(result['round']);streak=int(result['streak']);goal=int(result['goal'])
        ap=result.get('ap') is True
        life_failed=result.get('failure')=='life_depleted' or result.get('status')=='round_failed'
        if life_failed:ap=False;streak=0
        path=str(result.get('path') or '')
        if path and Path(path).suffix.lower()!='.png':
            candidate=Path(path)/('round-%03d-result.png' % round_number)
            path=str(candidate) if candidate.is_file() else ''
        self.practice_progress.set(('本轮 %d · 当前连胜 %d · 清 CP' % (round_number,streak)) if self.practice_route_active=='连续清 CP' else ('本轮 %d · 当前连胜 %d / %d' % (round_number,streak,goal)))
        self.practice_spent.set('累计支出 %d CP' % int(result.get('spent',0)))
        self.update_practice_accounting(result)
        self.practice_value.set(streak)
        self.practice_status.set('本轮生命耗尽 · 非 AP，连胜已清零' if life_failed else '本轮全 PERFECT' if ap else '本轮未达全 PERFECT · 连胜已重新计数')
        self.practice_path.set(path or '本轮没有结果截图，请查看运行记录')
        counts=result.get('counts')
        counts={str(key).lower():value for key,value in counts.items()} if isinstance(counts,dict) else {}
        values=' / '.join(str(counts[k]) if counts.get(k) is not None else '—' for k in ('perfect','great','good','bad','miss')) if counts else '—'
        combo=result.get('max_combo',result.get('MAX_COMBO',result.get('maxCombo',result.get('MAX COMBO'))))
        self.practice_table.insert('','end',values=(round_number,'生命耗尽' if life_failed else '全 PERFECT' if ap else '未全 PERFECT',streak,Path(path).name if path else '未保存',values,combo if combo is not None else '—'))
        self.practice_table.see(self.practice_table.get_children()[-1])
        self.draw_logs(('恢复历史' if result.get('history') else '连续演出')+' · 第%d轮 · %s · 连胜%d/%d · %s' % (round_number,'全P' if ap else '未全P',streak,goal,path or '无截图'))

    def load_practice_history(self,directory,summary):
        for number in range(1,int(summary.get('rounds',0))+1):
            png=Path(directory)/('round-%03d-result.png' % number)
            try:
                record=json.loads(png.with_suffix('.json').read_text(encoding='utf-8'))
                with png.open('rb') as image:
                    if image.read(8)!=b'\x89PNG\r\n\x1a\n':continue
                if record.get('round')!=number:continue
                self.receive_practice_result({**record,'goal':summary['goal'],'path':str(png.resolve()),'history':True})
            except (OSError,ValueError,TypeError,KeyError):
                self.draw_logs('历史第%d轮证据不完整，请查看原证据目录' % number)

    def update_practice_accounting(self,record):
        if self.practice_route_active not in ('200 CP 挑战','连续清 CP'):return
        number=int(record.get('round',0))
        before,after=record.get('balance_before'),record.get('balance_after')
        if record.get('balance_reconciled') is True and type(before) is int and type(after) is int and before-after==200:
            self.practice_accounting.set('第%d局已对账：余额 %s → %s CP，差额 200 CP。累计支出按已核实开始记录。' % (number,record.get('balance_before','?'),record.get('balance_after','?')))
        else:self.practice_accounting.set('第%d局已预记 200 CP；尚未取得该局的余额差核对。累计支出按已核实开始记录。' % number)

    def finish_practice(self,result):
        if isinstance(result,dict):self.apply_practice_summary(result)
        status=result.get('status') if isinstance(result,dict) else None
        if status in ('complete','goal_reached'):
            if self.practice_route_active=='连续清 CP':
                self.practice_status.set('连续清 CP 已结束 · '+str(result.get('reason','请查看逐轮结果与余额记录')))
            else:self.practice_status.set('目标已完成 · 连续全 PERFECT %s 首' % result.get('goal',self.practice_goal_active))
        elif status=='needs_fix':
            failures=result.get('results') or []
            reason=str(result.get('reason') or '')
            life_failed=result.get('failure')=='life_depleted' or '生命耗尽' in reason or any(isinstance(item,dict) and item.get('failure')=='life_depleted' for item in failures)
            self.practice_status.set('验收已停 · 本局生命耗尽，非 AP；修正后从零重新开始。' if life_failed else '验收已停 · 出现非 AP，修正后从零重新开始。')
        elif status=='reconciled':
            self.practice_status.set('已核对此前一局并停止 · 未开新局、未新增消费；目标尚未达成')
        elif status=='insufficient_cp':
            self.practice_status.set('CP 余额不足 200，已停止消费 · 本次结果与累计支出已保留')
        elif status in ('stopped','cancelled'):
            self.practice_status.set('已停止 · '+str(result.get('reason') or '每轮结果和证据已保留'))
        else:self.practice_status.set('连续排练已结束；请核对逐轮结果')

    def apply_practice_summary(self,result):
        if 'spent' in result:self.practice_spent.set('累计支出 %d CP' % int(result['spent']))
        if 'rounds' in result:
            number=int(result['rounds']);streak=int(result.get('streak',0));goal=int(result.get('goal',self.practice_goal_active))
            self.practice_progress.set(('本轮 %d · 当前连胜 %d · 清 CP' % (number,streak)) if self.practice_route_active=='连续清 CP' else ('本轮 %d · 当前连胜 %d / %d' % (number,streak,goal)))
            self.practice_value.set(streak)
        if self.practice_route_active in ('200 CP 挑战','连续清 CP'):
            rounds=int(result.get('rounds',0));spent=int(result.get('spent',0))
            if spent>rounds*200:
                self.practice_accounting.set('第%d局已预记 200 CP，结算尚未确认；尚未取得该局余额差核对。累计预记 %d CP。' % (rounds+1,spent))
            elif rounds and self.practice_output:
                try:
                    record=json.loads((self.practice_output/('round-%03d-result.json' % rounds)).read_text(encoding='utf-8'))
                    self.update_practice_accounting(record)
                except (OSError,ValueError,TypeError):
                    self.practice_accounting.set('累计 %d CP 按已核实开始预记；最后一局余额差尚未确认。' % spent)

    def recover_practice_summary(self):
        if not self.practice_output:return
        try:
            result=json.loads((self.practice_output/'summary.json').read_text(encoding='utf-8'))
            if isinstance(result,dict):self.apply_practice_summary(result)
        except (OSError,ValueError,TypeError):pass

    def start_streak(self,*,resume_dir=None,resume_summary=None):
        if self.active:return self.draw_logs('当前操作尚未结束，请先停止或等待。')
        if not self.device or not self.game or not self.vision:return self.draw_logs('请先连接国服 MuMu 模拟器。')
        if self.var['region'].get()!='cn' or self.game.region!='cn' or self.var['source'].get()!='MuMu 模拟器' or self.device.phone:
            return self.draw_logs('连续模式仅支持国服 MuMu，请先连接对应设备。')
        route=self.var['practice_route'].get()
        if route not in ('免费单人排练','200 CP 挑战','连续清 CP'):return self.draw_logs('请选择有效的连续模式。')
        try:
            if resume_dir is not None:
                if route!='200 CP 挑战' or not resume_summary:raise ValueError('恢复仅限原 200 CP 挑战任务')
                goal=int(resume_summary['goal'])
            else:goal=5 if route=='连续清 CP' else int(self.var['streak_goal'].get())
            if goal<1:raise ValueError('目标连胜必须是正整数')
            o=self.options(dict(mode=MODES[0],count=0,profile='AP',jitter=0,auto_restart=False,third_miss=False))
            if route!='免费单人排练' and (o.song!=789 or o.diff!='expert'):raise ValueError('200 CP 挑战与连续清 CP 当前仅适配 #789 EXPERT，请先选择该曲目与难度。')
            if o.diff not in self.book.difficulties(o.song):raise ValueError('所选歌曲没有对应的本地谱面')
        except ValueError as exc:return self.draw_logs(str(exc))
        o.streak_confirmed=self.practice_confirm.get()
        self.practice_running=True
        self.practice_route_active=route
        self.practice_goal_active=goal
        self.practice_spent.set('累计支出 0 CP')
        self.practice_accounting.set('本次尚未提交开打；每次已核实开始预记 200 CP，返回选曲页后以余额差核对。' if route!='免费单人排练' else '支出口径：免费单人排练，不计 CP')
        self.practice_summary_read_at=0.0
        self.practice_target_active=self.song_label.get()+'  /  '+o.diff.upper()+'  · '+route
        self.practice_target.set('正在运行 · '+self.practice_target_active)
        self.practice_progress.set('本轮 0 · 连续清 CP' if route=='连续清 CP' else '本轮 0 · 当前连胜 0 / %d' % goal)
        self.practice_value.set(0);self.practice_bar.configure(maximum=goal)
        self.practice_status.set('继续原任务 · 正在核对已扣 CP 的待结算轮次，不重打本轮' if resume_dir is not None else '准备开始 · '+route)
        self.practice_table.delete(*self.practice_table.get_children())
        folder={'免费单人排练':'连续全P排练','200 CP 挑战':'挑战演出','连续清 CP':'连续清CP'}[route]
        self.practice_output=Path(resume_dir) if resume_dir is not None else LOCAL/folder/(time.strftime('%Y%m%d-%H%M%S')+'-'+str(time.time_ns()))
        output=self.practice_output
        self.practice_path.set(str(output))
        if resume_summary:
            self.load_practice_history(output,resume_summary)
            self.apply_practice_summary(resume_summary)
            self.practice_status.set('继续原任务 · 正在核对已扣 CP 的待结算轮次，不重打本轮')
            self.draw_logs('继续原挑战任务 · 原目录 %s · 已完成%d轮 · 已支出%d CP' % (output,int(resume_summary.get('rounds',0)),int(resume_summary.get('spent',0))))
        def run():
            self.game.set_auto_restart(False)
            args=(self.device,self.book,self.vision,self.game,o,self.stop,self.emit,lambda:self.offset,
                goal,output,lambda result:self.messages.put(('practice_result',dict(result))))
            if route=='免费单人排练':
                from practice_streak import run_streak
                return run_streak(*args)
            from challenge_streak import run_challenge
            if resume_dir is not None:
                from challenge_streak import latest_paid_session
                latest=latest_paid_session(LOCAL,serial=getattr(self.device,'serial',None))
                if latest is None or latest.resolve()!=output.resolve():raise ValueError('出现更新的已扣点场次，未恢复旧记录')
                return run_challenge(*args,drain=False,resume_dir=output)
            return run_challenge(*args,drain=route=='连续清 CP')
        try:self.save(False)
        except OSError as exc:
            self.practice_running=False
            self.practice_status.set('未开始 · 设置保存失败')
            return self.draw_logs(str(exc))
        self.task('继续上次结算' if resume_dir is not None else '连续全P排练' if route=='免费单人排练' else route,run,self.finish_practice,needs=True)

    def mode_changed(self):
        self.count_field.configure(state='disabled' if self.var['mode'].get()==MODES[0] else 'normal')
        self.legacy_hint.set('旧版通用清 CP 不含 200 CP 余额核查；#789 EXPERT 将导向上方受保护入口，不直接开打。原自动首数与连胜目标是不同停止条件。' if self.var['mode'].get() in ('旧版通用清 CP','清 CP') else '')
    def create_preview(self):
        row=ttk.Frame(self.cal);row.pack(fill='x')
        for title,fn in [('刷新截图',self.snapshot),('实时画面',self.toggle_preview),('录制按钮',lambda:self.record(False)),('录制歌曲',lambda:self.record(True)),('应用画面范围',self.calibrate),('恢复全画面',self.reset_content)]:
            ttk.Button(row,text=title,command=fn).pack(side='left',padx=3)
        self.mirror=tk.BooleanVar(value=False)
        ttk.Checkbutton(row,text='鼠标控制设备',variable=self.mirror).pack(side='left',padx=8)
        self.pic=tk.Canvas(self.cal,background='#171a22',highlightthickness=0);self.pic.pack(fill='both',expand=True,pady=6)
        self.shot=None;self.box=None;self.begin=None;self.photo=None;self.mapping=None
        self.pic.bind('<Configure>',lambda e:self.show(self.shot) if self.shot is not None else None)
        self.pic.bind('<ButtonPress-1>',self.drag_start);self.pic.bind('<B1-Motion>',self.dragging);self.pic.bind('<ButtonRelease-1>',self.drag_end)
        ttk.Label(self.cal,text='拖框选取按钮或歌名后点录制。启用鼠标控制后，点击或拖动会发送给设备。').pack(anchor='w')
    def create_library(self):
        row=ttk.Frame(self.lib);row.pack(fill='x')
        ttk.Label(row,text='歌名 / 乐队 / ID').pack(side='left')
        box=ttk.Entry(row,textvariable=self.var['query']);box.pack(side='left',fill='x',expand=True,padx=6)
        self.var['query'].trace_add('write',lambda *args:self.search())
        for title,fn in [('选择',self.select_song),('更新目录',self.update),('下载所选难度',self.download),('导入谱面',self.import_score)]:
            ttk.Button(row,text=title,command=fn).pack(side='left',padx=2)
        self.table=ttk.Treeview(self.lib,columns=('id','title','difficulty'),show='headings',selectmode='browse')
        for k,t,w in [('id','ID',70),('title','歌曲',340),('difficulty','本地难度',290)]:
            self.table.heading(k,text=t);self.table.column(k,width=w,stretch=k!='id')
        scroll=ttk.Scrollbar(self.lib,command=self.table.yview);scroll.pack(side='right',fill='y',pady=6)
        self.table.configure(yscrollcommand=scroll.set);self.table.pack(fill='both',expand=True,pady=6)
        self.table.bind('<Double-1>',lambda e:self.select_song())
    def create_settings(self):
        f=self.group(self.settings,'七轨与时序（坐标为画面比例）')
        for i,(k,s) in enumerate([('center','中央轨 X'),('gap','轨道间距 X'),('touch_y','触摸判定线 Y'),('detect_y','首音符检测 Y'),('sensitivity','检测灵敏度 0–1'),('delay_ms','触发延迟 ms'),('tap_hold_ms','AP 单点按住 ms'),('slide_settle_ms','AP 滑尾提前到位 ms'),('slide_head_hold_ms','短滑起点驻留 ms'),('slide_release_ms','移动滑尾保持 ms'),('jitter','触摸抖动 ±ms'),('mining_queue','挖矿 ID 顺序（可留空）')]):
            self.entry(f,s,k,i//4,i%4)
        row=ttk.Frame(self.settings);row.pack(fill='x')
        self.combo(row,'模拟器触控','backend',['scrcpy','minitouch'],1,0)
        ttk.Checkbutton(row,text='演奏中按画面校时（试验）',variable=self.flags['live_sync']).grid(row=1,column=2,columnspan=2,sticky='w')
        ttk.Checkbutton(row,text='高精度演奏计时',variable=self.flags['precise_wait']).grid(row=2,column=2,columnspan=2,sticky='w')
        ttk.Checkbutton(row,text='用实测 AP 校准开头',variable=self.flags['early_sync']).grid(row=3,column=2,columnspan=2,sticky='w')
        ttk.Button(row,text='应用触控方式',command=self.apply_backend).grid(row=1,column=1,sticky='s',padx=5)
        self.combo(row,'界面','theme',['浅色','深色'],0,0).bind('<<ComboboxSelected>>',lambda e:self.apply_theme())
        ttk.Button(row,text='保存设置',command=self.save).grid(row=0,column=1,sticky='s',padx=5,pady=4)
        ttk.Button(row,text='模拟器默认值',command=lambda:self.preset(False)).grid(row=0,column=2,sticky='s')
        ttk.Button(row,text='手机默认值',command=lambda:self.preset(True)).grid(row=0,column=3,sticky='s',padx=4)
    def preset(self,phone):
        values=(.5,.086,.821,.76,.15,30) if phone else (.5,.1154,.821,.795,.3,0)
        for k,v in zip(('center','gap','touch_y','detect_y','sensitivity','delay_ms'),values):
            self.var[k].set(v)
    def apply_theme(self):
        dark=self.var['theme'].get()=='深色'
        bg,fg,panel=('#222733','#edf1f7','#343b4c') if dark else ('#f2f4f8','#202638','#ffffff')
        self.root.configure(bg=bg)
        self.main_canvas.configure(bg=bg)
        self.style.configure('.',background=bg,foreground=fg,fieldbackground=panel,font=FONTS)
        self.style.configure('TButton',padding=(6,4));self.style.map('TButton',background=[('active','#5282b8')])
        self.style.configure('Treeview',background=panel,fieldbackground=panel,rowheight=26)
        self.style.map('Treeview',background=[('selected','#365f93')],foreground=[('selected','white')])
        self.logs.configure(bg=panel,fg=fg)
    def draw_logs(self,msg):
        self.logs.configure(state='normal');self.logs.insert('end',time.strftime('%H:%M:%S  ')+msg+'\n')
        if int(self.logs.index('end').split('.')[0])>600:self.logs.delete('1.0','101.0')
        self.logs.see('end');self.logs.configure(state='disabled')
    def emit(self,msg):
        self.messages.put(('log',msg))
    def task(self,name,fn,callback=None,needs=False):
        if self.active:
            self.draw_logs('请等待当前操作结束，演出可按 Esc 停止。');return
        if needs and not self.device:
            self.draw_logs('请先连接设备。');return
        self.active=True;self.stop.clear();self.status.set(name)
        self.startbtn.state(['disabled']);self.streakbtn.state(['disabled']);self.resumebtn.state(['disabled']);self.goal_field.state(['disabled']);self.route_field.state(['disabled'])
        practice_task=self.practice_running
        def work():
            try:
                result=fn()
                self.messages.put(('success',(callback,result)))
            except Cancelled:
                self.emit('已停止')
                if practice_task:self.messages.put(('practice_state','已停止 · 可保留证据并重新开始'))
            except Exception as exc:
                self.emit(f'{name}未完成 · {exc}')
                if practice_task:self.messages.put(('practice_state','未完成 · '+str(exc)))
            finally:self.messages.put(('idle',None))
        threading.Thread(target=work,daemon=True).start()
    def poll(self):
        while not self.messages.empty():
            typ,value=self.messages.get()
            if typ=='log':
                self.draw_logs(value)
                if self.practice_running:self.practice_status.set(str(value))
            elif typ=='practice_result':self.receive_practice_result(value)
            elif typ=='practice_state':
                self.recover_practice_summary()
                self.practice_status.set(value)
            elif typ=='success':
                fn,res=value
                if fn:fn(res)
            else:
                was_practice=self.practice_running
                self.active=False;self.practice_running=False;self.startbtn.state(['!disabled']);self.streakbtn.state(['!disabled']);self.goal_field.state(['!disabled']);self.route_field.state(['!disabled','readonly'])
                if was_practice and self.practice_target_active:self.practice_target.set('本次目标 · '+self.practice_target_active)
                self.update_practice_route(reset_progress=False)
                self.status.set('已连接 · '+self.device.serial if self.device else '未连接')
        if self.practice_running and self.practice_route_active in ('200 CP 挑战','连续清 CP') and time.monotonic()-self.practice_summary_read_at>=1.0:
            self.practice_summary_read_at=time.monotonic()
            self.recover_practice_summary()
        if self.closing and not self.active:
            self.release();self.root.destroy();return
        self.root.after(50,self.poll)
    def scan(self):
        source = 'phone' if self.var['source'].get() == '安卓手机' else 'mumu'
        def found(items):
            if self.stop.is_set():return
            if items:
                self.var['serial'].set(items[0])
                if len(items)>1:
                    self.var['serial'].set(simpledialog.askstring('选择设备','复制所需设备序列号：\n'+'\n'.join(items),initialvalue=items[0],parent=self.root) or items[0])
            self.draw_logs('找到设备：'+('、'.join(items) or '无'))
        self.task('扫描设备',lambda:Device.scan(TRANSPORT, source=source),found)
    def release(self):
        if self.device:self.device.close()
        self.device=self.game=self.vision=None
    def disconnect(self):
        self.task('断开设备',self.release)
    def connect(self):
        serial=self.var['serial'].get().strip();region=self.var['region'].get(); phone=self.var['source'].get()=='安卓手机'
        backend=self.var['backend'].get()
        def open_device():
            self.release()
            if not serial:raise ValueError('请先扫描或填写设备')
            target = serial if phone else resolve_mumu_target(TRANSPORT, serial)
            vision=Vision(DATA,region,LOCAL/'模板'/region)
            if self.stop.is_set():raise Cancelled()
            game=GameControl(TRANSPORT,target,region,mumu=not phone)
            device=Device(TRANSPORT,target,phone).open()
            if self.stop.is_set():
                device.close()
                raise Cancelled()
            if not phone and backend=='minitouch':
                device.auto_minitouch()
            self.emit('触控方式 · '+device.touch_backend)
            self.vision,self.game,self.device=vision,game,device
            return device.frame()
        self.task('连接设备',open_device,self.show)
    def apply_backend(self):
        mode=self.var['backend'].get()
        def change():
            if mode=='minitouch':self.device.auto_minitouch()
            else:self.device.disable_minitouch()
            return self.device.touch_backend+' · '+self.device.touch_backend_reason
        self.task('切换触控方式',change,self.draw_logs,True)
    def switch(self):
        region=self.var['region'].get()
        def switch():
            self.game.switch_region(region,launch=True)
            self.vision=Vision(DATA,region,LOCAL/'模板'/region)
        self.task('启动所选区服',switch,needs=True)
    def search(self):
        songs=self.book.search(self.var['query'].get(),include_unavailable=True)
        self.table.delete(*self.table.get_children())
        for song in songs:
            self.table.insert('','end',iid=str(song.id),values=(song.id,song.title,'  '.join(self.book.difficulties(song.id)) or '待下载'))
    def select_id(self,sid):
        for song in self.book.search(str(sid),include_unavailable=True):
            if str(song.id)==str(sid):
                self.var['song'].set(sid);self.song_label.set('#%s  %s' % (sid,song.title));self.update_practice_target();return
    def select_song(self):
        item=self.table.selection()
        if item:self.select_id(item[0]);self.tabs.select(self.main)
    def recognize(self):
        def apply(res):
            if res:self.select_id(res[0]);self.draw_logs('已识别歌曲 #%s' % res[0])
            else:self.draw_logs('当前画面未能唯一确定歌名，请手动选曲。')
        self.task('识别歌曲',lambda:self.vision.song(self.device.frame(),manual=True),apply,True)
    def refresh(self,unused):
        self.book=SongBook(DATA,OVERLAY);self.search();self.draw_logs('曲库已刷新')
    def update(self):
        self.task('更新歌曲目录',lambda:update_catalog(OVERLAY,self.stop),self.refresh)
    def target(self):
        return int(next(iter(self.table.selection()),self.var['song'].get())),self.var['diff'].get()
    def download(self):
        sid,diff=self.target()
        self.task('下载谱面',lambda:download_chart(OVERLAY,sid,diff,self.stop),self.refresh)
    def import_score(self):
        sid,diff=self.target();p=filedialog.askopenfilename(filetypes=[('Bestdori JSON','*.json')])
        if p:self.task('导入谱面',lambda:import_chart(OVERLAY,sid,diff,Path(p)),self.refresh)
    def options(self,overrides=None):
        v={k:x.get() for k,x in self.var.items()}
        if v['mode']=='旧版通用清 CP':v['mode']='清 CP'
        o=Options(**{k:v[k] for k in ('mode','diff','region','room','profile','pick','mining_queue')},
            **{k:float(v[k]) for k in ('center','gap','touch_y','detect_y','sensitivity')},
            **{k:int(v[k]) for k in ('song','count','delay_ms','tap_hold_ms','slide_settle_ms','slide_head_hold_ms','slide_release_ms','jitter')},settle=.95 if v['speed']=='摸鱼' else .48,
            **{k:x.get() for k,x in self.flags.items()})
        for key,value in (overrides or {}).items():setattr(o,key,value)
        o.validate();return o
    def start(self):
        if self.active:return self.draw_logs('当前操作尚未结束，请先停止或等待。')
        try:o=self.options()
        except ValueError as exc:self.draw_logs(str(exc));return
        if self.device and self.game.region!=o.region:self.draw_logs('请先点击切换 / 启动区服，或重新连接');return
        if o.mode=='清 CP' and o.song==789 and o.diff=='expert':
            self.var['practice_route'].set('200 CP 挑战')
            self.tabs.select(self.main);self.main_canvas.yview_moveto(0)
            self.draw_logs('#789 EXPERT 已适配 200 CP 余额核查，原清 CP 入口不会直接开打。已导向连续面板；原自动首数未转换为连胜目标，请确认停止条件后手动开始。')
            return
        def run():
            self.game.set_auto_restart(o.auto_restart)
            runner=Runner(self.device,self.book,self.vision,self.game,o,self.stop,self.emit,lambda:self.offset)
            runner.refill_state_root = LOCAL
            runner.run();self.emit('演出任务结束 · %d 首' % runner.done)
        self.save(False);self.task('演出运行中',run,needs=True)
    def change_offset(self,n):
        self.offset=0 if n==0 else max(-500,min(500,self.offset+n))
        self.keys.set('实时偏移  %+d ms' % self.offset)
    def save(self,announce=True):
        LOCAL.mkdir(exist_ok=True)
        state={k:v.get() for group in (self.var,self.flags) for k,v in group.items()}
        tmp=SETTINGS.with_suffix('.tmp');tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,SETTINGS)
        if announce:self.draw_logs('设置已保存')
    def snapshot(self):
        self.task('截取设备画面',lambda:self.device.frame(),self.show,True)
    def show(self,image):
        if image is None:return
        self.shot=image
        w,h=max(1,self.pic.winfo_width()),max(1,self.pic.winfo_height())
        scale=min(w/image.width,h/image.height);sz=(max(1,round(image.width*scale)),max(1,round(image.height*scale)))
        view=image.resize(sz);self.photo=ImageTk.PhotoImage(view)
        x,y=(w-sz[0])/2,(h-sz[1])/2;self.mapping=x,y,*sz
        self.pic.delete('all');self.pic.create_image(x,y,anchor='nw',image=self.photo)
        if self.box:
            a,b,c,d=self.box;self.pic.create_rectangle(x+a*sz[0],y+b*sz[1],x+c*sz[0],y+d*sz[1],outline='#ffbc52',width=2)
    def toggle_preview(self):
        if self.preview_id is not None:
            self.root.after_cancel(self.preview_id);self.preview_id=None;return
        if not self.device:return self.draw_logs('请先连接设备')
        def draw():
            if self.closing or not self.device:self.preview_id=None;return
            if not self.active:self.task('设备预览',lambda:self.device.frame_fast(),self.show,True)
            self.preview_id=self.root.after(160,draw)
        draw()
    def coords(self,e):
        x,y,w,h=self.mapping
        return max(0,min(1,(e.x-x)/w)),max(0,min(1,(e.y-y)/h))
    def drag_start(self,e):
        if self.mapping:self.begin=self.coords(e)
    def dragging(self,e):
        if self.begin and not self.mirror.get():
            a,b=self.begin;c,d=self.coords(e);self.box=min(a,c),min(b,d),max(a,c),max(b,d);self.show(self.shot)
    def drag_end(self,e):
        if self.begin and self.mirror.get() and self.device and not self.active:
            a,b=self.begin;c,d=self.coords(e)
            def send():
                try:
                    if abs(a-c)+abs(b-d)<.015:self.device.tap(a,b);return
                    self.device.touch('down',0,a,b);self.device.commit()
                    for i in range(1,13):
                        self.device.touch('move',0,a+(c-a)*i/12,b+(d-b)*i/12);self.device.commit();time.sleep(.012)
                finally:self.device.release()
            self.task('控制设备',send,needs=True)
        self.begin=None
    def calibrate(self):
        if not self.vision or self.shot is None:return self.draw_logs('请先截取设备画面')
        box=self.box or self.vision.detect_content_box(self.shot)
        if not box:return self.draw_logs('请拖框选取游戏画面后应用')
        self.vision.calibrate_content(box)
        self.draw_logs('已更新文字和按钮识别范围。轨道坐标仍以整个设备画面为准。')
    def reset_content(self):
        if self.vision:self.vision.calibrate_content()
        self.box=None
        if self.shot is not None:self.show(self.shot)
    def record(self,song):
        if not self.vision or not self.shot or not self.box:return self.draw_logs('请先截图，并拖框选择识别区域')
        name=simpledialog.askstring('录制模板','歌曲 ID' if song else '按钮名（例如 暂停 或 下一步）',parent=self.root)
        if name:
            try:
                if song:self.vision.record_song(self.shot,int(name),self.box)
                else:self.vision.record_button(self.shot,name,self.box)
                self.draw_logs('模板已保存 · '+name)
            except Exception as e:self.draw_logs(str(e))
    def close(self):
        self.stop.set();self.closing=True
        if self.preview_id:self.root.after_cancel(self.preview_id);self.preview_id=None
        try:self.save(False)
        except OSError:pass

if __name__=='__main__':
    root=tk.Tk()
    try:
        App(root)
    except Exception as exc:
        root.withdraw()
        messagebox.showerror('自用演出助手未能启动',str(exc),parent=root)
        root.destroy()
    else:
        root.mainloop()

