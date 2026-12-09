"""演出控制：九种模式、按模式出现的选项、开始前核对与开始。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Dict, List, Optional, Tuple

from ..model import JUDGMENTS, MODE_BY_KEY, MODES, REGION_NAMES, ROOMS, ModeDef, Phase, Store
from ..theme import DIFF_COLORS, ICON
from ..widgets import (Btn, Card, Corners, Hero, NoteBox, Pill, Segmented, Toggle, divider, draw_pill, elide, field,
                       mix, on_dark)
from .base import Page

# 选项定义：key → (标签, 说明)。控件类型在 _option_widget 里决定。
from ..model import MODE_PRESETS, FIXED_CHARTS

OPTION_TEXT = {
    'convoy_preset': ('车队固定曲目', '固定曲目使用 EXPERT。'),
    'medley_preset': ('组曲曲目', '同一首 EXPERT 连打三首为一轮。'),
    'count': ('自动首数', '0 表示连续运行，直到停止或出现需要处理的界面。'),
    'judgment': ('判定策略', 'AP 追求全 PERFECT；其余策略会有意留下少量 GREAT 或末键 MISS。'),
    'speed': ('导航速度', '「摸鱼」在页面之间停留更久，更接近手动操作。'),
    'room': ('协力房间', ''),
    'coop_diff': ('协力难度', '本次匹配后仍会核对实际歌曲和已选难度。'),
    'coop_pick': ('协力投票歌曲', '当前谱面仅代表个人投票，演奏曲目以房间抽选为准。'),
    'convoy_diff': ('车队难度', '选择队员演奏难度。'),
    'mining_diff': ('挖矿难度', ''),
    'v5_diff': ('5v5 难度', ''),
    'versus_diff': ('对邦难度', ''),
    'versus_room': ('对邦房型', ''),
    'versus_pick': ('对邦选歌', ''),
    'pick': ('车队选曲', '「直接点确定」沿用房主所选歌曲。'),
    'auto_song': ('自动识曲', '识别车队实际匹配的歌曲，并切换到对应谱面。'),
    'match': ('匹配方式', '单人匹配与车队模式须先在游戏中进入各自入口。'),
    'mining_queue': ('挖矿队列', '歌曲 ID，用逗号分隔，例如 325, 610, 700。留空则从当前可见曲目继续；队列完成后停止。'),
    'auto_restart': ('异常重启', '识别失败、掉线或卡住时重启游戏后继续。'),
    'third_key': ('组曲第三首末键', '只对每组第三首生效。'),
}


class ModeTile(tk.Frame):
    """模式卡：浅底圆角块；选中时变为粉色实底白字，一眼能看出当前模式。"""

    def __init__(self, master: tk.Misc, page: 'PerformPage', mode: ModeDef) -> None:
        t, c = page.t, page.t.c
        super().__init__(master, bg=c['sunken'], cursor='hand2')
        self.page, self.mode, self.t = page, mode, t
        self.selected = self.hover = False
        top = tk.Frame(self, bg=c['sunken'])
        top.pack(fill='x', padx=t.px(14), pady=(t.px(12), 0))
        self.name = tk.Label(top, text=mode.label, font=t.f['base_b'], fg=c['text'], bg=c['sunken'])
        self.name.pack(side='left')
        self.tag = tk.Label(top, text=mode.tag, font=t.f['small_b'], bg=c['sunken']) if mode.tag else None
        if self.tag is not None:
            self.tag.pack(side='right')
        self.desc = tk.Label(self, text=mode.desc, font=t.f['small'], fg=c['text2'], bg=c['sunken'],
                             anchor='nw', justify='left', wraplength=t.px(190), height=2)
        self.desc.pack(fill='x', padx=t.px(14), pady=(t.px(4), t.px(12)))
        self.corners = Corners(self, t.px(12), c['surface'], c['sunken'])
        self.parts = [self, top, self.name, self.desc] + ([self.tag] if self.tag else [])
        for w in self.parts + self.corners.widgets():
            w.bind('<Button-1>', lambda e: page.select_mode(mode.key))
            w.bind('<Enter>', lambda e: self._hover(True))
            w.bind('<Leave>', lambda e: self._hover(False))
        self.bind('<Configure>', lambda e: self.desc.configure(wraplength=max(t.px(120), e.width - t.px(30))))

    def _hover(self, on: bool) -> None:
        self.hover = on
        self.paint()

    def paint(self) -> None:
        c = self.t.c
        if self.selected:
            bg, fg, sub = c['accent'], '#FFFFFF', mix(c['accent'], '#FFFFFF', 0.78)
        else:
            bg, fg, sub = (c['pressed'] if self.hover else c['sunken']), c['text'], c['text2']
        for w in self.parts:
            w.configure(bg=bg)
        self.name.configure(fg=fg)
        self.desc.configure(fg=sub)
        if self.tag is not None:
            warn = self.mode.key == 'challenge'
            self.tag.configure(fg=sub if self.selected else (c['warning'] if warn else c['text3']))
        self.corners.paint(c['surface'], bg)


class PerformPage(Page):
    key, nav, icon = 'perform', '演出控制', ICON.play
    title = '演出控制'
    subtitle = '选择模式与选项，核对后开始。开始后可在底栏微调偏移，Esc 随时停止。'

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, minsize=t.px(360))
        left = self.col(body)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, t.px(16)))
        right = self.col(body)
        right.grid(row=0, column=1, sticky='nsew')

        modes = Card(left, t, '演出模式', ICON.play)
        modes.pack(fill='x')
        grid = tk.Frame(modes.body, bg=modes.bg)
        grid.pack(fill='x')
        self.tiles: Dict[str, ModeTile] = {}
        for i, m in enumerate(MODES):
            tile = ModeTile(grid, self, m)
            tile.grid(row=i // 3, column=i % 3, sticky='nsew', padx=(0 if i % 3 == 0 else t.px(8), 0), pady=(0, t.px(8)))
            self.tiles[m.key] = tile
        for i in range(3):
            grid.columnconfigure(i, weight=1, uniform='tile')
        note = tk.Label(modes.body, text='CP挑战请使用「活动演出」明确选择消耗档位；免费排练按首数运行，AP练习目标在工具中单独设置。',
                        font=t.f['small'], fg=c['text2'], bg=modes.bg, anchor='w', justify='left')
        note.pack(fill='x', pady=(t.px(2), 0))
        modes.body.bind('<Configure>', lambda e: note.configure(wraplength=max(t.px(300), e.width - t.px(4))))

        self.opt_card = Card(left, t, '选项', ICON.sliders)
        self.opt_card.pack(fill='x', pady=(t.px(16), 0))

        # ---- 右栏：运行状态（仅演出控制的任务出现时显示）+ 本次演出
        self.live = Card(right, t, '运行状态', ICON.clock)
        lb = self.live.body
        top = tk.Frame(lb, bg=self.live.bg)
        top.pack(fill='x')
        self.lv_phase = Pill(top, t, '待机', 'neutral', dot=True)
        self.lv_phase.pack(side='left')
        self.lv_count = tk.Label(top, text='', font=t.f['num_m'], fg=c['text'], bg=self.live.bg)
        self.lv_count.pack(side='right')
        self.lv_bar = ttk.Progressbar(lb, style='Accent.Horizontal.TProgressbar', maximum=1.0)
        self.lv_bar.pack(fill='x', pady=(t.px(10), 0))
        self.lv_detail = tk.Label(lb, text='', font=t.f['small'], fg=c['text2'], bg=self.live.bg, anchor='w',
                                  justify='left', wraplength=t.px(310))
        self.lv_detail.pack(fill='x', pady=(t.px(8), 0))
        run = Card(right, t, '本次演出', ICON.checklist)
        run.pack(fill='x')
        self.run_card = run
        b = run.body
        self.ch_hero = Hero(b, t, self.ctx.assets, 92, self._draw_chart, radius=12)
        self.ch_hero.pack(fill='x')
        links = tk.Frame(b, bg=run.bg)
        links.pack(fill='x', pady=(t.px(6), 0))
        Btn(links, t, '更换谱面', icon=ICON.chart, size='sm', variant='ghost', command=lambda: self.ctx.go('charts')).pack(side='left')
        Btn(links, t, '从画面识别', icon=ICON.eye, size='sm', variant='ghost', command=self.b.recognize_song).pack(side='left')
        self.ch_note = tk.Label(b, text='', font=t.f['small'], fg=c['info'], bg=run.bg, anchor='w', justify='left',
                                wraplength=t.px(310))
        self.ch_note.pack(fill='x')
        divider(b, t).pack(fill='x', pady=t.px(12))
        tk.Label(b, text='开始前核对', font=t.f['small_b'], fg=c['text2'], bg=run.bg).pack(anchor='w')
        self.checks = tk.Frame(b, bg=run.bg)
        self.checks.pack(fill='x', pady=(t.px(6), 0))
        self.prep = NoteBox(b, t, '游戏中的准备', wrap=290)
        self.prep.pack(fill='x', pady=(t.px(12), 0))
        self.start_btn = Btn(b, t, '开始演出', icon=ICON.play, variant='primary', size='lg', command=self._start)
        self.start_btn.pack(fill='x', pady=(t.px(14), 0))
        self.start_hint = tk.Label(b, text='', font=t.f['small'], fg=c['text3'], bg=run.bg, anchor='w', justify='left',
                                   wraplength=t.px(310))
        self.start_hint.pack(fill='x', pady=(t.px(6), 0))

        self.vars: Dict[str, tk.Variable] = {}
        self.s.on('device chart run micro', self.refresh)
        self._build_options()

    # ---- 模式与选项 -----------------------------------------------------
    @property
    def mode(self) -> ModeDef:
        return MODE_BY_KEY.get(self.s.options.get('mode', 'single'), MODES[0])

    def select_mode(self, key: str) -> None:
        if self.s.run.phase.active:
            return
        self.s.options['mode'] = key
        self._build_options()
        self.refresh()

    def _var(self, key: str) -> tk.Variable:
        value = self.s.options.get(key)
        if isinstance(value, bool):
            var: tk.Variable = tk.BooleanVar(value=value)
        else:
            var = tk.StringVar(value=str(value))
        var.trace_add('write', lambda *a, k=key, v=var: self._store_option(k, v))
        self.vars[key] = var
        return var

    def _store_option(self, key: str, var: tk.Variable) -> None:
        try:
            value = var.get()
        except tk.TclError:
            return
        if key == 'count':
            try:
                value = max(0, int(value))
            except (TypeError, ValueError):
                return
        self.s.options[key] = value

    def _build_options(self) -> None:
        t, c = self.t, self.t.c
        card = self.opt_card
        card.set_title('选项 · %s' % self.mode.label)
        for w in card.body.winfo_children():
            w.destroy()
        self.vars.clear()
        grid = tk.Frame(card.body, bg=card.bg)
        grid.pack(fill='x')
        grid.columnconfigure(0, weight=1, uniform='opt')
        grid.columnconfigure(1, weight=1, uniform='opt')
        toggles: List[str] = []
        cells = 0
        for key in self.mode.options:
            if key in ('auto_song', 'auto_restart'):
                toggles.append(key)
                continue
            label, hint = OPTION_TEXT[key]
            if key == 'count' and self.mode.key == 'medley': label = '组曲轮数（三首一轮）'
            span = 2 if key == 'mining_queue' else 1
            if span == 2 and cells % 2:
                cells += 1
            f = field(grid, t, label, hint)
            f.grid(row=cells // 2, column=cells % 2, columnspan=span, sticky='new',
                   padx=(0 if cells % 2 == 0 else t.px(12), 0), pady=(0, t.px(14)))
            self._option_widget(key, f.slot)
            cells += span
        for key in toggles:
            label, hint = OPTION_TEXT[key]
            Toggle(card.body, t, label, self._var(key), hint=hint).pack(anchor='w', pady=(0, t.px(10)))
        if not self.mode.options or self.mode.options == ('judgment',):
            tk.Label(card.body, text='单曲模式只演奏当前这一首，结算与下一步由你在游戏中点击。', font=t.f['small'],
                     fg=c['text3'], bg=card.bg, anchor='w').pack(fill='x')
        self._lock_options()

    def _option_widget(self, key: str, slot: tk.Frame) -> None:
        t = self.t
        if key == 'count':
            ttk.Spinbox(slot, from_=0, to=999, width=8, textvariable=self._var(key)).pack(anchor='w')
        elif key == 'judgment':
            ttk.Combobox(slot, values=JUDGMENTS, state='readonly', textvariable=self._var(key)).pack(fill='x')
        elif key == 'room':
            ttk.Combobox(slot, values=ROOMS, state='readonly', textvariable=self._var(key)).pack(fill='x')
        elif key == 'coop_diff':
            ttk.Combobox(slot, values=('EASY', 'NORMAL', 'HARD', 'EXPERT'), state='readonly', textvariable=self._var(key)).pack(fill='x')
        elif key in ('convoy_diff', 'versus_diff', 'v5_diff'):
            ttk.Combobox(slot, values=('沿用当前谱面', 'EASY', 'NORMAL', 'HARD', 'EXPERT'), state='readonly', textvariable=self._var(key)).pack(fill='x')
        elif key in ('mining_diff','v5_diff','versus_room','versus_pick'):
            values = {'versus_room': ('活动歌曲', '自由选曲'), 'versus_pick': ('不指定歌曲', '直接点确定')}
            choices = values.get(key, ('沿用当前谱面', 'EASY', 'NORMAL', 'HARD', 'EXPERT', 'SPECIAL'))
            ttk.Combobox(slot, values=choices, state='readonly', textvariable=self._var(key)).pack(fill='x')
        elif key == 'coop_pick':
            ttk.Combobox(slot, values=('不指定歌曲', '直接确认（当前选曲）', '当前谱面'), state='readonly', textvariable=self._var(key)).pack(fill='x')
        elif key == 'pick':
            ttk.Combobox(slot, values=('不指定歌曲', '直接点确定'), state='readonly', textvariable=self._var(key)).pack(fill='x')
        elif key == 'speed':
            Segmented(slot, t, ['高能', '摸鱼'], self._var(key)).pack(anchor='w')  # type: ignore[arg-type]
        elif key == 'match':
            Segmented(slot, t, ['单人匹配', '车队模式'], self._var(key)).pack(anchor='w')  # type: ignore[arg-type]
        elif key in ('convoy_preset', 'medley_preset'):
            ttk.Combobox(slot, values=MODE_PRESETS[self.mode.key], state='readonly', textvariable=self._var(key)).pack(fill='x')
        elif key == 'third_key':
            Segmented(slot, t, ['正常打完', '末键 MISS'], self._var(key)).pack(anchor='w')  # type: ignore[arg-type]
        elif key == 'mining_queue':
            ttk.Entry(slot, textvariable=self._var(key)).pack(fill='x')

    def _lock_options(self) -> None:
        active = self.s.run.phase.active
        for child in self._descendants(self.opt_card.body):
            if isinstance(child, (ttk.Entry, ttk.Spinbox)):
                child.state(['disabled'] if active else ['!disabled'])
            elif isinstance(child, ttk.Combobox):
                child.state(['disabled'] if active else ['!disabled', 'readonly'])
            elif isinstance(child, (Segmented, Toggle)):
                child.set_enabled(not active)

    def _descendants(self, w: tk.Misc) -> List[tk.Misc]:
        out = []
        for ch in w.winfo_children():
            out.append(ch)
            out.extend(self._descendants(ch))
        return out

    # ---- 核对与开始 -----------------------------------------------------
    def _checks(self) -> List[Tuple[str, str, Optional[Tuple[str, Any]]]]:
        """[(tone, 文本, (动作文字, 回调) 或 None)]；tone 为 success / warning / danger / info。"""
        d, m, ch, run = self.s.device, self.mode, self.s.chart, self.s.run
        out: List[Tuple[str, str, Optional[Tuple[str, Any]]]] = []
        if d.connected and d.device:
            out.append(('success', '已连接 %s · %s' % (d.device.name, REGION_NAMES.get(d.region, '')), None))
        else:
            out.append(('danger', '未连接设备', ('去连接', lambda: self.ctx.go('device'))))
        if m.region and d.region != m.region:
            out.append(('danger', '%s需要%s，当前为%s' % (m.label, REGION_NAMES[m.region], REGION_NAMES.get(d.region, '')),
                        ('切换区服', lambda: self.b.set_region(m.region))))
        elif m.region:
            out.append(('success', '区服符合：%s' % REGION_NAMES[m.region], None))
        if d.is_phone and not m.phone_ok:
            out.append(('danger', '安卓手机只支持「单曲」模式', ('改用单曲', lambda: self.select_mode('single'))))
        if m.needs_chart and self.s.options.get(m.key+'_preset') not in FIXED_CHARTS:
            if ch and ch.difficulty and ch.difficulty.local:
                out.append(('success', '谱面 #%d · %s' % (ch.song.id, ch.diff_label), None))
            elif ch:
                out.append(('danger', '所选难度没有本地谱面', ('去下载', lambda: self.ctx.go('charts'))))
            else:
                out.append(('danger', '尚未选择谱面', ('去选曲', lambda: self.ctx.go('charts'))))
        else:
            out.append(('info', '歌曲由游戏决定，开始后自动识曲', None))
        plan = self.s.micro.active_plan()
        if plan is not None:
            if ch and ch.song.id == plan.song_id and ch.diff == plan.diff:
                out.append(('info', '微操：%s（%d 处偏移）' % (plan.name, len(plan.offsets)), ('查看', lambda: self.ctx.go('micro'))))
            else:
                out.append(('danger', '启用的微操方案与当前谱面不符：请先停用方案，或切换到对应谱面后再开始', ('查看方案', lambda: self.ctx.go('micro'))))
        if run.phase.active:
            out.append(('warning', '已有任务在运行：%s' % (run.mode or run.kind), None))
        return out

    def _draw_chart(self, cv: tk.Canvas, w: int, h: int) -> None:
        t, c, ch = self.t, self.t.c, self.s.chart
        px = t.px
        x = px(16)
        img = self.ctx.assets.jacket(ch.song.id, 60, 8) if ch else None
        self._ch_img = img
        if img is not None:
            cv.create_image(x, h / 2, image=img, anchor='w')
            x += px(60) + px(14)
        if ch is None:
            cv.create_text(x, h / 2, text='未选择谱面', anchor='w', font=t.f['h2'], fill='#FFFFFF')
            return
        cv.create_text(x, px(26), text='#%d' % ch.song.id, anchor='w', font=t.f['num_b'], fill=on_dark(t, 3))
        cv.create_text(x, px(48), text=elide(t.f['h2'], ch.song.title, w - x - px(14)), anchor='w', font=t.f['h2'], fill='#FFFFFF')
        pw = draw_pill(cv, t, x, px(72), ch.diff_label, DIFF_COLORS.get(ch.diff, c['accent']), '#FFFFFF', h=20)
        cv.create_text(x + pw + px(8), px(72), text='%s 判定' % (ch.notes or '?'), anchor='w', font=t.f['small'],
                       fill=on_dark(t, 2))

    def _render_checks(self) -> bool:
        t, c = self.t, self.t.c
        for w in self.checks.winfo_children():
            w.destroy()
        ok = True
        icons = {'success': ICON.check, 'warning': ICON.warning, 'danger': ICON.error, 'info': ICON.info}
        for tone, text, action in self._checks():
            if tone in ('danger', 'warning'):
                ok = False
            row = tk.Frame(self.checks, bg=c['surface'])
            row.pack(fill='x', pady=t.px(2))
            tk.Label(row, text=icons[tone], font=t.f['icon_s'], fg=t.tone(tone)[0], bg=c['surface']).pack(side='left', padx=(0, t.px(8)))
            tk.Label(row, text=text, font=t.f['small'], fg=c['text'] if tone != 'danger' else c['danger'],
                     bg=c['surface'], anchor='w').pack(side='left')
            if action:
                Btn(row, t, action[0], size='sm', variant='ghost', command=action[1]).pack(side='right')
        return ok

    def _start(self) -> None:
        if not self._render_checks():
            return
        m = self.mode
        opts = {k: self.s.options.get(k) for k in m.options}
        self.b.start_perform(m.key, opts)

    def refresh(self) -> None:
        t, c = self.t, self.t.c
        run = self.s.run
        if run.kind == 'perform' and run.phase.active:
            running = next((x.key for x in MODES if x.label == run.mode), None)
            if running and running != self.s.options.get('mode'):
                self.s.options['mode'] = running
                self._build_options()
        m, ch = self.mode, self.s.chart
        for key, tile in self.tiles.items():
            tile.selected = key == m.key
            tile.paint()
        self.ch_hero.set_song(ch.song.id if ch else None)
        self.ch_hero.redraw()
        self.ch_note.configure(text='' if m.needs_chart else '本模式的歌曲由游戏匹配或歌单决定；开始后识别到的歌曲会自动成为演出谱面。')
        self.prep.set(m.prep)
        ok = self._render_checks()
        self.start_btn.set_text('开始演出 · %s' % m.label)
        self.start_btn.set_enabled(ok)
        if run.phase.active:
            hint = '正在运行。按 Esc 或底栏「停止」结束后，才能开始新的演出。'
        elif ok:
            hint = '开始后：底栏可 ±10 ms 微调偏移、归零；Esc 或「停止」结束当前操作并释放触点。'
        else:
            hint = '请先处理上面标红的项目。'
        self.start_hint.configure(text=hint)
        self._lock_options()
        # 运行状态
        mine = run.kind == 'perform'
        if mine and run.phase != Phase.IDLE:
            self.live.pack(fill='x', pady=(0, t.px(16)), before=self.run_card)
        else:
            self.live.pack_forget()
        self.lv_phase.set(run.phase.label if mine else '待机', run.phase.tone if mine else 'neutral')
        if mine and run.round:
            self.lv_count.configure(text='第 %d%s 首' % (run.round, ' / %d' % run.total if run.total else ''))
        else:
            self.lv_count.configure(text='')
        self.lv_bar.configure(value=run.progress if mine else 0)
        if mine:
            self.lv_detail.configure(text=run.reason or run.detail,
                                     fg=t.tone(run.phase.tone)[0] if run.phase in (Phase.ERROR, Phase.STOPPED) else c['text2'])
        else:
            self.lv_detail.configure(text='尚未开始。活动消耗在活动演出中选择；AP练习是可选工具。', fg=c['text3'])

    @classmethod
    def badge(cls, store: Store) -> Optional[Tuple[str, str]]:
        r = store.run
        if r.kind == 'perform' and r.phase.active:
            return ('运行中', 'accent')
        return None
