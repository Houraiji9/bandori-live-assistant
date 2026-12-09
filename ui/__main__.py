"""python -m ui [--theme light|dark] [--page 页面key] [--scenario 预览场景]"""
from __future__ import annotations

import argparse
import tkinter as tk
from typing import List, Optional

from .theme import enable_dpi_awareness


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog='python -m ui', description='邦多利自用演出助手 · 界面预览（示例数据）')
    parser.add_argument('--theme', choices=['light', 'dark'], help='界面主题，默认读取设置')
    parser.add_argument('--page', default='device',
                        help='启动后显示的页面：device charts perform ap cp results calibrate settings logs')
    parser.add_argument('--scenario', help='预览场景名称，例如「AP 验收 · 需要修复」')
    args = parser.parse_args(argv)
    enable_dpi_awareness()
    root = tk.Tk()
    from .app import App
    from .sample_backend import SampleBackend
    app = App(root, SampleBackend(), theme=args.theme, page=args.page)
    if args.scenario:
        app.load_scenario(args.scenario)
        if hasattr(app, 'scenario'):
            app.scenario.set(args.scenario)
        if args.page != 'device':
            app.show(args.page)
    root.mainloop()


if __name__ == '__main__':
    main()
