"""可选AP练习工具：仅免费排练；活动历史仍可查看。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Dict, List, Optional, Tuple

from ..model import Phase, RoundResult, Store
from ..theme import DIFF_COLORS, ICON
from ..widgets import (Banner, Btn, Card, Hero, JacketView, NoteBox, Segmented, Table, draw_pill, draw_pips, elide,
                       field, fmt_int, mix, on_dark, round_rect)
from .base import Page

ROUTE_LABELS = [('practice', '免费单人排练')]
ROUTE_INFO = {
    'practice': '不消耗 CP。达到目标连续 AP 后自动停止；出现非 AP 立即停止，修正后从第 1 局重新练习。',
    'challenge': '这是历史挑战记录；新的活动请在活动演出页配置，不从练习工具开局。',
}
ROUTE_PREP = {
    'practice': '在游戏选好同一首歌与难度，切换到显示「排练开始」的准备页。',
    'challenge': '历史活动记录可在每局结果查看或核对。',
}

# 每局结果列表的列（AP 练习页与每局结果页共用）
ROUND_COLUMNS = [('r', '轮次', 44, 'center', False, 'num'), ('time', '时间', 72, 'w', False, 'muted'),
                 ('v', '结果', 76, 'w', False, 'pill'), ('p', 'PERFECT', 74, 'e', False, 'count'),
                 ('g', 'GREAT', 58, 'e', False, 'great'), ('gd', 'GOOD', 54, 'e', False, 'great'),
                 ('b', 'BAD', 46, 'e', False, 'great'), ('m', 'MISS', 50, 'e', False, 'miss'),
                 ('c', '最高连击', 70, 'e', False, 'num'), ('s', '连胜', 46, 'center', False, 'num'),
                 ('cp', '点数', 96, 'w', True, 'cp')]


def round_cells(r: RoundResult) -> Tuple[str, ...]:
    if r.status == 'interrupted':
        verdict = '待核对'
    elif r.ap is None:
        verdict = 'AP未确认' if r.status=='counts_read' else '未读到'
    else:
        verdict = 'AP' if r.ap else '非 AP'
    if r.ap is None and r.status!='counts_read':
        counts = ('—',) * 6
    else:
        counts = tuple(str(v) if v is not None else '—' for v in (r.perfect, r.great, r.good, r.bad, r.miss, r.max_combo))
    if r.cost:
        cost = '−%d %s' % (r.cost, '✓' if r.reconciled else '待核对')
    else:
        cost = '免费'
    return (str(r.round), r.time, verdict) + counts + (str(r.streak), cost)


def round_tone(r: RoundResult) -> str:
    if r.status == 'interrupted' or r.ap is None:
        return 'warn'
    return 'ok' if r.ap else 'bad'


class ApStreakPage(Page):
    key, nav, icon = 'ap', 'AP 练习', ICON.checklist
    title = 'AP 练习'
    subtitle = 'AP：游戏结算中所有音符都是 PERFECT。可自行设置连续练习目标；活动演出请使用活动入口。'

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        top = self.col(body)
        top.pack(fill='both', expand=True)
        top.columnconfigure(0, minsize=t.px(350))
        top.columnconfigure(1, weight=1)
        right = self.col(top)
        right.grid(row=0, column=1, sticky='nsew')

        # ---- 设置
        cfg = Card(top, t, '练习设置')
        cfg.grid(row=0, column=0, sticky='nsew', padx=(0, t.px(16)))
        b = cfg.body
        f = field(b, t, '练习方式')
        f.pack(fill='x')
        self.route = tk.StringVar(value='practice')
        Segmented(f.slot, t, ROUTE_LABELS, self.route, command=self._route, size='sm', fill=True).pack(fill='x')
        self.route_info = tk.Label(b, text='', font=t.f['small'], fg=c['text3'], bg=cfg.bg, anchor='w', justify='left',
                                   wraplength=t.px(320))
        self.route_info.pack(fill='x', pady=(t.px(8), t.px(14)))
        row = tk.Frame(b, bg=cfg.bg)
        row.pack(fill='x')
        g = field(row, t, '目标连续 AP')
        g.pack(side='left', anchor='n')
        self.goal = tk.StringVar(value=str(self.s.options.get('ap_goal', 1)))
        self.goal_box = ttk.Spinbox(g.slot, from_=1, to=100, width=5, textvariable=self.goal)
        self.goal_box.pack(side='left')
        tk.Label(g.slot, text='局', font=t.f['base'], fg=c['text2'], bg=cfg.bg).pack(side='left', padx=(t.px(6), 0))
        self.goal.trace_add('write', lambda *a: self._goal())
        ch = field(row, t, '练习谱面')
        ch.pack(side='left', padx=(t.px(20), 0), fill='x', expand=True, anchor='n')
        line = tk.Frame(ch.slot, bg=cfg.bg)
        line.pack(fill='x')
        self.ch_sq = JacketView(line, t, self.ctx.assets, 40, 8)
        self.ch_sq.pack(side='left', padx=(0, t.px(10)))
        box = tk.Frame(line, bg=cfg.bg)
        box.pack(side='left', fill='x')
        self.ch_title = tk.Label(box, text='', font=t.f['base_b'], fg=c['text'], bg=cfg.bg, anchor='w')
        self.ch_title.pack(anchor='w')
        self.ch_meta = tk.Label(box, text='', font=t.f['small'], fg=c['text3'], bg=cfg.bg, anchor='w')
        self.ch_meta.pack(anchor='w')
        self.ch_warn = tk.Label(b, text='', font=t.f['small'], fg=c['warning'], bg=cfg.bg, anchor='w', justify='left',
                                wraplength=t.px(320))
        self.ch_warn.pack(fill='x', pady=(t.px(6), 0))
        self.prep = NoteBox(b, t, '游戏中的准备', wrap=300)
        self.prep.pack(fill='x', pady=(t.px(8), 0))
        self.confirm = tk.BooleanVar(value=False)
        ttk.Checkbutton(b, text='已确认游戏中的曲目与难度一致（识别失败时用）', variable=self.confirm).pack(anchor='w', pady=(t.px(12), 0))
        acts = tk.Frame(b, bg=cfg.bg)
        acts.pack(fill='x', pady=(t.px(12), 0))
        self.start_btn = Btn(acts, t, '开始练习', icon=ICON.play, variant='primary', size='lg', command=self._start)
        self.start_btn.pack(side='left', fill='x', expand=True)
        self.stop_btn = Btn(acts, t, '停止', icon=ICON.stop, size='lg', command=self.b.stop)
        self.stop_btn.pack(side='left', padx=(t.px(8), 0))
        self.resume_btn = Btn(b, t, '继续核对上一局', icon=ICON.restore, variant='ghost', command=lambda: self.b.resume_pending(self.s.resumable.path) if self.s.resumable else None,
                              tip='已开局扣点、但结算读取中断时使用：核对余额差与当前判定明细，计入原记录。')
        self.resume_btn.pack(fill='x', pady=(t.px(6), 0))

        # ---- 进度头图（曲绘模糊底 + 大号连胜数）
        self.hs: Dict[str, Any] = {}
        self.hero = Hero(right, t, self.ctx.assets, 236, self._draw_hero)
        self.hero.pack(fill='x')
        self.outcome = Banner(right, t, 'info', ICON.info, '', '')
        self.shot_btn = Btn(self.outcome.actions, t, '查看结算', icon=ICON.report, size='sm', command=lambda: self.ctx.go('results'))
        self.shot_btn.pack(anchor='e')
        self.fix_btn = Btn(self.outcome.actions, t, '调整演出设置', icon=ICON.wrench, size='sm', command=lambda: self.ctx.go('settings'))
        self.fix_btn.pack(anchor='e', pady=(t.px(6), 0))

        # ---- 本轮记录
        rec = Card(right, t, '本轮记录')
        rec.pack(fill='both', expand=True, pady=(t.px(14), 0))
        self.rec = rec
        Btn(rec.actions, t, '打开记录目录', icon=ICON.folder, size='sm', variant='ghost', command=self._open_dir).pack(side='right')
        Btn(rec.actions, t, '结算截图', icon=ICON.report, size='sm', variant='ghost',
            command=lambda: self.ctx.go('results')).pack(side='right', padx=(0, t.px(4)))
        # 头图已显示连胜，这里省掉时间、最高连击、连胜三列（完整列在「每局结果」）
        self.cols_keep = [i for i, col in enumerate(ROUND_COLUMNS) if col[0] not in ('time', 'c', 's')]
        cols = [ROUND_COLUMNS[i] for i in self.cols_keep]
        self.table = Table(rec.body, t, cols, height=5, empty='本轮尚未开始。点「开始练习」后，每局结果会出现在这里。',
                           on_open=lambda iid: self.ctx.go('results'), art=self.ctx.assets.mascot('calm', 64))
        self.table.pack(fill='both', expand=True)
        self.s.on('run rounds cp chart resumable device', self.refresh)

    # ---- 操作 ------------------------------------------------------------
    def _route(self, value: str) -> None:
        self.s.options['ap_route'] = value
        self.confirm.set(False)
        self.refresh()

    def _goal(self) -> None:
        try:
            self.s.options['ap_goal'] = max(1, int(self.goal.get()))
        except ValueError:
            return
        self.refresh()

    def _start(self) -> None:
        self.b.start_ap_streak('practice', int(self.s.options.get('ap_goal', 1)), bool(self.confirm.get()))

    def _open_dir(self) -> None:
        sess = next((x for x in self.s.sessions if x.kind == 'ap'), None)
        if sess:
            self.b.open_path(sess.path)

    # ---- 头图 ------------------------------------------------------------
    def _draw_hero(self, cv: tk.Canvas, w: int, h: int) -> None:
        t, c, hs = self.t, self.t.c, self.hs
        if not hs:
            return
        px = t.px
        x0 = px(26)
        cv.create_text(x0, px(26), text='当前连续 AP', anchor='w', font=t.f['small_b'], fill=on_dark(t, 2))
        streak = str(hs['streak'])
        nf = t.f['num_hero']
        cv.create_text(x0 - px(2), px(76), text=streak, anchor='w', font=nf,
                       fill=c['success'] if hs['goal_hit'] else '#FFFFFF')
        nx = x0 + nf.measure(streak) + px(8)
        cv.create_text(nx, px(86), text='/ %d' % hs['goal'], anchor='w', font=t.f['num_l'], fill=on_dark(t, 3))
        sx = nx + t.f['num_l'].measure('/ %d' % hs['goal']) + px(22)
        cv.create_text(sx, px(68), text=hs['side1'], anchor='w', font=t.f['base_b'], fill='#FFFFFF')
        cv.create_text(sx, px(90), text=hs['side2'], anchor='w', font=t.f['small'], fill=on_dark(t, 2))
        # 右上：阶段徽标 + 点数
        tone = hs['tone']
        fill = c['accent'] if tone == 'accent' else (mix(c['bar_bg'], '#FFFFFF', 0.18) if tone == 'neutral' else t.tone(tone)[0])
        draw_pill(cv, t, w - px(22), px(26), hs['phase'], fill, '#FFFFFF', anchor='e', font=t.f['base_b'], h=28)
        y = px(58)
        for text, color in hs['cp']:
            if color == 'pill':   # 待核对用实心徽标，保证在曲绘底上看得清
                draw_pill(cv, t, w - px(22), y + px(4), text, c['warning'], '#FFFFFF', anchor='e')
                y += px(28)
            else:
                cv.create_text(w - px(24), y, text=text, anchor='e', font=t.f['small_b'], fill=color)
                y += px(20)
        # 逐局方块
        draw_pips(cv, t, x0, px(140), min(w - x0 * 2, px(48) * hs['goal'] + px(8) * hs['goal']), hs['goal'], hs['states'],
                  dark=True, size=42)
        # 曲目进度 + 详情
        ty = h - px(36)
        round_rect(cv, x0, ty - px(3), w - x0, ty + px(3), px(3), fill=mix(c['bar_bg'], '#FFFFFF', 0.16), outline='')
        if hs['progress'] > 0:
            round_rect(cv, x0, ty - px(3), x0 + (w - 2 * x0) * hs['progress'], ty + px(3), px(3),
                       fill=c['accent'] if hs['active'] else c['success'], outline='')
        song_w = t.f['small_b'].measure(hs['song'])
        cv.create_text(w - x0, h - px(16), text=hs['song'], anchor='e', font=t.f['small_b'], fill=on_dark(t, 2))
        cv.create_text(x0, h - px(16), text=elide(t.f['small'], hs['detail'], w - 2 * x0 - song_w - px(24)),
                       anchor='w', font=t.f['small'], fill=on_dark(t, 2))

    # ---- 刷新 ------------------------------------------------------------
    def refresh(self) -> None:
        t, c = self.t, self.t.c
        run, ch, cp = self.s.run, self.s.chart, self.s.cp
        mine = run.kind == 'ap' and run.route in ('practice','')
        route = run.route if mine and run.route else self.route.get()
        active = run.phase.active
        goal = run.goal if mine and run.goal else int(self.s.options.get('ap_goal', 1))
        self.route_info.configure(text=ROUTE_INFO[route])
        self.prep.set(ROUTE_PREP[route])
        self.ch_sq.set(ch.song.id if ch else None, ch.diff if ch else None)
        if ch:
            self.ch_title.configure(text='#%d %s' % (ch.song.id, ch.song.title))
            self.ch_meta.configure(text='%s · %s 个判定' % (ch.diff_label, ch.notes or '?'))
        else:
            self.ch_title.configure(text='未选择谱面')
            self.ch_meta.configure(text='请先在「谱面」选择')
        warn = ''
        if route == 'challenge':
            warn = '本工具仅启动免费排练；新活动请使用活动演出入口。'
        elif not self.s.device.connected:
            warn = '未连接设备。'
        self.ch_warn.configure(text=warn)
        rounds = self.s.rounds if mine else []
        needs_fix = mine and run.phase == Phase.NEEDS_FIX
        self.start_btn.set_enabled(not active and not warn and ch is not None)
        self.start_btn.set_text('重新练习 · 从第 1 局' if needs_fix else '开始练习' if route == 'practice'
                                else '历史活动记录 · 不从此处开局')
        self.stop_btn.set_enabled(active and mine)
        self.stop_btn.set_variant('danger' if active and mine else 'secondary')
        self.resume_btn.set_enabled(self.s.resumable is not None and not active and route == 'challenge')
        self.goal_box.state(['disabled'] if active else ['!disabled'])
        # 头图数据
        states: List[str] = ['pending' if r.status == 'interrupted' else 'ap' if r.ap else 'fail' for r in rounds]
        if mine and active and run.phase in (Phase.WAITING, Phase.PLAYING, Phase.READING) and len(states) < run.round:
            states.append('current')
        played = len([r for r in rounds if r.status != 'interrupted'])
        cp_lines: List[Tuple[str, str]] = []
        if route == 'challenge':
            cp_lines.append(('本次花费 %s CP' % fmt_int(cp.spent if mine else 0), on_dark(t, 1)))
            cp_lines.append(('最新核对余额 %s CP' % fmt_int(cp.balance_latest), on_dark(t, 2)))
            if mine and cp.pending_round:
                cp_lines.append(('第 %d 局已开局 · 待核对 %s CP' % (cp.pending_round,fmt_int(cp.cost)), 'pill'))
        else:
            cp_lines.append(('免费排练 · 不消耗 CP', on_dark(t, 2)))
        if mine and active:
            detail = run.detail
        elif mine and run.phase != Phase.IDLE:
            detail = run.reason or run.phase.label
        else:
            detail = '就绪。达到目标自动停止；出现非 AP 立即停止。'
        self.hs = dict(
            streak=run.streak if mine else 0, goal=goal, goal_hit=mine and run.phase == Phase.GOAL,
            side1='本轮目标 %d 连 AP' % goal,
            side2=('已进行 %d 局' % played) if mine and rounds else ('第 %d 局' % run.round if mine and run.round else '尚未开始'),
            phase=run.phase.label if mine else '待机', tone=run.phase.tone if mine else 'neutral',
            cp=cp_lines, states=states[-goal:] if len(states) > goal else states,
            progress=run.progress if mine and active else (1.0 if mine and rounds else 0.0), active=mine and active,
            detail=detail,
            song=('%s · %s' % (ch.song.title, ch.diff_label)) if ch else '',
        )
        self.hero.set_song(ch.song.id if ch else None)
        self.hero.redraw()
        self._outcome(mine, run, rounds)
        self.table.set_rows([(str(r.round), tuple(round_cells(r)[i] for i in self.cols_keep), round_tone(r))
                             for r in rounds])

    def _outcome(self, mine: bool, run, rounds: List[RoundResult]) -> None:  # type: ignore[no-untyped-def]
        t, c = self.t, self.t.c
        ob = self.outcome
        show = mine and not run.phase.active and run.phase != Phase.IDLE
        if not show:
            ob.pack_forget()
            return
        last = rounds[-1] if rounds else None
        alert = run.phase in (Phase.NEEDS_FIX, Phase.ERROR)
        ob.art(self.ctx.assets.mascot('alert', 56) if alert else None)
        self.fix_btn.pack_forget()
        self.shot_btn.pack(anchor='e')
        if run.phase == Phase.NEEDS_FIX and last:
            ob.set('warning', ICON.wrench, '第 %d 局非 AP · 连胜归零 · 已停止，等待修复' % last.round,
                   'PERFECT %s · GREAT %s · GOOD %s · BAD %s · MISS %s · 连击 %s / %s\n修正设置后点「重新练习」，从第 1 局重新开始计数。'
                   % tuple(fmt_int(value) for value in (last.perfect, last.great, last.good, last.bad, last.miss, last.max_combo, last.notes)))
            self.fix_btn.pack(anchor='e', pady=(t.px(6), 0))
        elif run.phase == Phase.GOAL:
            ob.set('success', ICON.check, '练习通过：已连续 %d 局 AP，已自动停止' % run.streak,
                   '每局结算均为 PERFECT %s，其余判定为 0。' % (fmt_int(last.notes) if last else '全部'))
        elif run.phase == Phase.INSUFFICIENT:
            ob.set('neutral', ICON.info, '活动余额不足，已停止', run.reason)
        elif run.phase == Phase.ERROR:
            ob.set('danger', ICON.error, '异常停止', run.reason + ('\n可在「每局结果」继续核对此前一局。' if self.s.resumable else ''))
        elif run.phase == Phase.STOPPED:
            ob.set('neutral', ICON.stop, '用户停止', run.reason)
        else:
            ob.set('neutral', ICON.info, run.phase.label, run.reason)
        ob.pack(fill='x', pady=(t.px(14), 0), **({'after': self.hero} if hasattr(self, 'hero') else {}))

    @classmethod
    def badge(cls, store: Store) -> Optional[Tuple[str, str]]:
        r = store.run
        if r.kind != 'ap':
            return None
        if r.phase.active:
            return ('%d/%d' % (r.streak, r.goal), 'accent')
        if r.phase == Phase.NEEDS_FIX:
            return ('需修复', 'warning')
        if r.phase == Phase.GOAL:
            return ('达标', 'success')
        if r.phase == Phase.ERROR:
            return ('异常', 'danger')
        return None
