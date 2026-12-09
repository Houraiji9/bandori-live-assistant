"""界面截图：用示例后端打开 Qt 主窗口，逐页 grab() 成 PNG（不连接设备）。

用法（在 自用版 目录）：
    .venv\\Scripts\\python.exe tools\\qt_capture.py [输出目录] [页面过滤] [--dark]
默认输出到 tmp\\界面截图。截图按真实 DPI 渲染，和使用者看到的一致。
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

SHOTS = [
    ('01-设备', '待机 · 已连接', 'device'),
    ('02-谱面', '待机 · 已连接', 'charts'),
    ('03-演出控制', '待机 · 已连接', 'perform'),
    ('04-演出控制-运行中', '挖矿 · 运行中', 'perform'),
    ('05-每局结果', 'AP 验收 · 需要修复', 'results'),
    ('06-画面与校准', '待机 · 已连接', 'calibrate'),
    ('07-演出设置', '待机 · 已连接', 'settings'),
    ('08-微操方案', '待机 · 已连接', 'micro'),
    ('09-运行记录', '异常停止', 'logs'),
    ('10-设备-未连接', '未连接设备', 'device'),
    ('11-系统设置', '待机 · 已连接', 'system'),
    ('12-新手引导', '待机 · 已连接', 'guide'),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    mode = next((a.split('=')[1] for a in sys.argv if a.startswith('--mode=')), '')
    out = Path(args[0]) if args else HERE / 'tmp' / '界面截图'
    only = args[1] if len(args) > 1 else ''
    dark = '--dark' in sys.argv
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    font = Path('C:/Windows/Fonts/msyh.ttc')
    if font.exists():
        QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont('Microsoft YaHei UI', 10))
    from qt_shell import MainWindow
    from ui.sample_backend import SampleBackend
    backend = SampleBackend()
    window = MainWindow(backend, page='device')
    size = next((a.split('=')[1] for a in sys.argv if a.startswith('--size=')), '1280x800')
    window.resize(*map(int, size.split('x')))
    window.show()
    if dark:
        window.set_theme('dark')
    shots = [s for s in SHOTS if only in s[0] and s[2] in window.page_types]

    def step(i=0):
        if i >= len(shots):
            window.closer.done = True
            window.close()
            app.quit()
            return
        name, scenario, page = shots[i]
        if hasattr(window, 'scenario'):
            window.scenario.setCurrentText(scenario)
        else:
            window._load_scenario(scenario)
        if mode and page == 'perform':
            window.store.options['mode'] = mode
        window.go(page)
        QTimer.singleShot(700, lambda: grab(i, name))

    def grab(i, name):
        app.processEvents()
        path = out / ('%s%s.png' % (name, '-深色' if dark else ''))
        window.grab().save(str(path))
        print('saved', path.name, window.width(), window.height(), flush=True)
        step(i + 1)

    QTimer.singleShot(800, step)
    app.exec()


if __name__ == '__main__':
    main()
