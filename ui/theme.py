"""视觉令牌与 ttk 样式。

所有颜色、字体、间距、图标都只从这里取；页面代码里不允许出现十六进制颜色
或裸像素值（用 ``t.px(n)`` 换算 DPI）。新增令牌时同时补齐浅色与深色两套。
"""
from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Dict, Tuple

PALETTES: Dict[str, Dict[str, str]] = {
    # 浅色：微暖的薰衣草灰底 + 白色圆角面板 + 粉色主色；侧栏与底栏为深梅紫，框住内容区。
    'light': dict(
        bg='#F5F3F8', surface='#FFFFFF', surface2='#FAF9FC', sunken='#F0EDF5',
        hover='#F5F2F9', pressed='#E9E4F0', seg_sel='#FFFFFF', seg_sel_border='#FFFFFF',
        border='#ECE8F1', border_strong='#DCD6E5', field='#F3F0F7',
        text='#231E33', text2='#655D7A', text3='#A098B2', focus='#231E33',
        accent='#E9407F', accent_hover='#D93272', accent_pressed='#C02763',
        accent_soft='#FDEAF2', accent_text='#D02E6C', on_accent='#FFFFFF',
        success='#13946A', success_soft='#E1F5ED',
        warning='#C27500', warning_soft='#FFF1DA',
        danger='#DF3B45', danger_soft='#FDE7E8',
        danger_btn='#DF3B45', danger_hover='#C92F39', danger_pressed='#B0262F', on_danger='#FFFFFF',
        info='#4E63E8', info_soft='#ECEEFF',
        neutral='#655D7A', neutral_soft='#F0EDF5',
        screen='#120F1C', scroll='#C9C1D6', tooltip='#231E33', on_tooltip='#FFFFFF',
        nav_bg='#1E1A2B', nav_text='#BDB5D0', nav_dim='#7E7694', nav_hover='#2A2539', nav_sel='#372F4C',
        nav_active='#FFFFFF', bar_bg='#1E1A2B', bar_text='#F3F0F9', bar_text2='#AFA7C4', bar_soft='#302944',
        bar_soft_hover='#3C344F', bar_line='#2C2640',
    ),
    'dark': dict(
        bg='#14111D', surface='#1E1A2A', surface2='#231F31', sunken='#2A2539',
        hover='#262132', pressed='#312B42', seg_sel='#3B3451', seg_sel_border='#3B3451',
        border='#2C2739', border_strong='#3B3550', field='#272236',
        text='#EEEBF5', text2='#AFA7C4', text3='#746C8A', focus='#FFFFFF',
        accent='#FF5A96', accent_hover='#FF74A8', accent_pressed='#E8478A',
        accent_soft='#3A1E31', accent_text='#FF86B3', on_accent='#FFFFFF',
        success='#3CCB93', success_soft='#16302A',
        warning='#F0A93C', warning_soft='#352914',
        danger='#FF6B70', danger_soft='#3A1D22',
        danger_btn='#E2474F', danger_hover='#EC5A61', danger_pressed='#C93D44', on_danger='#FFFFFF',
        info='#8696FF', info_soft='#232846',
        neutral='#AFA7C4', neutral_soft='#2A2539',
        screen='#0C0A12', scroll='#4A4363', tooltip='#EEEBF5', on_tooltip='#14111D',
        nav_bg='#0F0D17', nav_text='#AAA2BE', nav_dim='#665F7C', nav_hover='#1C1828', nav_sel='#2B243B',
        nav_active='#FFFFFF', bar_bg='#0F0D17', bar_text='#F3F0F9', bar_text2='#A39BB8', bar_soft='#251F35',
        bar_soft_hover='#322A45', bar_line='#211C2E',
    ),
}

# 难度色只用于小色块标识，不用于大面积背景。
DIFF_COLORS = dict(easy='#3D7BE0', normal='#2F9E5B', hard='#D99A0B', expert='#D9434B', special='#C34FC9')
DIFF_NAMES = dict(easy='EASY', normal='NORMAL', hard='HARD', expert='EXPERT', special='SPECIAL')
DIFF_ORDER = ('easy', 'normal', 'hard', 'expert', 'special')


class ICON:
    """Segoe MDL2 Assets 字形（Windows 10 自带）。只用这里列出的字形。"""
    device = ''
    chart = ''
    play = ''
    stop = ''
    checklist = ''
    ledger = ''
    report = ''
    screen = ''
    sliders = ''
    history = ''
    search = ''
    refresh = ''
    sync = ''
    download = ''
    import_ = ''
    folder = ''
    check = ''
    close = ''
    warning = ''
    error = ''
    info = ''
    add = ''
    minus = ''
    chevron_down = ''
    chevron_right = ''
    game = ''
    switch = ''
    copy = ''
    power = ''
    link = ''
    wrench = ''
    mouse = ''
    region = ''
    record = ''
    restore = ''
    save = ''
    clock = ''
    camera = ''
    eye = ''
    touch = ''
    pending = ''
    flash = ''


