"""Activity entry: explicit activity, current target, CP tier, and finite count."""
from __future__ import annotations
import tkinter as tk
from tkinter import ttk
from ..model import Phase
from ..theme import ICON
from ..widgets import Btn,Card,JacketView,Strip,Table,field,fmt_int
from .base import Page

ACTIVITIES={'挑战演出（CP）':'cp_challenge','对邦':'versus','5v5':'v5','组曲':'medley'}

def ledger_caption(cp):
    if cp.spent_uncertain:
        return '费用及当前余额未知 · 第%s局开始结果待核对\n已确认提交 %s CP · 所选每局 %s CP'%(cp.pending_round,fmt_int(cp.started_rounds*cp.cost),fmt_int(cp.cost))
    return '已开局 %d 局 · 已花费 %s CP\n最新核对余额 %s · 每局 %s CP'%(cp.started_rounds,fmt_int(cp.spent),fmt_int(cp.balance_latest),fmt_int(cp.cost))

class CpDrainPage(Page):
    # Keep the old internal route for saved navigation/history links.
    key,nav,icon='cp','活动演出',ICON.ledger
    title='活动演出'
    subtitle='选择当前活动、曲目与消耗方式。没有完整画面证据不会开局；历史记录继续保留。'
    def build(self,body):
        t,c=self.t,self.t.c
        Strip(body,t,'info',ICON.info,'按当前活动设置',
              'CP挑战会逐局核对歌曲、难度、所选档位和余额差。其他活动沿用对应演出流程，不把CP档位套到其它活动。').pack(fill='x')
        main=self.col(body);main.pack(fill='both',expand=True,pady=t.px(16));main.columnconfigure(0,minsize=t.px(350));main.columnconfigure(1,weight=1)
        config=Card(main,t,'本次活动',ICON.play);config.grid(row=0,column=0,sticky='nsew',padx=(0,t.px(16)));b=config.body
        slot=field(b,t,'活动类型');slot.pack(fill='x')
        self.activity=tk.StringVar(value='');self.activity_box=ttk.Combobox(slot.slot,textvariable=self.activity,values=list(ACTIVITIES),state='readonly');self.activity_box.pack(fill='x')
        self.activity_box.bind('<<ComboboxSelected>>',lambda e:self._changed())
        head=tk.Frame(b,bg=config.bg);head.pack(fill='x',pady=t.px(12));self.jacket=JacketView(head,t,self.ctx.assets,48,6);self.jacket.pack(side='left',padx=(0,t.px(10)))
        self.target=tk.Label(head,text='',font=t.f['base_b'],fg=c['text'],bg=config.bg,anchor='w',justify='left',wraplength=t.px(260));self.target.pack(fill='x')
        cp=field(b,t,'每局消耗 CP（须与游戏可见档位一致）');cp.pack(fill='x',pady=(0,t.px(10)))
        self.cost=tk.StringVar(value='');self.cost_box=ttk.Combobox(cp.slot,textvariable=self.cost,values=('200','400','800','1600'),state='normal',width=12);self.cost_box.pack(anchor='w')
        # These are choices visible together on reviewed CP dialog evidence, not a selected/default cost.
        tk.Label(cp.slot,text='选择或填写游戏弹窗中的数值；不会自动选200。',font=t.f['small'],fg=c['text3'],bg=config.bg).pack(anchor='w')
        row=tk.Frame(b,bg=config.bg);row.pack(fill='x');count=field(row,t,'本次首数');count.pack(side='left')
        self.count=tk.StringVar(value='1');self.count_box=ttk.Spinbox(count.slot,from_=1,to=999,textvariable=self.count,width=8);self.count_box.pack()
        self.drain=tk.BooleanVar(value=False);self.drain_box=ttk.Checkbutton(b,text='持续至余额不足所选档位（单独选择）',variable=self.drain,command=self._changed);self.drain_box.pack(anchor='w',pady=t.px(10))
        self.confirm=tk.BooleanVar(value=False);self.confirm_box=ttk.Checkbutton(b,text='确认本次按所选档位消费；不使用星石继续',variable=self.confirm,command=self.refresh);self.confirm_box.pack(anchor='w')
        self.warning=tk.Label(b,text='',font=t.f['small'],fg=c['warning'],bg=config.bg,wraplength=t.px(310),anchor='w',justify='left');self.warning.pack(fill='x',pady=t.px(10))
        self.prep=tk.Label(b,text='CP挑战：停在活动选曲页，游戏选中歌曲与助手一致。需国服MuMu 1280×720。\n选择档位后仍会读取实际弹窗和最终页，任何不符停止。',font=t.f['small'],fg=c['text2'],bg=config.bg,wraplength=t.px(310),anchor='w',justify='left');self.prep.pack(fill='x')
        self.pending_frame=tk.Frame(b,bg=config.bg)
        self.pending_label=tk.Label(self.pending_frame,text='',font=t.f['small'],fg=c['warning'],bg=config.bg,wraplength=t.px(310),anchor='w',justify='left');self.pending_label.pack(fill='x')
        self.manual_balance=tk.StringVar(value='');ttk.Label(self.pending_frame,text='人工核对的当前CP余额').pack(anchor='w')
        self.manual_entry=ttk.Entry(self.pending_frame,textvariable=self.manual_balance,width=16);self.manual_entry.pack(anchor='w')
        self.manual_confirm=tk.BooleanVar(value=False);self.manual_box=ttk.Checkbutton(self.pending_frame,text='已人工核对上次场次和当前余额，授权新消费；旧账仍保留',variable=self.manual_confirm,command=self.refresh);self.manual_box.pack(anchor='w')
        self.manual_balance.trace_add('write',lambda *a:self._manual_changed())
        self._pending_info=None
        acts=tk.Frame(b,bg=config.bg);self.acts=acts;acts.pack(fill='x',pady=t.px(12));self.start_btn=Btn(acts,t,'开始活动',variant='primary',icon=ICON.play,command=self._start);self.start_btn.pack(side='left')
        self.stop_btn=Btn(acts,t,'停止',icon=ICON.stop,command=self.b.stop);self.stop_btn.pack(side='left',padx=t.px(8))
        self.stats=tk.Label(b,text='',font=t.f['small_b'],fg=c['text'],bg=config.bg,justify='left',anchor='w');self.stats.pack(fill='x')
        record=Card(main,t,'本次活动记录',ICON.report);record.grid(row=0,column=1,sticky='nsew')
        Btn(record.actions,t,'全部历史',command=lambda:self.ctx.go('results')).pack()
        self.table=Table(record.body,t,[('round','局',40,'center',False),('cost','消耗',70,'e',False),('balance','核对余额',100,'e',False),('result','结果',90,'center',False),('check','核对',90,'center',True)],height=10,empty='尚无本次活动记录；先明确选择活动与消费档位。');self.table.pack(fill='both',expand=True)
        for var in (self.cost,self.count):var.trace_add('write',lambda *a:self._changed())
        self.s.on('chart device run rounds cp activity_pending',self.refresh)
    def _manual_changed(self):
        self.manual_confirm.set(False);self.refresh()
    def _changed(self):
        self.confirm.set(False);self.refresh()
    def _start(self):
        activity=ACTIVITIES.get(self.activity.get())
        if activity!='cp_challenge':
            page=self.ctx.page('perform')
            if page and activity:page.select_mode(activity)
            self.ctx.go('perform');return
        try:cost=int(self.cost.get());count=0 if self.drain.get() else int(self.count.get())
        except ValueError:return
        ack=None
        if self._pending_info:
            try:balance=int(self.manual_balance.get())
            except ValueError:return
            ack={**self._pending_info,'confirmed':self.manual_confirm.get() is True,'balance':balance}
        self.b.start_activity(activity,cost,count,self.confirm.get() is True,drain=self.drain.get() is True,**({'pending_ack':ack} if ack is not None else {}))
        self.confirm.set(False);self.manual_confirm.set(False)
    def refresh(self):
        ch=self.s.chart;run=self.s.run;active=run.phase.active;cp=self.s.cp
        self.jacket.set(ch.song.id if ch else None,ch.diff if ch else None)
        self.target.configure(text='#%s %s\n%s'%(ch.song.id,ch.song.title,ch.diff_label) if ch else '请先选择当前活动歌曲和难度')
        target=(ch.song.id,ch.diff) if ch else None
        if getattr(self,'_last_target',None)!=target:self.confirm.set(False);self._last_target=target
        is_cp=ACTIVITIES.get(self.activity.get())=='cp_challenge'
        warn=_entry_warning(self.s) if is_cp else '' if self.activity.get() else '请选择活动类型。'
        if is_cp:
            try:
                value=int(self.cost.get())
                if value<=0:raise ValueError()
                if not self.drain.get() and int(self.count.get())<1:raise ValueError()
            except ValueError:warn=warn or '请选择游戏中可见的CP档位和有效首数；未设置默认消费。'
        self.warning.configure(text=run.reason or run.phase.label if run.kind=='activity' and run.phase in (Phase.ERROR,Phase.STOPPED,Phase.INSUFFICIENT) else warn)
        self.cost_box.configure(state='disabled' if active or not is_cp else 'normal')
        self.activity_box.configure(state='disabled' if active else 'readonly')
        self.count_box.configure(state='disabled' if active or self.drain.get() or not is_cp else 'normal')
        self.drain_box.state(['disabled'] if active or not is_cp else ['!disabled'])
        self.confirm_box.state(['disabled'] if active or not is_cp else ['!disabled'])
        pending=getattr(self.s,'activity_pending',None) if is_cp else None
        marker=(pending.get('path'),pending.get('summary_sha256')) if pending else None
        if getattr(self,'_pending_marker',None)!=marker:
            self._pending_marker=marker;self._pending_info=pending;self.manual_confirm.set(False)
        ack_ok=True
        if pending:
            self.pending_label.configure(text='上次 #%s %s 尚未核对（%sCP）。请先在游戏人工核对，不会自动清除旧账。'%(pending.get('song'),str(pending.get('difficulty','')).upper(),'费用未知，所选'+str(pending.get('cost')) if pending.get('start_uncertain') else '待核对'+str(pending.get('cost'))))
            self.pending_frame.pack(fill='x',pady=t.px(8),before=self.acts)
            try:ack_ok=self.manual_confirm.get() and int(self.manual_balance.get())>=0
            except ValueError:ack_ok=False
        else:self.pending_frame.pack_forget();self._pending_info=None
        self.manual_box.state(['disabled'] if active else ['!disabled']);self.manual_entry.configure(state='disabled' if active else 'normal')
        self.start_btn.set_enabled(not active and not warn and ack_ok and (not is_cp or self.confirm.get()))
        self.start_btn.set_text('开始活动' if is_cp else '前往对应演出设置')
        self.stop_btn.set_enabled(active)
        mine=run.kind=='activity'
        self.stats.configure(text=ledger_caption(cp) if mine else '')
        self.table.set_rows([(str(r.round),(r.round,'−%s'%r.cost,fmt_int(r.balance_after),'AP未确认' if r.status=='counts_read' else '未读到' if r.ap is None else 'AP' if r.ap else '已结算','已核对' if r.reconciled else '待核对'),'') for r in (self.s.rounds if mine else [])])
    @classmethod
    def badge(cls,store):return ('运行中','accent') if store.run.kind=='activity' and store.run.phase.active else None

def _entry_warning(store):
    if not store.device.connected:return '未连接设备。'
    if store.device.region!='cn':return '当前CP活动画面仅适配国服。'
    if store.device.is_phone:return '当前CP活动画面仅适配MuMu。'
    if store.chart is None:return '请选择当前活动歌曲和难度；不会自动改成历史测试曲。'
    return ''
