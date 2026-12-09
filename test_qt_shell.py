"""Small native-widget integration tests. No Android/device operations."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import queue
import threading
import time
import unittest
from unittest.mock import Mock
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QWidget,QLineEdit,QVBoxLayout,QDialog
from qt_shell import MainWindow,QtScheduler,PAGE_KEYS
from ui.sample_backend import SampleBackend
from ui.model import Phase


class ShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    def setUp(self):self.windows=[]
    def tearDown(self):
        for window in self.windows:
            window.close();QTest.qWait(65);window.deleteLater()
        self.app.processEvents()
    def window(self,**kwargs):
        backend=SampleBackend();backend.shutdown=Mock(wraps=backend.shutdown)
        window=MainWindow(backend,**kwargs);self.windows.append(window);return window
    def test_all_product_pages_share_store_no_animation_and_native_icon(self):
        window=self.window();window.show();self.app.processEvents()
        for key in PAGE_KEYS:
            window.go(key);self.app.processEvents()
            self.assertEqual(window.current,key);self.assertIs(window.pages[key].s,window.store)
        self.assertEqual(set(window.pages),{'device','charts','perform','results','calibrate','settings','micro','logs'})
        self.assertFalse(window.windowIcon().isNull())
        window.go('cp');self.assertEqual(window.current,'perform');self.assertEqual(window.store.options['mode'],'challenge')
        window.go('ap');self.assertEqual(window.current,'perform');self.assertEqual(window.store.options['mode'],'practice')
        window.activateWindow();self.app.processEvents()
        for key in (Qt.Key_9,Qt.Key_0):QTest.keyClick(window,key,Qt.ControlModifier)
        self.assertEqual(window.current,'perform')
        self.assertEqual(window.minimumWidth(),min(1100,self.app.primaryScreen().availableGeometry().width()-24))
        animations=window.findChildren(__import__('PySide6.QtCore',fromlist=['QPropertyAnimation']).QPropertyAnimation)
        self.assertFalse([a for a in animations if bytes(a.propertyName())==b'windowOpacity'])
    def test_device_chip_text_and_navigation_use_the_visible_layout(self):
        window=self.window()
        window.resize(1280,800)
        window.show()
        self.app.processEvents()
        self.assertGreaterEqual(window.nav['device'].height(),39)
        self.assertGreaterEqual(window.header.width(),window.header.sizeHint().width())
        self.assertGreater(window.hregion.width(),25)
        QTest.mouseClick(window.device_chip,Qt.LeftButton)
        self.assertEqual(window.current,'device')

    def test_rescue_is_available_without_chart_and_fires_on_each_press_only(self):
        from ui.model import DeviceInfo
        window=self.window();window.show();self.app.processEvents()
        button=window.rescue_button
        window.backend.emergency_tap=Mock();window.backend.stop=Mock()
        window.store.device.status='disconnected';window._chrome()
        self.assertFalse(button.isEnabled())
        QTest.mouseClick(button,Qt.LeftButton)
        window.backend.emergency_tap.assert_not_called()
        window.store.device.status='connected'
        window.store.device.device=DeviceInfo('rescue-test','测试设备','emulator','1280×720','已连接')
        window.store.chart=None;window.store.run.phase=Phase.IDLE;window._chrome()
        self.assertTrue(button.isEnabled());self.assertFalse(button.autoRepeat())
        QTest.mousePress(button,Qt.LeftButton)
        window.backend.emergency_tap.assert_called_once_with()
        QTest.qWait(button.autoRepeatDelay()+100)
        window.backend.emergency_tap.assert_called_once_with()
        QTest.mouseRelease(button,Qt.LeftButton)
        window.backend.emergency_tap.assert_called_once_with()
        QTest.mouseClick(button,Qt.LeftButton)
        self.assertEqual(window.backend.emergency_tap.call_count,2)
        window.backend.stop.assert_not_called()
        self.assertEqual(button.objectName(),'barButton')
        self.assertGreaterEqual(window.stop_button.geometry().left()-button.geometry().right(),8)
        window.store.run.phase=Phase.PLAYING;window._chrome()
        self.assertTrue(button.isEnabled())
        window.store.device.status='disconnected';window._chrome()
        self.assertFalse(button.isEnabled())

    def test_rescue_error_uses_nonblocking_toast_and_retains_reason(self):
        window=self.window();window.show();window.toasts.show=Mock()
        phase=window.store.run.phase
        window.backend.emit('rescue_error','设备点击失败：连接已断开')
        window.pump()
        window.toasts.show.assert_called_once_with('紧急救场失败',tone='danger',sub='设备点击失败：连接已断开',ms=6000)
        self.assertIsNone(self.app.activeModalWidget())
        self.assertEqual(window.store.run.phase,phase)

    def test_footer_status_colors_switch_and_terminal_phases_override_live_song(self):
        from ui.model import RunState,MODE_BY_KEY
        from qt_style import footer_status_colors
        from PySide6.QtGui import QPalette
        window=self.window();window.show()
        while not window.backend.events.empty():window.pump()
        run=RunState(kind='perform',mode='coop',phase=Phase.IDLE)
        window.store.run=run
        cases=[(Phase.IDLE,'','neutral','待机'),
               (Phase.WAITING,'waiting','info','等待识曲'),
               (Phase.WAITING,'recognizing','info','正在识曲'),
               (Phase.WAITING,'recognized','success','识别成功'),
               (Phase.PLAYING,'playing','accent','演奏中'),
               (Phase.READING,'reading','info','读取结算'),
               (Phase.WAITING,'failed','danger','失败'),
               (Phase.STOPPING,'playing','warning','正在停止'),
               (Phase.STOPPED,'playing','warning','用户停止'),
               (Phase.ERROR,'playing','danger','异常停止'),
               (Phase.DONE,'failed','success','已完成'),
               (Phase.IDLE,'playing','neutral','待机')]
        for theme in ('light','dark'):
            window.set_theme(theme)
            for phase,live,tone,text in cases:
                with self.subTest(theme=theme,phase=phase,live=live):
                    run.phase=phase;run.live_status=live;window._chrome();self.app.processEvents()
                    self.assertEqual(window.phase_badge.property('footerTone'),tone)
                    self.assertIn(text,window.phase_badge.text())
                    self.assertIn(text,window.phase_badge.accessibleName())
                    foreground,_=footer_status_colors(window.colors,tone)
                    self.assertEqual(window.phase_badge.palette().color(QPalette.WindowText).name(),foreground.lower())
                    self.assertEqual(window.run_title.text(),'演出控制 · '+MODE_BY_KEY['coop'].label)
        run.mode=MODE_BY_KEY['convoy'].label;window._chrome()
        self.assertEqual(window.run_title.text(),'演出控制 · '+run.mode)
        run.mode='future-mode';window._chrome();self.assertTrue(window.run_title.text().endswith('future-mode'))

    def test_footer_status_palette_contrast_in_both_themes(self):
        from qt_style import footer_status_colors
        from ui.theme import PALETTES
        def luminance(color):
            rgb=[int(color[i:i+2],16)/255 for i in (1,3,5)]
            rgb=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in rgb]
            return sum(a*b for a,b in zip(rgb,(.2126,.7152,.0722)))
        for theme,palette in PALETTES.items():
            colors=[]
            for tone in ('neutral','info','accent','success','warning','danger'):
                foreground,background=footer_status_colors(palette,tone)
                low,high=sorted((luminance(foreground),luminance(background)))
                self.assertGreaterEqual((high+.05)/(low+.05),4.5,(theme,tone))
                colors.append((foreground,background))
            self.assertEqual(len(set(colors)),6)

    def test_coop_live_song_is_shared_by_page_and_footer_across_navigation(self):
        from ui.model import RunState,ChartRef,MODE_BY_KEY
        window=self.window();window.show()
        while not window.backend.events.empty():window.pump()
        self.app.processEvents();original=window.store.chart
        self.assertIsNotNone(original)
        # Merely choosing coop while idle keeps the ordinary library selection.
        window.store.options['mode']='coop';window.pages['perform'].refresh();window._chrome()
        self.assertIn(str(original.song.id),window.status.toolTip())
        self.assertIs(window.pages['perform'].target._chart,original)
        run=RunState(kind='perform',mode=MODE_BY_KEY['coop'].label,phase=Phase.WAITING)
        run.live_status='recognizing';run.live_detail='正在读取抽选结果'
        window.backend.emit('run',run);window.pump();self.app.processEvents();window._chrome()
        self.assertIn('正在识曲',window.status.toolTip());self.assertIsNone(window.pages['perform'].target._chart)
        self.assertTrue(window.cover.pixmap() is None or window.cover.pixmap().isNull())
        actual=ChartRef(original.song,'hard');run.live_status='recognized';run.live_chart=actual
        window.backend.emit('run',run);window.pump();self.app.processEvents();window._chrome()
        self.assertIn(str(actual.song.id),window.status.toolTip());self.assertIn('HARD',window.meta.text())
        self.assertIn('识别成功',window.phase_badge.text())
        window.go('logs');run.live_status='playing';run.phase=Phase.PLAYING
        window.backend.emit('run',run);window.pump();self.app.processEvents();window._chrome()
        self.assertIn('演奏中',window.phase_badge.text());self.assertIn('HARD',window.meta.text())
        run.live_status='waiting';run.live_chart=None;run.phase=Phase.WAITING
        window.backend.emit('run',run);window.pump();self.app.processEvents();window._chrome()
        self.assertEqual(window.status.toolTip(),'等待识曲')
        window.go('perform');self.app.processEvents()
        self.assertIn('等待识曲',window.pages['perform'].target.caption.text())

    def test_live_terminal_footer_and_feedback_preserve_specific_failure_reason(self):
        from ui.model import RunState,MODE_BY_KEY
        window=self.window()
        while not window.backend.events.empty():window.pump()
        run=RunState(kind='perform',mode=MODE_BY_KEY['convoy'].label,phase=Phase.PLAYING)
        run.live_status='playing';run.live_chart=window.store.chart
        window.store.run=run;window.feedback.last=window.feedback.snapshot();window.toasts.show=Mock()
        run.phase=Phase.ERROR;run.reason='没有可用 HARD 谱面';run.live_detail='旧演奏状态'
        window._chrome();window.feedback.check()
        self.assertEqual(window.run_detail.toolTip(),run.reason)
        self.assertIn(Phase.ERROR.label,window.phase_badge.text())
        self.assertIn(str(run.live_chart.song.id),window.status.toolTip())
        self.assertEqual(window.toasts.show.call_args.kwargs['sub'],run.reason)
        run.phase=Phase.PLAYING;window.feedback.last=window.feedback.snapshot()
        run.phase=Phase.STOPPED;run.reason='用户按 Esc 停止';window.feedback.check();window._chrome()
        self.assertEqual(window.toasts.show.call_args.kwargs['sub'],run.reason)
        self.assertIn(Phase.STOPPED.label,window.phase_badge.text())

    def test_footer_reloads_same_song_cover_only_after_asset_ready_event(self):
        from PySide6.QtGui import QPixmap,QColor
        window=self.window()
        while not window.backend.events.empty():window.pump()
        window.go('logs');self.app.processEvents()
        empty=QPixmap();art=QPixmap(46,46);art.fill(QColor('red'))
        window.ctx.assets.jacket=Mock(return_value=empty);window._last_cover=object();window._chrome()
        self.assertTrue(window.cover.pixmap().isNull());window.ctx.assets.jacket.assert_called_once()
        window._chrome();window.ctx.assets.jacket.assert_called_once()
        window.ctx.assets.jacket.return_value=art
        window.ctx.assets.ready.emit();self.app.processEvents();QTest.qWait(20);self.app.processEvents()
        self.assertFalse(window.cover.pixmap().isNull())
        self.assertEqual(window.ctx.assets.jacket.call_count,2)
        window._chrome();self.assertEqual(window.ctx.assets.jacket.call_count,2)

    def test_only_visible_page_refreshes_for_events_and_duplicate_navigation_is_safe(self):
        window=self.window();window.go('logs');window.go('perform')
        hidden=window.pages['logs'];hidden.refresh=Mock(wraps=hidden.refresh)
        current=window.pages['perform'];current.refresh=Mock(wraps=current.refresh)
        window.backend.emit('run',window.store.run);window.pump();self.app.processEvents()
        hidden.refresh.assert_not_called();current.refresh.assert_called()
        window.go('perform');self.assertEqual(window.stack.count(),2)
    def test_saved_legacy_paid_route_does_not_enable_cp_and_zero_goal_default_is_not_five(self):
        window=self.window();window.backend.emit('settings',{'practice_route':'200 CP 挑战','streak_goal':5,'theme':'深色'})
        window.pump();self.app.processEvents()
        self.assertEqual(window.store.options['ap_route'],'practice');self.assertEqual(window.store.options['ap_goal'],1)
        self.assertEqual(window.theme,'dark')
    def test_unrelated_settings_preserve_perform_drafts_but_changed_saved_fields_sync(self):
        window=self.window()
        while not window.backend.events.empty():window.pump()
        self.app.processEvents();page=window.pages['perform'];page.select_mode('practice')
        saved={**window.store.settings,'count':'0','speed':'摸鱼','profile':'AP'}
        window.backend.emit('settings',saved);window.pump();self.app.processEvents()
        self.assertEqual(page.controls['count'].value(),0);self.assertEqual(page.controls['speed'].currentText(),'摸鱼')
        page.controls['count'].setValue(7);page.controls['speed'].setCurrentText('高能')
        # Changing SDK/theme/chart metadata must not replace the unsaved run draft.
        unrelated={**saved,'count':0,'mumu_sdk':{'root':'example','index':2},'theme':'深色','song':'570'}
        window.backend.emit('settings',unrelated);window.pump();self.app.processEvents()
        self.assertEqual(page.controls['count'].value(),7);self.assertEqual(page.controls['speed'].currentText(),'高能')
        # An explicit saved count change updates that field only; the speed draft stays.
        window.backend.emit('settings',{**unrelated,'count':'3'});window.pump();self.app.processEvents()
        self.assertEqual(page.controls['count'].value(),3);self.assertEqual(page.controls['speed'].currentText(),'高能')
        window.backend.start_perform=Mock();page.start_run()
        self.assertEqual(window.backend.start_perform.call_args.args,('practice',{'count':3,'judgment':'AP','speed':'高能'}))
    def test_perform_draft_round_trips_disk_into_new_window(self):
        import json,tempfile
        from pathlib import Path
        from unittest.mock import patch
        from test_ui_settings_atomic import SettingsHost
        with tempfile.TemporaryDirectory() as folder, patch('ui_backend.SETTINGS',Path(folder)/'settings.json'):
            host=SettingsHost();first=self.window()
            while not first.backend.events.empty():first.pump()
            first.backend.save_perform_options=host.save_perform_options
            page=first.pages['perform'];page.select_mode('coop');page.controls['coop_diff'].setCurrentText('HARD')
            page.controls['count'].setValue(7);page.select_mode('challenge');page.cp_cost.setCurrentText('1600')
            page.cp_count.setValue(3);page.cp_drain.setChecked(True)
            second=self.window()
            while not second.backend.events.empty():second.pump()
            disk=json.loads((Path(folder)/'settings.json').read_text(encoding='utf-8'))
            second.backend.emit('settings',disk);second.pump();self.app.processEvents()
            restored=second.pages['perform']
            self.assertEqual(restored.mode.currentData(),'challenge')
            self.assertEqual((restored.cp_cost.currentText(),restored.cp_count.value(),restored.cp_drain.isChecked()),('1600',3,True))
            restored.select_mode('coop');self.assertEqual(restored.controls['coop_diff'].currentText(),'HARD')
            self.assertEqual(restored.controls['count'].value(),7)
            restored.controls['count'].setValue(9)
            second.backend.emit('settings',{**disk,'theme':'深色','song':'789'});second.pump();self.app.processEvents()
            self.assertEqual(restored.controls['count'].value(),9)

    def test_perform_choices_survive_actual_process_restart(self):
        import subprocess,sys,tempfile
        from pathlib import Path
        script = """