# 语气 → (前景色键, 浅底色键)。状态、提示、徽标都只用这五种语气。
TONES: Dict[str, Tuple[str, str]] = {
    'neutral': ('neutral', 'neutral_soft'),
    'accent': ('accent_text', 'accent_soft'),
    'info': ('info', 'info_soft'),
    'success': ('success', 'success_soft'),
    'warning': ('warning', 'warning_soft'),
    'danger': ('danger', 'danger_soft'),
}


def enable_dpi_awareness() -> None:
    """必须在创建 Tk() 之前调用，否则高缩放屏幕上界面会发虚。"""
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def set_dark_titlebar(root: tk.Tk, dark: bool) -> None:
    """Windows 10 1809+ 的深色标题栏；失败时静默忽略。"""
    if sys.platform != 'win32':
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass






class Theme:
    def __init__(self, root: tk.Tk, mode: str = 'light') -> None:
        self.root = root
        self.mode = mode if mode in PALETTES else 'light'
        self.c: Dict[str, str] = dict(PALETTES[self.mode])
        self.scale = max(1.0, root.winfo_fpixels('1i') / 96.0)
        self.f: Dict[str, tkfont.Font] = {}
        self._fonts()
        self._ttk()

    # ---- 基础换算 -------------------------------------------------------
    def px(self, n: float) -> int:
        return int(round(n * self.scale))

    def tone(self, name: str) -> Tuple[str, str]:
        fg, bg = TONES.get(name, TONES['neutral'])
        return self.c[fg], self.c[bg]

    @property
    def dark(self) -> bool:
        return self.mode == 'dark'

    # ---- 字体 -----------------------------------------------------------
    def _fonts(self) -> None:
        families = set(tkfont.families(self.root))

        def pick(*names: str) -> str:
            for name in names:
                if name in families:
                    return name
            return 'TkDefaultFont'

        ui = pick('Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI')
        num = pick('Bahnschrift', 'Segoe UI')
        mono = pick('Consolas', 'Courier New')
        icon = pick('Segoe MDL2 Assets', 'Segoe Fluent Icons', 'Segoe UI Symbol')
        spec = {
            'base': (ui, 10, 'normal'), 'base_b': (ui, 10, 'bold'),
            'small': (ui, 9, 'normal'), 'small_b': (ui, 9, 'bold'),
            'h1': (ui, 17, 'bold'), 'h2': (ui, 11, 'bold'), 'title_l': (ui, 15, 'bold'),
            'hero': (ui, 20, 'bold'),
            'num_hero': (num, 48, 'bold'), 'num_xl': (num, 34, 'bold'), 'num_l': (num, 20, 'bold'),
            'num_m': (num, 13, 'bold'), 'num': (num, 11, 'normal'), 'num_b': (num, 11, 'bold'),
            'num_s': (num, 10, 'normal'), 'mono': (mono, 9, 'normal'),
            'eyebrow': (ui, 8, 'bold'),
            'icon': (icon, 11, 'normal'), 'icon_s': (icon, 9, 'normal'),
            'icon_l': (icon, 15, 'normal'), 'icon_xl': (icon, 20, 'normal'),
        }
        for key, (family, size, weight) in spec.items():
            self.f[key] = tkfont.Font(root=self.root, family=family, size=size, weight=weight)

    # ---- ttk 样式 -------------------------------------------------------
    def _ttk(self) -> None:
        c, px, f = self.c, self.px, self.f
        root = self.root
        s = ttk.Style(root)
        s.theme_use('clam')
        s.configure('.', background=c['surface'], foreground=c['text'], font=f['base'],
                    bordercolor=c['border_strong'], lightcolor=c['surface'], darkcolor=c['surface'],
                    troughcolor=c['sunken'], focuscolor=c['accent'], selectbackground=c['accent'],
                    selectforeground=c['on_accent'], fieldbackground=c['field'], insertcolor=c['text'],
                    arrowcolor=c['text2'])
        field = dict(fieldbackground=c['field'], foreground=c['text'], bordercolor=c['border_strong'],
                     lightcolor=c['field'], darkcolor=c['field'], insertcolor=c['text'],
                     selectbackground=c['accent'], selectforeground=c['on_accent'])
        focus_map = dict(bordercolor=[('focus', c['accent']), ('disabled', c['border'])],
                         lightcolor=[('focus', c['accent'])], darkcolor=[('focus', c['accent'])],
                         foreground=[('disabled', c['text3'])], fieldbackground=[('disabled', c['sunken'])])
        # 输入框：填充底色、无描边，聚焦时出现主色描边
        field.update(bordercolor=c['field'], lightcolor=c['field'], darkcolor=c['field'])
        s.configure('TEntry', padding=(px(10), px(6)), **field)
        s.map('TEntry', **focus_map)
        s.configure('TSpinbox', padding=(px(10), px(5)), arrowsize=px(11), background=c['field'], **field)
        s.map('TSpinbox', **focus_map)
        s.configure('TCombobox', padding=(px(10), px(5)), arrowsize=px(12), background=c['field'], **field)
        s.map('TCombobox', fieldbackground=[('readonly', c['field']), ('disabled', c['sunken'])],
              selectbackground=[('readonly', c['field'])], selectforeground=[('readonly', c['text'])],
              background=[('active', c['pressed']), ('readonly', c['field'])],
              bordercolor=[('focus', c['accent']), ('disabled', c['field'])],
              lightcolor=[('focus', c['accent'])], darkcolor=[('focus', c['accent'])],
              foreground=[('disabled', c['text3'])], arrowcolor=[('disabled', c['text3'])])
        root.option_add('*TCombobox*Listbox.background', c['surface'])
        root.option_add('*TCombobox*Listbox.foreground', c['text'])
        root.option_add('*TCombobox*Listbox.selectBackground', c['accent'])
        root.option_add('*TCombobox*Listbox.selectForeground', c['on_accent'])
        root.option_add('*TCombobox*Listbox.font', f['base'])
        root.option_add('*TCombobox*Listbox.borderWidth', 0)

        s.configure('App.Treeview', background=c['surface'], fieldbackground=c['surface'],
                    foreground=c['text'], rowheight=px(30), borderwidth=0, relief='flat', font=f['base'])
        s.layout('App.Treeview', [('Treeview.treearea', {'sticky': 'nswe'})])
        s.map('App.Treeview', background=[('selected', c['accent_soft'])],
              foreground=[('selected', c['text'])])
        s.configure('App.Treeview.Heading', background=c['surface2'], foreground=c['text2'],
                    relief='flat', borderwidth=0, padding=(px(6), px(6)), font=f['small_b'],
                    bordercolor=c['border'], lightcolor=c['surface2'], darkcolor=c['surface2'])
        s.map('App.Treeview.Heading', background=[('active', c['sunken'])])

        for orient in ('Vertical', 'Horizontal'):
            name = 'Slim.%s.TScrollbar' % orient
            s.layout(name, [('%s.Scrollbar.trough' % orient, {
                'children': [('%s.Scrollbar.thumb' % orient, {'expand': '1', 'sticky': 'nswe'})],
                'sticky': 'ns' if orient == 'Vertical' else 'we'})])
            s.configure(name, troughcolor=c['bg'], background=c['scroll'], bordercolor=c['bg'],
                        lightcolor=c['scroll'], darkcolor=c['scroll'], gripcount=0, arrowsize=px(8),
                        relief='flat', borderwidth=0)
            s.map(name, background=[('active', c['text3'])])
            surf = 'Surface.' + name
            s.layout(surf, s.layout(name))
            s.configure(surf, troughcolor=c['surface'], background=c['scroll'], bordercolor=c['surface'],
                        lightcolor=c['scroll'], darkcolor=c['scroll'], gripcount=0, arrowsize=px(8),
                        relief='flat', borderwidth=0)
            s.map(surf, background=[('active', c['text3'])])

        for tone in ('accent', 'success', 'warning', 'danger', 'info'):
            color = c['accent'] if tone == 'accent' else c[tone]
            s.configure('%s.Horizontal.TProgressbar' % tone.title(), troughcolor=c['sunken'],
                        background=color, bordercolor=c['sunken'], lightcolor=color, darkcolor=color,
                        thickness=px(6))

        s.configure('TCheckbutton', background=c['surface'], foreground=c['text'], font=f['base'],
                    indicatorbackground=c['field'], indicatorforeground=c['on_accent'],
                    upperbordercolor=c['border_strong'], lowerbordercolor=c['border_strong'],
                    indicatormargin=(0, 0, px(8), 0), focuscolor=c['surface'], padding=(0, px(2)))
        s.map('TCheckbutton', indicatorbackground=[('selected', c['accent']), ('disabled', c['sunken'])],
              upperbordercolor=[('selected', c['accent'])], lowerbordercolor=[('selected', c['accent'])],
              foreground=[('disabled', c['text3'])], background=[('active', c['surface'])])

        s.configure('TScale', background=c['accent'], troughcolor=c['sunken'], bordercolor=c['surface'],
                    lightcolor=c['accent'], darkcolor=c['accent'], sliderlength=px(16), sliderthickness=px(16),
                    troughrelief='flat')
