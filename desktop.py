"""Open the self-use controller with the released desktop interface."""
import argparse
import tkinter as tk
from tkinter import ttk
import queue
import threading
import time
import json
import os
from pathlib import Path

from ui.app import App
from ui.pages import PAGE_GROUPS
from ui.theme import enable_dpi_awareness
from ui_backend import DesktopBackend


class DesktopStartup:
    """Show a responsive shell before scanning the local chart collection."""
    def __init__(self, root, page='perform', backend_factory=DesktopBackend, app_factory=App):
        from ui.assets import install_window_icon
        self.root,self.page,self.app_factory=root,page,app_factory
        self.closed=threading.Event();self.results=queue.Queue();self.started=time.perf_counter()
        self.first_tick_ms=None;self.backend_ready_ms=None
        self.app=None
        root.title('邦多利 · 自用演出助手')
        install_window_icon(root)
        root.geometry('980x620')
        self.panel=tk.Frame(root,bg='#F5F3F8');self.panel.pack(fill='both',expand=True)
        tk.Label(self.panel,text='自用演出助手',font=('Microsoft YaHei UI',20,'bold'),bg='#F5F3F8',fg='#211A30').pack(pady=(180,18))
        self.message=tk.Label(self.panel,text='正在读取本地曲库与设置…',bg='#F5F3F8',fg='#685F78')
        self.message.pack()
        self.progress=ttk.Progressbar(self.panel,mode='indeterminate',length=280)
        self.progress.pack(pady=20);self.progress.start(30)
        root.protocol('WM_DELETE_WINDOW',self.close)
        def load():
            try:
                backend=backend_factory(root)
                self.backend_ready_ms=(time.perf_counter()-self.started)*1000
                if self.closed.is_set():backend.shutdown()
                else:self.results.put((backend,None))
            except Exception as exc:self.results.put((None,exc))
        self.loader=threading.Thread(target=load,name='desktop-catalog-startup',daemon=True)
        # Work begins only after Tk has entered its event loop and painted the shell.
        self.jobs=[root.after(0,self.mark_tick),root.after(40,self.loader.start),root.after(60,self.poll)]

    def mark_tick(self):
        self.first_tick_ms=(time.perf_counter()-self.started)*1000

    def close(self):
        self.closed.set()
        for job in self.jobs:
            try:self.root.after_cancel(job)
            except tk.TclError:pass
        try:self.progress.stop()
        except tk.TclError:pass
        self.root.destroy()

    def poll(self):
        if self.closed.is_set():return
        try:backend,error=self.results.get_nowait()
        except queue.Empty:
            self.jobs.append(self.root.after(30,self.poll));return
        self.progress.stop()
        if error:
            self.message.configure(text='本地数据读取失败：'+str(error))
            return
        self.panel.destroy()
        self.app=self.app_factory(self.root,backend,page=self.page)
        self.ready_ms=(time.perf_counter()-self.started)*1000
        output=getattr(backend,'output_root',None)
        if output is not None:
            try:
                folder=Path(output)/'运行日志';folder.mkdir(exist_ok=True)
                data={'pid':os.getpid(),'page':self.page,'first_event_loop_ms':self.first_tick_ms,
                      'backend_ready_ms':self.backend_ready_ms,'app_ready_ms':self.ready_ms,
                      'device_connected':getattr(backend,'device',None) is not None}
                (folder/('窗口启动-%s-%s.json'%(time.strftime('%Y%m%d-%H%M%S'),os.getpid()))).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
            except OSError:pass


def start_desktop(root, page='perform'):
    root._startup=DesktopStartup(root,page)
    return root._startup


def main():
    parser = argparse.ArgumentParser(description='邦多利自用演出助手')
    parser.add_argument('--page', choices=tuple(cls.key for _, pages in PAGE_GROUPS for cls in pages), default='perform')
    entry = parser.parse_args()
    enable_dpi_awareness()
    # Distinguish this window from unrelated pythonw applications in the taskbar.
    import sys
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Bandori.SelfUse.Desktop')
    root = tk.Tk()
    start_desktop(root,entry.page)
    root.mainloop()


if __name__ == '__main__':
    main()