import json,sys
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from qt_shell import MainWindow
from ui.sample_backend import SampleBackend
from test_ui_settings_atomic import SettingsHost
app=QApplication([]);backend=SampleBackend();window=MainWindow(backend)
while not backend.events.empty():window.pump()
page=window.pages['perform'];path=Path(sys.argv[1])
if sys.argv[2]=='write':
    host=SettingsHost()
    with patch('ui_backend.SETTINGS',path):
        backend.save_perform_options=host.save_perform_options
        page.select_mode('coop');page.controls['coop_diff'].setCurrentText('HARD')
        page.controls['auto_song'].setChecked(False);page.controls['count'].setValue(7)
        page.select_mode('challenge');page.cp_cost.setCurrentText('1600')
        page.cp_count.setValue(3);page.cp_drain.setChecked(True)
else:
    backend.emit('settings',json.loads(path.read_text(encoding='utf-8')));window.pump();app.processEvents()
    assert page.mode.currentData()=='challenge'
    assert (page.cp_cost.currentText(),page.cp_count.value(),page.cp_drain.isChecked())==('1600',3,True)
    page.select_mode('coop')
    assert page.controls['coop_diff'].currentText()=='HARD'
    assert page.controls['count'].value()==7
    assert not page.controls['auto_song'].isChecked()
