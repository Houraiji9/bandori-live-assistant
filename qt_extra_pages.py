"""系统设置、新手引导页与首次启动欢迎窗。

界面偏好（主题、看板角色、贴纸、启动页、是否看过引导）只影响界面，单独保存在
本地数据\\界面偏好.json，不经过演出设置的保存校验；预览后端只保存在内存里。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from ui.model import MODES

APP_ROOT = Path(__file__).resolve().parent
START_PAGES = (('perform', '演出控制'), ('device', '设备'), ('charts', '谱面'), ('results', '每局结果'))


class UiPrefs:
    """界面偏好：键 theme / stickers / start_page / guide_seen。"""

    def __init__(self, backend):
        root = getattr(backend, 'output_root', None)
        self.path = Path(root) / '界面偏好.json' if root and getattr(backend, 'is_preview', False) is not True else None
        self.data = {}
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text('utf-8'))
                if isinstance(loaded, dict):
                    self.data = loaded
            except (OSError, ValueError):
                self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, **values):
        self.data.update(values)
        if self.path is None:
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix('.tmp')
            temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(temporary, self.path)
            return True
        except OSError:
            return False


def _label(text='', name=None, wrap=False):
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def _card(title=''):
    frame = QFrame()
    frame.setObjectName('card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)
    # 卡片被网格拉高时，内容贴顶，标题与同排卡片对齐。
    layout.setAlignment(Qt.AlignTop)
    if title:
        layout.addWidget(_label(title, 'cardTitle'))
    return frame, layout


def _sticker(ctx, name, height):
    widget = QLabel()
    widget.setStyleSheet('background:transparent;')
    assets = getattr(ctx, 'assets', None)
    art = assets.stamp(name, height) if assets is not None and hasattr(assets, 'stamp') else None
    if art is not None and not art.isNull():
        widget.setPixmap(art)
    return widget


def _button(text, callback, name=None):
    button = QPushButton(text)
    if name:
        button.setObjectName(name)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(lambda checked=False: callback())
    return button


class SystemPage(QWidget):
    key = 'system'
    title = '系统设置'
    header_hint = '外观、启动、文件夹与帮助'

    def __init__(self, ctx):
        super().__init__()
        self.ctx, self.b, self.s = ctx, ctx.backend, ctx.store
        self.prefs = getattr(ctx, 'prefs', None) or UiPrefs(self.b)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 8, 28, 16)
        outer.setSpacing(12)
        # 网格：同一行的两张卡等高，上下边对齐。
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(14)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        outer.addLayout(grid, 1)

        # ---- 外观
        look, lay = _card('外观')
        grid.addWidget(look, 0, 0)
        row = QHBoxLayout()
        row.addWidget(_label('主题', 'muted'))
        row.addSpacing(8)
        self.theme_buttons = {}
        group = QButtonGroup(self)
        for value, name in (('light', '浅色'), ('dark', '深色')):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setProperty('segment', True)
            b.clicked.connect(lambda checked=False, v=value: self.set_theme(v))
            group.addButton(b)
            row.addWidget(b)
            self.theme_buttons[value] = b
        row.addStretch()
        lay.addLayout(row)

        self.stickers = QCheckBox('在演出控制里显示角色贴纸')
        self.stickers.setProperty('toggle', True)
        self.stickers.toggled.connect(lambda on: self.save(stickers=on))
        lay.addWidget(self.stickers)

        # ---- 启动与连接
        start, lay = _card('启动')
        grid.addWidget(start, 1, 0)
        row = QHBoxLayout()
        row.addWidget(_label('打开后先进入', 'muted'))
        self.start_page = QComboBox()
        for key, name in START_PAGES:
            self.start_page.addItem(name, key)
        self.start_page.currentIndexChanged.connect(lambda *_: self.save(start_page=self.start_page.currentData()))
        row.addWidget(self.start_page, 1)
        lay.addLayout(row)
        self.auto_connect = QCheckBox('启动时自动连接上次的模拟器')
        self.auto_connect.setProperty('toggle', True)
        self.auto_connect.toggled.connect(self.set_auto_connect)
        lay.addWidget(self.auto_connect)
        self.auto_connect.setVisible(callable(getattr(self.b, 'set_auto_connect_emulator', None)))

        folders, lay = _card('文件夹')
        grid.addWidget(folders, 0, 1)
        row = QHBoxLayout()
        root = getattr(self.b, 'output_root', None)
        self.folder_buttons = []
        for name, path in (('本地数据', root), ('运行日志', self.b.log_dir() if callable(getattr(self.b, 'log_dir', None)) else None),
                           ('按钮模板', Path(root) / '模板' if root else None)):
            b = _button(name, lambda p=path: self.open_folder(p))
            b.setEnabled(bool(path))
            row.addWidget(b)
            self.folder_buttons.append(b)
        lay.addLayout(row)

        help_card, lay = _card('帮助')
        grid.addWidget(help_card, 1, 1)
        row = QHBoxLayout()
        row.addWidget(_button('新手引导', lambda: self.ctx.go('guide'), 'soft'))
        row.addWidget(_button('欢迎页', self.welcome))
        # 便携版里 exe 旁边没有 .md，按「源码目录 → 数据目录上一级 → exe 旁的 txt」依次找。
        candidates = [APP_ROOT / '使用说明.md']
        if root:
            candidates.append(Path(root).parent / '使用说明.md')
        candidates += [Path(sys.executable).parent / '使用说明.md', Path(sys.executable).parent / '使用说明.txt']
        manual = next((p for p in candidates if p.exists()), candidates[0])
        b = _button('使用说明', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(manual))))
        b.setEnabled(manual.exists())
        row.addWidget(b)
        lay.addLayout(row)

        about, lay = _card('关于')
        grid.addWidget(about, 2, 0, 1, 2)
        lay.addWidget(_label('自用演出助手 · 仅本机使用', 'muted'))
        lay.addWidget(_label('贴纸与乐队标志来自 Bestdori（国服）', 'hint', True))
        lay.addWidget(_button('程序更新', self.program_update))
        if root:
            path = _label('数据目录：' + str(root), 'hint', True)
            path.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(path)
        grid.setRowStretch(3, 1)
        self.message = _label('', 'pageMessage', True)
        outer.addWidget(self.message)
        self.refresh()

    # 偏好 ------------------------------------------------------------------
    def save(self, **values):
        if not self.prefs.set(**values):
            self.message.setText('界面偏好未能写入磁盘，本次运行仍然有效。')
        if 'stickers' in values:
            self.ctx.refresh()

    def set_theme(self, theme):
        self.save(theme=theme)
        window = getattr(self.ctx, 'window', None)
        if window is not None:
            window.set_theme(theme)


    def set_auto_connect(self, on):
        try:
            self.b.set_auto_connect_emulator(on)
        except (ValueError, RuntimeError, OSError, TypeError) as exc:
            self.message.setText(str(exc))

    def open_folder(self, path):
        if path:
            Path(path).mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def welcome(self):
        WelcomeDialog(getattr(self.ctx, 'window', None) or self, self.ctx).open()

    def program_update(self):
        from qt_update_dialog import ProductUpdateDialog
        self.update_dialog = ProductUpdateDialog(self, preview=getattr(self.b, 'is_preview', False) is True)
        self.update_dialog.open()

    def refresh(self):
        theme = getattr(self.ctx, 'theme', 'light')
        for value, b in self.theme_buttons.items():
            b.setChecked(value == theme)

        for widget, value in ((self.stickers, self.prefs.get('stickers', True) is not False),
                              (self.auto_connect, self.s.settings.get('auto_connect_emulator', True) is True)):
            blocked = widget.blockSignals(True)
            widget.setChecked(value)
            widget.blockSignals(blocked)
        blocked = self.start_page.blockSignals(True)
        self.start_page.setCurrentIndex(max(0, self.start_page.findData(self.prefs.get('start_page', 'perform'))))
        self.start_page.blockSignals(blocked)


STEPS = (
    ('连接设备', '打开 MuMu 或接好手机，扫描后连接，并选好国服或日服。', 'support', 'device', '去连接'),
    ('选择谱面', '搜歌名、乐队或 ID，挑好难度后点「设为演出谱面」。', 'what', 'charts', '去选歌'),
    ('选模式开始', '在演出控制选模式和选项，看过核对后点「开始演出」。', 'go', 'perform', '去演出'),
    ('演出中', 'Esc 立即停止；← → 微调偏移，↓ 归零。成绩在「每局结果」。', 'fever', 'results', '看结果'),
)


class GuidePage(QWidget):
    key = 'guide'
    title = '新手引导'
    header_hint = '四步开始一场演出'

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 8, 28, 16)
        outer.setSpacing(14)
        # ---- 欢迎条
        hero = QFrame()
        hero.setObjectName('card')
        row = QHBoxLayout(hero)
        row.setContentsMargins(22, 12, 18, 12)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(_label('新手引导', 'eyebrow'))
        words.addWidget(_label('跟着四步，打出第一场演出', 'welcomeTitle'))
        words.addWidget(_label('之后随时可以从侧栏「新手引导」回到这里。', 'hint'))
        row.addLayout(words, 1)
        row.addWidget(_sticker(ctx, 'hello', 96))
        outer.addWidget(hero)
        # ---- 四步
        steps = QHBoxLayout()
        steps.setSpacing(12)
        for i, (title, text, sticker, page, action) in enumerate(STEPS, 1):
            card = QFrame()
            card.setObjectName('stepCard')
            lay = QVBoxLayout(card)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(6)
            top = QHBoxLayout()
            number = _label(str(i), 'stepNumber')
            number.setFixedSize(26, 26)
            number.setAlignment(Qt.AlignCenter)
            top.addWidget(number)
            top.addWidget(_label(title, 'cardTitle'), 1)
            lay.addLayout(top)
            art = _sticker(ctx, sticker, 74)
            art.setAlignment(Qt.AlignCenter)
            lay.addWidget(art)
            lay.addWidget(_label(text, 'hint', True), 1)
            lay.addWidget(_button(action, lambda p=page: self.ctx.go(p), 'soft'))
            steps.addWidget(card, 1)
        outer.addLayout(steps)
        # ---- 模式速查 + 按键
        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        modes, lay = _card('九种模式')
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        for i, m in enumerate(MODES):
            cell = QVBoxLayout()
            cell.setSpacing(1)
            cell.addWidget(_label(m.label + ('  ·  ' + m.tag if m.tag else ''), 'deviceName'))
            cell.addWidget(_label(m.desc, 'hint', True))
            grid.addLayout(cell, i // 3, i % 3)
        for c in range(3):
            grid.setColumnStretch(c, 1)
        lay.addLayout(grid)
        bottom.addWidget(modes, 7)
        keys, lay = _card('常用按键')
        for cap, text in (('Esc', '立即停止并松开所有触点'), ('← →', '演出中偏移 ±10 ms'), ('↓', '偏移归零'), ('Ctrl+1…8', '切换页面')):
            line = QHBoxLayout()
            line.addWidget(_label(cap, 'keycap'))
            line.addWidget(_label(text, 'muted'), 1)
            lay.addLayout(line)
        lay.addSpacing(4)
        lay.addWidget(_label('进阶', 'muted'))
        more = QHBoxLayout()
        for name, page in (('画面校准', 'calibrate'), ('微操方案', 'micro'), ('演出设置', 'settings')):
            more.addWidget(_button(name, lambda p=page: self.ctx.go(p), 'ghost'))
        lay.addLayout(more)
        lay.addStretch()
        bottom.addWidget(keys, 4)
        outer.addLayout(bottom, 1)

    def refresh(self):
        pass


class WelcomeDialog(QDialog):
    """首次启动的欢迎窗：看过之后写入界面偏好 guide_seen。"""

    def __init__(self, parent, ctx=None):
        super().__init__(parent)
        self.ctx = ctx or getattr(parent, 'ctx', None)
        self.setWindowTitle('欢迎')
        self.setModal(True)
        self.resize(720, 440)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 20, 24, 20)
        row.setSpacing(22)
        row.addWidget(_sticker(self.ctx, 'welcome', 170), 0, Qt.AlignVCenter)
        body = QVBoxLayout()
        body.setSpacing(10)
        row.addLayout(body, 1)
        body.addWidget(_label('欢迎使用自用演出助手', 'welcomeTitle'))
        for i, (title, text, _s, _p, _a) in enumerate(STEPS[:3], 1):
            line = QHBoxLayout()
            number = _label(str(i), 'stepNumber')
            number.setFixedSize(26, 26)
            number.setAlignment(Qt.AlignCenter)
            line.addWidget(number, 0, Qt.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(_label(title, 'deviceName'))
            words.addWidget(_label(text, 'hint', True))
            line.addLayout(words, 1)
            body.addLayout(line)
        body.addWidget(_label('演出中随时按 Esc 停止。', 'muted'))
        body.addStretch()
        self.dont_show = QCheckBox('下次不再显示')
        self.dont_show.setChecked(True)
        body.addWidget(self.dont_show)
        buttons = QHBoxLayout()
        buttons.addStretch()
        guide = _button('看看新手引导', self.open_guide, 'soft')
        go = _button('开始使用', self.accept, 'primary')
        go.setMinimumWidth(120)
        buttons.addWidget(guide)
        buttons.addWidget(go)
        body.addLayout(buttons)
        self.finished.connect(self.remember)

    def open_guide(self):
        if self.ctx is not None:
            self.ctx.go('guide')
        self.accept()

    def remember(self, *_):
        prefs = getattr(self.ctx, 'prefs', None)
        if prefs is not None and self.dont_show.isChecked():
            prefs.set(guide_seen=True)


EXTRA_PAGES = {'system': SystemPage, 'guide': GuidePage}
