"""主窗口：深色侧栏（标志 + 导航）+ 浅色内容区（顶部信息条 + 页面）+ 深色「正在演出」底栏。"""
from __future__ import annotations

import queue
import time
import tkinter as tk
from tkinter import ttk
from typing import Dict, Optional, Tuple, Type

from .assets import Assets
from .backend import Backend
from .model import REGION_NAMES, Store
from .pages import PAGE_GROUPS
from .pages.base import Page
from .theme import DIFF_COLORS, ICON, Theme, set_dark_titlebar
from .widgets import Btn, Corners, Dot, JacketView, Pill, Segmented, Tooltip, alive, elide, mix, round_rect

ENTRY_CLASSES = ('TEntry', 'Entry', 'TSpinbox', 'Spinbox', 'TCombobox', 'Text', 'Listbox')


def hms(seconds: float) -> str:
    s = max(0, int(seconds))
    return '%02d:%02d:%02d' % (s // 3600, s // 60 % 60, s % 60)


class Ctx:
    """传给每个页面的共享对象。"""

    def __init__(self, app: 'App') -> None:
        self.app = app
        self.root = app.root
        self.t = app.theme
        self.store = app.store
        self.backend = app.backend
        self.assets = app.assets

    def go(self, key: str) -> None:
        self.app.show(key)

    def set_theme(self, mode: str) -> None:
        self.app.root.after_idle(lambda: self.app.set_theme(mode))

    def page(self, key: str) -> Optional[Page]:
        return self.app.pages.get(key)


class NavItem(tk.Frame):
    """深色侧栏中的一项：图标 + 文字 + 徽标；选中为圆角浅块 + 粉色图标。"""

    def __init__(self, master: tk.Misc, app: 'App', cls: Type[Page], index: int) -> None:
        t = app.theme
        c = t.c
        super().__init__(master, bg=c['nav_bg'], cursor='hand2', height=t.px(40))
        self.app, self.cls, self.t = app, cls, t
        self.selected = self.hover = False
        self.pack_propagate(False)
        self.ic = tk.Label(self, text=cls.icon, font=t.f['icon'], bg=c['nav_bg'], width=2)
        self.ic.pack(side='left', padx=(t.px(12), t.px(8)))
        self.lb = tk.Label(self, text=cls.nav, font=t.f['base'], bg=c['nav_bg'], anchor='w')
        self.lb.pack(side='left', fill='x', expand=True)
        self.badge: Optional[Pill] = None
        self.dot: Optional[Dot] = None
        self.corners = Corners(self, t.px(10), c['nav_bg'], c['nav_bg'])
        for w in [self, self.ic, self.lb] + self.corners.widgets():
            w.bind('<Button-1>', lambda e: app.show(cls.key))
            w.bind('<Enter>', lambda e: self._hover(True))
            w.bind('<Leave>', lambda e: self._hover(False))
        Tooltip(self, t, 'Ctrl+%d' % (index % 10) if index <= 10 else '')
        self.paint()

    def _hover(self, on: bool) -> None:
        self.hover = on
        self.paint()

    def paint(self) -> None:
        c = self.t.c
        bg = c['nav_sel'] if self.selected else c['nav_hover'] if self.hover else c['nav_bg']
        for w in (self, self.ic, self.lb):
            w.configure(bg=bg)
        self.ic.configure(fg=c['accent'] if self.selected else c['nav_text'])
        self.lb.configure(fg=c['nav_active'] if self.selected or self.hover else c['nav_text'],
                          font=self.t.f['base_b'] if self.selected else self.t.f['base'])
        self.corners.paint(c['nav_bg'], bg)
        for w in (self.badge, self.dot):
            if w is not None:
                w.configure(bg=bg)
        if self.badge is not None:
            self.badge.draw()
        if self.dot is not None:
            self.dot.set(getattr(self, '_dot_tone', 'neutral'))

    def set_badge(self, spec: Optional[Tuple[str, str]]) -> None:
        t = self.t
        for w in (self.badge, self.dot):
            if w is not None:
                w.destroy()
        self.badge = self.dot = None
        if spec is None:
            return
        text, tone = spec
        if text:
            fg = t.tone(tone)[0] if tone != 'accent' else t.c['accent']
            self.badge = Pill(self, t, text, tone, bg=self['bg'], colors=(fg, '#FFFFFF'))
            self.badge.pack(side='right', padx=(t.px(4), t.px(12)))
            self.badge.bind('<Button-1>', lambda e: self.app.show(self.cls.key))
        else:
            self._dot_tone = tone
            self.dot = Dot(self, t, tone, 8, bg=self['bg'])
            self.dot.pack(side='right', padx=(t.px(4), t.px(16)))
        for w in self.corners.widgets():
            w.lift()


class App:
    def __init__(self, root: tk.Tk, backend: Backend, theme: Optional[str] = None, page: str = 'device') -> None:
        self.root, self.backend = root, backend
        self.store = Store()
        self.pages: Dict[str, Page] = {}
        self.nav_items: Dict[str, NavItem] = {}
        self.current = page
        self.seen_errors = 0
        root.title('邦多利 · 自用演出助手' + ('（界面预览 · 示例数据）' if backend.is_preview else ''))
        from .assets import install_window_icon
        install_window_icon(root)
        backend.start()
        self._drain()
        if not backend.is_preview:
            saved = self.store.settings
            self.store.options['ap_route'] = 'practice'
            self.store.options['ap_goal'] = int(saved.get('ap_goal', 1))
            for key in ('count', 'speed', 'room', 'pick', 'auto_song', 'auto_restart', 'mining_queue'):
                if key in saved:
                    self.store.options[key] = saved[key]
            self.store.options['judgment'] = saved.get('profile', 'AP')
        mode = theme or ('dark' if self.store.settings.get('theme') == '深色' else 'light')
        self.theme = Theme(root, mode)
        self.assets = Assets(backend.asset_dirs(), self.theme.scale, master=root)
        px = self.theme.px
        w, h = px(1280), px(800)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(w, sw - px(40)), min(h, sh - px(80))
        root.geometry('%dx%d+%d+%d' % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 3)))
        root.minsize(min(px(1100), w), min(px(700), h))
        self.build()
        self._bind_global()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<Unmap>', self._unmap, add='+')
        root.after(40, self.poll)
        root.after(1000, self.tick)

    # ================================================================ 构建
    def build(self) -> None:
        root, t = self.root, self.theme
        c = t.c
        for w in root.winfo_children():
            w.destroy()
        self.store.clear_subscribers()
        self.pages.clear()
        self.nav_items.clear()
        root.configure(bg=c['bg'])
        set_dark_titlebar(root, t.dark)
        self.ctx = Ctx(self)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)
        self._build_nav(root).grid(row=0, column=0, rowspan=2, sticky='ns')
        self._build_header().grid(row=0, column=1, sticky='ew')
        self.host = tk.Frame(root, bg=c['bg'])
        self.host.grid(row=1, column=1, sticky='nsew')
        for _, classes in PAGE_GROUPS:
            for cls in classes:
                page = cls(self.host, self.ctx)
                # Keep native children mapped behind the active page. Re-mapping
                # hundreds of children at every switch exposes partial paints.
                self.pages[cls.key] = page
        self._build_runbar().grid(row=2, column=0, columnspan=2, sticky='ew')
        self.store.on('device', self._refresh_header)
        self.store.on('run chart device micro', self._refresh_runbar)
        self.store.on('*', self._refresh_badges)
        self._refresh_header()
        self._refresh_runbar()
        self._refresh_badges()
        self.show(self.current if self.current in self.pages else 'device')

    def _build_nav(self, parent: tk.Misc) -> tk.Frame:
        t, c = self.theme, self.theme.c
        nav = tk.Frame(parent, bg=c['nav_bg'], width=t.px(224))
        nav.pack_propagate(False)
        brand = tk.Frame(nav, bg=c['nav_bg'])
        brand.pack(fill='x', padx=t.px(18), pady=(t.px(20), t.px(10)))
        logo = tk.Canvas(brand, width=t.px(38), height=t.px(38), bg=c['nav_bg'], highlightthickness=0)
        round_rect(logo, 0, 0, t.px(38), t.px(38), t.px(11), fill=c['accent'], outline='')
        logo.create_text(t.px(19), t.px(20), text=ICON.chart, font=t.f['icon_l'], fill='#FFFFFF')
        logo.pack(side='left')
        box = tk.Frame(brand, bg=c['nav_bg'])
        box.pack(side='left', padx=(t.px(12), 0))
        tk.Label(box, text='自用演出助手', font=t.f['h2'], fg='#FFFFFF', bg=c['nav_bg']).pack(anchor='w')
        tk.Label(box, text='邦多利 · BanG Dream!', font=t.f['small'], fg=c['nav_dim'], bg=c['nav_bg']).pack(anchor='w')
        index = 0
        for section, classes in PAGE_GROUPS:
            tk.Label(nav, text=section, font=t.f['small'], fg=c['nav_dim'], bg=c['nav_bg'], anchor='w').pack(
                fill='x', padx=t.px(24), pady=(t.px(16), t.px(4)))
            for cls in classes:
                index += 1
                item = NavItem(nav, self, cls, index)
                item.pack(fill='x', padx=t.px(10), pady=t.px(1))
                self.nav_items[cls.key] = item
        foot = tk.Frame(nav, bg=c['nav_bg'])
        foot.pack(side='bottom', fill='x', padx=t.px(22), pady=t.px(16))
        for text in ('Esc 停止  ·  Ctrl+数字 切换页面', '运行中 ←/→ 调偏移，↓ 归零'):
            tk.Label(foot, text=text, font=t.f['small'], fg=c['nav_dim'], bg=c['nav_bg'], anchor='w').pack(anchor='w')
        return nav

    def _build_header(self) -> tk.Frame:
        t, c = self.theme, self.theme.c
        h = tk.Frame(self.root, bg=c['bg'])
        inner = tk.Frame(h, bg=c['bg'])
        inner.pack(fill='x', padx=t.px(28), pady=(t.px(14), 0))
        if self.backend.is_preview:
            Pill(inner, t, '界面预览 · 示例数据', 'warning', icon=ICON.info, bg=c['bg']).pack(side='left')
            box = tk.Frame(inner, bg=c['bg'])
            box.pack(side='right', padx=(t.px(12), 0))
            tk.Label(box, text='预览场景', font=t.f['small'], fg=c['text3'], bg=c['bg']).pack(side='left', padx=(0, t.px(6)))
            self.scenario = tk.StringVar(value=getattr(self, '_scenario_name', '待机 · 已连接'))
            cb = ttk.Combobox(box, textvariable=self.scenario, values=self.backend.scenarios(), state='readonly',
                              width=22, font=t.f['base'])
            cb.pack(side='left')
            cb.bind('<<ComboboxSelected>>', lambda e: self.load_scenario(self.scenario.get()))
            Tooltip(cb, t, '只在预览中出现：切换示例状态，查看各页面在不同情况下的样子。')
        # 设备芯片：白色圆角块
        chip = tk.Frame(inner, bg=c['surface'], cursor='hand2')
        chip.pack(side='right')
        cin = tk.Frame(chip, bg=c['surface'])
        cin.pack(padx=t.px(12), pady=t.px(6))
        self.h_dot = Dot(cin, t, 'neutral', 9, bg=c['surface'])
        self.h_dot.pack(side='left', padx=(0, t.px(8)))
        self.h_device = tk.Label(cin, text='', font=t.f['base'], fg=c['text'], bg=c['surface'], cursor='hand2')
        self.h_device.pack(side='left')
        self.h_status = tk.Label(cin, text='', font=t.f['small'], fg=c['text3'], bg=c['surface'])
        self.h_status.pack(side='left', padx=(t.px(8), 0))
        self.h_region = Pill(cin, t, '国服', 'accent', bg=c['surface'])
        self.h_region.pack(side='left', padx=(t.px(10), 0))
        Corners(chip, t.px(10), c['bg'], c['surface'])
        for w in (chip, cin, self.h_device, self.h_status, self.h_dot, self.h_region):
            w.bind('<Button-1>', lambda e: self.show('device'))
        Tooltip(chip, t, '设备、连接状态与当前区服。点击前往「设备」。')
        return h

    def _build_runbar(self) -> tk.Frame:
        t, c = self.theme, self.theme.c
        bb = c['bar_bg']
        outer = tk.Frame(self.root, bg=bb)
        self.r_line = tk.Canvas(outer, height=t.px(3), bg=c['bar_line'], highlightthickness=0, bd=0)
        self.r_line.pack(fill='x', side='top')
        self.r_line.bind('<Configure>', lambda e: self._draw_line())
        bar = tk.Frame(outer, bg=bb)
        bar.pack(fill='x', padx=t.px(20), pady=t.px(11))
        bar.columnconfigure(1, weight=1)
        # 正在演出的谱面
        now = tk.Frame(bar, bg=bb, width=t.px(360), height=t.px(48), cursor='hand2')
        now.grid(row=0, column=0, sticky='w')
        now.pack_propagate(False)
        self.r_jacket = JacketView(now, t, self.assets, 46, 8, bg=bb)
        self.r_jacket.pack(side='left')
        tb = tk.Frame(now, bg=bb)
        tb.pack(side='left', fill='x', expand=True, padx=(t.px(12), 0))
        self.r_chart = tk.Label(tb, text='', font=t.f['base_b'], fg=c['bar_text'], bg=bb, anchor='w')
        self.r_chart.pack(fill='x')
        sub = tk.Frame(tb, bg=bb)
        sub.pack(fill='x')
        self.r_diff_sq = tk.Frame(sub, width=t.px(7), height=t.px(7), bg=bb)
        self.r_diff_sq.pack(side='left', padx=(0, t.px(6)))
        self.r_meta = tk.Label(sub, text='', font=t.f['small'], fg=c['bar_text2'], bg=bb, anchor='w')
        self.r_meta.pack(side='left')
        for w in (now, self.r_jacket, tb, self.r_chart, sub, self.r_meta):
            w.bind('<Button-1>', lambda e: self.show('charts'))
        Tooltip(now, t, '目标谱面。运行前核对：游戏中的曲目与难度必须与这里一致。点击前往「谱面」。')
        # 运行状态
        st = tk.Frame(bar, bg=bb)
        st.grid(row=0, column=1, sticky='ew', padx=(t.px(20), t.px(12)))
        top = tk.Frame(st, bg=bb)
        top.pack(fill='x')
        self.r_phase = Pill(top, t, '待机', 'neutral', dot=True, bg=bb, colors=(c['bar_soft'], c['bar_text']))
        self.r_phase.pack(side='left')
        self.r_title = tk.Label(top, text='', font=t.f['base_b'], fg=c['bar_text'], bg=bb, anchor='w')
        self.r_title.pack(side='left', padx=(t.px(10), 0))
        self.r_detail = tk.Label(st, text='', font=t.f['small'], fg=c['bar_text2'], bg=bb, anchor='w')
        self.r_detail.pack(fill='x', pady=(t.px(3), 0))
        Tooltip(st, t, lambda: self._run_tooltip())
        # 偏移
        off = tk.Frame(bar, bg=bb)
        off.grid(row=0, column=2, sticky='e', padx=(0, t.px(16)))
        tk.Label(off, text='实时偏移 · 正值提前', font=t.f['small'], fg=c['bar_text2'], bg=bb).pack(anchor='w')
        row = tk.Frame(off, bg=bb)
        row.pack(anchor='w', pady=(t.px(3), 0))
        Btn(row, t, '−10', size='sm', variant='bar', command=lambda: self.backend.adjust_offset(-10), tip='延后 10 ms（←）').pack(side='left')
        self.r_offset = tk.Label(row, text='0 ms', font=t.f['num_m'], fg=c['bar_text'], bg=bb, width=7)
        self.r_offset.pack(side='left')
        Btn(row, t, '+10', size='sm', variant='bar', command=lambda: self.backend.adjust_offset(10), tip='提前 10 ms（→）').pack(side='left')
        Btn(row, t, '归零', size='sm', variant='bar', command=self.backend.reset_offset, tip='恢复 0 ms（↓）').pack(side='left', padx=(t.px(6), 0))
        # 停止
        self.r_stop = Btn(bar, t, '停止  Esc', icon=ICON.stop, size='lg', variant='bar', command=self.backend.stop,
                          tip='停止当前操作并安全释放触点。任何页面按 Esc 都有效。')
        self.r_stop.grid(row=0, column=3, sticky='e')
        return outer

    # ================================================================ 刷新
    def _refresh_header(self) -> None:
        d = self.store.device
        if not alive(self.h_device):
            return
        self.h_device.configure(text='%s · %s' % (d.device.name, d.device.serial) if d.device else d.source)
        status = {'connected': ('已连接', 'success'), 'connecting': ('连接中…', 'info'), 'scanning': ('扫描中…', 'info'),
                  'error': ('连接失败', 'danger')}.get(d.status, ('未连接', 'neutral'))
        self.h_dot.set(status[1])
        self.h_status.configure(text=status[0], fg=self.theme.tone(status[1])[0] if status[1] != 'neutral' else self.theme.c['text3'])
        self.h_region.set(REGION_NAMES.get(d.region, d.region), 'accent')

    def _run_title(self) -> str:
        r = self.store.run
        if r.kind == 'none':
            return '没有运行中的任务'
        name = {'perform': '演出控制', 'activity': '活动演出', 'ap': 'AP练习', 'cp': '历史CP'}.get(r.kind, '')
        return '%s · %s' % (name, r.mode) if r.mode and r.kind != 'cp' else name

    def _run_tooltip(self) -> str:
        r = self.store.run
        return r.reason or r.detail or '就绪'

    def _refresh_runbar(self) -> None:
        if not alive(self.r_phase):
            return
        t, c, r = self.theme, self.theme.c, self.store.run
        tone = r.phase.tone
        fill = c['bar_soft'] if tone == 'neutral' else (c['accent'] if tone == 'accent' else t.tone(tone)[0])
        self.r_phase.colors = (fill, '#FFFFFF' if tone != 'neutral' else c['bar_text'])
        self.r_phase.set(r.phase.label)
        self.r_title.configure(text=elide(t.f['base_b'], self._run_title(), t.px(300)))
        self._refresh_detail()
        ch = self.store.chart
        self.r_jacket.set(ch.song.id if ch else None, ch.diff if ch else None)
        if ch is not None:
            self.r_chart.configure(text=elide(t.f['base_b'], '#%d  %s' % (ch.song.id, ch.song.title), t.px(280)))
            self.r_diff_sq.configure(bg=DIFF_COLORS.get(ch.diff, c['bar_text2']))
            plan = self.store.micro.active_plan()
            micro = plan is not None and plan.song_id == ch.song.id and plan.diff == ch.diff
            meta = '%s · %s 判定' % (ch.diff_label, ch.notes if ch.notes else '?')
            if micro and plan:
                meta += ' · 微操 %d 处' % len(plan.offsets)
            self.r_meta.configure(text=meta)
        else:
            self.r_chart.configure(text='未选择谱面')
            self.r_diff_sq.configure(bg=c['bar_bg'])
            self.r_meta.configure(text='在「谱面」中选择')
        self.r_offset.configure(text='%+d ms' % r.offset_ms if r.offset_ms else '0 ms',
                                fg=c['accent'] if r.offset_ms else c['bar_text'])
        self.r_stop.set_variant('danger' if r.phase.active else 'bar')
        self._draw_line()

    def _draw_line(self) -> None:
        cv, r = self.r_line, self.store.run
        if not alive(cv):
            return
        cv.delete('all')
        w = cv.winfo_width()
        p = r.progress if r.phase.active else (1.0 if r.kind != 'none' and r.phase.tone == 'success' else 0.0)
        if p > 0:
            color = self.theme.c['accent'] if r.phase.active else self.theme.c['success']
            cv.create_rectangle(0, 0, w * min(1.0, p), self.theme.px(3), fill=color, outline='')

    def _refresh_detail(self) -> None:
        t, r = self.theme, self.store.run
        if r.phase.active and r.started_at:
            text = '%s · 已运行 %s' % (r.detail, hms(time.time() - r.started_at))
        elif r.reason:
            text = r.reason
        elif self.store.logs:
            text = self.store.logs[-1].text
        else:
            text = '就绪'
        width = max(t.px(200), self.r_detail.master.winfo_width() or t.px(320))
        self.r_detail.configure(text=elide(t.f['small'], text, width))

    def _refresh_badges(self) -> None:
        errors = sum(1 for e in self.store.logs if e.level == 'error')
        for key, item in self.nav_items.items():
            if key == 'logs':
                n = errors - self.seen_errors if self.current != 'logs' else 0
                spec = (str(n), 'danger') if n > 0 else None
            else:
                spec = item.cls.badge(self.store)
            if getattr(item, '_spec', 'x') != spec:
                item._spec = spec  # type: ignore[attr-defined]
                item.set_badge(spec)
        if self.current == 'logs':
            self.seen_errors = errors

    # ================================================================ 交互
    def show(self, key: str) -> None:
        if key not in self.pages:
            return
        old = self.pages.get(self.current)
        if old is not None and self.current != key:
            old.on_hide()
            old.set_visible(False)
        self.current = key
        page = self.pages[key]
        if not page.winfo_manager():
            page.place(x=0, y=0, relwidth=1, relheight=1)
        page.set_visible(True)
        page.lift()
        for k, item in self.nav_items.items():
            item.selected = k == key
            item.paint()
        page.on_show()
        self._refresh_badges()

    def load_scenario(self, name: str) -> None:
        self._scenario_name = name
        page = self.backend.load_scenario(name)
        self._drain()
        if page:
            self.show(page)

    def set_theme(self, mode: str) -> None:
        if mode == self.theme.mode:
            return
        self.theme = Theme(self.root, mode)
        self.build()

    def _bind_global(self) -> None:
        r = self.root
        r.bind_all('<Escape>', lambda e: self.backend.stop(), add='+')
        keys = [cls.key for _, classes in PAGE_GROUPS for cls in classes]
        for i, key in enumerate(keys[:10], 1):
            r.bind_all('<Control-Key-%d>' % (i % 10), lambda e, k=key: self.show(k))
        for keysym, delta in (('Left', -10), ('Right', 10), ('Down', 0)):
            r.bind_all('<%s>' % keysym, lambda e, d=delta: self._offset_key(e, d), add='+')
        r.bind_all('<MouseWheel>', self._wheel)

    def _offset_key(self, e: tk.Event, delta: int) -> None:
        if not self.store.run.phase.active:
            return
        try:
            cls = e.widget.winfo_class()
        except (tk.TclError, AttributeError):
            cls = ''
        if cls in ENTRY_CLASSES or isinstance(e.widget, Segmented) or getattr(e.widget, '_scroll_owner', None):
            return
        if delta:
            self.backend.adjust_offset(delta)
        else:
            self.backend.reset_offset()

    def _wheel(self, e: tk.Event) -> Optional[str]:
        try:
            w = self.root.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError):
            return
        # Do not scroll our page when the pointer belongs to another window.
        if w is None or w.winfo_toplevel() is not self.root:
            return
        if isinstance(w, (ttk.Entry, ttk.Spinbox, ttk.Combobox, tk.Scale, ttk.Scale)):
            return
        page = self.pages.get(self.current)
        inside_page = False
        while w is not None:
            inside_page = inside_page or w is page
            if isinstance(w, (tk.Text, tk.Listbox)):
                return
            owner = getattr(w, '_scroll_owner', None)
            if owner is not None and owner.wheel(e.delta):
                return 'break'
            w = getattr(w, 'master', None)
        if inside_page and page.scroller is not None and page.scroller.wheel(e.delta):
            return 'break'

    def _unmap(self, event) -> None:
        if event.widget is self.root:
            for tip in list(getattr(self.root, '_tooltips', ())):
                tip._hide()
            # Restore only the page the user can see, rather than asking GDI to
            # repaint the entire cached ten-page child-window tree at once.
            for key, page in self.pages.items():
                if key != self.current:
                    page.place_forget()

    # ================================================================ 循环
    def _drain(self, budget_ms: Optional[float] = None) -> None:
        began = time.perf_counter()
        for _ in range(500):
            try:
                topic, value = self.backend.events.get_nowait()
            except queue.Empty:
                break
            self.store.apply(topic, value)
            if budget_ms is not None and (time.perf_counter() - began) * 1000 >= budget_ms:
                break

    def poll(self) -> None:
        self._drain(budget_ms=8)
        self.root.after(5 if not self.backend.events.empty() else 40, self.poll)

    def tick(self) -> None:
        if self.store.run.phase.active and alive(self.r_detail):
            self._refresh_detail()
        self.root.after(1000, self.tick)

    def close(self) -> None:
        try:
            self.backend.shutdown()
        finally:
            try:
                for ident in self.root.tk.splitlist(self.root.tk.call('after','info')):
                    self.root.after_cancel(ident)
                self.root.destroy()
            except tk.TclError:
                # Rebuilt theme widgets can have already removed variable callbacks.
                # Still close the native window after the backend has released work.
                self.root.tk.call('destroy', '.')
