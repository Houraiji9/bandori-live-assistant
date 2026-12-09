"""预览用的示意画面（不是游戏截图）：设备画面、结算画面、轨道示意。

正式程序有真实截图时，页面优先显示截图（PIL.Image），这里的示意图只在没有图时出现，
并始终带「预览画面 / 预览数据」水印。
"""
from __future__ import annotations

import math
import tkinter as tk
from typing import Any, Dict, Optional, Tuple

from .theme import DIFF_COLORS, Theme
from .widgets import round_rect

Box = Tuple[float, float, float, float]   # x, y, w, h（画布像素）


def fit_16_9(width: float, height: float, pad: float = 0) -> Box:
    w, h = width - 2 * pad, height - 2 * pad
    if w / max(h, 1) > 16 / 9:
        bw, bh = h * 16 / 9, h
    else:
        bw, bh = w, w * 9 / 16
    return pad + (w - bw) / 2, pad + (h - bh) / 2, bw, bh


def lane_x(settings: Dict[str, Any], lane: int, y_ratio: float) -> float:
    """lane 0–6 在给定高度（比例）上的横向比例位置，带简单透视。"""
    center = float(settings.get('center', .5) or .5)
    gap = float(settings.get('gap', .1154) or .1154)
    touch = float(settings.get('touch_y', .821) or .821)
    vanish = 0.08
    k = max(0.0, min(1.2, (y_ratio - vanish) / max(touch - vanish, 0.01)))
    k = 0.22 + 0.78 * k
    return center + (lane - 3) * gap * k


def draw_game(cv: tk.Canvas, box: Box, t: Theme, settings: Dict[str, Any], overlays: Dict[str, bool],
              tick: float = 0.0, notes: bool = True, title: str = 'WHAT AN EXPLOSION') -> None:
    x0, y0, w, h = box
    X = lambda r: x0 + r * w  # noqa: E731
    Y = lambda r: y0 + r * h  # noqa: E731
    # 背景
    cv.create_rectangle(x0, y0, x0 + w, y0 + h, fill='#151826', outline='')
    for i in range(6):
        cv.create_rectangle(x0, Y(i / 6), x0 + w, Y((i + 1) / 6), fill=_mix('#151826', '#2A2140', i / 6), outline='')
    touch = float(settings.get('touch_y', .821) or .821)
    detect = float(settings.get('detect_y', .795) or .795)
    # 轨道
    top = 0.08
    poly = [X(lane_x(settings, -0.5, top)), Y(top), X(lane_x(settings, 6.5, top)), Y(top),
            X(lane_x(settings, 6.5, 1.0)), Y(1.0), X(lane_x(settings, -0.5, 1.0)), Y(1.0)]
    cv.create_polygon(poly, fill='#0D0F18', outline='')
    if overlays.get('lanes', True):
        for i in range(8):
            edge = i - 0.5
            cv.create_line(X(lane_x(settings, edge, top)), Y(top), X(lane_x(settings, edge, 1.0)), Y(1.0),
                           fill='#3B4160', width=1)
    # 音符
    if notes:
        pattern = [(0, .05), (3, .17), (6, .29), (2, .41), (4, .41), (1, .55), (5, .66), (3, .78), (0, .9)]
        for lane, phase in pattern:
            r = ((phase + tick) % 1.0)
            yr = top + r * (touch + 0.06 - top)
            if yr > touch + 0.03:
                continue
            half = (lane_x(settings, lane + 0.42, yr) - lane_x(settings, lane - 0.42, yr)) * w / 2
            cx = X(lane_x(settings, lane, yr))
            hh = max(2.0, h * 0.012 * (0.4 + yr))
            round_rect(cv, cx - half, Y(yr) - hh, cx + half, Y(yr) + hh, hh, fill='#E9EDF7', outline='#9FD8FF')
    # 判定线与检测线
    if overlays.get('touch', True):
        cv.create_line(X(lane_x(settings, -0.5, touch)), Y(touch), X(lane_x(settings, 6.5, touch)), Y(touch),
                       fill='#3FD0E0', width=t.px(2))
        cv.create_text(X(lane_x(settings, 6.5, touch)), Y(touch) + t.px(3), text='判定线 %.3f' % touch,
                       anchor='ne', font=t.f['small'], fill='#3FD0E0')
    if overlays.get('detect', True):
        cv.create_line(X(lane_x(settings, -0.5, detect)), Y(detect), X(lane_x(settings, 6.5, detect)), Y(detect),
                       fill='#F2B84B', width=t.px(1), dash=(6, 4))
        cv.create_text(X(lane_x(settings, -0.5, detect)), Y(detect) - t.px(3), text='首音符检测 %.3f' % detect,
                       anchor='sw', font=t.f['small'], fill='#F2B84B')
    if overlays.get('center', False):
        cx = X(float(settings.get('center', .5) or .5))
        cv.create_line(cx, Y(top), cx, Y(1.0), fill='#C38BFF', dash=(2, 4))
    # 顶栏
    cv.create_rectangle(x0, y0, x0 + w, Y(0.065), fill='#0B0D15', outline='')
    cv.create_text(X(0.02), Y(0.033), text=title, anchor='w', font=t.f['small_b'], fill='#E7EAF0')
    px0, py0 = X(0.955), Y(0.012)
    sz = h * 0.04
    round_rect(cv, px0, py0, px0 + sz, py0 + sz, sz * 0.25, fill='#2A2F45', outline='#5A6185')
    cv.create_rectangle(px0 + sz * .33, py0 + sz * .25, px0 + sz * .43, py0 + sz * .75, fill='#E7EAF0', outline='')
    cv.create_rectangle(px0 + sz * .57, py0 + sz * .25, px0 + sz * .67, py0 + sz * .75, fill='#E7EAF0', outline='')
    cv.create_text(x0 + t.px(8), y0 + h - t.px(8), text='预览画面 · 非游戏截图', anchor='sw',
                   font=t.f['small'], fill='#7C849C')


