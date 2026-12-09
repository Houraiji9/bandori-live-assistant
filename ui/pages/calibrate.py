"""画面与校准：截图、实时预览、鼠标控制、圈选录制、画面识别区域。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, List, Optional, Tuple

from ..drawing import draw_placeholder, draw_game, fit_16_9, ripple
from ..theme import ICON
from ..widgets import Btn, Card, Corners, KV, Pill, ScrollFrame, Segmented, Table, Toggle, divider, field
from .base import Page

TOOLS = [('view', '查看'), ('button', '圈选按钮'), ('song', '圈选歌曲'), ('region', '识别区域')]


class CalibratePage(Page):
    key, nav, icon = 'calibrate', '画面与校准', ICON.screen
    title = '画面与校准'
    subtitle = '查看设备画面，圈选并录制按钮或歌曲识别区域，调整画面识别区域。'
    scroll = False

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        W, H = self.b.screen_size()
        self.W, self.H = W, H
        # ---- 工具条
        bar = self.col(body)
        bar.pack(fill='x', pady=(0, t.px(12)))
        Btn(bar, t, '截图', icon=ICON.camera, command=self._snapshot).pack(side='left')
        self.live_btn = Btn(bar, t, '实时预览', icon=ICON.eye, command=self._toggle_live)
        self.live_btn.pack(side='left', padx=(t.px(8), 0))
        divider(bar, t, vertical=True).pack(side='left', fill='y', padx=t.px(14), pady=t.px(4))
        tk.Label(bar, text='工具', font=t.f['small_b'], fg=c['text2'], bg=c['bg']).pack(side='left', padx=(0, t.px(8)))
        self.tool = tk.StringVar(value='view')
        Segmented(bar, t, TOOLS, self.tool, command=self._tool).pack(side='left')
        divider(bar, t, vertical=True).pack(side='left', fill='y', padx=t.px(14), pady=t.px(4))
        self.mouse = tk.BooleanVar(value=False)
        self.mouse_toggle = Toggle(bar, t, '鼠标控制设备', self.mouse, command=lambda on: self._status(), bg=c['bg'])
        self.mouse_toggle.pack(side='left')

        # ---- 主体
        main = self.col(body)
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, minsize=t.px(320))
        main.rowconfigure(0, weight=1)
        screen = tk.Frame(main, bg=c['screen'])
        screen.grid(row=0, column=0, sticky='nsew', padx=(0, t.px(16)))
        self.cv = tk.Canvas(screen, bg=c['screen'], highlightthickness=0, cursor='crosshair')
        self.cv.pack(fill='both', expand=True)
        status = tk.Frame(screen, bg=c['screen'])
        status.pack(fill='x', padx=t.px(10), pady=(0, t.px(8)))
        self.st_left = tk.Label(status, text='', font=t.f['small'], fg='#9C94B2', bg=c['screen'], anchor='w')
        self.st_left.pack(side='left', padx=t.px(4), pady=t.px(4))
        self.st_mouse = Pill(status, t, '鼠标控制已开启：点按和拖动会发送到设备', 'warning', icon=ICON.mouse,
                             colors=(c['warning'], '#FFFFFF'))
        self.st_pos = tk.Label(status, text='', font=t.f['mono'], fg='#9C94B2', bg=c['screen'])
        self.st_pos.pack(side='right', padx=t.px(4))
        Corners(screen, t.px(16), c['bg'], c['screen'])

        side_scroll = ScrollFrame(main, t, c['bg'])
        side_scroll.grid(row=0, column=1, sticky='nsew')
        side = side_scroll.inner
        sel = Card(side, t, '选区', ICON.region)
        sel.pack(fill='x')
        self.sel_kv = KV(sel.body, t, ['位置', '大小', '比例'], key_width=40)
        self.sel_kv.pack(fill='x')
        self.name_field = field(sel.body, t, '模板名称', '按运行记录或 engine.py / selection.py 中的名称填写，例如 final_cost200。')
        self.name_field.pack(fill='x', pady=(t.px(10), 0))
        self.tpl_name = tk.StringVar(value='')
        ttk.Entry(self.name_field.slot, textvariable=self.tpl_name).pack(fill='x')
        rf = field(sel.body, t, '保存到区服')
        rf.pack(fill='x', pady=(t.px(10), 0))
        self.tpl_region = tk.StringVar(value=self.s.device.region)
        Segmented(rf.slot, t, [('cn', '国服'), ('jp', '日服')], self.tpl_region, size='sm').pack(anchor='w')
        self.rec_btn = Btn(sel.body, t, '录制按钮模板', icon=ICON.record, variant='primary', command=self._record)
        self.rec_btn.pack(fill='x', pady=(t.px(12), 0))
        self.sel_hint = tk.Label(sel.body, text='', font=t.f['small'], fg=c['text3'], bg=sel.bg, anchor='w',
                                 justify='left', wraplength=t.px(280))
        self.sel_hint.pack(fill='x', pady=(t.px(8), 0))

        reg = Card(side, t, '画面识别区域', ICON.screen)
        reg.pack(fill='x', pady=(t.px(12), 0))
        self.reg_kv = KV(reg.body, t, ['当前', '状态'], key_width=40)
        self.reg_kv.pack(fill='x')
        row = tk.Frame(reg.body, bg=reg.bg)
        row.pack(fill='x', pady=(t.px(10), 0))
        self.apply_reg = Btn(row, t, '应用所选区域', icon=ICON.check, command=self._apply_region)
        self.apply_reg.pack(side='left')
        Btn(row, t, '恢复默认区域', icon=ICON.restore, variant='ghost', command=self._reset_region).pack(side='left', padx=(t.px(6), 0))

        ov = Card(side, t, '叠加显示', ICON.eye)
        ov.pack(fill='x', pady=(t.px(12), 0))
        self.ov = {k: tk.BooleanVar(value=v) for k, v in (('lanes', True), ('touch', True), ('detect', True), ('center', False))}
        for k, label in (('lanes', '轨道'), ('touch', '判定线'), ('detect', '首音符检测线'), ('center', '中央轨')):
            Toggle(ov.body, t, label, self.ov[k], command=lambda on: self._draw()).pack(anchor='w', pady=(0, t.px(6)))

        tpl = Card(side, t, '已录制模板', ICON.record)
        tpl.pack(fill='both', expand=True, pady=(t.px(12), 0))
        self.tpl_table = Table(tpl.body, t, [('name', '名称', 120, 'w', True), ('kind', '类型', 80, 'w', False, 'muted'),
                                             ('region', '区服', 56, 'center', False, 'pill')], height=4, empty='暂无用户模板')
        self.tpl_table.pack(fill='both', expand=True)

        # ---- 画面交互
        self.box: Tuple[float, float, float, float] = (0, 0, 1, 1)
        self.sel: Optional[Tuple[int, int, int, int]] = None
        self.drag_from: Optional[Tuple[float, float]] = None
        self.live = False
        self.tick = 0.0
        self.anim: Optional[str] = None
        self.cv.bind('<Configure>', lambda e: self._draw())
        self.cv.bind('<ButtonPress-1>', self._press)
        self.cv.bind('<B1-Motion>', self._motion)
        self.cv.bind('<ButtonRelease-1>', self._release)
        self.cv.bind('<Motion>', self._hover)
        self.cv.bind('<Leave>', lambda e: self.st_pos.configure(text=''))
        self.s.on('settings templates device frame', self.refresh)

    # ---- 坐标 ------------------------------------------------------------
    def _to_dev(self, x: float, y: float) -> Tuple[int, int]:
        bx, by, bw, bh = self.box
        dx = (x - bx) / bw * self.W
        dy = (y - by) / bh * self.H
        return int(max(0, min(self.W, dx))), int(max(0, min(self.H, dy)))

    def _to_cv(self, x: float, y: float) -> Tuple[float, float]:
        bx, by, bw, bh = self.box
        return bx + x / self.W * bw, by + y / self.H * bh

    # ---- 交互 ------------------------------------------------------------
    def _frame_ready(self) -> bool:
        return bool(self.b.is_preview or (self.s.frame is not None and self.s.device.connected))

    def _hover(self, e: Any) -> None:
        x, y = self._to_dev(e.x, e.y)
        self.st_pos.configure(text='(%d, %d)' % (x, y))

    def _press(self, e: Any) -> None:
        self.drag_from = (e.x, e.y) if self._frame_ready() else None

    def _motion(self, e: Any) -> None:
        if self.drag_from is None or not self._frame_ready():
            return
        self._hover(e)
        if self.tool.get() != 'view':
            x1, y1 = self._to_dev(*self.drag_from)
            x2, y2 = self._to_dev(e.x, e.y)
            self.sel = (min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
            self._draw()
            self._refresh_sel()

    def _release(self, e: Any) -> None:
        start, self.drag_from = self.drag_from, None
        if start is None or not self._frame_ready():
            return
        if self.tool.get() == 'view':
            if not self.mouse.get():
                return
            x1, y1 = self._to_dev(*start)
            x2, y2 = self._to_dev(e.x, e.y)
            if abs(x2 - x1) + abs(y2 - y1) < 6:
                self.b.tap(x1, y1)
            else:
                self.b.drag(x1, y1, x2, y2, 300)
            ripple(self.cv, e.x, e.y, self.t)
        elif self.sel and (self.sel[2] < 4 or self.sel[3] < 4):
            self.sel = None
            self._draw()
            self._refresh_sel()

    def _tool(self, value: str) -> None:
        self._refresh_sel()
        self._draw()

    def _snapshot(self) -> None:
        self.b.snapshot()
        self._draw()

    def _toggle_live(self) -> None:
        self.live = not self.live
        self.b.set_live(self.live)
        self.live_btn.set_selected(self.live)
        self.live_btn.set_text('实时预览中' if self.live else '实时预览')
        self._status()
        if self.live:
            self._animate()

    def _animate(self) -> None:
        if not self.live or not self.winfo_ismapped():
            self.anim = None
            return
        self.tick = (self.tick + 0.012) % 1.0
        self._draw()
        self.anim = self.after(50, self._animate)

    def on_show(self) -> None:
        if self.live and self.anim is None:
            self._animate()

    def on_hide(self) -> None:
        if self.anim:
            self.after_cancel(self.anim)
            self.anim = None

    def _record(self) -> None:
        if not self.sel or not self._frame_ready():
            return
        kind = '歌曲识别区' if self.tool.get() == 'song' else '按钮'
        name = self.tpl_name.get().strip() or ('选曲曲名' if kind == '歌曲识别区' else '未命名按钮')
        self.b.record_template(kind, name, self.sel, self.tpl_region.get())

    def _apply_region(self) -> None:
        if self.sel and self._frame_ready():
            self.b.set_content_region(self.sel)
            self._refresh_region()
            self._draw()

    def _reset_region(self) -> None:
        if not self._frame_ready():
            return
        self.b.reset_content_region()
        self._refresh_region()
        self._draw()

    def set_selection(self, tool: str, rect: Tuple[int, int, int, int], name: str = '') -> None:
        """供截图工具或其他页面预先放一个选区。"""
        self.tool.set(tool)
        self.sel = rect
        if name:
            self.tpl_name.set(name)
        self._refresh_sel()
        self._draw()

    # ---- 绘制 ------------------------------------------------------------
    def _draw(self) -> None:
        cv, t, c = self.cv, self.t, self.t.c
        cv.delete('all')
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 20 or h < 20:
            return
        self.box = fit_16_9(w, h, t.px(12))
        frame = self.s.frame
        if frame is not None:
            self._draw_image(frame)
        elif self.b.is_preview:
            ch = self.s.chart
            draw_game(cv, self.box, t, self.s.settings, {k: v.get() for k, v in self.ov.items()},
                      self.tick, title=ch.song.title if ch else '')
        else:
            draw_placeholder(cv, self.box, t, '尚无真实设备画面，请先截图或开启实时预览')
            return
        # 识别区域
        rx, ry, rw, rh = self.b.content_region()
        if (rx, ry, rw, rh) != (0, 0, self.W, self.H) or self.tool.get() == 'region':
            x1, y1 = self._to_cv(rx, ry)
            x2, y2 = self._to_cv(rx + rw, ry + rh)
            cv.create_rectangle(x1, y1, x2, y2, outline=c['success'], width=t.px(2), dash=(6, 3))
            cv.create_text(x1 + t.px(4), y1 + t.px(4), text='识别区域', anchor='nw', font=t.f['small_b'], fill=c['success'])
        if self.sel:
            x, y, sw, sh = self.sel
            x1, y1 = self._to_cv(x, y)
            x2, y2 = self._to_cv(x + sw, y + sh)
            color = '#F2B84B' if self.tool.get() == 'region' else '#7C89FF'
            cv.create_rectangle(x1, y1, x2, y2, outline=color, width=t.px(2))
            for hx, hy in ((x1, y1), (x2, y1), (x1, y2), (x2, y2)):
                cv.create_rectangle(hx - 3, hy - 3, hx + 3, hy + 3, fill=color, outline='')
            cv.create_text(x1, y2 + t.px(4), text='%d×%d' % (sw, sh), anchor='nw', font=t.f['small_b'], fill=color)

    def _draw_image(self, image: Any) -> None:
        try:
            from PIL import ImageTk
        except ImportError:
            return
        bx, by, bw, bh = self.box
        self._photo = ImageTk.PhotoImage(image.resize((max(1, int(bw)), max(1, int(bh)))))
        self.cv.create_image(bx, by, image=self._photo, anchor='nw')

    # ---- 刷新 ------------------------------------------------------------
    def _status(self) -> None:
        d = self.s.device
        res = d.device.resolution if d.device else '未连接'
        ready = self._frame_ready()
        if not ready:
            self.mouse.set(False)
        self.mouse_toggle.set_enabled(ready)
        mode = ('实时画面' if self.live else '静态截图') if ready else '等待真实截图'
        self.st_left.configure(text='画面 %s · %s · %s' % (res, mode, '预览示意' if self.b.is_preview else d.transport))
        if self.mouse.get() and ready:
            self.st_mouse.pack(side='left', padx=(0, t_px(self.t, 6)))
        else:
            self.st_mouse.pack_forget()

    def _refresh_sel(self) -> None:
        tool = self.tool.get()
        if self.sel:
            x, y, w, h = self.sel
            self.sel_kv.set('位置', '(%d, %d)' % (x, y))
            self.sel_kv.set('大小', '%d × %d' % (w, h))
            self.sel_kv.set('比例', '%.3f, %.3f, %.3f, %.3f' % (x / self.W, y / self.H, w / self.W, h / self.H))
        else:
            for k in ('位置', '大小', '比例'):
                self.sel_kv.set(k, '—')
        if tool == 'song':
            self.rec_btn.set_text('录制歌曲识别区')
        else:
            self.rec_btn.set_text('录制按钮模板')
        self.rec_btn.set_enabled(self._frame_ready() and bool(self.sel) and tool in ('button', 'song'))
        self.apply_reg.set_enabled(self._frame_ready() and bool(self.sel) and tool == 'region')
        hints = {
            'view': '在「查看」下，开启「鼠标控制设备」后，点击或拖动会发送到设备；未开启时不会发送任何操作。',
            'button': '在画面上拖框圈出独有的按钮或标识，填写名称后录制。模板按国服、日服分别保存。',
            'song': '拖框圈出选曲页的曲名区域，录制后用于从画面识别歌曲。',
            'region': '拖框圈出游戏实际画面（去掉黑边或侧栏），点「应用所选区域」。',
        }
        self.sel_hint.configure(text=hints[tool])

    def _refresh_region(self) -> None:
        rx, ry, rw, rh = self.b.content_region()
        full = (rx, ry, rw, rh) == (0, 0, self.W, self.H)
        self.reg_kv.set('当前', '(%d, %d) %d × %d' % (rx, ry, rw, rh))
        self.reg_kv.set('状态', '默认 · 全画面' if full else '已自定义', None if full else 'accent')

    def refresh(self) -> None:
        rows = [('%s|%s' % (tp.name, tp.region), (tp.name, tp.kind, '国服' if tp.region == 'cn' else '日服'), '')
                for tp in self.s.templates]
        self.tpl_table.set_rows(rows)
        self._refresh_sel()
        self._refresh_region()
        self._status()
        self._draw()


def t_px(t: Any, n: int) -> int:
    return t.px(n)

