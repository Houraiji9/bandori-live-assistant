"""通用控件。页面只用这里的控件拼装，不各自造按钮、卡片、列表或徽标。

视觉原则（详见设计方案第 6 节）：
* 无描边：面板、按钮、输入框都用填充色区分层次，圆角由 ``Corners`` 在四角补出。
* 数据用自绘列表 ``Table``（不是 ttk.Treeview）：无网格线、无表格底色，结果用彩色徽标，
  0 值变淡、异常值着色；滚动条是悬浮细条，滚动或悬停时才出现。
* 头图 ``Hero`` 以曲绘模糊图为底，前景用画布元素绘制。

所有控件第二个参数都是 Theme（约定变量名 ``t``）。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .theme import DIFF_COLORS, ICON, Theme

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # 没有 Pillow 时圆角退化为画布椭圆
    Image = ImageDraw = ImageTk = None  # type: ignore[assignment]

Option = Union[str, Tuple[str, str]]




# ================================================================ 小工具
def bg_of(widget: tk.Misc, fallback: str = '#FFFFFF') -> str:
    try:
        return str(widget.cget('bg'))
    except tk.TclError:
        return fallback


def alive(widget: tk.Misc) -> bool:
    try:
        return bool(widget.winfo_exists())
    except tk.TclError:
        return False


def round_rect(cv: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kw: Any) -> int:
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


def pointer_inside(widget: tk.Misc) -> bool:
    try:
        x, y = widget.winfo_pointerxy()
        w = widget.winfo_containing(x, y)
    except (tk.TclError, KeyError):
        return False
    while w is not None:
        if w is widget:
            return True
        w = getattr(w, 'master', None)
    return False


def fmt_int(value: Optional[int], unit: str = '') -> str:
    if value is None:
        return '—'
    return '{:,}{}'.format(value, unit)


def elide(font: Any, text: str, max_px: float) -> str:
    if max_px <= 0:
        return ''
    if font.measure(text) <= max_px:
        return text
    while text and font.measure(text + '…') > max_px:
        text = text[:-1]
    return text + '…' if text else ''


def _rgb(color: str) -> Tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def mix(a: str, b: str, k: float) -> str:
    """颜色插值：k=0 得 a，k=1 得 b。用来在画布上模拟半透明。"""
    ra, rb = _rgb(a), _rgb(b)
    return '#%02X%02X%02X' % tuple(int(round(x + (y - x) * k)) for x, y in zip(ra, rb))


# ================================================================ 圆角
def _corner_image(widget: tk.Misc, r: int, outer: str, inner: str, anchor: str) -> Any:
    root = widget._root()
    if not hasattr(root, '_corner_images'):
        root._corner_images = {}
    key = (r, outer, inner, anchor)
    if key in root._corner_images:
        return root._corner_images[key]
    if Image is None or r <= 0:
        return None
    s = 4
    big = r * s
    im = Image.new('RGB', (big, big), _rgb(outer))
    cx = big if 'w' in anchor else 0
    cy = big if 'n' in anchor else 0
    ImageDraw.Draw(im).ellipse((cx - big, cy - big, cx + big, cy + big), fill=_rgb(inner))
    photo = ImageTk.PhotoImage(im.resize((r, r), Image.LANCZOS), master=widget)
    root._corner_images[key] = photo
    return photo


class Corners:
    """给一个矩形控件补四个圆角：在四角放 r×r 的小图，外侧涂父背景色（抗锯齿）。

    lift=True：圆角压在子控件上面（子控件离边缘的距离 ≥ 半径时使用）。
    """

    def __init__(self, widget: tk.Misc, r: int, outer: str, inner: str, lift: bool = True) -> None:
        self.r, self.lift, self.cur = r, lift, ('', '')
        self.items: List[Tuple[str, tk.Widget]] = []
        for anchor, rx, ry in (('nw', 0, 0), ('ne', 1, 0), ('sw', 0, 1), ('se', 1, 1)):
            if Image is not None:
                w: tk.Widget = tk.Label(widget, bd=0, highlightthickness=0, padx=0, pady=0)
            else:
                w = tk.Canvas(widget, width=r, height=r, bd=0, highlightthickness=0)
            w.place(relx=rx, rely=ry, anchor=anchor)
            self.items.append((anchor, w))
        self.paint(outer, inner)

    def widgets(self) -> List[tk.Widget]:
        return [w for _, w in self.items]

    def paint(self, outer: str, inner: str) -> None:
        if (outer, inner) == self.cur:
            return
        self.cur = (outer, inner)
        r = self.r
        for anchor, w in self.items:
            img = _corner_image(w, r, outer, inner, anchor)
            if img is not None:
                w.configure(image=img, bg=outer)
            else:
                cv = w  # type: ignore[assignment]
                cv.configure(bg=outer)
                cv.delete('all')
                cx = r if 'w' in anchor else 0
                cy = r if 'n' in anchor else 0
                cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=inner, outline=inner)
            if self.lift:
                w.lift()


# ================================================================ 提示
class Tooltip:
    def __init__(self, widget: tk.Misc, t: Theme, text: Union[str, Callable[[], str]]) -> None:
        self.w, self.t, self.text = widget, t, text
        self.tip: Optional[tk.Toplevel] = None
        self.job: Optional[str] = None
        root = widget._root()
        if not hasattr(root, '_tooltips'):
            import weakref
            root._tooltips = weakref.WeakSet()
        root._tooltips.add(self)
        widget.bind('<Destroy>', lambda e: self._hide() if e.widget is widget else None, add='+')
        self._bind(widget)

    def _bind(self, w: tk.Misc) -> None:
        w.bind('<Enter>', self._schedule, add='+')
        w.bind('<Leave>', self._leave, add='+')
        w.bind('<ButtonPress>', self._hide, add='+')
        for child in w.winfo_children():
            self._bind(child)

    def _schedule(self, _e: Any = None) -> None:
        self._cancel()
        self.job = self.w.after(450, self._show)

    def _leave(self, _e: Any = None) -> None:
        if not pointer_inside(self.w):
            self._hide()

    def _cancel(self) -> None:
        if self.job:
            try:
                self.w.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None

    def _show(self) -> None:
        text = self.text() if callable(self.text) else self.text
        if not text or not alive(self.w) or not self.w.winfo_viewable():
            return
        self._hide()
        t = self.t
        self.tip = tk.Toplevel(self.w)
        self.tip.wm_overrideredirect(True)
        self.tip.transient(self.w.winfo_toplevel())
        tk.Label(self.tip, text=text, font=t.f['small'], bg=t.c['tooltip'], fg=t.c['on_tooltip'],
                 padx=t.px(10), pady=t.px(6), justify='left', wraplength=t.px(300)).pack()
        x = self.w.winfo_pointerx() + t.px(12)
        y = self.w.winfo_rooty() + self.w.winfo_height() + t.px(6)
        self.tip.wm_geometry('+%d+%d' % (x, y))

    def _hide(self, _e: Any = None) -> None:
        self._cancel()
        if self.tip is not None:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None


# ================================================================ 按钮
class Btn(tk.Frame):
    """圆角填充按钮。variant: primary | secondary | ghost | danger | soft | bar（深色底栏用）。"""

    PAD = {'sm': (10, 4), 'md': (14, 7), 'lg': (22, 11)}
    RADIUS = {'sm': 6, 'md': 8, 'lg': 10}

    def __init__(self, master: tk.Misc, t: Theme, text: str = '', icon: Optional[str] = None,
                 variant: str = 'secondary', size: str = 'md', command: Optional[Callable[[], Any]] = None,
                 bg: Optional[str] = None, tip: Union[None, str, Callable[[], str]] = None) -> None:
        super().__init__(master, bd=0, highlightthickness=0, takefocus=1, cursor='hand2')
        self.t, self.variant, self.size, self.command = t, variant, size, command
        self.parent_bg = bg or bg_of(master, t.c['surface'])
        self.enabled, self.hover, self.down, self.selected, self.focused = True, False, False, False, False
        padx, pady = self.PAD[size]
        if not text:
            padx = pady + (4 if size == 'sm' else 5)
        font = t.f['small'] if size == 'sm' else t.f['base_b'] if size == 'lg' else t.f['base']
        self.inner = tk.Frame(self, bd=0)
        self.inner.pack(expand=True, padx=t.px(padx), pady=t.px(pady))
        self.ic = tk.Label(self.inner, text=icon, bd=0, font=t.f['icon_s' if size == 'sm' else 'icon']) if icon else None
        self.lb = tk.Label(self.inner, text=text, bd=0, font=font) if text else None
        if self.ic is not None:
            self.ic.pack(side='left', padx=(0, t.px(7) if text else 0))
        if self.lb is not None:
            self.lb.pack(side='left')
        self.corners = Corners(self, t.px(self.RADIUS[size]), self.parent_bg, self.parent_bg)
        for w in self._parts():
            w.bind('<Enter>', self._enter, add='+')
            w.bind('<Leave>', self._leave, add='+')
            w.bind('<ButtonPress-1>', self._press)
            w.bind('<ButtonRelease-1>', self._release)
        self.bind('<space>', self._key)
        self.bind('<Return>', self._key)
        self.bind('<FocusIn>', lambda e: self._focus(True))
        self.bind('<FocusOut>', lambda e: self._focus(False))
        self._tip = Tooltip(self, t, tip) if tip else None
        self.paint()

    def _parts(self) -> List[tk.Misc]:
        return [w for w in (self, self.inner, self.ic, self.lb) if w is not None] + self.corners.widgets()

    def _colors(self) -> Tuple[str, str]:
        c, v = self.t.c, self.variant
        if not self.enabled:
            if v == 'ghost':
                return self.parent_bg, c['text3']
            if v == 'bar':
                return c['bar_soft'], mix(c['bar_soft'], c['bar_text2'], 0.5)
            return c['sunken'], c['text3']
        hot = self.hover or self.focused
        if self.selected or v == 'soft':
            base, hov, dn, fg = c['accent_soft'], mix(c['accent_soft'], c['accent'], 0.12), mix(c['accent_soft'], c['accent'], 0.22), c['accent_text']
        elif v == 'primary':
            base, hov, dn, fg = c['accent'], c['accent_hover'], c['accent_pressed'], c['on_accent']
        elif v == 'danger':
            base, hov, dn, fg = c['danger_btn'], c['danger_hover'], c['danger_pressed'], c['on_danger']
        elif v == 'ghost':
            base, hov, dn, fg = self.parent_bg, c['sunken'], c['pressed'], c['text2']
            if hot:
                fg = c['text']
        elif v == 'bar':
            base, hov, dn, fg = c['bar_soft'], c['bar_soft_hover'], mix(c['bar_soft_hover'], '#FFFFFF', 0.08), c['bar_text']
        else:
            base, hov, dn, fg = c['sunken'], c['pressed'], mix(c['pressed'], c['text'], 0.06), c['text']
        return (dn if self.down else hov if hot else base), fg

    def paint(self) -> None:
        if not alive(self):
            return
        bg, fg = self._colors()
        self.configure(bg=bg, cursor='hand2' if self.enabled else 'arrow')
        self.inner.configure(bg=bg)
        for w in (self.ic, self.lb):
            if w is not None:
                w.configure(bg=bg, fg=fg, cursor='hand2' if self.enabled else 'arrow')
        self.corners.paint(self.parent_bg, bg)

    def _focus(self, on: bool) -> None:
        self.focused = on
        self.paint()

    def _enter(self, _e: Any) -> None:
        self.hover = True
        self.paint()

    def _leave(self, _e: Any) -> None:
        self.hover = pointer_inside(self)
        if not self.hover:
            self.down = False
        self.paint()

    def _press(self, _e: Any) -> None:
        if self.enabled:
            self.down = True
            self.paint()

    def _release(self, _e: Any) -> None:
        fire = self.down and self.enabled and pointer_inside(self)
        self.down = False
        self.paint()
        if fire and self.command:
            self.command()

    def _key(self, _e: Any) -> str:
        if self.enabled and self.command:
            self.command()
        return 'break'

    def set_enabled(self, on: bool) -> None:
        if self.enabled != bool(on):
            self.enabled = bool(on)
            self.configure(takefocus=1 if on else 0)
            self.paint()

    def set_text(self, text: str) -> None:
        if self.lb is not None and self.lb.cget('text') != text:
            self.lb.configure(text=text)

    def set_variant(self, variant: str) -> None:
        if variant != self.variant:
            self.variant = variant
            self.paint()

    def set_selected(self, on: bool) -> None:
        if self.selected != bool(on):
            self.selected = bool(on)
            self.paint()

    def set_parent_bg(self, bg: str) -> None:
        self.parent_bg = bg
        self.paint()


# ================================================================ 徽标与小图
class Pill(tk.Canvas):
    """圆角徽标。solid=True 为实心（深色底上用）；colors=(底色, 字色) 可直接指定。"""

    def __init__(self, master: tk.Misc, t: Theme, text: str = '', tone: str = 'neutral', dot: bool = False,
                 icon: Optional[str] = None, bg: Optional[str] = None, size: str = 'sm', solid: bool = False,
                 colors: Optional[Tuple[str, str]] = None) -> None:
        super().__init__(master, highlightthickness=0, bd=0, bg=bg or bg_of(master, t.c['surface']))
        self.t, self.text, self.tone, self.dot, self.icon, self.size, self.solid = t, text, tone, dot, icon, size, solid
        self.colors = colors
        self.draw()

    def set(self, text: Optional[str] = None, tone: Optional[str] = None, dot: Optional[bool] = None,
            icon: Any = False) -> None:
        if text is not None:
            self.text = text
        if tone is not None:
            self.tone = tone
        if dot is not None:
            self.dot = dot
        if icon is not False:
            self.icon = icon
        self.draw()

    def draw(self) -> None:
        t = self.t
        fg, soft = t.tone(self.tone)
        if self.colors:
            fill, color = self.colors
        elif self.solid:
            fill, color = (t.c['accent'] if self.tone == 'accent' else fg), '#FFFFFF'
        else:
            fill, color = soft, fg
        font = t.f['small_b'] if self.size == 'sm' else t.f['base_b']
        h = t.px(22 if self.size == 'sm' else 28)
        padx = t.px(9 if self.size == 'sm' else 12)
        width = padx * 2 + font.measure(self.text)
        dot_w = t.px(6)
        if self.dot:
            width += dot_w + t.px(6)
        if self.icon:
            width += t.f['icon_s'].measure(self.icon) + t.px(5)
        self.configure(width=width, height=h)
        self.delete('all')
        round_rect(self, 0, 0, width, h, h / 2, fill=fill, outline='')
        x = padx
        if self.dot:
            self.create_oval(x, h / 2 - dot_w / 2, x + dot_w, h / 2 + dot_w / 2, fill=color, outline='')
            x += dot_w + t.px(6)
        if self.icon:
            self.create_text(x, h / 2 + 1, text=self.icon, font=t.f['icon_s'], fill=color, anchor='w')
            x += t.f['icon_s'].measure(self.icon) + t.px(5)
        self.create_text(x, h / 2, text=self.text, font=font, fill=color, anchor='w')


def draw_pill(cv: tk.Canvas, t: Theme, x: float, y: float, text: str, fill: str, color: str,
              anchor: str = 'w', font: Any = None, h: int = 22) -> float:
    """在画布上画一个徽标，返回宽度。anchor: w | e | center（y 为中线）。"""
    font = font or t.f['small_b']
    hh = t.px(h)
    w = font.measure(text) + t.px(18)
    x0 = x if anchor == 'w' else x - w if anchor == 'e' else x - w / 2
    round_rect(cv, x0, y - hh / 2, x0 + w, y + hh / 2, hh / 2, fill=fill, outline='')
    cv.create_text(x0 + w / 2, y, text=text, font=font, fill=color)
    return w


class JacketView(tk.Canvas):
    """曲绘方块。有素材显示曲绘，没有则显示难度色块 + 音符图标。"""

    def __init__(self, master: tk.Misc, t: Theme, assets: Any, size: int = 48, radius: int = 6,
                 bg: Optional[str] = None) -> None:
        d = t.px(size)
        super().__init__(master, width=d, height=d, highlightthickness=0, bd=0, bg=bg or bg_of(master))
        self.t, self.assets, self.size, self.radius, self.d = t, assets, size, radius, d
        self._img: Any = None

    def set(self, song_id: Optional[int], diff: Optional[str] = None) -> None:
        self.delete('all')
        img = self.assets.jacket(song_id, self.size, self.radius) if self.assets is not None and song_id else None
        self._img = img
        if img is not None:
            self.create_image(0, 0, image=img, anchor='nw')
            return
        fill = DIFF_COLORS.get(diff or '', self.t.c['sunken']) if song_id else self.t.c['sunken']
        round_rect(self, 0, 0, self.d, self.d, self.t.px(self.radius), fill=fill, outline='')
        self.create_text(self.d / 2, self.d / 2, text=ICON.chart, font=self.t.f['icon_l' if self.size >= 40 else 'icon'],
                         fill='#FFFFFF' if song_id else self.t.c['text3'])


class Dot(tk.Canvas):
    def __init__(self, master: tk.Misc, t: Theme, tone: str = 'neutral', size: int = 10, bg: Optional[str] = None) -> None:
        d = t.px(size)
        super().__init__(master, width=d, height=d, highlightthickness=0, bd=0, bg=bg or bg_of(master))
        self.t, self.d = t, d
        self.set(tone)

    def set(self, tone: str) -> None:
        self.delete('all')
        self.create_oval(1, 1, self.d - 1, self.d - 1, fill=self.t.tone(tone)[0], outline='')


# ================================================================ 容器
class Card(tk.Frame):
    """无描边圆角面板：标题 + 副标题 + 右上 ``actions`` + ``body``。（icon 参数保留但不显示）"""

    def __init__(self, master: tk.Misc, t: Theme, title: Optional[str] = None, icon: Optional[str] = None,
                 subtitle: Optional[str] = None, pad: int = 18, bg_key: str = 'surface') -> None:
        bg = t.c[bg_key]
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.t, self.bg = t, bg
        self.actions = tk.Frame(self, bg=bg)
        self.title_lb: Optional[tk.Label] = None
        self.sub_lb: Optional[tk.Label] = None
        if title:
            head = tk.Frame(self, bg=bg)
            head.pack(fill='x', padx=t.px(pad), pady=(t.px(pad - 2), t.px(12)))
            box = tk.Frame(head, bg=bg)
            box.pack(side='left', fill='x', expand=True)
            self.title_lb = tk.Label(box, text=title, font=t.f['h2'], fg=t.c['text'], bg=bg, anchor='w')
            self.title_lb.pack(anchor='w')
            if subtitle:
                self.sub_lb = tk.Label(box, text=subtitle, font=t.f['small'], fg=t.c['text3'], bg=bg,
                                       anchor='w', justify='left')
                self.sub_lb.pack(anchor='w', pady=(t.px(1), 0))
            self.actions = tk.Frame(head, bg=bg)
            self.actions.pack(side='right', anchor='n')
        self.body = tk.Frame(self, bg=bg)
        self.body.pack(fill='both', expand=True, padx=t.px(pad), pady=(0 if title else t.px(pad), t.px(pad)))
        self.corners = Corners(self, t.px(14), bg_of(master, t.c['bg']), bg)

    def set_title(self, text: str) -> None:
        if self.title_lb is not None:
            self.title_lb.configure(text=text)


class _ToneBox(tk.Frame):
    """Banner / Strip 的公共部分：语气底色、圆角、换色。"""

    def _recolor(self, tone: str) -> None:
        fg, soft = self.t.tone(tone)
        for w in self._tinted():
            w.configure(bg=soft)
        self.ic.configure(fg=fg)
        self.title_lb.configure(fg=fg)
        for child in self.actions.winfo_children():
            if isinstance(child, Btn):
                child.set_parent_bg(soft)
        self.corners.paint(self.outer, soft)

    def _tinted(self) -> List[tk.Misc]:
        return [self, self.ic, self.title_lb, self.text_lb, self.actions]


class Banner(_ToneBox):
    """多行提示：语气底色 + 图标（或角色插图）+ 标题 + 正文 + 右侧操作。"""

    def __init__(self, master: tk.Misc, t: Theme, tone: str = 'info', icon: Optional[str] = None,
                 title: str = '', text: str = '') -> None:
        fg, soft = t.tone(tone)
        super().__init__(master, bg=soft, bd=0)
        self.t, self.outer = t, bg_of(master, t.c['bg'])
        self.ic = tk.Label(self, font=t.f['icon_l'], bg=soft, fg=fg)
        self.ic.grid(row=0, column=0, rowspan=2, sticky='n', padx=(t.px(16), t.px(12)), pady=(t.px(13), t.px(12)))
        self.title_lb = tk.Label(self, font=t.f['base_b'], bg=soft, fg=fg, anchor='w', justify='left')
        self.title_lb.grid(row=0, column=1, sticky='w', pady=(t.px(12), 0))
        self.text_lb = tk.Label(self, font=t.f['small'], bg=soft, fg=t.c['text'], anchor='w', justify='left')
        self.text_lb.grid(row=1, column=1, sticky='w', pady=(t.px(3), t.px(12)))
        self.actions = tk.Frame(self, bg=soft)
        self.actions.grid(row=0, column=2, rowspan=2, sticky='e', padx=(t.px(8), t.px(14)))
        self.columnconfigure(1, weight=1)
        self.corners = Corners(self, t.px(12), self.outer, soft)
        self.bind('<Configure>', self._wrap)
        self._art: Any = None
        self.set(tone, icon, title, text)

    def _wrap(self, e: Any) -> None:
        avail = e.width - self.t.px(70) - self.actions.winfo_reqwidth() - self.ic.winfo_reqwidth()
        self.text_lb.configure(wraplength=max(self.t.px(200), avail))
        self.title_lb.configure(wraplength=max(self.t.px(200), avail))

    def art(self, photo: Any) -> None:
        """用角色插图替换左侧图标；photo 为 None 时恢复图标。"""
        self._art = photo
        self.ic.configure(image=photo if photo is not None else '')

    def set(self, tone: Optional[str] = None, icon: Optional[str] = None, title: Optional[str] = None,
            text: Optional[str] = None) -> None:
        if tone is not None:
            self._recolor(tone)
        if icon is not None:
            self.ic.configure(text=icon)
        if title is not None:
            self.title_lb.configure(text=title)
            self.title_lb.grid() if title else self.title_lb.grid_remove()
        if text is not None:
            self.text_lb.configure(text=text)
            self.text_lb.grid() if text else self.text_lb.grid_remove()


class Strip(_ToneBox):
    """单行提示条：语气底色 + 图标 + 粗体标题 + 正文 + 右侧操作。比 Banner 更省高度。"""

    def __init__(self, master: tk.Misc, t: Theme, tone: str = 'info', icon: Optional[str] = None,
                 title: str = '', text: str = '') -> None:
        fg, soft = t.tone(tone)
        super().__init__(master, bg=soft, bd=0)
        self.t, self.outer = t, bg_of(master, t.c['bg'])
        self.ic = tk.Label(self, font=t.f['icon_s'], bg=soft, fg=fg)
        self.ic.pack(side='left', padx=(t.px(14), t.px(8)), pady=t.px(9))
        self.title_lb = tk.Label(self, font=t.f['small_b'], bg=soft, fg=fg)
        self.title_lb.pack(side='left')
        self.actions = tk.Frame(self, bg=soft)
        self.actions.pack(side='right', padx=(t.px(8), t.px(10)))
        self.text_lb = tk.Label(self, font=t.f['small'], bg=soft, fg=t.c['text'], anchor='w', justify='left')
        self.text_lb.pack(side='left', fill='x', expand=True, padx=(t.px(8), 0), pady=t.px(9))
        self.corners = Corners(self, t.px(10), self.outer, soft)
        self.bind('<Configure>', lambda e: self.text_lb.configure(
            wraplength=max(t.px(160), e.width - self.title_lb.winfo_reqwidth() - self.actions.winfo_reqwidth() - t.px(80))))
        self.set(tone, icon, title, text)

    def set(self, tone: Optional[str] = None, icon: Optional[str] = None, title: Optional[str] = None,
            text: Optional[str] = None) -> None:
        if tone is not None:
            self._recolor(tone)
        if icon is not None:
            self.ic.configure(text=icon)
        if title is not None:
            self.title_lb.configure(text=title)
        if text is not None:
            self.text_lb.configure(text=text)


class OverlayBar:
    """悬浮细滚动条：滚动、悬停时出现，1.2 秒后隐藏；可拖动。"""

    def __init__(self, host: tk.Misc, t: Theme, on_drag: Callable[[float], None]) -> None:
        self.host, self.t, self.on_drag = host, t, on_drag
        self.bar = tk.Frame(host, bg=t.c['scroll'], width=t.px(5), cursor='hand2')
        self.job: Optional[str] = None
        self.lo, self.hi = 0.0, 1.0
        self._drag: Optional[Tuple[int, float]] = None
        host.bind('<Destroy>', self._destroy, add='+')
        self.bar.bind('<ButtonPress-1>', lambda e: setattr(self, '_drag', (e.y_root, self.lo)))
        self.bar.bind('<B1-Motion>', self._motion)
        self.bar.bind('<ButtonRelease-1>', lambda e: (setattr(self, '_drag', None), self.flash()))
        self.bar.bind('<Enter>', lambda e: self.bar.configure(bg=t.c['text3']))
        self.bar.bind('<Leave>', lambda e: self.bar.configure(bg=t.c['scroll']))

    def _destroy(self, event) -> None:
        if event.widget is self.host and self.job:
            self.host.after_cancel(self.job)
            self.job = None

    def _motion(self, e: Any) -> None:
        if self._drag is None:
            return
        y0, lo0 = self._drag
        h = max(1, self.host.winfo_height())
        self.on_drag(lo0 + (e.y_root - y0) / h)

    def update(self, lo: float, hi: float, top: int = 0) -> None:
        self.lo, self.hi = lo, hi
        if lo <= 0 and hi >= 1:
            self.bar.place_forget()
            return
        self.top = top
        self.flash()

    def flash(self) -> None:
        if self.lo <= 0 and self.hi >= 1:
            return
        t = self.t
        h = self.host.winfo_height() - getattr(self, 'top', 0)
        y = getattr(self, 'top', 0) + self.lo * h
        bh = max(t.px(28), (self.hi - self.lo) * h)
        self.bar.place(relx=1.0, x=-t.px(4), y=y, height=bh, width=t.px(5), anchor='ne')
        self.bar.lift()
        if self.job:
            self.host.after_cancel(self.job)
        self.job = self.host.after(1200, self.hide)

    def hide(self) -> None:
        self.job = None
        if self._drag is not None or pointer_inside(self.bar):
            self.job = self.host.after(800, self.hide)
            return
        self.bar.place_forget()


class ScrollFrame(tk.Frame):
    """竖向滚动容器。内容放进 ``.inner``。滚轮由 App 统一分发；滚动条悬浮且自动隐藏。"""

    def __init__(self, master: tk.Misc, t: Theme, bg: str) -> None:
        super().__init__(master, bg=bg)
        self.t = t
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, yscrollincrement=t.px(24))
        self.canvas.pack(fill='both', expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor='nw')
        self.inner.bind('<Configure>', lambda e: self.canvas.configure(scrollregion=(0, 0, e.width, e.height)))
        self.canvas.bind('<Configure>', lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.bar = OverlayBar(self, t, lambda f: self.canvas.yview_moveto(max(0.0, f)))
        self.canvas.configure(yscrollcommand=self._yscroll)
        self.canvas._scroll_owner = self  # type: ignore[attr-defined]
        self._fits = True

    def _yscroll(self, lo: str, hi: str) -> None:
        a, b = float(lo), float(hi)
        first = self._fits
        self._fits = a <= 0.0 and b >= 1.0
        self.bar.update(a, b)
        if first and not self._fits:
            self.bar.flash()

    def wheel(self, delta: int) -> bool:
        if self._fits:
            return False
        self.canvas.yview_scroll(-1 * (delta // 120 or (1 if delta > 0 else -1)) * 2, 'units')
        return True

    def to_top(self) -> None:
        self.canvas.yview_moveto(0)


# ================================================================ 输入
class Segmented(tk.Frame):
    """圆角分段选择：浅色轨道 + 白色选中块。"""

    def __init__(self, master: tk.Misc, t: Theme, options: Sequence[Option], variable: tk.StringVar,
                 command: Optional[Callable[[str], Any]] = None, size: str = 'md',
                 disabled: Optional[Dict[str, str]] = None, fill: bool = False) -> None:
        super().__init__(master, bg=t.c['sunken'], bd=0, takefocus=1, highlightthickness=0)
        self.t, self.var, self.command = t, variable, command
        self.disabled: Dict[str, str] = dict(disabled or {})
        self.enabled = True
        self.hover: Optional[str] = None
        self.items: List[Tuple[str, tk.Label, Corners]] = []
        self.track = Corners(self, t.px(9), bg_of(master, t.c['surface']), t.c['sunken'], lift=False)
        font = t.f['small'] if size == 'sm' else t.f['base']
        padx, pady = (10, 3) if size == 'sm' else (14, 5)
        for i, opt in enumerate(options):
            value, label = (opt, opt) if isinstance(opt, str) else opt
            lb = tk.Label(self, text=label, font=font, bd=0, padx=t.px(padx), pady=t.px(pady),
                          highlightthickness=0, cursor='hand2')
            lb.grid(row=0, column=i, sticky='nsew', padx=(t.px(3) if i == 0 else 0, t.px(3)), pady=t.px(3))
            if fill:
                self.columnconfigure(i, weight=1, uniform='seg')
            corners = Corners(lb, t.px(7), t.c['sunken'], t.c['sunken'])
            for w in [lb] + corners.widgets():
                w.bind('<Button-1>', lambda e, v=value: self.select(v))
                w.bind('<Enter>', lambda e, v=value: self._hover(v))
                w.bind('<Leave>', lambda e: self._hover(None))
            self.items.append((value, lb, corners))
            reason = self.disabled.get(value)
            if reason:
                Tooltip(lb, t, reason)
        self.bind('<Left>', lambda e: self._step(-1))
        self.bind('<Right>', lambda e: self._step(1))
        self._trace = variable.trace_add('write', lambda *a: self.paint())
        self.bind('<Destroy>', self._untrace, add='+')
        self.paint()

    def _untrace(self, e: Any) -> None:
        if e.widget is self:
            try:
                self.var.trace_remove('write', self._trace)
            except (tk.TclError, ValueError):
                pass

    def _hover(self, value: Optional[str]) -> None:
        self.hover = value
        self.paint()

    def _step(self, d: int) -> None:
        values = [v for v, _, _ in self.items if v not in self.disabled]
        if self.var.get() in values:
            self.select(values[(values.index(self.var.get()) + d) % len(values)])

    def select(self, value: str) -> None:
        if not self.enabled or value in self.disabled:
            return
        if self.var.get() != value:
            self.var.set(value)
        if self.command:
            self.command(value)

    def set_enabled(self, on: bool) -> None:
        self.enabled = bool(on)
        self.paint()

    def paint(self) -> None:
        if not alive(self):
            return
        c = self.t.c
        for value, lb, corners in self.items:
            sel = self.var.get() == value
            off = (not self.enabled) or value in self.disabled
            if sel:
                bg, fg = c['seg_sel'], (c['text3'] if not self.enabled else c['accent_text'])
                font_w = 'bold'
            else:
                bg = c['sunken']
                fg = c['text3'] if off else c['text'] if self.hover == value else c['text2']
                font_w = 'normal'
            lb.configure(bg=bg, fg=fg, cursor='arrow' if off else 'hand2')
            corners.paint(c['sunken'], bg)
            _ = font_w


class Toggle(tk.Frame):
    def __init__(self, master: tk.Misc, t: Theme, text: str, variable: tk.BooleanVar,
                 command: Optional[Callable[[bool], Any]] = None, hint: str = '', bg: Optional[str] = None) -> None:
        bg = bg or bg_of(master, t.c['surface'])
        super().__init__(master, bg=bg, takefocus=1, highlightthickness=0)
        self.t, self.var, self.command, self.enabled = t, variable, command, True
        self.cv = tk.Canvas(self, width=t.px(38), height=t.px(22), bg=bg, highlightthickness=0, bd=0, cursor='hand2')
        self.cv.grid(row=0, column=0, sticky='w')
        self.lb = tk.Label(self, text=text, font=t.f['base'], fg=t.c['text'], bg=bg, cursor='hand2')
        self.lb.grid(row=0, column=1, sticky='w', padx=(t.px(10), 0))
        self.hint_lb: Optional[tk.Label] = None
        if hint:
            self.hint_lb = tk.Label(self, text=hint, font=t.f['small'], fg=t.c['text3'], bg=bg,
                                    justify='left', anchor='w', wraplength=t.px(300))
            self.hint_lb.grid(row=1, column=1, sticky='w', padx=(t.px(10), 0))
        for w in (self.cv, self.lb):
            w.bind('<Button-1>', lambda e: self.toggle())
        self.bind('<space>', lambda e: self.toggle())
        self.bind('<FocusIn>', lambda e: self.draw())
        self.bind('<FocusOut>', lambda e: self.draw())
        self._trace = variable.trace_add('write', lambda *a: self.draw())
        self.bind('<Destroy>', self._untrace, add='+')
        self.draw()

    def _untrace(self, e: Any) -> None:
        if e.widget is self:
            try:
                self.var.trace_remove('write', self._trace)
            except (tk.TclError, ValueError):
                pass

    def toggle(self) -> None:
        if not self.enabled:
            return
        self.var.set(not self.var.get())
        if self.command:
            self.command(bool(self.var.get()))

    def set_enabled(self, on: bool) -> None:
        self.enabled = bool(on)
        self.lb.configure(fg=self.t.c['text'] if on else self.t.c['text3'])
        self.draw()

    def draw(self) -> None:
        if not alive(self):
            return
        c, px = self.t.c, self.t.px
        w, h = px(38), px(22)
        on = bool(self.var.get())
        track = (c['accent'] if on else c['border_strong']) if self.enabled else c['sunken']
        self.cv.delete('all')
        round_rect(self.cv, 1, 1, w - 1, h - 1, (h - 2) / 2, fill=track, outline=track)
        r = h / 2 - px(4)
        cx = w - h / 2 if on else h / 2
        self.cv.create_oval(cx - r, h / 2 - r, cx + r, h / 2 + r, fill='#FFFFFF', outline='')


class Slider(tk.Canvas):
    """0–1 滑条：圆角轨道 + 粉色已选段 + 白色圆钮。command(value) 在拖动时调用。"""

    def __init__(self, master: tk.Misc, t: Theme, command: Optional[Callable[[float], Any]] = None,
                 value: float = 0.0, width: int = 160) -> None:
        super().__init__(master, height=t.px(24), width=t.px(width), highlightthickness=0, bd=0,
                         bg=bg_of(master, t.c['surface']), cursor='hand2')
        self.t, self.command, self.value = t, command, value
        self.bind('<Configure>', lambda e: self.draw())
        self.bind('<Button-1>', self._at)
        self.bind('<B1-Motion>', self._at)

    def _at(self, e: Any) -> None:
        pad = self.t.px(10)
        w = max(1, self.winfo_width() - 2 * pad)
        self.set((e.x - pad) / w)
        if self.command:
            self.command(self.value)

    def set(self, value: float) -> None:
        self.value = max(0.0, min(1.0, float(value)))
        self.draw()

    def draw(self) -> None:
        if not alive(self):
            return
        t, c = self.t, self.t.c
        self.delete('all')
        w, h = self.winfo_width(), self.winfo_height()
        pad, cy = t.px(10), h / 2
        x = pad + (w - 2 * pad) * self.value
        round_rect(self, pad, cy - t.px(3), w - pad, cy + t.px(3), t.px(3), fill=c['sunken'], outline='')
        round_rect(self, pad, cy - t.px(3), max(pad + t.px(6), x), cy + t.px(3), t.px(3), fill=c['accent'], outline='')
        r = t.px(8)
        self.create_oval(x - r, cy - r, x + r, cy + r, fill='#FFFFFF', outline=c['accent'], width=t.px(2))


class SearchBox(tk.Frame):
    def __init__(self, master: tk.Misc, t: Theme, variable: tk.StringVar, placeholder: str = '') -> None:
        c = t.c
        outer = bg_of(master, c['bg'])
        fill = c['surface'] if outer == c['bg'] else c['field']
        super().__init__(master, bg=fill, highlightthickness=0, bd=0)
        self.t, self.var = t, variable
        self.icon = tk.Label(self, text=ICON.search, font=t.f['icon_s'], fg=c['text3'], bg=fill)
        self.icon.pack(side='left', padx=(t.px(14), t.px(8)))
        self.entry = tk.Entry(self, textvariable=variable, relief='flat', bd=0, bg=fill, fg=c['text'],
                              insertbackground=c['accent'], font=t.f['base'], highlightthickness=0)
        self.entry.pack(side='left', fill='x', expand=True, ipady=t.px(8))
        self.clear = tk.Label(self, text=ICON.close, font=t.f['icon_s'], fg=c['text3'], bg=fill, cursor='hand2')
        self.clear.bind('<Button-1>', lambda e: (variable.set(''), self.entry.focus_set()))
        self.ph = tk.Label(self, text=placeholder, font=t.f['base'], fg=c['text3'], bg=fill, cursor='xterm')
        self.ph.bind('<Button-1>', lambda e: self.entry.focus_set())
        self.entry.bind('<FocusIn>', lambda e: (self.icon.configure(fg=c['accent']), self._sync()))
        self.entry.bind('<FocusOut>', lambda e: (self.icon.configure(fg=c['text3']), self._sync()))
        self.corners = Corners(self, t.px(10), outer, fill)
        self._trace = variable.trace_add('write', lambda *a: self._sync())
        self.bind('<Destroy>', lambda e: self._untrace(e), add='+')
        self._sync()

    def _untrace(self, e: Any) -> None:
        if e.widget is self:
            try:
                self.var.trace_remove('write', self._trace)
            except (tk.TclError, ValueError):
                pass

    def _sync(self) -> None:
        if not alive(self):
            return
        if self.var.get():
            self.ph.place_forget()
            self.clear.pack(side='right', padx=(self.t.px(6), self.t.px(12)))
        else:
            self.clear.pack_forget()
            self.ph.place(in_=self.entry, x=0, rely=0.5, anchor='w')


def field(parent: tk.Misc, t: Theme, label: str, hint: str = '', bg: Optional[str] = None) -> tk.Frame:
    """返回一个带标签（和可选说明）的字段容器；控件放进返回值的 ``.slot``。"""
    bg = bg or bg_of(parent, t.c['surface'])
    box = tk.Frame(parent, bg=bg)
    tk.Label(box, text=label, font=t.f['small'], fg=t.c['text2'], bg=bg, anchor='w').pack(anchor='w')
    slot = tk.Frame(box, bg=bg)
    slot.pack(fill='x', pady=(t.px(5), 0))
    if hint:
        tk.Label(box, text=hint, font=t.f['small'], fg=t.c['text3'], bg=bg, anchor='w', justify='left',
                 wraplength=t.px(280)).pack(anchor='w', pady=(t.px(4), 0))
    box.slot = slot  # type: ignore[attr-defined]
    return box


class NoteBox(tk.Frame):
    """浅底圆角说明块（如「游戏中的准备」）。``set(text)`` 更新正文。"""

    def __init__(self, master: tk.Misc, t: Theme, title: str, text: str = '', wrap: int = 300) -> None:
        c = t.c
        bg = c['sunken']
        super().__init__(master, bg=bg)
        self.t = t
        tk.Label(self, text=title, font=t.f['small_b'], fg=c['text2'], bg=bg, anchor='w').pack(
            anchor='w', padx=t.px(14), pady=(t.px(10), 0))
        self.lb = tk.Label(self, text=text, font=t.f['small'], fg=c['text'], bg=bg, anchor='w', justify='left',
                           wraplength=t.px(wrap))
        self.lb.pack(fill='x', padx=t.px(14), pady=(t.px(3), t.px(11)))
        Corners(self, t.px(10), bg_of(master, c['surface']), bg)

    def set(self, text: str) -> None:
        self.lb.configure(text=text)


def divider(parent: tk.Misc, t: Theme, vertical: bool = False, color_key: str = 'border') -> tk.Frame:
    if vertical:
        return tk.Frame(parent, bg=t.c[color_key], width=1)
    return tk.Frame(parent, bg=t.c[color_key], height=1)


# ================================================================ 数据展示
class KV(tk.Frame):
    """两列「名称 · 值」。``set(key, value, tone)`` 更新。"""

    def __init__(self, master: tk.Misc, t: Theme, keys: Sequence[str], key_width: int = 72,
                 bg: Optional[str] = None, wrap: int = 0) -> None:
        bg = bg or bg_of(master, t.c['surface'])
        super().__init__(master, bg=bg)
        self.t = t
        self.vals: Dict[str, tk.Label] = {}
        for i, key in enumerate(keys):
            tk.Label(self, text=key, font=t.f['small'], fg=t.c['text3'], bg=bg, anchor='w').grid(
                row=i, column=0, sticky='w', pady=t.px(4))
            v = tk.Label(self, text='—', font=t.f['base'], fg=t.c['text'], bg=bg, anchor='w', justify='left',
                         wraplength=t.px(wrap) if wrap else 0)
            v.grid(row=i, column=1, sticky='w', padx=(t.px(12), 0), pady=t.px(4))
            self.vals[key] = v
        self.columnconfigure(0, minsize=t.px(key_width))
        self.columnconfigure(1, weight=1)

    def set(self, key: str, value: str, tone: Optional[str] = None) -> None:
        color = self.t.tone(tone)[0] if tone else self.t.c['text']
        self.vals[key].configure(text=value, fg=color)


# 列表里会自动显示成彩色徽标的值
PILL_TONES = {
    'AP': 'success', '非 AP': 'danger', '待核对': 'warning', '—': 'neutral', '演出中': 'accent',
    '已连接': 'success', '可连接': 'neutral', '未授权': 'danger', '离线': 'danger',
    '错误': 'danger', '警告': 'warning', '完成': 'success', '信息': 'neutral',
    '✓ 可用': 'success', '超出范围': 'danger', '✓ 相差 200': 'success', '已核对': 'success',
    '国服': 'accent', '日服': 'info', '按钮': 'neutral', '歌曲识别区': 'info',
}
ROW_TONES = {'ok': 'success', 'bad': 'danger', 'warn': 'warning', 'accent': 'accent', 'muted': 'neutral', '': 'neutral'}


class Table(tk.Frame):
    """自绘数据列表（取代 ttk.Treeview）。

    columns: [(key, 标题, 宽度, 对齐 'w'|'e'|'center', 是否拉伸, 类型)]，类型可省略：
        ''      普通文字            'num'   数字字体
        'count' 0 变淡、非 0 加粗    'great' 非 0 黄色（GREAT/GOOD/BAD）
        'miss'  非 0 红色            'pill'  彩色徽标（按 PILL_TONES 或行语气）
        'muted' 次要文字            'mono'  等宽（路径）
        'signed' +/− 着色            'cp'    点数（✓ 绿、待核对 黄、免费 淡）
    rows: [(iid, 值元组, 行语气 'ok'|'bad'|'warn'|'muted'|'accent'|'')]
    """

    def __init__(self, master: tk.Misc, t: Theme, columns: Sequence[Tuple[Any, ...]], height: int = 8,
                 on_select: Optional[Callable[[Optional[str]], Any]] = None, empty: str = '暂无记录',
                 on_open: Optional[Callable[[str], Any]] = None, art: Any = None, bg: Optional[str] = None) -> None:
        bg = bg or bg_of(master, t.c['surface'])
        super().__init__(master, bg=bg)
        self.t, self.bg = t, bg
        self.cols = []
        for col in columns:
            key, title, width, anchor, stretch = col[:5]
            self.cols.append(dict(key=key, title=title, base=t.px(width), anchor=anchor, stretch=stretch,
                                  kind=col[5] if len(col) > 5 else ''))
        self.row_h, self.head_h = t.px(38), t.px(30)
        self.cv = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, takefocus=1,
                            height=self.head_h + self.row_h * height)
        self.cv.pack(fill='both', expand=True)
        self.cv._scroll_owner = self  # type: ignore[attr-defined]
        self.rows: List[Tuple[str, Sequence[Any], str]] = []
        self.top = 0
        self.sel: Optional[str] = None
        self.hover: Optional[int] = None
        self.empty_text, self.art = empty, art
        self.on_select, self.on_open = on_select, on_open
        self.xs: List[Tuple[float, float]] = []
        self.bar_until = 0.0
        self._bar_drag: Optional[Tuple[int, int]] = None
        self._after: Optional[str] = None
        cv = self.cv
        cv.bind('<Configure>', lambda e: self.draw())
        cv.bind('<Motion>', self._motion)
        cv.bind('<Leave>', lambda e: self._set_hover(None))
        cv.bind('<ButtonPress-1>', self._press)
        cv.bind('<B1-Motion>', self._drag)
        cv.bind('<ButtonRelease-1>', lambda e: setattr(self, '_bar_drag', None))
        cv.bind('<Double-Button-1>', lambda e: self._open())
        cv.bind('<Return>', lambda e: self._open())
        cv.bind('<Up>', lambda e: self._step(-1))
        cv.bind('<Down>', lambda e: self._step(1))

    # ---- 几何 ------------------------------------------------------------
    def _layout(self) -> None:
        w = max(1, self.cv.winfo_width() - self.t.px(10))
        fixed = sum(c['base'] for c in self.cols if not c['stretch'])
        stretch = [c for c in self.cols if c['stretch']]
        extra = w - fixed
        total_base = sum(c['base'] for c in stretch) or 1
        pad = self.t.px(10)
        mins = []
        for i, c in enumerate(self.cols):
            m = max(self.t.f['small'].measure(c['title']) + pad * 2, self.t.px(36))
            if c['kind'] == 'pill':
                m = max(m, self.t.f['small_b'].measure('待核对') + self.t.px(40))
            elif not c['stretch'] and self.rows:   # 固定列：容纳最宽的值，只有拉伸列才截断
                font = self._font(c['kind'])
                m = max(m, max(font.measure(str(r[1][i])) for r in self.rows if i < len(r[1])) + pad * 2)
            mins.append(m)
        widths = [max(mins[i], float(c['base']) if not c['stretch'] else extra * c['base'] / total_base)
                  for i, c in enumerate(self.cols)]
        over = sum(widths) - w
        # 放不下时：先收拉伸列，再按富余量收其他列；任何列都不窄于表头文字
        if over > 0:
            for i, c in enumerate(self.cols):
                if c['stretch'] and over > 0:
                    cut = min(over, widths[i] - mins[i])
                    widths[i] -= cut
                    over -= cut
        if over > 0:
            slack = sum(max(0.0, wd - mn) for wd, mn in zip(widths, mins))
            if slack > 0:
                k = min(1.0, over / slack)
                widths = [wd - max(0.0, wd - mn) * k for wd, mn in zip(widths, mins)]
        x = 0.0
        self.xs = []
        for cw in widths:
            self.xs.append((x, cw))
            x += cw

    def _font(self, kind: str) -> Any:
        f = self.t.f
        return {'num': f['num'], 'count': f['num_b'], 'great': f['num_b'], 'miss': f['num_b'], 'signed': f['num_b'],
                'cp': f['num'], 'muted': f['small'], 'mono': f['mono']}.get(kind, f['base'])

    def _view_h(self) -> int:
        return max(1, self.cv.winfo_height() - self.head_h)

    def _content_h(self) -> int:
        return len(self.rows) * self.row_h

    def _clamp(self) -> None:
        self.top = int(max(0, min(self.top, self._content_h() - self._view_h())))

    def _index_at(self, y: float) -> Optional[int]:
        if y < self.head_h:
            return None
        i = int((y - self.head_h + self.top) // self.row_h)
        return i if 0 <= i < len(self.rows) else None

    # ---- 交互 ------------------------------------------------------------
    def wheel(self, delta: int) -> bool:
        if self._content_h() <= self._view_h():
            return False
        self.top -= int(delta / 120 * self.row_h * 2)
        self._clamp()
        self._show_bar()
        return True

    def _show_bar(self) -> None:
        import time
        self.bar_until = time.time() + 1.2
        self.draw()
        if self._after:
            self.after_cancel(self._after)
        self._after = self.after(1300, self.draw)

    def _set_hover(self, i: Optional[int]) -> None:
        if i != self.hover:
            self.hover = i
            self.draw()

    def _motion(self, e: Any) -> None:
        self._set_hover(self._index_at(e.y))
        if e.x > self.cv.winfo_width() - self.t.px(14) and self._content_h() > self._view_h():
            self._show_bar()

    def _press(self, e: Any) -> None:
        self.cv.focus_set()
        if e.x > self.cv.winfo_width() - self.t.px(14) and self._content_h() > self._view_h():
            self._bar_drag = (e.y, self.top)
            return
        i = self._index_at(e.y)
        if i is not None:
            self.sel = self.rows[i][0]
            self.draw()
            if self.on_select:
                self.on_select(self.sel)

    def _drag(self, e: Any) -> None:
        if self._bar_drag is None:
            return
        y0, top0 = self._bar_drag
        ratio = self._content_h() / max(1, self._view_h())
        self.top = int(top0 + (e.y - y0) * ratio)
        self._clamp()
        self._show_bar()

    def _open(self) -> None:
        if self.on_open and self.sel:
            self.on_open(self.sel)

    def _step(self, d: int) -> str:
        if not self.rows:
            return 'break'
        ids = [r[0] for r in self.rows]
        i = ids.index(self.sel) + d if self.sel in ids else (0 if d > 0 else len(ids) - 1)
        i = max(0, min(len(ids) - 1, i))
        self.select(ids[i])
        if self.on_select:
            self.on_select(self.sel)
        return 'break'

    # ---- 公共方法 --------------------------------------------------------
    def set_rows(self, rows: Iterable[Tuple[str, Sequence[Any], str]]) -> None:
        updated = [(str(a), tuple(b), c) for a, b, c in rows]
        if updated == self.rows:
            return
        self.rows = updated
        self._lw = None   # 数据变了，列宽按新内容重新分配
        if self.sel not in [r[0] for r in self.rows]:
            self.sel = None
        self._clamp()
        self.draw()

    def selected(self) -> Optional[str]:
        return self.sel

    def select(self, iid: str) -> None:
        ids = [r[0] for r in self.rows]
        if iid not in ids:
            return
        self.sel = iid
        if self.cv.winfo_height() <= self.head_h + self.row_h:   # 还没布局好：等真正有高度时再滚动到位
            self._pending_see = True
            self.draw()
            return
        i = ids.index(iid)
        y = i * self.row_h
        if y < self.top:
            self.top = y
        elif y + self.row_h > self.top + self._view_h():
            self.top = y + self.row_h - self._view_h()
        self._clamp()
        self.draw()

    def last(self) -> Optional[str]:
        return self.rows[-1][0] if self.rows else None

    # ---- 绘制 ------------------------------------------------------------
    def draw(self) -> None:
        if not alive(self.cv):
            return
        import time
        t, c, cv = self.t, self.t.c, self.cv
        cv.delete('all')
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 10:
            return
        if not self.xs or getattr(self, '_lw', None) != w:   # 宽度变了就重新分配列宽
            self._layout()
            self._lw = w
        if self.sel and getattr(self, '_pending_see', False) and h > self.head_h + self.row_h:
            self._pending_see = False
            self.select(self.sel)
            return
        self._clamp()
        right = w - t.px(10)
        if not self.rows:
            cy = self.head_h + (h - self.head_h) / 2
            if self.art is not None:
                ah = self.art.height()
                cv.create_image(w / 2, cy - t.px(12), image=self.art, anchor='s')
                cv.create_text(w / 2, cy, text=self.empty_text, font=t.f['small'], fill=c['text3'],
                               anchor='n', width=max(t.px(160), w - t.px(60)), justify='center')
                _ = ah
            else:
                cv.create_text(w / 2, cy, text=self.empty_text, font=t.f['small'], fill=c['text3'],
                               width=max(t.px(160), w - t.px(60)), justify='center')
        first = max(0, self.top // self.row_h)
        last = min(len(self.rows), first + self._view_h() // self.row_h + 2)
        for i in range(first, last):
            iid, values, tone = self.rows[i]
            y0 = self.head_h + i * self.row_h - self.top
            y1 = y0 + self.row_h
            mid = (y0 + y1) / 2
            if iid == self.sel:
                round_rect(cv, 0, y0 + t.px(2), right, y1 - t.px(2), t.px(10), fill=c['accent_soft'], outline='')
            elif i == self.hover:
                round_rect(cv, 0, y0 + t.px(2), right, y1 - t.px(2), t.px(10), fill=c['hover'], outline='')
            if tone == 'accent' and iid != self.sel:
                round_rect(cv, t.px(2), mid - t.px(8), t.px(5), mid + t.px(8), t.px(2), fill=c['accent'], outline='')
            for (x, cw), col, value in zip(self.xs, self.cols, values):
                self._cell(x, cw, mid, value, col, tone)
        # 表头最后画，盖住滚到上面的行
        cv.create_rectangle(0, 0, w, self.head_h, fill=self.bg, outline='')
        for (x, cw), col in zip(self.xs, self.cols):
            self._text(x, cw, self.head_h / 2 - t.px(1), col['title'], t.f['small'], c['text3'], col['anchor'])
        cv.create_line(0, self.head_h - 1, right, self.head_h - 1, fill=c['border'])
        # 悬浮滚动条
        content, view = self._content_h(), self._view_h()
        if content > view and (time.time() < self.bar_until or self._bar_drag is not None):
            th = max(t.px(28), view * view / content)
            ty = self.head_h + (view - th) * (self.top / max(1, content - view))
            round_rect(cv, w - t.px(7), ty, w - t.px(2), ty + th, t.px(3), fill=c['scroll'], outline='')

    def _text(self, x: float, cw: float, y: float, text: str, font: Any, color: str, anchor: str) -> None:
        pad = self.t.px(10)
        s = elide(font, text, cw - pad * 2)
        if anchor == 'e':
            self.cv.create_text(x + cw - pad, y, text=s, font=font, fill=color, anchor='e')
        elif anchor == 'center':
            self.cv.create_text(x + cw / 2, y, text=s, font=font, fill=color)
        else:
            self.cv.create_text(x + pad, y, text=s, font=font, fill=color, anchor='w')

    def _cell(self, x: float, cw: float, y: float, value: Any, col: Dict[str, Any], tone: str) -> None:
        t, c = self.t, self.t.c
        kind, text = col['kind'], str(value)
        if kind == 'pill' and text not in ('', '—'):
            ptone = PILL_TONES.get(text) or ROW_TONES.get(tone, 'neutral')
            fg, soft = t.tone(ptone)
            font = t.f['small_b']
            pw = min(font.measure(text) + t.px(18), cw - t.px(12))
            label = elide(font, text, pw - t.px(14))
            x0 = x + t.px(8) if col['anchor'] == 'w' else x + (cw - pw) / 2 if col['anchor'] == 'center' else x + cw - t.px(8) - pw
            hh = t.px(11)
            round_rect(self.cv, x0, y - hh, x0 + pw, y + hh, hh, fill=soft, outline='')
            self.cv.create_text(x0 + pw / 2, y, text=label, font=font, fill=fg)
            return
        font, color = t.f['base'], c['text']
        zero = text in ('0', '—', '', '-', '0.0')
        if kind == 'num':
            font = t.f['num']
        elif kind == 'count':
            font, color = (t.f['num'], c['text3']) if zero else (t.f['num_b'], c['text'])
        elif kind == 'great':
            font, color = (t.f['num'], c['text3']) if zero else (t.f['num_b'], c['warning'])
        elif kind == 'miss':
            font, color = (t.f['num'], c['text3']) if zero else (t.f['num_b'], c['danger'])
        elif kind == 'muted':
            font, color = t.f['small'], c['text3']
        elif kind == 'mono':
            font, color = t.f['mono'], c['text2']
        elif kind == 'signed':
            font = t.f['num_b']
            color = c['accent_text'] if text.startswith('+') else c['info'] if text.startswith(('-', '−')) else c['text']
        elif kind == 'cp':
            font = t.f['num']
            color = c['success'] if '✓' in text else c['warning'] if '待核对' in text else c['text3']
        if tone == 'muted':
            color = c['text3']
        self._text(x, cw, y, text, font, color, col['anchor'])


class StatTile(tk.Frame):
    """统计块：小标签 + 大数字 + 单位 + 说明。无描边圆角，可整体着色（tone）。"""

    def __init__(self, master: tk.Misc, t: Theme, label: str, unit: str = '', icon: Optional[str] = None) -> None:
        c = t.c
        super().__init__(master, bg=c['surface'], bd=0, highlightthickness=0)
        self.t = t
        self.parts: List[tk.Misc] = [self]
        self.head = tk.Label(self, text=label, font=t.f['small'], fg=c['text2'], bg=c['surface'], anchor='w')
        self.head.pack(fill='x', padx=t.px(18), pady=(t.px(16), 0))
        row = tk.Frame(self, bg=c['surface'])
        row.pack(fill='x', padx=t.px(18), pady=(t.px(4), 0))
        self.value = tk.Label(row, text='—', font=t.f['num_l'], fg=c['text'], bg=c['surface'])
        self.value.pack(side='left')
        self.unit = tk.Label(row, text=unit, font=t.f['small'], fg=c['text3'], bg=c['surface'])
        self.unit.pack(side='left', anchor='s', padx=(t.px(5), 0), pady=(0, t.px(5)))
        self.sub = tk.Label(self, text='', font=t.f['small'], fg=c['text3'], bg=c['surface'], anchor='w', justify='left')
        self.sub.pack(fill='x', padx=t.px(18), pady=(t.px(2), t.px(16)))
        self.parts += [self.head, row, self.value, self.unit, self.sub]
        self.corners = Corners(self, t.px(14), bg_of(master, c['bg']), c['surface'])
        self.bind('<Configure>', lambda e: self.sub.configure(wraplength=max(t.px(100), e.width - t.px(36))))

    def set(self, value: str, sub: str = '', tone: Optional[str] = None, tint: bool = False) -> None:
        c = self.t.c
        fg, soft = self.t.tone(tone) if tone else (c['text'], c['surface'])
        bg = soft if tint and tone else c['surface']
        for w in self.parts:
            w.configure(bg=bg)
        self.corners.paint(self.corners.cur[0], bg)
        self.value.configure(text=value, fg=fg if tone else c['text'])
        self.sub.configure(text=sub, fg=fg if tint and tone else c['text3'])


class StreakPips(tk.Canvas):
    """连续 AP 方块（浅色底用；头图里由页面自绘）。states: ap | fail | current | pending | empty。"""

    def __init__(self, master: tk.Misc, t: Theme, bg: Optional[str] = None) -> None:
        super().__init__(master, height=t.px(44), highlightthickness=0, bd=0, bg=bg or bg_of(master))
        self.t = t
        self.goal, self.states = 5, []  # type: int, List[str]
        self.bind('<Configure>', lambda e: self.draw())

    def set(self, goal: int, states: List[str]) -> None:
        self.goal, self.states = max(1, goal), list(states)
        self.draw()

    def draw(self) -> None:
        self.delete('all')
        draw_pips(self, self.t, 0, self.t.px(22), max(self.winfo_width(), self.t.px(200)), self.goal, self.states,
                  dark=False)


def draw_pips(cv: tk.Canvas, t: Theme, x: float, cy: float, width: float, goal: int, states: List[str],
              dark: bool = True, size: int = 40) -> None:
    """在画布上画连续 AP 方块。dark=True 时用于深色头图。"""
    c = t.c
    n = max(1, goal)
    if n > 12:
        done = sum(1 for s in states if s == 'ap')
        track = '#FFFFFF' if not dark else '#3A3350'
        round_rect(cv, x, cy - t.px(5), x + width, cy + t.px(5), t.px(5), fill=c['sunken'] if not dark else track, outline='')
        if done:
            round_rect(cv, x, cy - t.px(5), x + max(t.px(10), width * min(1, done / n)), cy + t.px(5), t.px(5),
                       fill=c['success'], outline='')
        return
    gap = t.px(8)
    s = min(t.px(size), (width - gap * (n - 1)) / n)
    empty_fill = '#FFFFFF' if dark else c['sunken']
    for i in range(n):
        state = states[i] if i < len(states) else 'empty'
        x0 = x + i * (s + gap)
        box = (x0, cy - s / 2, x0 + s, cy + s / 2)
        mx = (box[0] + box[2]) / 2
        r = t.px(10)
        if state == 'ap':
            round_rect(cv, *box, r, fill=c['success'], outline='')
            cv.create_text(mx, cy, text=ICON.check, font=t.f['icon'], fill='#FFFFFF')
        elif state == 'fail':
            round_rect(cv, *box, r, fill=c['danger'], outline='')
            cv.create_text(mx, cy, text=ICON.close, font=t.f['icon'], fill='#FFFFFF')
        elif state == 'current':
            round_rect(cv, *box, r, fill=c['accent'], outline='')
            cv.create_text(mx, cy, text=str(i + 1), font=t.f['num_m'], fill='#FFFFFF')
        elif state == 'pending':
            round_rect(cv, *box, r, fill=c['warning'], outline='')
            cv.create_text(mx, cy, text='?', font=t.f['num_m'], fill='#FFFFFF')
        elif dark:
            round_rect(cv, *box, r, fill='', outline=mix('#FFFFFF', c['bar_bg'], 0.55), width=t.px(2))
            cv.create_text(mx, cy, text=str(i + 1), font=t.f['num_m'], fill=mix('#FFFFFF', c['bar_bg'], 0.45))
        else:
            round_rect(cv, *box, r, fill=empty_fill, outline='')
            cv.create_text(mx, cy, text=str(i + 1), font=t.f['num_m'], fill=c['text3'])


class Hero(tk.Canvas):
    """头图：以曲绘模糊图为底（无素材时为深色渐变），前景由 ``draw(cv, w, h)`` 用画布元素绘制。"""

    def __init__(self, master: tk.Misc, t: Theme, assets: Any, height: int,
                 draw: Callable[[tk.Canvas, int, int], None], radius: int = 16) -> None:
        super().__init__(master, height=t.px(height), highlightthickness=0, bd=0, bg=bg_of(master, t.c['bg']))
        self.t, self.assets, self.draw_fn, self.radius = t, assets, draw, radius
        self.song: Optional[int] = None
        self._img: Any = None
        self.bind('<Configure>', lambda e: self.redraw())

    def set_song(self, song_id: Optional[int]) -> None:
        if song_id != self.song:
            self.song = song_id
            self.redraw()

    def redraw(self) -> None:
        if not alive(self):
            return
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20 or h < 20:
            return
        self.delete('all')
        c = self.t.c
        img = None
        if self.assets is not None:
            img = self.assets.hero_bg(self.song, w, h, self.t.px(self.radius), str(self['bg']), c['bar_bg'], c['accent'])
        if img is not None:
            self._img = img
            self.create_image(0, 0, image=img, anchor='nw')
        else:
            round_rect(self, 0, 0, w, h, self.t.px(self.radius), fill=c['bar_bg'], outline='')
        self.draw_fn(self, w, h)


# 深色头图上的文字色
def on_dark(t: Theme, level: int = 1) -> str:
    return {1: '#FFFFFF', 2: mix('#FFFFFF', t.c['bar_bg'], 0.28), 3: mix('#FFFFFF', t.c['bar_bg'], 0.48)}[level]
