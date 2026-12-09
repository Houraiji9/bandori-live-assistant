"""运行记录：按级别筛选、搜索；选中一条查看阶段、原因、建议与相关文件。"""
from __future__ import annotations

import tkinter as tk
from typing import List, Optional, Tuple

from ..model import LogEntry, Store
from ..theme import ICON
from ..widgets import KV, Btn, Card, Pill, SearchBox, Segmented, Table, alive
from .base import Page

LEVELS = {'info': ('信息', 'neutral', ''), 'ok': ('完成', 'success', 'ok'), 'warn': ('警告', 'warning', 'warn'),
          'error': ('错误', 'danger', 'bad')}


class LogsPage(Page):
    key, nav, icon = 'logs', '运行记录', ICON.history
    title = '运行记录'
    subtitle = '每一步操作与识别结果。选中一条错误可查看发生阶段、原因和处理建议。'
    scroll = False

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        bar = self.col(body)
        bar.pack(fill='x', pady=(0, t.px(12)))
        self.level = tk.StringVar(value='all')
        self.seg = Segmented(bar, t, [('all', '全部'), ('error', '错误'), ('warn', '警告'), ('ok', '完成'), ('info', '信息')],
                             self.level, command=lambda v: self.refresh())
        self.seg.pack(side='left')
        self.query = tk.StringVar()
        self.query.trace_add('write', lambda *a: self.refresh())
        sb = SearchBox(bar, t, self.query, '搜索记录内容')
        sb.pack(side='left', fill='x', expand=True, padx=(t.px(12), t.px(12)))
        Btn(bar, t, '复制所选', icon=ICON.copy, command=self._copy).pack(side='right')
        Btn(bar, t, '打开日志目录', icon=ICON.folder, command=lambda: self.b.open_path(self.b.log_dir())).pack(
            side='right', padx=(0, t.px(8)))

        main = self.col(body)
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, minsize=t.px(360))
        main.rowconfigure(0, weight=1)
        panel = Card(main, t, pad=10)
        panel.grid(row=0, column=0, sticky='nsew', padx=(0, t.px(16)))
        self.table = Table(panel.body, t, [('time', '时间', 78, 'w', False, 'muted'), ('lv', '级别', 62, 'center', False, 'pill'),
                                     ('stage', '阶段', 110, 'w', False, 'muted'), ('text', '内容', 420, 'w', True)],
                           height=16, on_select=lambda iid: self._detail(), empty='没有符合条件的记录')
        self.table.pack(fill='both', expand=True)
        det = Card(main, t, '记录详情', ICON.info)
        det.grid(row=0, column=1, sticky='nsew')
        self.d_level = Pill(det.actions, t, '', 'neutral', size='md')
        self.d_level.pack(side='right')
        d = det.body
        head = tk.Frame(d, bg=det.bg)
        head.pack(fill='x')
        self.d_art = tk.Label(head, bg=det.bg, image=self.ctx.assets.mascot('alert', 60) or '')
        self.d_text = tk.Label(head, text='', font=t.f['base_b'], fg=c['text'], bg=det.bg, anchor='w', justify='left',
                               wraplength=t.px(250))
        self.d_text.pack(side='left', fill='x', expand=True)
        self.kv = KV(d, t, ['时间', '阶段'], key_width=48)
        self.kv.pack(fill='x', pady=(t.px(10), 0))
        self.sections = {}
        for key, title in (('detail', '具体原因'), ('hint', '建议'), ('file', '相关文件')):
            box = tk.Frame(d, bg=det.bg)
            tk.Label(box, text=title, font=t.f['small_b'], fg=c['text2'], bg=det.bg).pack(anchor='w')
            lb = tk.Label(box, text='', font=t.f['small'] if key != 'file' else t.f['mono'], fg=c['text'], bg=det.bg,
                          anchor='w', justify='left', wraplength=t.px(320))
            lb.pack(fill='x', pady=(t.px(2), 0))
            self.sections[key] = (box, lb)
        self.open_file = Btn(d, t, '打开相关文件', icon=ICON.folder, size='sm', command=self._open)
        self.counts = tk.Label(body, text='', font=t.f['small'], fg=c['text3'], bg=c['bg'], anchor='w')
        self.counts.pack(fill='x', pady=(t.px(8), 0))
        self.visible: List[LogEntry] = []
        self.s.on('logs', self.refresh)

    def _filtered(self) -> List[Tuple[int, LogEntry]]:
        level, q = self.level.get(), self.query.get().strip().casefold()
        out = []
        for i, e in enumerate(self.s.logs):
            if level != 'all' and e.level != level:
                continue
            if q and q not in (e.text + e.stage + e.detail).casefold():
                continue
            out.append((i, e))
        return out

    def refresh(self) -> None:
        if not alive(self.table):
            return
        items = self._filtered()
        at_end = self.table.selected() in (None, self.table.last())
        rows = [(str(i), (e.time, LEVELS[e.level][0], e.stage, e.text), LEVELS[e.level][2]) for i, e in items]
        self.table.set_rows(rows)
        if items and (at_end or not self.table.selected()):
            errors = [i for i, e in items if e.level == 'error']
            self.table.select(str(errors[-1] if errors and self.level.get() in ('all', 'error') else items[-1][0]))
        n = len(self.s.logs)
        errs = sum(1 for e in self.s.logs if e.level == 'error')
        warns = sum(1 for e in self.s.logs if e.level == 'warn')
        self.counts.configure(text='共 %d 条 · 错误 %d · 警告 %d · 当前显示 %d 条' % (n, errs, warns, len(items)))
        self._detail()

    def _entry(self) -> Optional[LogEntry]:
        iid = self.table.selected()
        if iid is None:
            return None
        try:
            return self.s.logs[int(iid)]
        except (ValueError, IndexError):
            return None

    def _detail(self) -> None:
        t = self.t
        e = self._entry()
        for box, _ in self.sections.values():
            box.pack_forget()
        self.open_file.pack_forget()
        if e is None:
            self.d_text.configure(text='选择一条记录查看详情')
            self.d_level.set('—', 'neutral')
            self.kv.set('时间', '—')
            self.kv.set('阶段', '—')
            return
        label, tone, _ = LEVELS[e.level]
        self.d_level.set(label, tone)
        if e.level == 'error' and self.d_art.cget('image'):
            self.d_art.pack(side='right', anchor='n', padx=(t.px(8), 0))
        else:
            self.d_art.pack_forget()
        self.d_text.configure(text=e.text, fg=t.tone(tone)[0] if e.level == 'error' else t.c['text'])
        self.kv.set('时间', e.time)
        self.kv.set('阶段', e.stage or '—')
        for key in ('detail', 'hint', 'file'):
            value = getattr(e, key)
            box, lb = self.sections[key]
            if value:
                lb.configure(text=value)
                box.pack(fill='x', pady=(t.px(12), 0))
        if e.file:
            self.open_file.pack(anchor='w', pady=(t.px(8), 0))

    def _copy(self) -> None:
        e = self._entry()
        if e is None:
            return
        text = '%s [%s] %s %s' % (e.time, LEVELS[e.level][0], e.stage, e.text)
        if e.detail:
            text += '\n原因：' + e.detail
        if e.hint:
            text += '\n建议：' + e.hint
        self.clipboard_clear()
        self.clipboard_append(text)

    def _open(self) -> None:
        e = self._entry()
        if e and e.file:
            self.b.open_path(e.file)
