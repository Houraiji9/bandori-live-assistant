"""列出每页里出现滚动条的滚动区域（用示例后端，1280x800，可加 --dark / --size=WxH）。"""
import sys
from pathlib import Path

HERE = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(HERE))
from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QAbstractScrollArea, QScrollArea, QLabel

PAGES = ['device', 'charts', 'perform', 'results', 'calibrate', 'settings', 'micro', 'logs', 'system', 'guide']


def chain(w):
    names = []
    while w is not None and len(names) < 6:
        names.append(type(w).__name__ + ('#' + w.objectName() if w.objectName() else ''))
        w = w.parentWidget()
    return ' < '.join(names)


def main():
    size = next((a.split('=')[1] for a in sys.argv if a.startswith('--size=')), '1280x800')
    width, height = map(int, size.split('x'))
    scenario = next((a.split('=')[1] for a in sys.argv if a.startswith('--scenario=')), '待机 · 已连接')
    app = QApplication(sys.argv)
    font = Path('C:/Windows/Fonts/msyh.ttc')
    if font.exists():
        QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont('Microsoft YaHei UI', 10))
    from qt_shell import MainWindow
    from ui.sample_backend import SampleBackend
    window = MainWindow(SampleBackend(), page='device')
    window.resize(width, height)
    window.show()
    if '--dark' in sys.argv:
        window.set_theme('dark')
    if hasattr(window, 'scenario'):
        window.scenario.setCurrentText(scenario)
    mode = next((a.split('=')[1] for a in sys.argv if a.startswith('--mode=')), '')
    if mode:
        window.store.options['mode'] = mode

    def step(i=0):
        if i >= len(PAGES):
            window.closer.done = True
            window.close()
            app.quit()
            return
        window.go(PAGES[i])
        QTimer.singleShot(400, lambda: check(i))

    def check(i):
        app.processEvents()
        page = window.pages[PAGES[i]]
        found = []
        for area in page.findChildren(QAbstractScrollArea):
            if not area.isVisible():
                continue
            v, h = area.verticalScrollBar(), area.horizontalScrollBar()
            if (v.maximum() > 0 and v.isVisible()) or (h.maximum() > 0 and h.isVisible()):
                inner = area.widget() if isinstance(area, QScrollArea) else None
                hint = inner.minimumSizeHint() if inner is not None else None
                found.append('   %s v=%d h=%d viewport=%dx%d inner_min=%s' % (
                    chain(area), v.maximum(), h.maximum(), area.viewport().width(), area.viewport().height(),
                    '%dx%d' % (hint.width(), hint.height()) if hint else '-'))
        clipped = []
        for label in page.findChildren(QLabel):
            if label.isVisible() and not label.wordWrap() and label.text() and not label.pixmap().isNull() is False:
                need = label.fontMetrics().horizontalAdvance(label.text().split('<')[0])
                if need > label.width() + 2 and '<' not in label.text():
                    clipped.append('%s(%d>%d)' % (label.text()[:18], need, label.width()))
        print('[%s] %s' % (PAGES[i], 'OK' if not found else 'SCROLL'))
        for line in found:
            print(line)
        if clipped:
            print('   clipped:', '; '.join(clipped[:8]))
        header = getattr(window, 'page_sub', None)
        if header is not None and header.isVisible():
            need = header.fontMetrics().horizontalAdvance(header.text())
            if need > header.width():
                print('   header hint clipped: %r (%d>%d)' % (header.text(), need, header.width()))
        step(i + 1)

    QTimer.singleShot(600, step)
    app.exec()


if __name__ == '__main__':
    main()
