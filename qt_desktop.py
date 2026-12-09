"""Qt entry point. The retained desktop.py remains the Tk fallback."""
import argparse
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
from PySide6.QtCore import QTimer, Qt, Slot
from PySide6.QtGui import QFont, QFontDatabase, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QProgressBar
from qt_shell import MainWindow, QtScheduler, BackendCloser, PAGE_KEYS, GAME_DIR


STARTUP_STYLE='''
QWidget#startup { background:qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #2B1F3D, stop:.55 #3A2350, stop:1 #E9407F); }
QWidget#startup QLabel { background:transparent; color:white; }
QLabel#startupTitle { font-size:30px; font-weight:800; }
QLabel#startupSub { color:rgba(255,255,255,.72); font-size:14px; }
QLabel#startupMessage { color:rgba(255,255,255,.86); font-size:13px; }
QProgressBar#startupBar { background:rgba(255,255,255,.18); border:0; border-radius:3px; max-height:6px; min-height:6px; }
QProgressBar#startupBar::chunk { background:white; border-radius:3px; }
'''


class DesktopStartup(QWidget):
    def __init__(self,page='perform',backend_factory=None):
        super().__init__();self.started=time.perf_counter();self.page=page;self.closed=False;self.results=queue.Queue();self.main_window=None
        self.load_started=False;self.close_ready=False;self.closer=None
        self.scheduler=QtScheduler();self.setWindowTitle('邦多利 · 自用演出助手')
        self.setWindowIcon(QIcon(str(Path(__file__).parent/'ui/resources/app.ico')));self.resize(980,620)
        self.setObjectName('startup');self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True);self.setStyleSheet(STARTUP_STYLE)
        outer=QHBoxLayout(self);outer.setContentsMargins(72,40,56,40);outer.setSpacing(36)
        text=QVBoxLayout();text.setSpacing(10);text.addStretch(3);outer.addLayout(text,1)
        title=QLabel('邦多利 · 自用演出助手');title.setObjectName('startupTitle');text.addWidget(title)
        sub=QLabel('连设备 → 选谱面 → 开演');sub.setObjectName('startupSub');text.addWidget(sub)
        text.addSpacing(26)
        bar=QProgressBar();bar.setObjectName('startupBar');bar.setRange(0,0);bar.setTextVisible(False);bar.setMaximumWidth(320);text.addWidget(bar)
        self.message=QLabel('正在读取本地曲库与设置…');self.message.setObjectName('startupMessage');self.message.setWordWrap(True);text.addWidget(self.message)
        text.addStretch(4)
        art=QLabel();art.setAlignment(Qt.AlignmentFlag.AlignCenter);outer.addWidget(art,0,Qt.AlignmentFlag.AlignVCenter)
        from public_library import art_file
        sticker=QPixmap(str(art_file('stamp','wait.png')))
        if not sticker.isNull():
            ratio=self.devicePixelRatioF() or 1.0
            scaled=sticker.scaled(int(300*ratio),int(248*ratio),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
            scaled.setDevicePixelRatio(ratio);art.setPixmap(scaled)
        self.first_tick_ms=None;QTimer.singleShot(0,self._tick)
        self.timer=QTimer(self);self.timer.timeout.connect(self.poll);self.timer.start(30)
        def load():
            try:
                if backend_factory is None:
                    from ui_backend import DesktopBackend
                    factory=DesktopBackend
                else:factory=backend_factory
                backend=factory(self.scheduler)
                # Always hand ownership back to the GUI, even if close raced
                # with completion. The visible startup window waits for cleanup.
                self.results.put((backend,None,(time.perf_counter()-self.started)*1000))
            except Exception as exc:self.results.put((None,exc,None))
        def start_load():
            if self.closed:return
            self.load_started=True
            threading.Thread(target=load,name='qt-catalog-startup',daemon=False).start()
        QTimer.singleShot(40,start_load)
    def _tick(self):self.first_tick_ms=(time.perf_counter()-self.started)*1000
    def poll(self):
        try:backend,error,ready=self.results.get_nowait()
        except queue.Empty:return
        self.timer.stop()
        if self.closed:
            if backend is None:self._finish_close(True,'')
            else:
                self.closer=BackendCloser(backend,self.scheduler,self);self.closer.finished.connect(self._finish_close);self.closer.request()
            return
        if error:self.load_started=False;self.message.setText('本地数据读取失败：'+str(error));return
        if self.page is None:
            # 没有指定 --page 时，按「系统设置 › 打开后先进入」。
            try:
                from qt_extra_pages import UiPrefs
                preferred=UiPrefs(backend).get('start_page','perform')
            except Exception:preferred='perform'
            self.page=preferred if preferred in PAGE_KEYS+('cp','ap','system','guide') else 'perform'
        try:
            self.main_window=MainWindow(backend,self.scheduler,self.page)
        except Exception as exc:
            self.message.setText('主窗口启动失败，可关闭窗口后核对设置：'+str(exc))
            self.closer=BackendCloser(backend,self.scheduler,self)
            self.closer.finished.connect(self._finish_close)
            self.closer.request()
            return
        self.scheduler=None  # Ownership transferred; closing hidden startup cannot stop the live main window.
        self.main_window.show();self.hide()
        data={'pid':os.getpid(),'page':self.page,'framework':'Qt','first_event_loop_ms':self.first_tick_ms,'backend_ready_ms':ready,
              'app_ready_ms':(time.perf_counter()-self.started)*1000,'device_connected':getattr(backend,'device',None) is not None}
        output=getattr(backend,'output_root',None)
        if output:
            folder=Path(output)/'运行日志';folder.mkdir(exist_ok=True)
            (folder/('Qt窗口启动-%s-%s.json'%(time.strftime('%Y%m%d-%H%M%S'),os.getpid()))).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    def closeEvent(self,event):
        if self.main_window is not None:event.accept();return
        self.closed=True
        if self.close_ready or not self.load_started:
            self.timer.stop()
            if self.scheduler:self.scheduler.shutdown()
            event.accept();return
        event.ignore();self.message.setText('正在等待本地读取结束并清理；完成后关闭…')
        if self.closer:self.closer.request()
        else:self.poll()
    @Slot(bool,str)
    def _finish_close(self,success,error):
        if not success:
            self.message.setText('清理尚未完成：'+error+'。请再次关闭窗口以重试。')
            return
        self.close_ready=True
        if self.closed:
            QTimer.singleShot(0,self.close)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--page',choices=PAGE_KEYS+('cp','ap','system','guide'),default=None,help='省略时使用系统设置中的启动页')
    parser.add_argument('--data-dir',type=Path,help='使用指定目录中的设备设置、曲库和微操方案')
    parser.add_argument('--start-saved-coop', action='store_true',
                        help='连接设备后从演出页启动一次已保存的有限局数协力方案')
    args=parser.parse_args()
    if args.data_dir is not None:
        import runtime_paths
        runtime_paths.use_data_directory(args.data_dir)
    if sys.platform=='win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Bandori.SelfUse.QtDesktop')
    app=QApplication(sys.argv);app.setApplicationName('邦多利自用演出助手')
    for effect in (Qt.UIEffect.UI_AnimateCombo,Qt.UIEffect.UI_FadeMenu,Qt.UIEffect.UI_FadeTooltip):app.setEffectEnabled(effect,False)
    font=Path('C:/Windows/Fonts/msyh.ttc')
    if font.exists():QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont('Microsoft YaHei UI',10))
    startup=DesktopStartup('perform' if args.start_saved_coop else args.page)
    if args.start_saved_coop:
        deadline = time.monotonic() + 60
        def start_when_ready():
            window = startup.main_window
            if time.monotonic() >= deadline:
                if window:
                    window.backend._run_log('未在一分钟内准备就绪，本次协力未启动')
                return
            if window is None or not window.store.device.connected:
                QTimer.singleShot(250, start_when_ready)
                return
            page = window.pages.get('perform')
            if page is None or page.mode.currentData() != 'coop' or page.controls['count'].value() <= 0:
                window.backend._run_log('启动参数要求已保存的协力方案及有限局数，本次未启动')
                return
            page.refresh()
            warnings = page.warnings()
            if page.busy():
                QTimer.singleShot(250, start_when_ready)
            elif not warnings:
                page.invoke(page.start_run)
            else:
                window.backend._run_log('协力方案未就绪：' + '，'.join(warnings))
        QTimer.singleShot(250, start_when_ready)
    startup.show()
    sys.exit(app.exec())


if __name__=='__main__':main()
