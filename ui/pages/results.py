"""每局结果：按记录目录查看每一局的判定、连胜、点数核对与结算截图。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk
from typing import Optional, Tuple

from ..drawing import draw_placeholder, draw_result, fit_16_9
from ..model import RoundResult, Session, Store
from ..theme import ICON
from ..widgets import KV, Btn, Card, Pill, Strip, Table, alive, fmt_int
from .ap_streak import ROUND_COLUMNS, round_cells, round_tone
from .base import Page


class ResultsPage(Page):
    key, nav, icon = 'results', '每局结果', ICON.report
    title = '每局结果'
    subtitle = '每一局的判定、最高连击、是否 AP、连胜与点数核对；可打开记录目录查看结算截图。'
    scroll = False

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        self.preview = Strip(body, t, 'warning', ICON.info, '示例成绩 · 预览数据',
                             '以下成绩、截图与路径由预览程序生成，不是真实游戏结果。')
        # ---- 工具条
        bar = self.col(body)
        bar.pack(fill='x', pady=(0, t.px(12)))
        self.bar = bar
        tk.Label(bar, text='记录', font=t.f['small_b'], fg=c['text2'], bg=c['bg']).pack(side='left', padx=(0, t.px(8)))
        self.session_var = tk.StringVar()
        self.session_box = ttk.Combobox(bar, textvariable=self.session_var, state='readonly', width=46)
        self.session_box.pack(side='left')
        self.session_box.bind('<<ComboboxSelected>>', lambda e: self._pick_session())
        self.s_phase = Pill(bar, t, '', 'neutral', dot=True, bg=c['bg'])
        self.s_phase.pack(side='left', padx=(t.px(10), 0))
        self.open_btn = Btn(bar, t, '打开记录目录', icon=ICON.folder, command=self._open_dir)
        self.open_btn.pack(side='right')
        self.resume_btn = Btn(bar, t, '继续核对此前一局', icon=ICON.restore, variant='primary', command=self._resume_selected,
                              tip='挑战已开局扣点、但结算读取中断时使用。请保持游戏停在该局的判定明细页。')
        self.resume_btn.pack(side='right', padx=(0, t.px(8)))
        self.reason = Strip(body, t, 'neutral', ICON.info, '', '')

        # ---- 主体
        main = self.col(body)
        main.pack(fill='both', expand=True)
        self.main = main
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, minsize=t.px(340))
        main.rowconfigure(0, weight=1)
        panel = Card(main, t, pad=10)
        panel.grid(row=0, column=0, sticky='nsew', padx=(0, t.px(16)))
        self.table = Table(panel.body, t, ROUND_COLUMNS,
                           height=14, on_select=lambda iid: self._detail(), empty='这个记录还没有结果。',
                           art=self.ctx.assets.mascot('calm', 72))
        self.table.pack(fill='both', expand=True)
        det = Card(main, t, '本局详情', ICON.report)
        det.grid(row=0, column=1, sticky='nsew')
        det.configure(width=t.px(340))
        det.pack_propagate(False)   # 宽度固定，不随内容撑开，表格才有足够空间
        self.det = det
        self.d_badge = Pill(det.actions, t, '', 'neutral')
        self.d_badge.pack(side='right')
        d = det.body
        self.shot = tk.Canvas(d, height=t.px(150), bg=det.bg, highlightthickness=0)
        self.shot.pack(fill='x')
        self.shot.bind('<Configure>', lambda e: self._draw_shot())
        grid = tk.Frame(d, bg=det.bg)
        grid.pack(fill='x', pady=(t.px(12), t.px(6)))
        self.counts = {}
        for i, (label, key) in enumerate((('PERFECT', 'perfect'), ('GREAT', 'great'), ('GOOD', 'good'),
                                          ('BAD', 'bad'), ('MISS', 'miss'))):
            grid.columnconfigure(i, weight=1, uniform='cnt')
            tk.Label(grid, text=label, font=t.f['small_b'], fg=c['text2'], bg=det.bg).grid(row=0, column=i, sticky='w')
            v = tk.Label(grid, text='—', font=t.f['num_m'], fg=c['text'], bg=det.bg)
            v.grid(row=1, column=i, sticky='w')
            self.counts[key] = v
        self.kv = KV(d, t, ['最高连击', '当前连胜', '点数'], key_width=64, wrap=220)
        self.kv.pack(fill='x')
        self.note = tk.Label(d, text='', font=t.f['small'], fg=c['warning'], bg=det.bg, anchor='w', justify='left',
                             wraplength=t.px(300))
        self.note.pack(fill='x', pady=(t.px(4), 0))
        self.shot_btn = Btn(det.actions, t, '', icon=ICON.camera, size='sm', variant='ghost', command=self._open_shot,
                            tip='打开这一局的结算截图')
        self.shot_btn.pack(side='right', padx=(0, t.px(6)))
        self.selected_session: Optional[str] = None
        self._last_top: Optional[str] = None
        self._last_res: Optional[str] = None
        self.round: Optional[RoundResult] = None
        self.s.on('sessions resumable run', self.refresh)

    # ---- 数据 ------------------------------------------------------------
    def _session(self) -> Optional[Session]:
        sessions = self.s.sessions
        if not sessions:
            return None
        found = next((x for x in sessions if x.id == self.selected_session), None)
        return found or sessions[0]

    def _pick_session(self) -> None:
        index = self.session_box.current()
        if 0 <= index < len(self.s.sessions):
            self.selected_session = self.s.sessions[index].id
        self.refresh(keep=False)

    def _open_dir(self) -> None:
        s = self._session()
        if s:
            self.b.open_path(s.path)

    def _open_shot(self) -> None:
        if self.round and self.round.screenshot:
            self.b.open_path(self.round.screenshot)

    def refresh(self, keep: bool = True) -> None:  # type: ignore[override]
        t, c = self.t, self.t.c
        sessions = self.s.sessions
        if not alive(self.table):
            return
        self.session_box.configure(values=['%s · %s' % (' '.join(x.id.split('-')[:2]), x.title) for x in sessions])
        s = self._session()
        if s is None:
            self.session_var.set('')
            self.table.set_rows([])
            self.s_phase.set('无记录', 'neutral')
            self._detail()
            return
        # 出现新记录或可继续核对的记录时，自动切过去
        top = sessions[0].id
        res = self.s.resumable.id if self.s.resumable else None
        if top != self._last_top or (res and res != self._last_res):
            self.selected_session = res or top
            keep = False
        self._last_top, self._last_res = top, res
        s = self._session() or s
        if not keep or self.selected_session is None or self.selected_session not in [x.id for x in sessions]:
            self.selected_session = s.id
        self.session_box.current(sessions.index(s))
        self.s_phase.set(s.phase.label, s.phase.tone)
        if any(r.preview for r in s.rounds):
            self.preview.pack(fill='x', pady=(0, t.px(12)), before=self.bar)
        else:
            self.preview.pack_forget()
        if s.reason:
            icon = {'danger': ICON.error, 'warning': ICON.wrench, 'success': ICON.check}.get(s.phase.tone, ICON.info)
            self.reason.set(s.phase.tone if s.phase.tone != 'accent' else 'info', icon, s.phase.label, s.reason)
            self.reason.pack(fill='x', pady=(0, t.px(12)), before=self.main)
        else:
            self.reason.pack_forget()
        self.resume_btn.set_enabled(bool(s.resumable) and not self.s.run.phase.active)
        rows = [(str(r.round), round_cells(r), round_tone(r)) for r in s.rounds]
        self.table.set_rows(rows)
        if not self.table.selected() or not keep:
            last = self.table.last()
            if last:
                self.table.select(last)
        self._detail()

    def _detail(self) -> None:
        t, c = self.t, self.t.c
        s = self._session()
        iid = self.table.selected()
        r = next((x for x in s.rounds if str(x.round) == iid), None) if s else None
        self.round = r
        if r is None:
            self.det.set_title('本局详情')
            self.d_badge.set('—', 'neutral')
            for v in self.counts.values():
                v.configure(text='—', fg=c['text3'])
            for k in ('最高连击', '当前连胜', '点数'):
                self.kv.set(k, '—')
            self.note.configure(text='')
            self.shot_btn.set_enabled(False)
        else:
            self.det.set_title('第 %d 局 · %s' % (r.round, r.time))
            if r.status == 'interrupted':
                self.d_badge.set('待核对', 'warning')
            elif r.ap is None:
                self.d_badge.set('AP未确认' if r.status=='counts_read' else '未读到', 'warning')
            else:
                self.d_badge.set('ALL PERFECT' if r.ap else '非 AP', 'success' if r.ap else 'danger')
            for key, v in self.counts.items():
                n = getattr(r, key)
                if n is None or (r.ap is None and r.status!='counts_read'):
                    v.configure(text='—', fg=c['text3'])
                else:
                    tone = c['success'] if key == 'perfect' else (c['danger'] if key == 'miss' else c['warning']) if n else c['text3']
                    v.configure(text=fmt_int(n), fg=tone)
            self.kv.set('最高连击', '%s / %s' % (fmt_int(r.max_combo), fmt_int(r.notes)) if r.max_combo is not None else '—')
            self.kv.set('当前连胜', str(r.streak))
            if r.cost:
                if r.reconciled:
                    self.kv.set('点数', '−%d CP · 已核对（%s → %s）' % (r.cost, fmt_int(r.balance_before), fmt_int(r.balance_after)), 'success')
                else:
                    self.kv.set('点数', '−%d CP · 待核对（开局前 %s）' % (r.cost, fmt_int(r.balance_before)), 'warning')
            else:
                self.kv.set('点数', '免费排练，不计 CP')
            self.note.configure(text=r.note)
            self.shot_btn.set_enabled(bool(r.screenshot) and r.status != 'interrupted')
        self._draw_shot()

    def _draw_shot(self) -> None:
        cv = self.shot
        cv.delete('all')
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 10:
            return
        box = fit_16_9(w, h)
        if self.round is None:
            draw_placeholder(cv, box, self.t, '选择一局查看结算截图')
        elif self.round.status == 'interrupted':
            draw_placeholder(cv, box, self.t, '结算读取中断：没有可用的结算截图')
        elif not self.round.preview:
            target = (self.round.screenshot, max(1, int(box[2])), max(1, int(box[3])))
            if getattr(self, '_shot_target', None) != target:
                self._shot_target, self._shot_image = target, None
                if target[0]:
                    try:
                        with Image.open(target[0]) as original:
                            original.thumbnail(target[1:])
                            self._shot_image = ImageTk.PhotoImage(original.copy(), master=cv)
                    except (ValueError, OSError):
                        pass
            if self._shot_image is None:
                draw_placeholder(cv, box, self.t, '这局没有可用的结算截图')
            else:
                cv.create_image(w / 2, h / 2, image=self._shot_image)
        else:
            size = max(16, int(box[3] * 0.17 / self.t.scale))
            draw_result(cv, box, self.t, self.round, self.ctx.assets.jacket(self.round.song_id, size, 4))

    @classmethod
    def badge(cls, store: Store) -> Optional[Tuple[str, str]]:
        return ('可核对', 'warning') if store.resumable else None

    def _resume_selected(self) -> None:
        session = self._session()
        if session is not None:
            self.b.resume_pending(session.path)