backend.shutdown()
"""
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'settings.json')
            for action in ('write','read'):
                result=subprocess.run([sys.executable,'-c',script,path,action],capture_output=True,text=True,timeout=20)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_headers_fit_all_ten_pages_in_small_window(self):
        window=self.window();window.resize(1056,700);window.show()
        for theme in ('light','dark'):
            window.set_theme(theme)
            for key in window.page_types:
                window.go(key);self.app.processEvents()
                self.assertLessEqual(window.page_sub.fontMetrics().horizontalAdvance(window.page_sub.text()),window.page_sub.width(),(theme,key))
                self.assertEqual(window.current,key);self.assertTrue(window.nav[key].isChecked())

    def test_system_preferences_and_guide_navigation_work_in_preview(self):
        from PySide6.QtWidgets import QPushButton
        window=self.window();window.go('system');system=window.pages['system']
        system.theme_buttons['dark'].click();self.assertEqual(window.theme,'dark')
        self.assertEqual(window.prefs.get('theme'),'dark')
        system.start_page.setCurrentIndex(system.start_page.findData('charts'))
        self.assertEqual(window.prefs.get('start_page'),'charts')
        before=system.stickers.isChecked();system.stickers.setChecked(not before)
        self.assertEqual(window.prefs.get('stickers'),not before)
        self.assertIsNone(window.prefs.path)
        for caption,target in (('去连接','device'),('去选歌','charts'),('去演出','perform'),('看结果','results'),('画面校准','calibrate'),('微操方案','micro'),('演出设置','settings')):
            window.go('guide');guide=window.pages['guide']
            button=next(b for b in guide.findChildren(QPushButton) if b.text()==caption)
            button.click();self.assertEqual(window.current,target)

    def test_scheduler_callbacks_run_on_gui_thread_and_cancel_and_shutdown(self):
        scheduler=QtScheduler();seen=[];thread=threading.Thread(target=lambda:scheduler.after(0,lambda:seen.append(threading.get_ident())))
        thread.start();thread.join();QTest.qWait(15)
        self.assertEqual(seen,[threading.get_ident()])
        token=scheduler.after(30,lambda:seen.append('bad'));scheduler.after_cancel(token);QTest.qWait(45)
        scheduler.after(10,lambda:seen.append('bad'));self.app.processEvents();scheduler.shutdown();QTest.qWait(20)
        self.assertEqual(len(seen),1)
    def test_footer_locks_running_target_until_run_stops(self):
        window=self.window();window.pump();self.app.processEvents();original=window.backend.chart;window.store.run.phase=Phase.PLAYING
        window.backend.run_chart=original;window._chrome()
        window.backend.select_chart(24,'expert');window.pump();self.app.processEvents()
        self.assertIn('#%s'%original.song.id,window.status.text())
        window.store.run.phase=Phase.STOPPED;window._chrome();self.assertIn('#24',window.status.text())
    def test_shutdown_calls_shared_backend_once(self):
        window=self.window();window.close();window.close();QTest.qWait(65);window.backend.shutdown.assert_called_once()
    def test_escape_stops_even_from_our_dialog_and_input_arrows_are_preserved(self):
        window=self.window();window.backend.stop=Mock();window.backend.adjust_offset=Mock();window.show()
        field=QLineEdit(window);field.setText('ab');field.show();field.setFocus();self.app.setActiveWindow(window);self.app.processEvents()
        QTest.keyClick(field,Qt.Key.Key_Left);window.backend.adjust_offset.assert_not_called()
        dialog=QDialog(window);dialog.show();self.app.setActiveWindow(dialog);self.app.processEvents()
        window.store.run.phase=Phase.PLAYING;window.backend.run_active=True
        QTest.keyClick(dialog,Qt.Key.Key_Escape);window.backend.stop.assert_called_once();dialog.close()
    def test_catalog_startup_keeps_first_gui_tick_and_constructs_backend_off_thread(self):
        from qt_desktop import DesktopStartup
        entered=threading.Event();release=threading.Event();threads=[]
        def factory(scheduler):
            threads.append(threading.get_ident());entered.set();release.wait(1);return SampleBackend()
        startup=DesktopStartup(backend_factory=factory);startup.show();self.app.processEvents()
        QTest.qWait(70)
        self.assertTrue(entered.is_set());self.assertIsNotNone(startup.first_tick_ms)
        self.assertIsNone(startup.main_window);self.assertNotEqual(threads,[threading.get_ident()])
        release.set();QTest.qWait(80);startup.poll()
        self.assertIsNotNone(startup.main_window)
        scheduler=startup.main_window.scheduler;startup.close();self.assertFalse(scheduler.closed)
        seen=[];scheduler.after(0,lambda:seen.append('alive'))
        deadline=time.monotonic()+1
        while not seen and time.monotonic()<deadline: QTest.qWait(10)
        self.assertEqual(seen,['alive'])
        startup.main_window.close();QTest.qWait(65)
    def test_idle_dialog_escape_closes_dialog_without_cancelling_downloads(self):
        window=self.window();window.backend.stop=Mock();window.show()
        window.backend._worker_busy=True
        release=threading.Event();worker=threading.Thread(target=lambda:release.wait(1),name='desktop-下载谱面');worker.start()
        window.backend._worker_thread=worker
        try:
            dialog=QDialog(window);dialog.show();QTest.keyClick(dialog,Qt.Key.Key_Escape)
            self.assertFalse(dialog.isVisible());window.backend.stop.assert_not_called()
        finally:release.set();worker.join()
    def test_device_worker_escape_is_explicit_emergency_stop(self):
        window=self.window();window.backend.stop=Mock();window.show()
        release=threading.Event();worker=threading.Thread(target=lambda:release.wait(1),name='desktop-连接设备');worker.start();window.backend._worker_thread=worker
        try:
            dialog=QDialog(window);dialog.show();QTest.keyClick(dialog,Qt.Key.Key_Escape)
            window.backend.stop.assert_called_once();self.assertTrue(dialog.isVisible());dialog.close()
        finally:release.set();worker.join()
    def test_close_waits_visibly_for_device_users_then_cleans_off_gui_thread(self):
        window=self.window(scheduler=QtScheduler());window.show()
        release=threading.Event();worker=threading.Thread(target=lambda:release.wait(1),name='blocked-device');worker.start();window.backend._worker_thread=worker
        cleanup_threads=[]
        def cleaned():
            self.assertFalse(worker.is_alive());cleanup_threads.append(threading.get_ident())
        window.backend.shutdown.side_effect=cleaned
        try:
            window.close();QTest.qWait(75)
            self.assertTrue(window.isVisible());self.assertFalse(window.scheduler.closed);window.backend.shutdown.assert_not_called()
        finally:release.set();worker.join()
        QTest.qWait(90)
        self.assertFalse(window.isVisible());self.assertTrue(window.scheduler.closed)
        self.assertEqual(len(cleanup_threads),1);self.assertNotEqual(cleanup_threads[0],threading.get_ident())
    def test_startup_close_racing_queued_backend_performs_cleanup_once(self):
        from qt_desktop import DesktopStartup
        entered=threading.Event();release=threading.Event();done=threading.Event();backend=SampleBackend();backend.shutdown=Mock(wraps=backend.shutdown)
        def factory(scheduler):
            entered.set();release.wait(1);done.set();return backend
        startup=DesktopStartup(backend_factory=factory);startup.show();QTest.qWait(70);self.assertTrue(entered.is_set())
        startup.timer.stop();release.set();done.wait(.2)
        startup.close();QTest.qWait(90)
        self.assertIsNone(startup.main_window);self.assertTrue(startup.close_ready);self.assertFalse(startup.isVisible())
        backend.shutdown.assert_called_once()


if __name__=='__main__':unittest.main()
