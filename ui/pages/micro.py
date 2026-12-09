"""微操：导入 Bestdori「歌曲最佳化」结果，演出时对指定 note 按Bestdori的60Hz帧单位提前或延后。"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Any, List, Optional, Tuple

from ..micro import NOTE_KINDS, OPTIMIZER_URL, ChartNote, MicroPlan, check_plan, parse_optimizer_text, micro_toggle_enabled
from ..model import Store
from ..theme import ICON
from ..widgets import Btn, Card, JacketView, Pill, StatTile, Strip, Table, Toggle, alive, divider, field, fmt_int
from .base import Page


def fmt_time(s: float) -> str:
    return '%d:%06.3f' % (int(s // 60), s % 60)


class PasteDialog(tk.Toplevel):
    """粘贴 Bestdori 结果 → 实时解析 → 保存为方案。"""

    def __init__(self, page: 'MicroPage') -> None:
        t, c = page.t, page.t.c
        super().__init__(page)
        self.page, self.t = page, t
        self._pending = False
        self._open = True
        self.title('粘贴 Bestdori 歌曲最佳化结果')
        self.configure(bg=c['surface'])
        self.transient(page.winfo_toplevel())
        self.geometry('%dx%d' % (t.px(600), t.px(560)))
        body = tk.Frame(self, bg=c['surface'])
        body.pack(fill='both', expand=True, padx=t.px(20), pady=t.px(18))
        ch = page.s.chart
        tk.Label(body, text='把 Bestdori 结果页「概要」里的内容整段复制进来（至少包含「+3.5 @ 105」这样的行）。',
                 font=t.f['small'], fg=c['text2'], bg=c['surface'], anchor='w', justify='left',
                 wraplength=t.px(540)).pack(fill='x')
        # Saving prepares the official numbered chart asynchronously when supported.
        target = '#%d %s · %s · %s 个判定' % (ch.song.id, ch.song.title, ch.diff_label, ch.notes) if ch else '未选择谱面'
        tk.Label(body, text='方案对应谱面：' + target + '\n保存时将准备并核对官方编号谱面；不会猜测编号。', font=t.f['small_b'], fg=c['text'], bg=c['surface'],
                 anchor='w').pack(fill='x', pady=(t.px(8), 0))
        self.text = tk.Text(body, height=12, font=t.f['mono'], bg=c['field'], fg=c['text'], insertbackground=c['text'],
                            relief='flat', highlightthickness=1, highlightbackground=c['border_strong'],
                            highlightcolor=c['accent'], wrap='word')
        self.text.pack(fill='both', expand=True, pady=(t.px(10), 0))
        self.text.bind('<<Modified>>', self._changed)
        self.result = tk.Label(body, text='', font=t.f['small'], fg=c['text2'], bg=c['surface'], anchor='w', justify='left',
                               wraplength=t.px(540))
        self.result.pack(fill='x', pady=(t.px(8), 0))
        f = field(body, t, '方案名称')
        f.pack(fill='x', pady=(t.px(8), 0))
        self.name = tk.StringVar(value=('#%d %s ' % (ch.song.id, ch.diff.upper()) if ch else '') + time.strftime('%m-%d %H:%M'))
        ttk.Entry(f.slot, textvariable=self.name).pack(fill='x')
        acts = tk.Frame(body, bg=c['surface'])
        acts.pack(fill='x', pady=(t.px(14), 0))
        self.save = Btn(acts, t, '保存为方案', icon=ICON.save, variant='primary', command=self._save)
        self.save.pack(side='right')
        Btn(acts, t, '取消', variant='ghost', command=self.destroy).pack(side='right', padx=(0, t.px(8)))
        self.parsed: Tuple[list, dict] = ([], {})
        self._changed()
        self.text.focus_set()
        self.grab_set()

    def _changed(self, _e: Any = None) -> None:
        self.text.edit_modified(False)
        offsets, meta = parse_optimizer_text(self.text.get('1.0', 'end'))
        self.parsed = (offsets, meta)
        ch = self.page.s.chart
        if not offsets:
            msg, tone = '尚未识别到偏移。', 'text3'
        else:
            parts = ['识别到 %d 处偏移（#%d … #%d）' % (len(offsets), offsets[0].index, offsets[-1].index)]
            if meta.get('score'):
                parts.append('预计分数 %s' % fmt_int(meta['score']))  # type: ignore[arg-type]
            if meta.get('skill_order'):
                parts.append('技能次序 %s' % meta['skill_order'])
            if ch and ch.notes and offsets[-1].index > ch.notes:
                parts.append('有序号超过当前谱面判定数 %d，请确认谱面' % ch.notes)
                tone = 'warning'
            else:
                tone = 'success'
            msg = '；'.join(parts)
        self.result.configure(text=msg, fg=self.t.c[tone] if tone != 'text3' else self.t.c['text3'])
        self.save.set_enabled(bool(offsets) and ch is not None and not self._pending)

    def destroy(self) -> None:
        self._open = False
        super().destroy()

    def _save(self) -> None:
        if self._pending or not self._open:
            return
        ch = self.page.s.chart
        offsets, meta = self.parsed
        if not offsets or ch is None:
            return
        # Capture this submission; edits during preparation must not change it.
        offsets, meta = list(offsets), dict(meta)
        name = self.name.get().strip() or '未命名方案'
        self._pending = True
        request = object()
        self._request = request
        self.save.set_enabled(False)

        def failed(message: Any) -> None:
            if not self._open or not self._pending or self._request is not request:
                return
            self._pending = False
            self.result.configure(text='未保存：' + str(message), fg=self.t.c['warning'])
            self.save.set_enabled(bool(self.parsed[0]) and self.page.s.chart is not None)

        def persist(notes: Any) -> None:
            if not self._open or not self._pending or self._request is not request:
                return
            try:
                current = self.page.s.chart
                if current is None or (current.song.id, current.diff) != (ch.song.id, ch.diff):
                    raise ValueError('当前谱面已改变，请重新核对后保存')
                plan = MicroPlan('plan-%d' % int(time.time() * 1000), name, ch.song.id, ch.diff,
                                 len(notes), offsets, meta.get('score'), meta.get('power'), str(meta.get('skill_order', '')),
                                 created=time.strftime('%Y-%m-%d %H:%M'))
                if self.page.b.save_micro_plan(plan) is False:
                    raise ValueError(getattr(self.page.b, 'micro_error', '') or '请查看日志中的谱面/单位核对原因。')
                self.page.sel_plan = plan.id
                self._pending = False
                self.destroy()
            except Exception as exc:
                failed(exc)

        try:
            prepare = getattr(self.page.b, 'prepare_micro_chart', None)
            if callable(prepare):
                self.result.configure(text='正在准备官方编号谱面；概要已保留，请稍候…', fg=self.t.c['text2'])
                accepted = prepare(ch.song.id, ch.diff, persist, failed)
                if accepted is False and self._pending:
                    failed(getattr(self.page.b, 'micro_error', '') or '官方谱面准备请求未受理，请重试')
            else:
                persist(self.page.b.chart_notes(ch.song.id, ch.diff))
        except Exception as exc:
            failed(exc)


class MicroPage(Page):
    key, nav, icon = 'micro', '微操方案', ICON.flash
    title = '微操 · 逐键偏移'
    subtitle = '按实际队伍计算或导入 Bestdori 方案，查看技能覆盖与逐键偏移。'

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        tip = Strip(body, t, 'info', ICON.info, '怎么得到方案',
                    '先点「计算…」输入实际五张卡、技能等级和综合力；也可从 Bestdori 复制结果「概要」后点「粘贴结果」。'
                    'Bestdori数值每单位为1/60秒；搜索范围不保证PERFECT，需先免费排练。')
        tip.pack(fill='x')
        Btn(tip.actions, t, '打开 Bestdori', size='sm', icon=ICON.link,
            command=lambda: self.b.open_url(OPTIMIZER_URL)).pack()

        main = self.col(body)
        main.pack(fill='both', expand=True, pady=(t.px(16), 0))
        main.columnconfigure(0, minsize=t.px(360))
        main.columnconfigure(1, weight=1)
        left = self.col(main)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, t.px(16)))
        right = self.col(main)
        right.grid(row=0, column=1, sticky='nsew')

        plans = Card(left, t, '方案', ICON.flash)
        plans.pack(fill='x')
        self.plan_table = Table(plans.body, t, [('name', '名称', 150, 'w', True), ('chart', '谱面', 90, 'w', False),
                                                ('n', '偏移', 50, 'center', False, 'num')],
                                height=4, on_select=lambda iid: self._select(iid), empty='还没有方案。先点「计算…」填写实际队伍，或粘贴官网概要。',
                                art=self.ctx.assets.mascot('calm', 56))
        self.plan_table.pack(fill='x')
        acts = tk.Frame(plans.body, bg=plans.bg)
        acts.pack(fill='x', pady=(t.px(10), 0))
        Btn(acts, t, '粘贴结果…', icon=ICON.add, variant='primary', command=self._paste).pack(side='left')
        Btn(acts, t, '计算…', variant='ghost', command=self._calculate).pack(side='left')
        self.del_btn = Btn(acts, t, '删除', icon=ICON.close, variant='ghost', command=self._delete)
        self.del_btn.pack(side='left', padx=(t.px(8), 0))
        divider(plans.body, t).pack(fill='x', pady=t.px(12))
        self.active = tk.BooleanVar(value=False)
        self.active_toggle = Toggle(plans.body, t, '演出时应用所选方案', self.active, command=self._toggle,
                                    hint='仅匹配歌曲和难度时应用；切换其他谱面使用原谱并记录，可随时停用。')
        self.active_toggle.pack(anchor='w')

        chk = Card(left, t, '应用前核对', ICON.checklist)
        chk.pack(fill='x', pady=(t.px(16), 0))
        self.checks = tk.Frame(chk.body, bg=chk.bg)
        self.checks.pack(fill='x')

        # ---- 右栏
        summary = Card(right, t, '方案概要', ICON.report)
        summary.pack(fill='x')
        self.sum_state = Pill(summary.actions, t, '', 'neutral', size='md')
        self.sum_state.pack(side='right')
        head = tk.Frame(summary.body, bg=summary.bg)
        head.pack(fill='x')
        self.sum_jacket = JacketView(head, t, self.ctx.assets, 48, 6)
        self.sum_jacket.pack(side='left', padx=(0, t.px(12)))
        hb = tk.Frame(head, bg=summary.bg)
        hb.pack(side='left', fill='x', expand=True)
        self.sum_title = tk.Label(hb, text='', font=t.f['h2'], fg=c['text'], bg=summary.bg, anchor='w')
        self.sum_title.pack(fill='x')
        self.sum_meta = tk.Label(hb, text='', font=t.f['small'], fg=c['text2'], bg=summary.bg, anchor='w')
        self.sum_meta.pack(fill='x')
        stats = tk.Frame(summary.body, bg=summary.bg)
        stats.pack(fill='x', pady=(t.px(12), 0))
        self.stat = {}
        for i, (key, label) in enumerate((('score', '预计分数'), ('power', '乐团总合力'), ('order', '技能发动次序'), ('n', '偏移'))):
            stats.columnconfigure(i, weight=1, uniform='ms')
            tk.Label(stats, text=label, font=t.f['small'], fg=c['text2'], bg=summary.bg).grid(row=0, column=i, sticky='w')
            v = tk.Label(stats, text='—', font=t.f['num_m'], fg=c['text'], bg=summary.bg)
            v.grid(row=1, column=i, sticky='w')
            self.stat[key] = v
        tk.Label(summary.body, text='偏移分布（横轴为谱面时间；向上 = 延后，向下 = 提前）', font=t.f['small'],
                 fg=c['text3'], bg=summary.bg, anchor='w').pack(fill='x', pady=(t.px(14), t.px(4)))
        self.timeline = tk.Canvas(summary.body, height=t.px(96), bg=c['sunken'], highlightthickness=0)
        self.timeline.pack(fill='x')
        self.timeline.bind('<Configure>', lambda e: self._draw_timeline())
        self.timeline.bind('<Motion>', self._hover)
        self.hover = tk.Label(summary.body, text='', font=t.f['small'], fg=c['text2'], bg=summary.bg, anchor='w')
        self.hover.pack(fill='x', pady=(t.px(4), 0))

        rows = Card(right, t, '逐键偏移', ICON.touch, '偏移按 Bestdori 原值；正值延后、负值提前，叠加在「触发延迟」之上。')
        rows.pack(fill='both', expand=True, pady=(t.px(16), 0))
        self.table = Table(rows.body, t, [('i', '键序号', 64, 'center', False, 'num'), ('time', '原始 → 应用 (秒)', 155, 'w', False, 'muted'),
                                          ('kind', '类型', 96, 'w', False), ('off', 'BD帧 / 毫秒', 145, 'e', False, 'signed'),
                                          ('dir', '方向', 60, 'center', False, 'muted'), ('range', '搜索范围(BD帧)', 110, 'center', False, 'muted'),
                                          ('ok', '状态', 80, 'center', True, 'pill')],
                           height=8, empty='先计算实际队伍或粘贴官网概要，再选择方案查看偏移')
        self.table.pack(fill='both', expand=True)

        self.sel_plan: Optional[str] = None
        self.notes: List[ChartNote] = []
        self._notes_key: Optional[Tuple[int, str]] = None
        self.s.on('micro chart settings', self.refresh)

    # ---- 数据 ------------------------------------------------------------
    def _plan(self) -> Optional[MicroPlan]:
        plans = self.s.micro.plans
        return next((p for p in plans if p.id == self.sel_plan), None) or (plans[0] if plans else None)

    def _load_notes(self, plan: Optional[MicroPlan]) -> None:
        key = (plan.song_id, plan.diff) if plan else None
        if key != self._notes_key:
            self._notes_key = key
            self.notes = self.b.chart_notes(*key) if key else []

    def _select(self, iid: Optional[str]) -> None:
        if iid and iid != self.sel_plan:
            self.sel_plan = iid
            self.refresh()

    def _paste(self) -> None:
        if self.s.chart is None:
            self.ctx.go('charts')
            return
        PasteDialog(self)

    def _calculate(self) -> None:
        chart=self.s.chart
        if chart is None:return
        try:
            context=self.b.optimizer_context(chart.song.id,chart.diff)
            from optimizer_dialog import open_optimizer_dialog
            def completed(result):
                if not alive(self):return False
                try:
                    plan_id=self.b.save_optimizer_result(result,chart.song.id,chart.diff,context['chart_sha256'])
                    if not plan_id:return False
                    self.sel_plan=plan_id;self.refresh();return True
                except Exception as exc:
                    self.b.log('保存计算结果失败：'+str(exc),'error');return False
            open_optimizer_dialog(self.winfo_toplevel(),completed,song_id=chart.song.id,
                                  difficulty=chart.diff,song_level=chart.difficulty.level if chart.difficulty else None,
                                  cache_dir=self.b.output_root/'官方计算缓存',chart=context['chart'])
        except Exception as exc:self.b.log('打开计算失败：'+str(exc),'error')

    def _delete(self) -> None:
        plan = self._plan()
        if plan:
            self.b.delete_micro_plan(plan.id)
            self.sel_plan = None

    def _toggle(self, on: bool) -> None:
        plan = self._plan()
        self.b.set_active_micro(plan.id if on and plan else None)

    # ---- 刷新 ------------------------------------------------------------
    def refresh(self) -> None:
        t, c = self.t, self.t.c
        if not alive(self.table):
            return
        ms = self.s.micro
        plan = self._plan()
        if plan:
            self.sel_plan = plan.id
        self._load_notes(plan)
        self.plan_table.set_rows([(p.id, (p.name + ('（示例）' if p.preview else ''), '#%d %s' % (p.song_id, p.diff.upper()),
                                          len(p.offsets)), 'accent' if p.id == ms.active else '') for p in ms.plans])
        if plan:
            self.plan_table.select(plan.id)
        self.del_btn.set_enabled(plan is not None)

        if bool(self.active.get()) != bool(plan and ms.active == plan.id):
            self.active.set(bool(plan and ms.active == plan.id))
        # 核对
        for w in self.checks.winfo_children():
            w.destroy()
        ch = self.s.chart
        if plan:
            try:
                jitter = float(self.s.settings.get('jitter', 0) or 0)
            except (ValueError,TypeError):
                jitter = float('nan')
            self.active_toggle.set_enabled(micro_toggle_enabled(plan,ms.active,ch.song.id if ch else None,ch.diff if ch else None,self.notes,jitter))
            icons = {'success': ICON.check, 'warning': ICON.warning, 'danger': ICON.error, 'info': ICON.info}
            for tone, text in check_plan(plan, ch.song.id if ch else None, ch.diff if ch else None, self.notes, jitter):
                row = tk.Frame(self.checks, bg=c['surface'])
                row.pack(fill='x', pady=t.px(2))
                tk.Label(row, text=icons[tone], font=t.f['icon_s'], fg=t.tone(tone)[0], bg=c['surface']).pack(side='left', anchor='n', padx=(0, t.px(8)), pady=(t.px(2), 0))
                tk.Label(row, text=text, font=t.f['small'], fg=c['danger'] if tone == 'danger' else c['text'], bg=c['surface'],
                         anchor='w', justify='left', wraplength=t.px(290)).pack(side='left', fill='x')
        else:
            self.active_toggle.set_enabled(False)
            tk.Label(self.checks, text='尚无方案：先点“计算…”输入实际队伍，或粘贴官网概要。', font=t.f['small'], fg=c['text3'], bg=c['surface']).pack(anchor='w')
        # 概要
        self.sum_jacket.set(plan.song_id if plan else None, plan.diff if plan else None)
        if plan:
            song = next((s for s in self.b.search(str(plan.song_id)) if s.id == plan.song_id), None)
            self.sum_title.configure(text='%s%s' % (plan.name, '（示例数据）' if plan.preview else ''))
            self.sum_meta.configure(text='#%d %s · %s · %d 个判定 · 导入于 %s' % (
                plan.song_id, song.title if song else '', plan.diff.upper(), plan.notes_total, plan.created or '—'))
            self.stat['score'].configure(text=fmt_int(plan.score))
            self.stat['power'].configure(text=fmt_int(plan.power))
            self.stat['order'].configure(text=plan.skill_order or '—')
            self.stat['n'].configure(text='%d 处' % len(plan.offsets))
            matches = bool(ch and ch.song.id == plan.song_id and ch.diff == plan.diff)
            if ms.active == plan.id:
                self.sum_state.set('已启用' if matches else '当前用原谱 · 微操未应用', 'success' if matches else 'warning')
            else:
                self.sum_state.set('未启用', 'neutral')
        else:
            self.sum_title.configure(text='未选择方案')
            self.sum_meta.configure(text='')
            for v in self.stat.values():
                v.configure(text='—')
            self.sum_state.set('—', 'neutral')
        # 逐键
        by_index = {n.index: n for n in self.notes}
        rows = []
        for o in (plan.offsets if plan else []):
            n = by_index.get(o.index)
            name, (lo, hi) = NOTE_KINDS.get(n.kind, ('?', (-8.5, 8.5))) if n else ('—', (-8.5, 8.5))
            ok = n is not None and lo <= o.offset_ms <= hi
            rows.append((str(o.index), ('#%d' % o.index, ('%.3f → %.3f' % (n.time_s,n.time_s+o.seconds)) if n else '—', name, '%+g BD帧 / %+.2f ms' % (o.offset_ms,o.milliseconds),
                                        '延后' if o.offset_ms > 0 else '提前' if o.offset_ms < 0 else '—',
                                        '%+g ~ %+g' % (lo, hi), '✓ 可用' if ok else '超出范围'), '' if ok else 'bad'))
        self.table.set_rows(rows)
        self._draw_timeline()

    def _draw_timeline(self) -> None:
        cv, t, c = self.timeline, self.t, self.t.c
        cv.delete('all')
        w, h = cv.winfo_width(), cv.winfo_height()
        plan = self._plan()
        if w < 20 or plan is None:
            return
        pad = t.px(10)
        mid = h / 2
        cv.create_line(pad, mid, w - pad, mid, fill=c['border_strong'])
        total = max((n.time_s for n in self.notes), default=plan.notes_total or 1) or 1
        by_index = {n.index: n for n in self.notes}
        self._marks = []
        for o in plan.offsets:
            n = by_index.get(o.index)
            pos = (n.time_s / total) if n else (o.index / max(plan.notes_total, 1))
            x = pad + pos * (w - 2 * pad)
            y = mid - (o.offset_ms / 12.5) * (h / 2 - pad)
            color = c['accent'] if o.offset_ms > 0 else c['info']
            cv.create_line(x, mid, x, y, fill=color, width=t.px(3))
            cv.create_oval(x - t.px(3), y - t.px(3), x + t.px(3), y + t.px(3), fill=color, outline='')
            self._marks.append((x, o, n))
        cv.create_text(pad, t.px(4), text='延后', anchor='nw', font=t.f['small'], fill=c['text3'])
        cv.create_text(pad, h - t.px(4), text='提前', anchor='sw', font=t.f['small'], fill=c['text3'])

    def _hover(self, e: Any) -> None:
        marks = getattr(self, '_marks', [])
        if not marks:
            return
        x, o, n = min(marks, key=lambda m: abs(m[0] - e.x))
        if abs(x - e.x) > self.t.px(12):
            self.hover.configure(text='')
            return
        kind = NOTE_KINDS.get(n.kind, ('?',))[0] if n else '?'
        self.hover.configure(text='#%d · %s · %s · %+g BD帧（%s）' % (
            o.index, fmt_time(n.time_s) if n else '—', kind, o.offset_ms, '延后' if o.offset_ms > 0 else '提前'))

    @classmethod
    def badge(cls, store: Store) -> Optional[Tuple[str, str]]:
        plan = store.micro.active_plan()
        if plan is None:
            return None
        ch = store.chart
        ok = bool(ch and ch.song.id == plan.song_id and ch.diff == plan.diff)
        return ('启用', 'success') if ok else ('不符', 'warning')
