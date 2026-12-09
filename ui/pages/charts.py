"""谱面：搜索、查看难度、选曲、识曲、更新曲库、下载与导入。"""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog,ttk
from typing import List, Optional, Tuple

from ..model import Song, Store
from ..theme import DIFF_COLORS, DIFF_NAMES, ICON
from ..widgets import (Btn, Card, Corners, Hero, JacketView, Pill, SearchBox, Table, alive, draw_pill, elide, mix,
                       on_dark)
from .base import Page


class ChartsPage(Page):
    key, nav, icon = 'charts', '谱面', ICON.chart
    title = '谱面'
    subtitle = '按歌名、乐队或歌曲 ID 搜索，选好难度后设为演出谱面。'
    scroll = False

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        ha = self.head_actions
        Btn(ha, t, '识别当前选曲与难度', icon=ICON.eye, command=self.b.recognize_song,
            tip='停在完整选曲页；确认曲绘、选中难度和等级后设置谱面，随后请核对演出模式').pack(side='left', padx=(0, t.px(8)))
        Btn(ha, t, '更新曲库', icon=ICON.sync, command=self.b.update_catalog,
            tip='读取 Bestdori 公开歌曲目录；已有本地 SSMC 优先').pack(side='left', padx=(0, t.px(8)))
        Btn(ha, t, '导入本地谱面…', icon=ICON.import_, command=self._import).pack(side='left')

        # ---- 当前谱面头图（曲绘模糊底）
        self.cur_hero = Hero(body, t, self.ctx.assets, 108, self._draw_hero)
        self.cur_hero.pack(fill='x', pady=(0, t.px(16)))

        # ---- 主体：搜索列表 + 详情
        main = self.col(body)
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=1)
        self.query = tk.StringVar(value='')
        sb = SearchBox(main, t, self.query, '输入歌名、乐队或歌曲 ID，例如 789 或 RAISE')
        sb.grid(row=0, column=0, sticky='ew', padx=(0, t.px(16)), pady=(0, t.px(10)))
        self.query.trace_add('write', lambda *a: self._search())
        lst = Card(main, t, pad=10)
        lst.grid(row=1, column=0, sticky='nsew', padx=(0, t.px(16)))
        self.table = Table(lst.body, t, [('id', 'ID', 56, 'center', False, 'muted'), ('title', '歌名', 200, 'w', True),
                                         ('band', '乐队', 140, 'w', False, 'muted'),
                                         ('diffs', '等级 E · N · H · EX · SP', 160, 'w', False, 'num'),
                                         ('local', '本地', 56, 'center', False, 'muted')],
                           height=11, on_select=self._on_select, empty='没有匹配的歌曲',
                           on_open=lambda iid: self._apply())
        self.table.pack(fill='both', expand=True)
        self.catalog = tk.Label(main, text='', font=t.f['small'], fg=c['text3'], bg=c['bg'], anchor='w')
        self.catalog.grid(row=2, column=0, sticky='ew', pady=(t.px(8), 0))

        det = Card(main, t, '歌曲详情')
        det.grid(row=0, column=1, rowspan=3, sticky='nsew')
        det.configure(width=t.px(340))
        det.pack_propagate(False)
        b = det.body
        hero = tk.Frame(b, bg=det.bg)
        hero.pack(fill='x', pady=(0, t.px(14)))
        self.d_jacket = JacketView(hero, t, self.ctx.assets, 92, 8)
        self.d_jacket.pack(side='left', anchor='n')
        info = tk.Frame(hero, bg=det.bg)
        info.pack(side='left', fill='x', expand=True, padx=(t.px(12), 0))
        self.d_title = tk.Label(info, text='', font=t.f['h2'], fg=c['text'], bg=det.bg, anchor='w', justify='left',
                                wraplength=t.px(200))
        self.d_title.pack(fill='x')
        self.d_band = tk.Label(info, text='', font=t.f['small'], fg=c['text2'], bg=det.bg, anchor='w', justify='left',
                               wraplength=t.px(200))
        self.d_band.pack(fill='x', pady=(t.px(2), t.px(6)))
        self.d_id = Pill(info, t, '', 'neutral')
        self.d_id.pack(anchor='w')
        tk.Label(b, text='可用难度', font=t.f['small_b'], fg=c['text2'], bg=det.bg).pack(anchor='w', pady=(0, t.px(6)))
        self.diff_box = tk.Frame(b, bg=det.bg)
        self.diff_box.pack(fill='x')
        acts = tk.Frame(b, bg=det.bg)
        acts.pack(fill='x', pady=(t.px(12), 0))
        acts.columnconfigure(0, weight=3, uniform='a')
        acts.columnconfigure(1, weight=2, uniform='a')
        self.apply_btn = Btn(acts, t, '设为演出谱面', icon=ICON.check, variant='primary', command=self._apply)
        self.apply_btn.grid(row=0, column=0, sticky='ew', padx=(0, t.px(6)))
        self.dl_btn = Btn(acts, t, '下载', icon=ICON.download, command=self._download, tip='下载所选难度的谱面到自用版曲库')
        self.dl_btn.grid(row=0, column=1, sticky='ew')
        self.d_hint = tk.Label(b, text='', font=t.f['small'], fg=c['text3'], bg=det.bg, anchor='w', justify='left',
                               wraplength=t.px(300))
        self.d_hint.pack(fill='x', pady=(t.px(12), 0))
        delay=tk.Frame(b,bg=det.bg);delay.pack(fill='x',pady=(t.px(12),0))
        self.delay_target=tk.Label(delay,text='',font=t.f['small_b'],fg=c['text2'],bg=det.bg,anchor='w',justify='left',wraplength=t.px(300))
        self.delay_target.pack(fill='x')
        self.delay_var=tk.StringVar(value='0')
        line=tk.Frame(delay,bg=det.bg);line.pack(fill='x',pady=t.px(5))
        self.delay_entry=ttk.Spinbox(line,from_=-1000,to=1000,increment=1,textvariable=self.delay_var,width=9)
        self.delay_entry.pack(side='left');self.delay_entry.bind('<Return>',lambda event:self._save_delay())
        tk.Label(line,text='ms',font=t.f['small'],fg=c['text3'],bg=det.bg).pack(side='left',padx=t.px(4))
        self.delay_save=Btn(line,t,'保存本首',command=self._save_delay,size='sm');self.delay_save.pack(side='left',padx=t.px(3))
        self.delay_zero=Btn(line,t,'本首归零',command=lambda:self._save_delay(0.),size='sm');self.delay_zero.pack(side='left')
        self.delay_help=tk.Label(delay,text='正值延后、负值提前；按区服和难度独立。\n立即保存，下次开始使用；全局延迟不变。',font=t.f['small'],fg=c['text3'],bg=det.bg,anchor='w',justify='left',wraplength=t.px(300))
        self.delay_help.pack(fill='x')
        det.grid_propagate(True)
        main.columnconfigure(1, minsize=t.px(340))

        self.results: List[Song] = []
        self.sel_song: Optional[Song] = None
        self.sel_diff: Optional[str] = None
        self.s.on('chart', self.refresh)
        self.s.on('catalog', self._refresh_catalog)
        self.s.on('run device settings',self._render_delay)
        self._search()

    # ---- 数据 ------------------------------------------------------------
    def _search(self) -> None:
        self.results = self.b.search(self.query.get())
        rows = []
        for s in self.results:
            levels = ' · '.join(str(d.level) if d.level else '—' for d in s.diffs)
            local = sum(1 for d in s.diffs if d.local)
            tone = 'accent' if self.s.chart and self.s.chart.song.id == s.id else '' if local == len(s.diffs) else 'muted'
            rows.append((str(s.id), (s.id, s.title, s.band, levels, '%d / %d' % (local, len(s.diffs))), tone))
        self.table.set_rows(rows)
        if not self.table.selected() and self.results:
            target = str(self.s.chart.song.id) if self.s.chart and any(x.id == self.s.chart.song.id for x in self.results) \
                else str(self.results[0].id)
            self.table.select(target)
        self._on_select(self.table.selected())

    def _on_select(self, iid: Optional[str]) -> None:
        song = next((s for s in self.results if str(s.id) == iid), None)
        if song is not self.sel_song:
            self.sel_song = song
            ch = self.s.chart
            if song and ch and ch.song.id == song.id:
                self.sel_diff = ch.diff
            elif song:
                local = [d.key for d in song.diffs if d.local]
                self.sel_diff = 'expert' if 'expert' in local else (local[-1] if local else song.diffs[-1].key)
        self._render_detail()

    def _render_detail(self) -> None:
        t, c = self.t, self.t.c
        song = self.sel_song
        for w in self.diff_box.winfo_children():
            w.destroy()
        self.d_jacket.set(song.id if song else None, self.sel_diff)
        if song is None:
            self.d_title.configure(text='未选择歌曲')
            self.d_band.configure(text='')
            self.d_id.set('—')
            self.apply_btn.set_enabled(False)
            self.dl_btn.set_enabled(False)
            self._render_delay()
            return
        self.d_title.configure(text=song.title)
        self.d_band.configure(text=song.band)
        self.d_id.set('ID %d' % song.id)
        ch = self.s.chart
        for d in song.diffs:
            sel = d.key == self.sel_diff
            current = bool(ch and ch.song.id == song.id and ch.diff == d.key)
            bg = c['accent_soft'] if sel else c['sunken']
            row = tk.Frame(self.diff_box, bg=bg, cursor='hand2')
            row.pack(fill='x', pady=(0, t.px(6)))
            sq = tk.Frame(row, width=t.px(4), height=t.px(18), bg=DIFF_COLORS[d.key])
            sq.pack(side='left', padx=(t.px(12), t.px(10)), pady=t.px(9))
            name = tk.Label(row, text=DIFF_NAMES[d.key], font=t.f['small_b'], fg=DIFF_COLORS[d.key], bg=bg, width=9, anchor='w')
            name.pack(side='left')
            lv = tk.Label(row, text=str(d.level) if d.level else '—', font=t.f['num_m'], fg=c['text'], bg=bg, width=3, anchor='w')
            lv.pack(side='left')
            notes = tk.Label(row, text='%s 判定' % (d.notes if d.notes else '?'), font=t.f['small'], fg=c['text3'], bg=bg)
            notes.pack(side='left', padx=(t.px(4), 0))
            if current:
                st_text, st_color = '当前', c['accent_text']
            elif d.local:
                st_text, st_color = '本地', c['success']
            else:
                st_text, st_color = '未下载', c['text3']
            st = tk.Label(row, text=st_text, font=t.f['small_b'], fg=st_color, bg=bg)
            st.pack(side='right', padx=t.px(12))
            corners = Corners(row, t.px(9), c['surface'], bg)
            for w in [row, sq, name, lv, notes, st] + corners.widgets():
                w.bind('<Button-1>', lambda e, k=d.key: self._pick_diff(k))
                w.bind('<Double-Button-1>', lambda e, k=d.key: (self._pick_diff(k), self._apply()))
        d = song.diff(self.sel_diff or '')
        current = bool(ch and d and ch.song.id == song.id and ch.diff == d.key)
        self.apply_btn.set_enabled(bool(d and d.local and not current))
        self.apply_btn.set_text('已是演出谱面' if current else '设为演出谱面')
        self.dl_btn.set_enabled(bool(d and not d.local))
        hint = '所选难度本地没有谱面，先下载或导入后才能设为演出谱面。' if d and not d.local else '游戏中需选择同一首歌和难度。'
        self.d_hint.configure(text=hint)
        self._render_delay()

    def _render_delay(self):
        if not hasattr(self,'delay_var'):return
        song=self.sel_song;diff=self.sel_diff
        region=getattr(self.b,'region',self.s.device.region)
        self.delay_target.configure(text='所选谱面偏移 · %s / #%s / %s'%(
            '国服' if region=='cn' else '日服',song.id,diff.upper()) if song and diff else '单曲偏移 · 请先选择歌曲和难度')
        supported=callable(getattr(self.b,'chart_delay_ms',None)) and callable(getattr(self.b,'set_chart_delay_ms',None))
        available=bool(song and diff and song.diff(diff) and song.diff(diff).local and supported)
        error=None
        try:number=self.b.chart_delay_ms(song.id,diff) if available else 0.
        except (ValueError,OSError) as exc:number=0.;error=str(exc);available=False
        self.delay_var.set('%g'%number if error is None else '—')
        busy=self.s.run.phase.active or bool(getattr(self.b,'active',False))
        enabled=available and not busy
        self.delay_entry.configure(state='normal' if enabled else 'disabled')
        self.delay_save.set_enabled(enabled);self.delay_zero.set_enabled(enabled)
        self.delay_help.configure(text=('读取失败：'+error) if error else
            '演出/设备操作中不可修改，当前演出使用开局快照。' if busy else
            '正值延后、负值提前；按区服和难度独立。\n立即保存，下次开始使用；全局延迟不变。')

    def _save_delay(self,forced=None):
        if not self.sel_song or not self.sel_diff:return
        try:number=float(self.delay_var.get()) if forced is None else forced
        except ValueError:return self.b.log('单曲偏移须为数值，正值延后、负值提前。','warn')
        if callable(getattr(self.b,'set_chart_delay_ms',None)):
            self.b.set_chart_delay_ms(self.sel_song.id,self.sel_diff,number)

    def _pick_diff(self, key: str) -> None:
        self.sel_diff = key
        self._render_detail()

    def _apply(self) -> None:
        if self.sel_song and self.sel_diff:
            d = self.sel_song.diff(self.sel_diff)
            if d and d.local:
                self.b.select_chart(self.sel_song.id, self.sel_diff)

    def _download(self) -> None:
        if self.sel_song and self.sel_diff:
            self.b.download_chart(self.sel_song.id, self.sel_diff)

    def _import(self) -> None:
        path = filedialog.askopenfilename(title='导入本地谱面', filetypes=[('谱面', '*.ssmc *.json'), ('所有文件', '*.*')])
        if path:
            self.b.import_chart(path)

    def _refresh_catalog(self) -> None:
        cat = self.s.catalog
        if cat is None or not alive(self.catalog):
            return
        text = '曲库 %s 首 · 本地谱面 %s 份 · 目录更新于 %s' % (format(cat.songs, ','), format(cat.charts, ','), cat.updated)
        if cat.busy:
            text = cat.busy + '    ' + text
        self.catalog.configure(text=text, fg=self.t.c['info'] if cat.busy else self.t.c['text3'])
        self._search()

    def _draw_hero(self, cv: tk.Canvas, w: int, h: int) -> None:
        t, c = self.t, self.t.c
        px = t.px
        ch = self.s.chart
        x = px(20)
        img = self.ctx.assets.jacket(ch.song.id, 76, 10) if ch else None
        self._hero_img = img
        if img is not None:
            cv.create_image(x, h / 2, image=img, anchor='w')
            x += px(76) + px(18)
        cv.create_text(x, px(26), text='当前演出谱面 · 下次开始时使用', anchor='w', font=t.f['small'], fill=on_dark(t, 2))
        if ch is None:
            cv.create_text(x, h / 2 + px(6), text='未选择谱面 · 在下方搜索并选择难度', anchor='w', font=t.f['hero'], fill='#FFFFFF')
            return
        idw = t.f['num_l'].measure('#%d' % ch.song.id)
        cv.create_text(x, px(58), text='#%d' % ch.song.id, anchor='w', font=t.f['num_l'], fill=on_dark(t, 3))
        cv.create_text(x + idw + px(10), px(58), text=elide(t.f['hero'], ch.song.title, w - x - idw - px(300)),
                       anchor='w', font=t.f['hero'], fill='#FFFFFF')
        cv.create_text(x, px(86), text=ch.song.band, anchor='w', font=t.f['base'], fill=on_dark(t, 2))
        rx = w - px(22)
        rx -= draw_pill(cv, t, rx, h / 2, ch.source, mix(c['bar_bg'], '#FFFFFF', 0.16), '#FFFFFF', anchor='e') + px(8)
        rx -= draw_pill(cv, t, rx, h / 2, '%s 个判定' % (ch.notes or '?'), mix(c['bar_bg'], '#FFFFFF', 0.16), '#FFFFFF',
                        anchor='e') + px(8)
        draw_pill(cv, t, rx, h / 2, ch.diff_label, DIFF_COLORS.get(ch.diff, c['accent']), '#FFFFFF', anchor='e',
                  font=t.f['base_b'], h=30)

    def refresh(self) -> None:
        ch = self.s.chart
        self.cur_hero.set_song(ch.song.id if ch else None)
        self.cur_hero.redraw()
        self._refresh_catalog()
