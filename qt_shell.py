"""Native Qt host for the existing production Backend and Store.

One QWidget backing store, no native-child embedding, fade, screen overlay or
device ownership. Only the visible page is refreshed after queued model events.
"""
from __future__ import annotations
import itertools
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt, QObject, Signal, QTimer, QEvent
from PySide6.QtGui import QIcon, QPixmap, QImage, QPainter, QPainterPath, QFont
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QFrame, QDialog,
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QScrollArea,
    QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox,
    QAbstractItemView)
from ui.model import Store, DEFAULT_OPTIONS
from ui.theme import PALETTES

from qt_chrome import Chrome, PAGE_GROUPS, PAGE_KEYS

DEVICE_TASK_NAMES=frozenset('desktop-'+name for name in (
    '识别当前选曲与难度','扫描设备','连接设备','断开设备','切换目标区服',
    '启动所选游戏','切换触控后端','截取设备画面','手动点击','手动拖动',
    '录制模板','应用画面识别范围','恢复全画面识别'))


class QtScheduler(QObject):
    """Thread-safe Tk-after compatibility; every timer/callback lives on GUI thread."""
    scheduled = Signal(str, int, object)
    cancelled = Signal(str)
    def __init__(self, parent=None):
        super().__init__(parent);self._ids=itertools.count();self._timers={};self._cancelled=set();self.closed=False
        self.scheduled.connect(self._schedule, Qt.ConnectionType.QueuedConnection)
        self.cancelled.connect(self._cancel, Qt.ConnectionType.QueuedConnection)
    def after(self, milliseconds, callback):
        token='qt-after-%d'%next(self._ids)
        if not self.closed:self.scheduled.emit(token,max(0,int(milliseconds)),callback)
        return token
    def after_idle(self, callback):return self.after(0,callback)
    def after_cancel(self, token):
        if not self.closed:self.cancelled.emit(str(token))
    def _schedule(self, token, milliseconds, callback):
        if self.closed or token in self._cancelled:
            self._cancelled.discard(token);return
        timer=QTimer(self);timer.setSingleShot(True);self._timers[token]=timer
        def fire():
            self._timers.pop(token,None);timer.deleteLater()
            if not self.closed:callback()
        timer.timeout.connect(fire);timer.start(milliseconds)
    def _cancel(self, token):
        timer=self._timers.pop(token,None)
        if timer:timer.stop();timer.deleteLater()
        else:self._cancelled.add(token)
    def shutdown(self):
        self.closed=True
        for timer in self._timers.values():timer.stop();timer.deleteLater()
        self._timers.clear();self._cancelled.clear()


GAME_DIR=Path(__file__).resolve().parent/'ui'/'resources'/'game'


def _dpr():
    app=QApplication.instance()
    screen=app.primaryScreen() if app else None
    return max(1.0,screen.devicePixelRatio()) if screen else 1.0


