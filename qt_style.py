"""全局界面样式：配色来自 ui.theme.PALETTES，控件外观全部在这里统一。

* 下拉箭头、勾选、开关、数值箭头是运行时用 QPainter 画出的小图（2 倍分辨率，按主题配色），
  缓存在临时目录，供样式表 url() 引用；不依赖系统主题。
* polish(widget)：给下拉框换成可自定义的条目代理和无边框圆角弹出层。由主窗口在
  QEvent.Polish 时自动调用，新建的对话框也会生效。
* 页面代码不写颜色；需要强调时用 objectName（primary / ghost / chip）或动态属性
  （segment="true"、toggle="true"、tone="success|warning|danger"）。
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QStyledItemDelegate

ICON_DIR = Path(tempfile.gettempdir()) / 'bandori-selfuse-ui'


def _mix(a, b, k):
    ca, cb = QColor(a), QColor(b)
    return QColor(round(ca.red() + (cb.red() - ca.red()) * k), round(ca.green() + (cb.green() - ca.green()) * k),
                  round(ca.blue() + (cb.blue() - ca.blue()) * k)).name()


def _contrast(a,b):
    def luminance(color):
        values=QColor(color).getRgbF()[:3]
        values=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in values]
        return sum(x*w for x,w in zip(values,(.2126,.7152,.0722)))
    left,right=sorted((luminance(a),luminance(b)))
    return (right+.05)/(left+.05)


def footer_status_colors(c,tone):
    """Keep the existing palette hues readable on the permanently dark footer."""
    if tone=='neutral':return c['bar_text2'],c['bar_soft']
    background=_mix(c['bar_bg'],c[tone],.18)
    foreground=c[tone]
    for amount in (.15,.30,.45,.60,.75,1):
        if _contrast(foreground,background)>=4.5:break
        foreground=_mix(c[tone],c['bar_text'],amount)
    return foreground,background


def _canvas(w, h, scale=3):
    img = QImage(w * scale, h * scale, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    return img, p


def _save(img, p, name):
    p.end()
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    path = ICON_DIR / name
    img.save(str(path))
    return path.as_posix()


def _chevron(color, up=False, size=12, width=1.8):
    img, p = _canvas(size, size)
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    m = size * .25
    ys = (size * .62, size * .36) if up else (size * .38, size * .64)
    p.drawPolyline([QPointF(m, ys[0]), QPointF(size / 2, ys[1]), QPointF(size - m, ys[0])])
    return img, p


def _check(color, size=14):
    img, p = _canvas(size, size)
    pen = QPen(QColor(color), 2.1)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawPolyline([QPointF(size * .22, size * .52), QPointF(size * .43, size * .72), QPointF(size * .80, size * .30)])
    return img, p


def _switch(track, knob, on, w=38, h=22):
    img, p = _canvas(w, h)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(track))
    p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
    r = h / 2 - 3
    cx = w - h / 2 if on else h / 2
    p.setBrush(QColor(0, 0, 0, 40))
    p.drawEllipse(QPointF(cx, h / 2 + .8), r, r)
    p.setBrush(QColor(knob))
    p.drawEllipse(QPointF(cx, h / 2), r, r)
    return img, p


def ensure_icons(c, theme=''):
    """生成本配色的小图标并返回 {名字: 路径}。文件名按配色区分，浅色/深色互不覆盖。"""
    tag = (c['accent'] + c['text2'] + c['surface']).replace('#', '')
    icons = {}
    for name, (img, p) in {
        'down': _chevron(c['text2']), 'up': _chevron(c['text2'], up=True),
        'down_dim': _chevron(c['text3']), 'up_dim': _chevron(c['text3'], up=True),
        'sdown': _chevron(c['text2'], size=10, width=1.6), 'sup': _chevron(c['text2'], up=True, size=10, width=1.6),
        'check': _check('#FFFFFF'),
        'switch_on': _switch(c['accent'], '#FFFFFF', True), 'switch_off': _switch(c['border_strong'], '#FFFFFF', False),
        'switch_dis': _switch(c['sunken'], c['surface'], False),
        'switch_on_dis': _switch(_mix(c['accent'], c['sunken'], .45), _mix('#FFFFFF', c['surface'], .20), True),
    }.items():
        icons[name] = _save(img, p, '%s-%s.png' % (tag, name))
    return icons


def stylesheet(c, theme='light'):
    """完整样式表。c 是 PALETTES 中的一套配色。"""
    v = dict(c)
    for tone in ('neutral','info','accent','success','warning','danger'):
        v['footer_'+tone],v['footer_'+tone+'_bg']=footer_status_colors(c,tone)
    v.update({k: 'url("%s")' % path for k, path in ensure_icons(c, theme).items()})
    v['primary_top'] = _mix(c['accent'], '#FFFFFF', .12)
    v['primary_hover_top'] = _mix(c['accent_hover'], '#FFFFFF', .10)
    v['press'] = _mix(c['pressed'], c['text'], .16)
    v['soft_press'] = _mix(c['accent_soft'], c['accent'], .30)
    v['toast_sub'] = _mix(c['on_tooltip'], c['tooltip'], .30)
    v['danger_press'] = _mix(c['danger_btn'], '#000000', .18)
    v['nav_press'] = _mix(c['nav_sel'], c['accent'], .25)
    v['bar_press'] = _mix(c['bar_soft_hover'], c['accent'], .35)
    v['soft_hover'] = _mix(c['accent_soft'], c['accent'], .12)
    v['row_line'] = _mix(c['surface'], c['border'], .7)
    return '''
    * { outline: 0; }
    QWidget { color:%(text)s; font-size:13px; }
    QMainWindow, QWidget#host, QDialog, QWidget#startup { background:%(bg)s; }
    QScrollArea > QWidget { background:transparent; }
    QLabel, QCheckBox, QRadioButton { background:transparent; }
    QToolTip { background:%(tooltip)s; color:%(on_tooltip)s; border:0; border-radius:8px; padding:6px 10px; }
    QFrame#toast { background:%(tooltip)s; border:0; border-radius:16px; }
    QFrame#toast QLabel { background:transparent; color:%(on_tooltip)s; }
    QFrame#toast QLabel#toastTitle { font-size:14px; font-weight:800; }
    QFrame#toast QLabel#toastSub { font-size:12px; color:%(toast_sub)s; }

    /* ---------- 侧栏 ---------- */
    QFrame#sidebar, QFrame#footer { background:%(nav_bg)s; }
    QFrame#sidebar QLabel, QFrame#footer QLabel { background:transparent; color:%(nav_text)s; }
    QFrame#sidebar QLabel#logo { background:%(accent)s; color:white; border-radius:12px; font:22px 'Segoe MDL2 Assets'; }
    QFrame#sidebar QLabel#brand { color:%(nav_active)s; font-size:17px; font-weight:800; }
    QFrame#sidebar QLabel#navHint { color:%(nav_dim)s; font-size:11px; }
    QFrame#sidebar QLabel#navGroup { color:%(nav_dim)s; font-size:12px; font-weight:700; }
    QPushButton#nav { background:transparent; color:%(nav_text)s; border:0; padding:0; border-radius:12px; text-align:left; }
    QPushButton#nav:hover { background:%(nav_hover)s; }
    QPushButton#nav:checked { background:%(nav_sel)s; }
    QPushButton#nav:pressed { background:%(nav_press)s; }
    QFrame#sidebar QLabel#navBadge { font-size:11px; }


    /* ---------- 顶栏 ---------- */
    QLabel#headerTitle { font-size:22px; font-weight:800; color:%(text)s; }
    QLabel#headerSub { font-size:12px; color:%(text3)s; }
    QPushButton#footerLink { background:transparent; border:0; padding:0; }
    QPushButton#deviceChip { background:%(surface)s; border:0; border-radius:12px; padding:0; }
    QPushButton#deviceChip:hover { background:%(hover)s; }
    QPushButton#deviceChip:pressed { background:%(press)s; }
    QLabel#deviceName { font-weight:700; }
    QLabel#regionTag { color:%(accent_text)s; background:%(accent_soft)s; border-radius:8px; padding:3px 8px; font-weight:700; }
    QLabel#previewTag { color:%(warning)s; background:%(warning_soft)s; border-radius:8px; padding:3px 8px; }

    /* ---------- 底栏 ---------- */
    QFrame#footer QLabel#barTitle { color:%(bar_text)s; font-weight:700; font-size:14px; }
    QFrame#footer QLabel#barHint { color:%(bar_text2)s; font-size:11px; }
    QFrame#footer QLabel#phaseBadge { color:%(bar_text)s; background:%(bar_soft)s; border-radius:8px; padding:3px 9px; font-size:12px; font-weight:700; }
    QFrame#footer QLabel#phaseBadge[footerTone="neutral"] { color:%(footer_neutral)s; background:%(footer_neutral_bg)s; }
    QFrame#footer QLabel#phaseBadge[footerTone="info"] { color:%(footer_info)s; background:%(footer_info_bg)s; }
    QFrame#footer QLabel#phaseBadge[footerTone="accent"] { color:%(footer_accent)s; background:%(footer_accent_bg)s; }
    QFrame#footer QLabel#phaseBadge[footerTone="success"] { color:%(footer_success)s; background:%(footer_success_bg)s; }
    QFrame#footer QLabel#phaseBadge[footerTone="warning"] { color:%(footer_warning)s; background:%(footer_warning_bg)s; }
    QFrame#footer QLabel#phaseBadge[footerTone="danger"] { color:%(footer_danger)s; background:%(footer_danger_bg)s; }
    QFrame#footer QLabel#offset { color:%(bar_text)s; font-weight:700; font-size:14px; }
    QPushButton#barButton, QPushButton#barStop { background:%(bar_soft)s; color:%(bar_text)s; border:0; border-radius:10px; padding:5px 10px; }
    QPushButton#barButton:hover, QPushButton#barStop:hover { background:%(bar_soft_hover)s; }
    QPushButton#barButton:pressed, QPushButton#barStop:pressed { background:%(bar_press)s; padding:6px 10px 4px 10px; }
    QPushButton#barStop { font-weight:700; }
    QPushButton#barStop[running="true"] { background:%(danger_btn)s; color:white; }
    QPushButton#barStop[running="true"]:pressed { background:%(danger_press)s; }
    QProgressBar#runLine { background:%(bar_line)s; border:0; padding:0; border-radius:0; }
    QProgressBar#runLine::chunk { background:%(accent)s; border-radius:0; }

    /* ---------- 标题与文字 ---------- */
    QLabel#pageTitle { font-size:22px; font-weight:800; }
    QLabel#cardTitle { font-size:15px; font-weight:800; }
    QLabel#subtitle, QLabel#muted { color:%(text2)s; }
    QLabel#hint { color:%(text3)s; font-size:12px; }
    QLabel#eyebrow { color:%(accent_text)s; font-size:11px; font-weight:800; }
    QLabel#bigNumber { font-size:26px; font-weight:800; }
    QLabel#metric { font-size:17px; font-weight:800; color:%(text)s; }
    QLabel#pageMessage { color:%(text2)s; }
    QLabel#heroNumber { color:%(accent)s; font-size:30px; font-weight:800; }
    QLabel[tone="success"] { color:%(success)s; } QLabel[tone="warning"] { color:%(warning)s; }
    QLabel[tone="danger"] { color:%(danger)s; } QLabel[tone="accent"] { color:%(accent_text)s; }
    QLabel#chip { background:%(sunken)s; color:%(text2)s; border-radius:9px; padding:3px 9px; font-size:12px; }
    QLabel#chip[tone="success"] { background:%(success_soft)s; color:%(success)s; }
    QLabel#chip[tone="warning"] { background:%(warning_soft)s; color:%(warning)s; }
    QLabel#chip[tone="danger"] { background:%(danger_soft)s; color:%(danger)s; }
    QLabel#chip[tone="accent"] { background:%(accent_soft)s; color:%(accent_text)s; }
    QLabel#shotPreview { background:%(sunken)s; color:%(text3)s; border-radius:12px; }
    QLabel#note { background:%(sunken)s; color:%(text2)s; border-radius:12px; padding:10px 14px; }

    /* ---------- 卡片 ---------- */
    QFrame#card, QGroupBox#card { background:%(surface)s; border:0; border-radius:18px; }
    QGroupBox#card { margin-top:0; padding:6px; }
    QGroupBox#card::title { subcontrol-origin:padding; subcontrol-position:top left; left:16px; top:12px; color:%(text)s; font-size:15px; font-weight:800; }
    QGroupBox { background:%(surface)s; border:0; border-radius:14px; margin-top:12px; padding:16px 12px 12px; }
    QGroupBox::title { subcontrol-origin:margin; left:14px; padding:0 4px; color:%(text2)s; font-weight:700; }
    QFrame#soft { background:%(sunken)s; border-radius:14px; }
    QGroupBox#microPanel { background:%(sunken)s; border:0; border-radius:14px; margin-top:0; padding:30px 10px 10px; }
    QGroupBox#microPanel::title { subcontrol-origin:padding; subcontrol-position:top left; left:12px; top:8px; color:%(text2)s; font-size:13px; font-weight:800; }
    QGroupBox#microPanel QComboBox, QFrame#soft QComboBox, QFrame#soft QLineEdit { background:%(surface)s; }
    QFrame#stepCard { background:%(surface)s; border-radius:18px; }
    QFrame#stepCard:hover { background:%(hover)s; }
    QLabel#stepNumber { color:white; background:%(accent)s; border-radius:13px; font-weight:800; font-size:13px; }
    QLabel#welcomeTitle { font-size:24px; font-weight:800; color:%(text)s; }
    QLabel#keycap { background:%(sunken)s; color:%(text)s; border-radius:7px; padding:2px 8px; font-weight:700; font-family:Consolas; }

    /* ---------- 按钮 ---------- */
    QPushButton { background:%(sunken)s; color:%(text)s; border:0; border-radius:10px; padding:8px 16px; }
    QPushButton:hover { background:%(pressed)s; }
    /* 按下反馈：颜色明显加深，文字下沉 1px */
    QPushButton:pressed { background:%(press)s; padding:9px 16px 7px 16px; }
    QPushButton:disabled { color:%(text3)s; background:%(sunken)s; }
    QPushButton#primary { background:qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 %(primary_top)s, stop:1 %(accent)s); color:white; font-weight:800; }
    QPushButton#primary:hover { background:qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 %(primary_hover_top)s, stop:1 %(accent_hover)s); }
    QPushButton#primary:pressed { background:%(accent_pressed)s; padding:9px 16px 7px 16px; }
    QPushButton#primary:disabled { color:%(text3)s; background:%(sunken)s; }
    QPushButton#danger { background:%(danger_btn)s; color:white; font-weight:700; }
    QPushButton#danger:hover { background:%(danger_hover)s; }
    QPushButton#danger:pressed { background:%(danger_press)s; padding:9px 16px 7px 16px; }
    QPushButton#danger:disabled { color:%(text3)s; background:%(sunken)s; }
    QPushButton#ghost, QPushButton#secondary[flat="true"] { background:transparent; color:%(text2)s; }
    QPushButton#ghost:hover { background:%(sunken)s; color:%(text)s; }
    QPushButton#ghost:pressed { background:%(press)s; color:%(text)s; padding:9px 16px 7px 16px; }
    QPushButton#soft { background:%(accent_soft)s; color:%(accent_text)s; font-weight:700; }
    QPushButton#soft:hover { background:%(soft_hover)s; }
    QPushButton#soft:pressed { background:%(soft_press)s; padding:9px 16px 7px 16px; }
    QPushButton#link { background:transparent; color:%(accent_text)s; padding:4px 6px; font-weight:700; }
    QPushButton#link:hover { background:%(accent_soft)s; }
    QPushButton#link:pressed { background:%(soft_press)s; padding:5px 6px 3px 6px; }
    QPushButton[segment="true"], QPushButton[calibrateTool="true"] { background:%(sunken)s; color:%(text2)s; border-radius:10px; padding:7px 15px; }
    QPushButton[segment="true"]:hover, QPushButton[calibrateTool="true"]:hover { color:%(text)s; background:%(pressed)s; }
    QPushButton[segment="true"]:pressed, QPushButton[calibrateTool="true"]:pressed { background:%(press)s; padding:8px 15px 6px 15px; }
    QPushButton[segment="true"]:checked, QPushButton[calibrateTool="true"]:checked { background:%(accent)s; color:white; font-weight:800; }
    QPushButton[segment="true"]:checked:pressed, QPushButton[calibrateTool="true"]:checked:pressed { background:%(accent_pressed)s; }
    QPushButton#modeTile { border:0; background:transparent; border-radius:14px; padding:0; }
    QPushButton[difficulty] { background:%(sunken)s; text-align:left; border:0; border-radius:10px; padding:7px 12px; }
    QPushButton[difficulty]:hover { background:%(pressed)s; }
    QPushButton[difficulty]:pressed { background:%(press)s; padding:8px 12px 6px 12px; }
    QPushButton[difficulty="easy"] { border-left:4px solid #3D7BE0; }
    QPushButton[difficulty="normal"] { border-left:4px solid #2F9E5B; }
    QPushButton[difficulty="hard"] { border-left:4px solid #D99A0B; }
    QPushButton[difficulty="expert"] { border-left:4px solid #D9434B; }
    QPushButton[difficulty="special"] { border-left:4px solid #C34FC9; }
    QPushButton[difficulty]:checked { background:%(accent_soft)s; color:%(accent_text)s; font-weight:800; }
    QPushButton#diffPill { background:%(surface)s; color:%(text2)s; border:0; border-radius:7px; padding:2px 0; font-size:11px; font-weight:700; }
    QPushButton#diffPill:hover { background:%(pressed)s; color:%(text)s; }
    QPushButton#diffPill:checked { background:%(accent)s; color:white; font-weight:800; }
    QPushButton#diffPill:disabled { color:%(text3)s; background:%(sunken)s; }
    QPushButton#diffPill:checked:disabled { background:%(accent_soft)s; color:%(accent_text)s; }

    /* ---------- 输入 ---------- */
    QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox, QComboBox {
        background:%(field)s; color:%(text)s; border:2px solid transparent; border-radius:10px; padding:5px 11px;
        selection-background-color:%(accent)s; selection-color:white; min-height:22px; }
    QPlainTextEdit, QTextEdit { padding:8px 10px; }
    QLineEdit:hover, QPlainTextEdit:hover, QAbstractSpinBox:hover, QComboBox:hover { border-color:%(border_strong)s; }
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QAbstractSpinBox:focus, QComboBox:focus, QComboBox:on {
        border-color:%(accent)s; background:%(surface)s; }
    QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled { color:%(text3)s; background:%(sunken)s; border-color:transparent; }
    QLineEdit[readOnly="true"] { background:%(sunken)s; }
    QComboBox { padding-right:30px; }
    QComboBox::drop-down { subcontrol-origin:padding; subcontrol-position:center right; width:28px; border:0; background:transparent; }
    QComboBox::down-arrow { image:%(down)s; width:12px; height:12px; }
    QComboBox::down-arrow:on { image:%(up)s; }
    QComboBox::down-arrow:disabled { image:%(down_dim)s; }
    QComboBox QAbstractItemView { background:%(surface)s; color:%(text)s; border:1px solid %(border)s; border-radius:12px; padding:6px; outline:0;
        selection-background-color:%(accent_soft)s; selection-color:%(accent_text)s; }
    QComboBox QAbstractItemView::item { min-height:30px; padding:2px 10px; border-radius:8px; }
    QComboBox QAbstractItemView::item:hover { background:%(hover)s; color:%(text)s; }
    QComboBox QAbstractItemView::item:selected { background:%(accent_soft)s; color:%(accent_text)s; }
    QAbstractSpinBox { padding-right:26px; }
    QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { subcontrol-origin:border; width:22px; border:0; background:transparent; border-radius:6px; }
    QAbstractSpinBox::up-button { subcontrol-position:top right; margin:3px 3px 0 0; }
    QAbstractSpinBox::down-button { subcontrol-position:bottom right; margin:0 3px 3px 0; }
    QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover { background:%(pressed)s; }
    QAbstractSpinBox::up-arrow { image:%(sup)s; width:10px; height:10px; }
    QAbstractSpinBox::down-arrow { image:%(sdown)s; width:10px; height:10px; }
    QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off { image:%(up_dim)s; }
    QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off { image:%(down_dim)s; }

    QCheckBox { spacing:9px; }
    QCheckBox::indicator { width:18px; height:18px; border-radius:6px; border:2px solid %(border_strong)s; background:%(surface)s; }
    QCheckBox::indicator:hover { border-color:%(accent)s; }
    QCheckBox::indicator:checked { background:%(accent)s; border-color:%(accent)s; image:%(check)s; }
    QCheckBox::indicator:disabled { background:%(sunken)s; border-color:%(border)s; }
    QCheckBox::indicator:checked:disabled { background:%(border_strong)s; border-color:%(border_strong)s; }
    QCheckBox[toggle="true"] { spacing:10px; }
    QCheckBox[toggle="true"]::indicator { width:38px; height:22px; border:0; border-radius:11px; background:transparent; image:%(switch_off)s; }
    QCheckBox[toggle="true"]::indicator:checked { image:%(switch_on)s; background:transparent; }
    QCheckBox[toggle="true"]::indicator:disabled { image:%(switch_dis)s; }
    QCheckBox[toggle="true"]::indicator:checked:disabled { image:%(switch_on_dis)s; background:transparent; }
    QRadioButton::indicator { width:16px; height:16px; border-radius:9px; border:2px solid %(border_strong)s; background:%(surface)s; }
    QRadioButton::indicator:checked { border:5px solid %(accent)s; }

    QSlider::groove:horizontal { height:6px; background:%(sunken)s; border-radius:3px; }
    QSlider::sub-page:horizontal { background:%(accent)s; border-radius:3px; }
    QSlider::handle:horizontal { background:white; border:2px solid %(accent)s; width:14px; height:14px; margin:-6px 0; border-radius:9px; }
    QProgressBar { background:%(sunken)s; border:0; border-radius:4px; max-height:8px; text-align:center; color:transparent; }
    QProgressBar::chunk { background:%(accent)s; border-radius:4px; }

    /* ---------- 滚动条：细、无箭头、轨道透明 ---------- */
    QScrollArea { border:0; background:transparent; }
    QScrollArea > QWidget > QWidget { background:transparent; }
    QScrollBar:vertical { background:transparent; width:8px; margin:4px 1px 4px 0; }
    QScrollBar:horizontal { background:transparent; height:8px; margin:0 4px 1px 4px; }
    QScrollBar::handle:vertical { background:%(scroll)s; min-height:32px; border-radius:3px; margin:0 1px; }
    QScrollBar::handle:horizontal { background:%(scroll)s; min-width:32px; border-radius:3px; margin:1px 0; }
    QScrollBar::handle:hover { background:%(text3)s; }
    QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; border:0; background:transparent; }
    QScrollBar::add-page, QScrollBar::sub-page { background:transparent; }
    QAbstractScrollArea::corner { background:transparent; border:0; }

    /* ---------- 列表 ---------- */
    QTableView, QTableWidget, QListView, QListWidget { background:%(surface)s; alternate-background-color:%(surface)s; border:0;
        gridline-color:transparent; selection-background-color:%(accent_soft)s; selection-color:%(text)s; outline:0; }
    QTableView::item, QTableWidget::item { padding:2px 8px; border:0; border-bottom:1px solid %(row_line)s; }
    QTableView::item:hover, QTableWidget::item:hover { background:%(hover)s; }
    QTableView::item:selected, QTableWidget::item:selected { background:%(accent_soft)s; color:%(text)s; }
    QListView::item, QListWidget::item { padding:6px 10px; border-radius:8px; }
    QListView::item:selected, QListWidget::item:selected { background:%(accent_soft)s; color:%(accent_text)s; }
    QHeaderView { background:transparent; border:0; }
    QHeaderView::section { background:transparent; color:%(text3)s; font-size:12px; font-weight:700; padding:6px 8px; border:0; border-bottom:2px solid %(border)s; }
    QTableCornerButton::section { background:transparent; border:0; }

    QTabWidget::pane { border:0; background:transparent; }
    QTabBar::tab { background:%(sunken)s; color:%(text2)s; border-radius:10px; padding:7px 16px; margin-right:6px; }
    QTabBar::tab:selected { background:%(accent)s; color:white; font-weight:800; }
    QTabBar::tab:hover:!selected { background:%(pressed)s; }
    QMenu { background:%(surface)s; border:1px solid %(border)s; border-radius:12px; padding:6px; }
    QMenu::item { padding:6px 16px; border-radius:8px; }
    QMenu::item:selected { background:%(accent_soft)s; color:%(accent_text)s; }
    QSplitter::handle { background:transparent; }
    QSplitter::handle:horizontal { width:14px; }
    QFrame#chartHero QLabel { background:transparent; color:white; }
    QDialogButtonBox QPushButton { min-width:72px; }
    ''' % v


class _ItemDelegate(QStyledItemDelegate):
    """让样式表里的 ::item 内边距、圆角和悬停生效。"""


def polish(widget):
    """给单个控件补上样式表做不到的部分（目前只有下拉框）。可重复调用。"""
    if isinstance(widget, QComboBox) and not widget.property('_polished'):
        widget.setProperty('_polished', True)
        widget.setItemDelegate(_ItemDelegate(widget))
        popup = widget.view().window()
        popup.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        widget.view().viewport().setAutoFillBackground(False)


def set_tone(label, tone):
    """给 QLabel 设置 tone 动态属性并刷新样式。tone: success / warning / danger / accent / ''。"""
    if label.property('tone') != tone:
        label.setProperty('tone', tone)
        label.style().unpolish(label)
        label.style().polish(label)


def toggle(checkbox):
    """把 QCheckBox 显示成开关。"""
    checkbox.setProperty('toggle', True)
    return checkbox


def rounded_pixmap(pixmap, radius):
    """圆角裁切（保持设备像素比）。"""
    from PySide6.QtGui import QPixmap
    if pixmap.isNull():
        return pixmap
    out = QPixmap(pixmap.size())
    out.setDevicePixelRatio(pixmap.devicePixelRatio())
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    dpr = pixmap.devicePixelRatio()
    path.addRoundedRect(QRectF(0, 0, pixmap.width() / dpr, pixmap.height() / dpr), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pixmap)
    p.end()
    return out


class EmptyState:
    """列表为空时，在视口中央显示角色贴纸 + 一句话。

    用法：EmptyState(table, pixmap, '还没有记录').update(is_empty)
    """

    def __init__(self, view, pixmap, text):
        from PySide6.QtCore import QObject, QEvent
        from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
        self.view = view
        self.box = QWidget(view.viewport())
        self.box.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QVBoxLayout(self.box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        art = QLabel()
        art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if pixmap is not None and not pixmap.isNull():
            art.setPixmap(pixmap)
        layout.addWidget(art)
        self.text = QLabel(text)
        self.text.setObjectName('hint')
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.text)
        owner = self

        class _Watcher(QObject):
            def eventFilter(self, watched, event):
                if event.type() == QEvent.Type.Resize:
                    owner.place()
                return False

        self._watcher = _Watcher(view)
        view.viewport().installEventFilter(self._watcher)
        self.box.hide()

    def place(self):
        size = self.box.sizeHint()
        rect = self.view.viewport().rect()
        self.box.setGeometry((rect.width() - size.width()) // 2, max(0, (rect.height() - size.height()) // 2),
                             size.width(), size.height())

    def update(self, empty, text=None):
        if text is not None:
            self.text.setText(text)
        self.box.setVisible(bool(empty))
        if empty:
            self.place()
            self.box.raise_()