def draw_result(cv: tk.Canvas, box: Box, t: Theme, r: Any, jacket: Any = None) -> None:
    """r: model.RoundResult；jacket：曲绘 PhotoImage（可选）。抽象的结算示意，不模仿游戏界面。"""
    x0, y0, w, h = box
    cv.create_rectangle(x0, y0, x0 + w, y0 + h, fill='#1A1D2B', outline='')
    for i in range(5):
        cv.create_rectangle(x0, y0 + h * i / 5, x0 + w, y0 + h * (i + 1) / 5,
                            fill=_mix('#1A1D2B', '#2C2442', i / 5), outline='')
    pad = w * 0.05
    tx = x0 + pad + w * 0.03
    if jacket is not None:
        cv.create_image(x0 + pad, y0 + h * 0.06, image=jacket, anchor='nw')
        tx = x0 + pad + jacket.width() + w * 0.025
    else:
        cv.create_rectangle(x0 + pad, y0 + h * 0.08, x0 + pad + w * 0.012, y0 + h * 0.2,
                            fill=DIFF_COLORS.get(getattr(r, 'diff', 'expert'), '#D9434B'), outline='')
    cv.create_text(tx, y0 + h * 0.09, text=getattr(r, 'title', ''), anchor='nw',
                   font=t.f['small_b'], fill='#F1F3F9')
    cv.create_text(tx, y0 + h * 0.2, text='%s %s' % (str(getattr(r, 'diff', '')).upper(), getattr(r, 'level', '')),
                   anchor='sw', font=t.f['small'], fill=DIFF_COLORS.get(getattr(r, 'diff', ''), '#AEB5C7'))
    ap = getattr(r, 'ap', None)
    if ap is None:
        verdict, color = '结算未读到', '#F2B84B'
    else:
        verdict, color = ('ALL PERFECT', '#5FE0A4') if ap else ('非 AP', '#FF8A8A')
    cv.create_text(x0 + w - pad, y0 + h * 0.14, text=verdict, anchor='e', font=t.f['h2'], fill=color)
    rows = (('PERFECT', 'perfect'), ('GREAT', 'great'), ('GOOD', 'good'), ('BAD', 'bad'), ('MISS', 'miss'))
    top = y0 + h * 0.32
    step = h * 0.1
    for i, (label, key) in enumerate(rows):
        y = top + i * step
        cv.create_text(x0 + pad, y, text=label, anchor='w', font=t.f['small_b'], fill='#AEB5C7')
        val = getattr(r, key, 0) if ap is not None else '—'
        cv.create_text(x0 + w * 0.45, y, text=str(val), anchor='e', font=t.f['num_m'], fill='#F1F3F9')
    cv.create_text(x0 + w * 0.58, top, text='最高连击', anchor='w', font=t.f['small_b'], fill='#AEB5C7')
    cv.create_text(x0 + w - pad, top + step, text=str(getattr(r, 'max_combo', 0)) if ap is not None else '—',
                   anchor='e', font=t.f['num_l'], fill='#F1F3F9')
    cv.create_text(x0 + w * 0.58, top + step * 2.4, text='判定总数', anchor='w', font=t.f['small_b'], fill='#AEB5C7')
    cv.create_text(x0 + w - pad, top + step * 3.2, text=str(getattr(r, 'notes', 0)), anchor='e',
                   font=t.f['num_m'], fill='#F1F3F9')
    # 预览水印
    cv.create_text(x0 + w / 2, y0 + h - t.px(10), text='预览数据 · 非游戏截图', anchor='s',
                   font=t.f['small_b'], fill='#8E7BC0')


def draw_placeholder(cv: tk.Canvas, box: Box, t: Theme, text: str) -> None:
    x0, y0, w, h = box
    cv.create_rectangle(x0, y0, x0 + w, y0 + h, fill=t.c['sunken'], outline=t.c['border'])
    cv.create_text(x0 + w / 2, y0 + h / 2, text=text, font=t.f['small'], fill=t.c['text3'])


def _mix(a: str, b: str, k: float) -> str:
    k = max(0.0, min(1.0, k))
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return '#%02X%02X%02X' % tuple(int(round(x + (y - x) * k)) for x, y in zip(ca, cb))


def ripple(cv: tk.Canvas, x: float, y: float, t: Theme) -> None:
    """鼠标控制时在画面上闪一下点按位置。"""
    items = []

    def step(i: int = 0) -> None:
        for it in items:
            cv.delete(it)
        items.clear()
        if i > 6:
            return
        r = t.px(6) + i * t.px(3)
        items.append(cv.create_oval(x - r, y - r, x + r, y + r, outline='#FFFFFF', width=t.px(2)))
        cv.after(35, step, i + 1)

    step()