class QtAssets(QObject):
    ready = Signal()
    """本机素材 → QPixmap（按屏幕缩放比渲染，保持清晰）。

    曲绘来自游戏数据目录；角色立绘、贴纸、乐队标志来自 ui/resources/game（Bestdori 国服素材，
    见该目录 manifest.json）。缺文件时返回空 QPixmap，调用方须能接受。
    """
    def __init__(self, dirs, allow_downloads=True):
        super().__init__()
        from ui.assets import Assets
        from public_library import ArtworkDownloads
        from runtime_paths import PUBLIC_LIBRARY
        self.files=Assets(dirs);self.cache={};self.banners={};self._manifest=None
        self.downloads = ArtworkDownloads(self.ready.emit) if PUBLIC_LIBRARY and allow_downloads else None
    @property
    def manifest(self):
        if self._manifest is None:
            try:
                import json
                self._manifest=json.loads((GAME_DIR/'manifest.json').read_text('utf-8'))
            except (OSError,ValueError):self._manifest={}
        return self._manifest
    def _render(self, key, path, width, height, radius=0, contain=False, align_top=False, offset=0.0):
        key=(key,str(path),int(width),int(height),int(radius),contain,align_top,offset)
        if key in self.cache:return self.cache[key]
        source=QPixmap(str(path)) if path else QPixmap()
        if source.isNull():return source
        ratio=_dpr();w,h=max(1,round(width*ratio)),max(1,round(height*ratio))
        mode=Qt.AspectRatioMode.KeepAspectRatio if contain else Qt.AspectRatioMode.KeepAspectRatioByExpanding
        source=source.scaled(w,h,mode,Qt.TransformationMode.SmoothTransformation)
        result=QPixmap(w,h);result.fill(Qt.GlobalColor.transparent)
        painter=QPainter(result);painter.setRenderHint(QPainter.RenderHint.Antialiasing);painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if radius:
            clip=QPainterPath();clip.addRoundedRect(0,0,w,h,radius*ratio,radius*ratio);painter.setClipPath(clip)
        y=-round(source.height()*offset) if align_top else (h-source.height())//2
        if align_top and source.height()+y<h:y=h-source.height()
        painter.drawPixmap((w-source.width())//2,y,source);painter.end()
        result.setDevicePixelRatio(ratio)
        if len(self.cache)>400:self.cache.clear()
        self.cache[key]=result;return result
    def _jacket(self,song_id):
        path=self.files.jacket_file(song_id)
        if not path and self.downloads and self.files.game and song_id:
            from public_library import jacket
            path=self.downloads.request(jacket(self.files.game,song_id,self.files._jacket_names().get(song_id)))
            if path:self.files._jacket_paths[song_id]=path
        return path

    def jacket(self,song_id,size=64,radius=8):return self._render('jacket',self._jacket(song_id),size,size,radius)

    def _decoration(self,category,name):
        from public_library import art_file, decoration
        if self.downloads and self.files.game:
            return self.downloads.request(decoration(self.files.game,self.manifest,category,name))
        return art_file(category,name+'.png')
    def stamp(self,name,height=110):
        """角色贴纸（宽高比 200:165）。name 见 manifest.json 的 stamps。"""
        return self._render('stamp',self._decoration('stamp',name),round(height*200/165),height,0,contain=True)
    def mascot(self,kind,size=160):
        # 旧接口：alert / calm 改用贴纸，保持调用方不变。
        return self.stamp({'alert':'okay','calm':'what'}.get(kind,kind),size)

    def band_logo(self,band,height=40):
        """按乐队名找标志；找不到返回空图。"""
        name=str(band or '').casefold().replace(' ','').replace('，',',').replace('！','!').replace('＊','*')
        for bid,title in self.manifest.get('bands',{}).items():
            t=title.casefold().replace(' ','').replace('＊','*')
            if name and (name==t or name.startswith(t[:6]) or t.startswith(name[:6])):
                return self._render('band',self._decoration('band',bid),round(height*448/214),height,0,contain=True)
        return QPixmap()

    def banner(self, song_id, width, height):
        if song_id and self.downloads and not self._jacket(song_id):
            return QPixmap()
        key=(song_id,max(1,int(width)),max(1,int(height)))
        if key not in self.banners:
            image=self.files.hero_image(*key, '#211D30', '#E9407F')
            if image is None:return QPixmap()
            image=image.convert('RGBA')
            data=image.tobytes()
            qimage=QImage(data,image.width,image.height,4*image.width,QImage.Format_RGBA8888)
            if len(self.banners)>=16:self.banners.pop(next(iter(self.banners)))
            self.banners[key]=QPixmap.fromImage(qimage.copy())
        return self.banners[key]


class BackendCloser(QObject):
    """Keep a responsive visible owner until users of the device have exited.

    Backend.shutdown has short historical joins. Do not invoke it until its run,
    exclusive device worker and preview thread are actually finished. Device
    close itself can block, so perform that final cleanup off the GUI thread.
    No timeout is treated as proof that a thread or device has gone away.
    """
    finished=Signal(bool,str)
    def __init__(self,backend,scheduler=None,parent=None):
        super().__init__(parent);self.backend=backend;self.scheduler=scheduler
        self.requested=False;self.done=False;self.cleanup=None;self.results=queue.Queue()
        self.timer=QTimer(self);self.timer.setInterval(30);self.timer.timeout.connect(self.poll)
    def request(self):
        if self.requested or self.done:return
        self.requested=True
        # Block new work before cancelling existing work, without closing the
        # transport while the performance thread can still be using it.
        if hasattr(self.backend,'_closing'):self.backend._closing=True
        if hasattr(self.backend,'_ui_device_closing'):self.backend._ui_device_closing=True
        self.backend.stop()
        live=getattr(self.backend,'set_live',None)
        if callable(live):live(False)
        self.timer.start();self.poll()
    def poll(self):
        if not self.requested or self.done:return
        if self.cleanup is None:
            users=[getattr(self.backend,name,None) for name in ('_run_thread','_worker_thread','_ui_live_thread','_rescue_thread')]
            if any(isinstance(thread,threading.Thread) and thread.is_alive() for thread in users):return
            def cleanup():
                try:self.backend.shutdown();self.results.put(None)
                except Exception as exc:self.results.put(str(exc))
            self.cleanup=threading.Thread(target=cleanup,name='qt-backend-close',daemon=False);self.cleanup.start()
        try:error=self.results.get_nowait()
        except queue.Empty:return
        self.timer.stop()
        if error:
            self.requested=False;self.cleanup=None;self.finished.emit(False,error);return
        self.done=True
        if self.scheduler:self.scheduler.shutdown()
        self.finished.emit(True,'')


from qt_style import stylesheet, polish  # noqa: E402  样式统一在 qt_style.py


class MainWindow(Chrome, QMainWindow):
    def __init__(self,backend,scheduler=None,page='perform',page_types=None,store=None):
        super().__init__();self.backend=backend;self.scheduler=scheduler;self.store=store or Store()
        self.closer=BackendCloser(backend,scheduler,self);self.closer.finished.connect(self._closed_backend)
        self.current='';self.pages={};self.nav={};self.refresh_pending=False;self.closed=False;self._locked_chart=None
        self._saved_run_options=None
        self._manual_song_dialog=None
        self.setWindowTitle('邦多利 · 自用演出助手'+('（界面预览 · 示例数据）' if backend.is_preview else ''));self.setWindowIcon(QIcon(str(Path(__file__).parent/'ui/resources/app.ico')))
        area=QApplication.primaryScreen().availableGeometry()
        self.resize(min(1280,area.width()-24),min(880,area.height()-24))
        self.setMinimumSize(min(1100,area.width()-24),min(700,area.height()-24))
        self.theme='light';self.colors=PALETTES[self.theme]
        self.ctx=SimpleNamespace(backend=backend,b=backend,store=self.store,s=self.store,window=self,
            go=self.go,refresh=self.request_refresh,theme=self.theme,colors=self.colors,assets=QtAssets(backend.asset_dirs(),not backend.is_preview))
        self.ctx.assets.ready.connect(self._assets_ready,Qt.ConnectionType.QueuedConnection)
        from qt_extra_pages import UiPrefs
        self.prefs=self.ctx.prefs=UiPrefs(backend)
        from qt_toast import Toasts, Feedback
        self.toasts=Toasts(self);self.feedback=Feedback(self);self.ctx.toast=self.toasts.show
        self.build_chrome()
        if page_types is None:
            from qt_session_pages import SESSION_PAGES
            from qt_library_pages import LIBRARY_PAGES
            page_types=dict(SESSION_PAGES,**LIBRARY_PAGES)
            from qt_calibrate_page import CALIBRATE_PAGES
            page_types.update(CALIBRATE_PAGES)
            from qt_extra_pages import EXTRA_PAGES
            page_types.update(EXTRA_PAGES)
        self.page_types=page_types
        self.set_theme(self.prefs.get('theme','light'));self.go(page)
        self.poll_timer=QTimer(self);self.poll_timer.timeout.connect(self.pump);self.poll_timer.start(40)
        QApplication.instance().installEventFilter(self)
        for box in self.findChildren(QComboBox):polish(box)
        backend.start();self.pump()
        if not backend.is_preview:QTimer.singleShot(600,self.maybe_welcome)
    def go(self,key):
        if key in ('ap','cp'):
            self.store.options['mode'] = 'challenge' if key=='cp' else 'practice'
            key='perform'
        if key not in self.page_types:return
        if key not in self.pages:
            page=self.page_types[key](self.ctx);self.pages[key]=page
            self.stack.addWidget(page)
            if hasattr(page,'themeRequested'):page.themeRequested.connect(self.set_theme)
        self.current=key;self.stack.setCurrentWidget(self.pages[key])
        for name,button in self.nav.items():button.setChecked(name==key)
        self.set_header(self.pages[key])
        self.pages[key].refresh();self._chrome()
    def set_header(self,page):
        """页面标题统一显示在顶栏；页面内自带的标题与长说明隐藏，省出纵向空间。"""
        title=getattr(page,'title','') or ''
        sub=getattr(page,'header_hint',None)
        if sub is None:sub=getattr(page,'subtitle','') or ''
        self.page_title.setText(title.split(' · ')[0]);self.page_sub.setText(sub);self.page_sub.setToolTip(sub)
        for name in ('pageTitle','subtitle'):
            for widget in page.findChildren(QLabel,name):widget.hide()
    def maybe_welcome(self):
        if self.closed or self.prefs.get('guide_seen') is True:return
        from qt_extra_pages import WelcomeDialog
        WelcomeDialog(self).open()
    def set_theme(self,theme):
        theme=theme if theme in PALETTES else 'light'
        if theme == getattr(self,'_applied_theme',None):return
        self._applied_theme=self.theme=theme
        self.colors=PALETTES[theme]
        self.ctx.theme=self.theme;self.ctx.colors=self.colors
        sheet=stylesheet(self.colors,theme)
        self.setStyleSheet(sheet)
        if getattr(self,'_manual_song_dialog',None) is not None:
            self._manual_song_dialog.setStyleSheet(sheet)

    def request_refresh(self):
        if self.refresh_pending or self.closed:return
        self.refresh_pending=True;QTimer.singleShot(0,self._refresh)
    def _refresh(self):
        self.refresh_pending=False
        if self.closed:return
        if self.current in self.pages:self.pages[self.current].refresh()
        self._chrome()
        self.feedback.check()
    def _handle_manual_song_pick(self, payload):
        if self.closed or not isinstance(payload, dict):
            return
        try:
            action = payload.get('action')
            if action == 'open':
                if self._manual_song_dialog is None:
                    from qt_song_pick_dialog import ManualSongPickDialog
                    # Top-level topmost dialog so it surfaces over the emulator even if MainWindow is minimized.
                    self._manual_song_dialog = ManualSongPickDialog(self.backend, None)
                    self._manual_song_dialog.setWindowIcon(self.windowIcon())
                    self._manual_song_dialog.setStyleSheet(self.styleSheet())
                self._manual_song_dialog.open_request(payload)
            elif action == 'close':
                if self._manual_song_dialog is not None:
                    self._manual_song_dialog.close_request(payload.get('token'), payload.get('reason', ''))
        except Exception:
            pass

    def pump(self):
        begin=time.perf_counter();changed=False
        while time.perf_counter()-begin<.008:
            try:topic,value=self.backend.events.get_nowait()
            except queue.Empty:break
            if topic=='manual_song_pick':
                self._handle_manual_song_pick(value)
                continue
            self.store.apply(topic,value);changed=True
            if topic=='rescue_error':
                self.toasts.show('紧急救场失败',tone='danger',sub=str(value),ms=6000)
            if topic=='settings':
                saved={key:value.get(key,DEFAULT_OPTIONS[key]) for key in ('count','speed','room','pick','auto_song','auto_restart','coop_bailout','coop_bailout_skill','coop_bailout_score','coop_bailout_min_score','coop_bailout_short','auto_refill','refill_method','refill_amount','mining_queue')}
                saved['judgment']=value.get('profile',DEFAULT_OPTIONS['judgment'])
                draft=value.get('perform_options')
                if isinstance(draft,dict):
                    allowed=set(DEFAULT_OPTIONS)|{'coop_diff','coop_pick','activity_drain'}
                    saved.update({key:item for key,item in draft.items() if key in allowed})
                saved['count']=int(saved['count'])
                saved['refill_amount']=max(1,min(90,int(saved.get('refill_amount',10))))
                saved['coop_bailout_min_score']=max(100,min(5000,int(saved.get('coop_bailout_min_score',1500))))
                if saved.get('refill_method') not in ('小火罐','大火罐','100星石'):
                    saved['refill_method']='小火罐'
                for key in ('auto_song','auto_restart','coop_bailout','coop_bailout_skill','coop_bailout_score','coop_bailout_short','auto_refill'):
                    if isinstance(saved[key],str):saved[key]=saved[key].lower() in ('true','1')
                # Compare saved configuration with its preceding saved snapshot,
                # not the editable Store draft. Song/SDK/theme notifications
                # must not restore unrelated disk values over pending edits.
                for key,new in saved.items():
                    if self._saved_run_options is None or self._saved_run_options.get(key)!=new:
                        self.store.options[key]=new
                self._saved_run_options=saved
                self.set_theme(self.prefs.get('theme') or ('dark' if value.get('theme') in ('dark','深色') else 'light'))
        if changed:self.request_refresh()
        self.poll_timer.setInterval(5 if not self.backend.events.empty() else 40)
    def eventFilter(self,watched,event):
        if event.type()==QEvent.Type.Polish and isinstance(watched,QComboBox):polish(watched)
        if event.type()==QEvent.Type.KeyPress:
            widget=watched if isinstance(watched,QWidget) else None
            in_song_picker=bool(widget is not None and widget.window().property('_manual_song_pick_dialog'))
            owner=widget
            while owner is not None and owner is not self:owner=owner.parentWidget()
            worker=getattr(self.backend,'_worker_thread',None)
            emergency=(self.store.run.phase.active or getattr(self.backend,'run_active',False) is True
                       or getattr(self.backend,'device_task_active',False) is True
                       or getattr(self.backend,'_rescue_thread',None) is not None
                       or isinstance(worker,threading.Thread) and worker.is_alive() and worker.name in DEVICE_TASK_NAMES)
            if event.key()==Qt.Key.Key_Escape and owner is self and not in_song_picker and emergency:
                self.backend.stop();return True
        if event.type()==QEvent.Type.KeyPress and self.isActiveWindow():
            if event.modifiers()==Qt.KeyboardModifier.ControlModifier:
                digit=chr(event.key()) if Qt.Key.Key_0 <= event.key() <= Qt.Key.Key_9 else ''
                if digit:
                    index='1234567890'.index(digit)
                    if index<len(PAGE_KEYS):
                        self.go(PAGE_KEYS[index]);return True
            focus=QApplication.focusWidget()
            if isinstance(focus,(QLineEdit,QTextEdit,QPlainTextEdit,QAbstractSpinBox,QComboBox,QAbstractItemView)):return False
            if event.modifiers()!=Qt.KeyboardModifier.NoModifier:return False
            if event.key() in (Qt.Key.Key_Left,Qt.Key.Key_Right):self.backend.adjust_offset(-10 if event.key()==Qt.Key.Key_Left else 10);return True
            if event.key()==Qt.Key.Key_Down:self.backend.reset_offset();return True
        return super().eventFilter(watched,event)
    def closeEvent(self,event):
        if self.closer.done:
            if self._manual_song_dialog is not None:
                self._manual_song_dialog.close_request(None, '主窗口已关闭')
                self._manual_song_dialog.close()
                self._manual_song_dialog.deleteLater()
                self._manual_song_dialog = None
            QApplication.instance().removeEventFilter(self);event.accept();return
        event.ignore();self.closed=True;self.poll_timer.stop();self.centralWidget().setEnabled(False)
        if self._manual_song_dialog is not None:
            self._manual_song_dialog.close_request(None, '主窗口正在关闭')
            self._manual_song_dialog.close()
        self.header.setText('正在停止并等待后台任务结束；完成设备清理后关闭窗口…')
        self.closer.request()
    def _closed_backend(self,success,error):
        if success:QTimer.singleShot(0,self.close)
        else:self.header.setText('设备清理尚未完成：'+error+'。窗口保持打开，可再次关闭重试。')
