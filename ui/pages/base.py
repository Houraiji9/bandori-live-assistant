"""页面基类。每个页面 = 标题区 + 内容区（可滚动或铺满）。"""
from __future__ import annotations

import tkinter as tk
from functools import wraps
from typing import TYPE_CHECKING, Any, Optional, Tuple

from ..widgets import ScrollFrame

if TYPE_CHECKING:  # pragma: no cover
    from ..app import Ctx
    from ..model import Store


class Page(tk.Frame):
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        refresh = cls.__dict__.get('refresh')
        if refresh is None:
            return
        @wraps(refresh)
        def visible_refresh(self, *args, **kw):
            if getattr(self, '_page_ready', False) and not self._page_visible:
                self._page_dirty = True
                return
            self._page_dirty = False
            return refresh(self, *args, **kw)
        cls.refresh = visible_refresh

    key = ''            # 页面标识，用于导航与 --page
    nav = ''            # 导航栏文字
    icon = ''           # theme.ICON 中的字形
    title = ''          # 页面大标题
    subtitle = ''       # 一句话说明这一页用来做什么
    scroll = True       # True：内容竖向滚动；False：内容铺满（表格、画面类页面）

    def __init__(self, master: tk.Misc, ctx: 'Ctx') -> None:
        t = ctx.t
        super().__init__(master, bg=t.c['bg'])
        self.ctx, self.t, self.s, self.b = ctx, t, ctx.store, ctx.backend
        bg = t.c['bg']
        head = tk.Frame(self, bg=bg)
        head.pack(fill='x', padx=(t.px(28), t.px(28)), pady=(t.px(8), t.px(16)))
        box = tk.Frame(head, bg=bg)
        box.pack(side='left', fill='x', expand=True)
        tk.Label(box, text=self.title, font=t.f['h1'], fg=t.c['text'], bg=bg, anchor='w').pack(anchor='w')
        if self.subtitle:
            subtitle = tk.Label(box, text=self.subtitle, font=t.f['base'], fg=t.c['text3'], bg=bg,
                                anchor='w', justify='left', wraplength=t.px(900))
            subtitle.pack(anchor='w', fill='x', pady=(t.px(3), 0))
            box.bind('<Configure>', lambda e: subtitle.configure(wraplength=max(t.px(120), e.width)), add='+')
        self.head_actions = tk.Frame(head, bg=bg)
        self.head_actions.pack(side='right', anchor='s')
        if self.scroll:
            self.scroller: Optional[ScrollFrame] = ScrollFrame(self, t, bg)
            self.scroller.pack(fill='both', expand=True)
            self.body = tk.Frame(self.scroller.inner, bg=bg)
            self.body.pack(fill='both', expand=True, padx=(t.px(28), t.px(28)), pady=(0, t.px(24)))
        else:
            self.scroller = None
            self.body = tk.Frame(self, bg=bg)
            self.body.pack(fill='both', expand=True, padx=t.px(28), pady=(0, t.px(20)))
        self.build(self.body)
        self.refresh()
        self._page_visible = False
        self._page_dirty = False
        self._page_ready = True

    def set_visible(self, visible: bool) -> None:
        self._page_visible = visible
        if visible and self._page_dirty:
            self.refresh()

    # 子类实现 -------------------------------------------------------------
    def build(self, body: tk.Frame) -> None:
        """只建控件、订阅 store 主题；不要在这里读运行状态（交给 refresh）。"""

    def refresh(self) -> None:
        """从 self.s（Store）读取并更新控件。可被频繁调用，必须幂等。"""

    def on_show(self) -> None:
        """页面切到前台。"""

    def on_hide(self) -> None:
        """页面离开前台（例如停止画面动画）。"""

    @classmethod
    def badge(cls, store: 'Store') -> Optional[Tuple[str, str]]:
        """导航栏徽标：(文字, 语气)；文字为 '' 时只显示圆点。None 表示不显示。"""
        return None

    # 常用小工具 -----------------------------------------------------------
    def col(self, parent: tk.Misc, **kw: Any) -> tk.Frame:
        return tk.Frame(parent, bg=self.t.c['bg'], **kw)

    def gap(self, parent: tk.Misc, h: int = 16) -> None:
        tk.Frame(parent, bg=self.t.c['bg'], height=self.t.px(h)).pack(fill='x')
