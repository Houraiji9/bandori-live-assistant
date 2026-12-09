"""操作完成后的轻提示（toast）与自动反馈规则。

Toasts(window).show(text, sticker=None, tone='success', ms=2600, action=None)
在主窗口内容区顶部居中弹出一条圆角提示，几秒后自动消失；点击提示会执行 action（如跳到运行记录）并关闭。
Feedback(window).check() 比较仓库前后状态，在演出结束、保存成功、出错等时机自动弹出提示。
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QEvent, QObject
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPixmap
from shiboken6 import isValid
from PySide6.QtWidgets import QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QVBoxLayout

TONE_DOT = {'success': '#2FB37A', 'warning': '#F2A33A', 'danger': '#E5484D', 'accent': '#E9407F', 'info': '#5B8DEF'}


def _width(text, px, bold):
    font = QFont(QApplication.font())
    font.setPixelSize(px)
    font.setBold(bold)
    return QFontMetrics(font).horizontalAdvance(text) + 6


class Toast(QFrame):
    def __init__(self, host, text, sub, pixmap, tone, action):
        super().__init__(host.window)
        self.host = host
        self.action = action
        self.setObjectName('toast')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 18, 8)
        row.setSpacing(10)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet('background:%s;border-radius:4px;' % TONE_DOT.get(tone, TONE_DOT['info']))
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            art = QLabel()
            art.setPixmap(pixmap)
            art.setStyleSheet('background:transparent;')
            row.addWidget(art)
        else:
            row.addSpacing(6)
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        title = QLabel(text)
        title.setObjectName('toastTitle')
        title.setWordWrap(True)
        title.setMaximumWidth(460)
        title.setMinimumWidth(min(460, _width(text, 14, True)))  # 短句不折行
        words.addWidget(title)
        if sub:
            detail = QLabel(sub)
            detail.setObjectName('toastSub')
            detail.setWordWrap(True)
            detail.setMaximumWidth(460)
            detail.setMinimumWidth(min(460, _width(sub, 12, False)))
            words.addWidget(detail)
        row.addLayout(words)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(20, 10, 40, 90))
        self.setGraphicsEffect(shadow)
        self.adjustSize()

    def mousePressEvent(self, event):
        if callable(self.action):
            self.action()
        self.host.dismiss(self)


class Toasts(QObject):
    """主窗口里的提示栈：最新的在最上面，最多同时显示 3 条。"""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.items = []
        self._recent = {}
        window.installEventFilter(self)

    def show(self, text, sticker=None, tone='success', ms=2600, action=None, sub=''):
        now = time.monotonic()
        key = (text, sub)
        if now - self._recent.get(key, 0) < 1.5:
            return None
        self._recent = {k: v for k, v in self._recent.items() if now - v < 10}
        self._recent[key] = now
        pixmap = None
        assets = getattr(getattr(self.window, 'ctx', None), 'assets', None)
        prefs = getattr(self.window, 'prefs', None)
        if sticker and assets is not None and hasattr(assets, 'stamp') and (prefs is None or prefs.get('stickers', True) is not False):
            pixmap = assets.stamp(sticker, 46)
        toast = Toast(self, text, sub, pixmap, tone, action)
        self.items.insert(0, toast)
        while len(self.items) > 3:
            self.dismiss(self.items[-1])
        toast.show()
        toast.raise_()
        self.layout()
        # 以提示本身为上下文：提示或窗口先被销毁时，计时器自动作废。
        QTimer.singleShot(ms, toast, lambda t=toast: self.dismiss(t))
        return toast

    def dismiss(self, toast):
        if not any(item is toast for item in self.items):
            return
        self.items = [item for item in self.items if item is not toast]
        if isValid(toast):
            toast.hide()
            toast.deleteLater()
        self.layout()

    def layout(self):
        self.items = [item for item in self.items if isValid(item)]
        if not isValid(self.window):
            return
        # 位置：内容区底部居中，紧贴底部运行条上方；最新的一条离运行条最近，旧的往上叠。
        side = self.window.findChild(QFrame, 'sidebar')
        footer = self.window.findChild(QFrame, 'footer')
        left = side.width() if side is not None and side.isVisible() else 0
        bottom = footer.mapTo(self.window, footer.rect().topLeft()).y() if footer is not None and footer.isVisible() else self.window.height()
        y = bottom - 14
        for toast in self.items:
            toast.adjustSize()
            y -= toast.height()
            x = left + (self.window.width() - left - toast.width()) // 2
            toast.move(max(left + 12, x), y)
            toast.raise_()
            y -= 8

    def eventFilter(self, watched, event):
        if watched is self.window and event.type() == QEvent.Type.Resize and self.items:
            self.layout()
        return False


# 演出结束时：贴纸、标题、语气
FINISH = {
    'GOAL': ('perfect', '达标啦！', 'success'),
    'DONE': ('excellent', '演出完成', 'success'),
    'NEEDS_FIX': ('nexttime', '这一轮没过，需要修正', 'warning'),
    'STOPPED': ('seeyou', '已停止', 'info'),
    'ERROR': ('emergency', '异常停止', 'danger'),
    'INSUFFICIENT': ('thanks', 'CP 不够了，已停止', 'info'),
}


def _log_key(entry):
    return (getattr(entry, 'time', None), getattr(entry, 'level', None), getattr(entry, 'text', None))


class Feedback:
    """看仓库前后变化，决定要不要弹提示。第一次调用只记基线。"""

    def __init__(self, window):
        self.window = window
        self.last = None

    def snapshot(self):
        s = self.window.store
        chart = s.chart
        recognized = s.chart_recognized if isinstance(s.chart_recognized, dict) else {}
        return dict(
            phase=s.run.phase, mode=s.run.mode,
            connected=bool(s.device.connected),
            chart=(chart.song.id, chart.diff) if chart else None,
            chart_text=('#%s %s · %s' % (chart.song.id, chart.song.title, chart.diff_label)) if chart else '',
            micro=s.micro.active,
            micro_name=next((p.name for p in s.micro.plans if p.id == s.micro.active), ''),
            plans=len(s.micro.plans),
            log=s.logs[-1] if s.logs else None,
            recognized=recognized.get('revision'),
            recognized_text=('#%s %s' % (recognized.get('song_id'), str(recognized.get('difficulty') or '').upper())) if recognized else '',
            reason=s.run.reason or getattr(s.run,'live_detail','') or s.run.detail,
        )

    def new_logs(self, old_entry):
        logs = self.window.store.logs
        if not logs:
            return []
        if old_entry is None:
            return list(logs)
        for index in range(len(logs) - 1, max(-1, len(logs) - 400), -1):
            if logs[index] is old_entry or _log_key(logs[index]) == _log_key(old_entry):
                return list(logs[index + 1:])
        return list(logs[-1:])

    def check(self):
        now = self.snapshot()
        old, self.last = self.last, now
        if old is None:
            return
        toast = self.window.toasts.show
        was_active, active = old['phase'].active, now['phase'].active
        # 演出开始 / 结束
        if not was_active and active:
            toast('开始了！按 Esc 随时停止', 'start', 'accent', 2400)
        if was_active and not active and now['phase'].name in FINISH:
            sticker, title, tone = FINISH[now['phase'].name]
            go_logs = (lambda: self.window.go('logs')) if tone == 'danger' else (lambda: self.window.go('results'))
            toast(title, sticker, tone, 6000, go_logs, sub=(now['reason'] or '')[:80])
            QApplication.alert(self.window, 0)
        # 设备断开
        if old['connected'] and not now['connected']:
            toast('设备已断开', 'what', 'warning', 3500, lambda: self.window.go('device'))
        # 谱面、识别、微操
        if now['chart'] != old['chart'] and now['chart'] and not active:
            toast('演出谱面：' + now['chart_text'], 'right', 'success')
        elif now['recognized'] != old['recognized'] and now['recognized'] and not active:
            toast('识别到 ' + now['recognized_text'], 'right', 'success')
        if now['micro'] != old['micro']:
            if now['micro']:
                toast('微操已启用', 'ready', 'success', sub=now['micro_name'])
            else:
                toast('微操已停用', 'seeyou', 'info')
        if now['plans'] > old['plans']:
            toast('微操方案已保存', 'banzai', 'success')
        elif now['plans'] < old['plans']:
            toast('方案已删除', 'seeyou', 'info')
        # 后端日志：成功、警告、错误
        for entry in self.new_logs(old['log'])[-2:]:
            level, text = getattr(entry, 'level', ''), str(getattr(entry, 'text', ''))
            if level == 'ok':
                sticker = 'hello' if '连接' in text else 'banzai' if '录制' in text else 'right' if '保存' in text else 'excellent'
                toast(text, sticker, 'success', 3000)
            elif level == 'error':
                toast(text, 'emergency', 'danger', 5000, lambda: self.window.go('logs'))
            elif level == 'warn' and not active:
                toast(text, 'what', 'warning', 3500)
