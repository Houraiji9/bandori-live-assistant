"""Offline native-widget checks. No device, network, settings file writes."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtCore import QThread,Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication
from ui.model import Store,Song,Difficulty,ChartRef
from ui.micro import MicroPlan,NoteOffset,ChartNote
from qt_library_pages import ChartsPage,SettingsPage,MicroPage,OptimizerDialog,LIBRARY_PAGES,TaskSignals,background


class FakeBackend:
    def __init__(self,s):
        self.s=s;self.calls=[];self.active=False;self.region='cn';self.output_root=Path('nonexistent-test-output');self.data_root=Path('nonexistent-test-data')
        self.songs=[Song(359,'HELL! or HELL?','RAISE A SUILEN',[Difficulty('expert',28,999,True),Difficulty('special',30,1001,True)]),Song(123,'Unknown','Band',[Difficulty('expert',None,None,False)])]
    def search(self,query):return [s for s in self.songs if query.casefold() in (str(s.id)+' '+s.title+' '+s.band).casefold()]
    def defaults(self,kind):return dict(center='.5',gap='.1154',touch_y='.821',detect_y='.795',sensitivity='.3',delay_ms='0')
    def chart_delay_ms(self,sid,diff):return {('cn',359,'expert'):3.,('cn',359,'special'):-2.}.get((self.region,sid,diff),0.)
    def set_chart_delay_ms(self,*args):self.calls.append(('delay',*args))
    def select_chart(self,*args):self.calls.append(('select',*args))
    def recognize_song(self):self.calls.append(('recognize',))
    def update_catalog(self):self.calls.append(('update',))
    def download_chart(self,*args):self.calls.append(('download',*args))
    def import_chart(self,*args):self.calls.append(('import',*args))
    def log(self,*args):self.calls.append(('log',*args))
    def save_settings(self,values,**kwargs):self.calls.append(('settings',values,kwargs))
    def configure_mumu_sdk(self,*args):self.calls.append(('sdk',*args))
    def apply_touch_backend(self,*args):self.calls.append(('backend',*args))
    def mumu_sdk_roots(self):return ['C:/MuMu']
    def chart_notes(self,*args):return [ChartNote(1,2.,'tap',3)]
    def set_active_micro(self,plan_id):self.calls.append(('active',plan_id));self.s.micro.active=plan_id
    def delete_micro_plan(self,plan_id):self.calls.append(('delete',plan_id))
    def open_url(self,*args):self.calls.append(('url',*args))
    def optimizer_context(self,*args):return dict(chart=[],chart_sha256='abc',notes_total=1)
    def save_optimizer_result(self,*args):self.calls.append(('optimizer_saved',*args,QThread.currentThread()));return 'saved-id'


class QtLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.s=Store();self.b=FakeBackend(self.s);self.s.chart=ChartRef(self.b.songs[0],'expert')
        self.widgets=[]
    def page(self,kind):
        page=kind(self.b,self.s);self.widgets.append(page);return page
    def tearDown(self):
        for w in self.widgets:w.close();w.deleteLater()
        self.app.processEvents()

    def test_primary_action_labels_are_complete_without_ellipsis(self):
        from qt_style import stylesheet
        from ui.theme import PALETTES
        for kind,names in ((MicroPage,('paste','calculate')),(ChartsPage,('import_button',))):
            page=self.page(kind);page.setStyleSheet(stylesheet(PALETTES['light']));page.resize(768,466);page.show();self.app.processEvents()
            for name in names:
                action=getattr(page,name)
                self.assertNotIn('…',action.text());self.assertNotIn('...',action.text())
                self.assertGreaterEqual(action.width(),action.sizeHint().width())
                self.assertGreater(action.width(),action.fontMetrics().horizontalAdvance(action.text()))
        self.assertEqual(self.widgets[0].paste.text(),'粘贴概要')
        self.assertEqual(self.widgets[0].calculate.text(),'按队伍计算')
        self.assertEqual(self.widgets[1].import_button.text(),'导入谱面')

    def test_context_protocol_and_exports(self):
        ctx=SimpleNamespace(backend=self.b,store=self.s,window=None)
        for key,kind in LIBRARY_PAGES.items():
            p=kind(ctx);self.widgets.append(p);self.assertEqual(p.key,key)

    def test_chart_diff_delay_exact_target_and_recognition_signal(self):
        p=self.page(ChartsPage);self.assertEqual(p.delay.value(),3)
        p.difficulties.setCurrentIndex(p.difficulties.findData('special'));self.assertEqual(p.delay.value(),-2)
        p.delay.setValue(7.5);p.delay_save.click();self.assertIn(('delay',359,'special',7.5),self.b.calls)
        p.delay_zero.click();self.assertIn(('delay',359,'special',0.),self.b.calls)
        p.apply.click();self.assertIn(('select',359,'special'),self.b.calls)
        p.recognize.click();self.assertIn(('recognize',),self.b.calls)

    def test_import_uses_visible_list_song_and_difficulty(self):
        p=self.page(ChartsPage);p.query.setText('123')
        with patch('qt_library_pages.QFileDialog.getOpenFileName',return_value=('chosen.ssmc','')):p.import_button.click()
        self.assertIn(('import','chosen.ssmc',123,'expert'),self.b.calls)
        self.assertEqual(self.s.chart.song.id,359)

    def test_recognized_event_focuses_filtered_target_exactly_once(self):
        import queue
        target=Song(283,'劣等上等','RAISE A SUILEN',[Difficulty('expert',28,1000,True),Difficulty('special',30,1100,True)])
        self.b.songs.append(target);events=queue.Queue()
        def recognize():
            events.put(('chart',ChartRef(target,'expert')))
            events.put(('chart_recognized',dict(revision='first',song_id=283,difficulty='expert')))
        self.b.recognize_song=recognize;p=self.page(ChartsPage);p.query.setText('359')
        p.difficulties.setCurrentIndex(p.difficulties.findData('special'));p.recognize.click()
        while not events.empty():self.s.apply(*events.get_nowait())
        p.refresh();self.assertEqual(p.query.text(),'');self.assertEqual(p.song.id,283)
        self.assertEqual(p.difficulties.currentData(),'expert');self.assertIn('#283',p.heading.text())
        p.query.setText('359');p.difficulties.setCurrentIndex(p.difficulties.findData('special'))
        for _ in range(3):self.s.apply('chart',ChartRef(target,'expert'));p.refresh()
        self.assertEqual(p.song.id,359);self.assertEqual(p.difficulties.currentData(),'special');self.assertEqual(p.query.text(),'359')
        # Same performance chart, fresh explicit recognition must focus again.
        self.s.apply('chart_recognized',dict(revision='second',song_id=283,difficulty='expert'));p.refresh()
        self.assertEqual(p.song.id,283);self.assertEqual(p.difficulties.currentData(),'expert')

    def test_failed_recognition_does_not_change_browsing(self):
        p=self.page(ChartsPage);p.query.setText('359');p.difficulties.setCurrentIndex(p.difficulties.findData('special'))
        self.b.recognize_song=lambda:self.b.log('识别失败','error');p.recognize.click();p.refresh()
        self.assertEqual(p.query.text(),'359');self.assertEqual(p.song.id,359);self.assertEqual(p.difficulties.currentData(),'special')

    def test_virtual_song_model_search_allocates_no_cell_items(self):
        from qt_library_pages import SongModel
        p=self.page(ChartsPage)
        with patch('qt_library_pages.QTableWidgetItem',side_effect=AssertionError('must not allocate cells during search')):
            p.query.setText('123');p.query.setText('359');p.query.setText('')
        model=p.songs.model();self.assertIsInstance(model,SongModel);self.assertIs(model.songs[0],self.b.songs[0])
        self.assertEqual(model.data(model.index(0,1)),'HELL! or HELL?')

    def test_unknown_and_search_and_busy(self):
        p=self.page(ChartsPage);p.query.setText('123');self.assertEqual(p.songs.rowCount(),1)
        self.assertIn('—',p.difficulties.currentText());self.assertFalse(p.apply.isEnabled());self.assertTrue(p.download.isEnabled())
        p.download.click();self.assertIn(('download',123,'expert'),self.b.calls)
        self.b.active=True;p.refresh();self.assertFalse(p.recognize.isEnabled());self.assertFalse(p.delay_save.isEnabled())

    def test_poll_refresh_preserves_unsaved_chart_delay(self):
        p=self.page(ChartsPage);p.delay.setValue(17.)
        for _ in range(5):p.refresh()
        self.assertEqual(p.delay.value(),17.)

    def test_preview_without_delay_api_has_clear_disabled_control(self):
        self.b.chart_delay_ms=None;self.b.set_chart_delay_ms=None
        p=self.page(ChartsPage)
        self.assertFalse(p.delay_save.isEnabled());self.assertNotIn('object has no attribute',p.message.text())
        self.assertIn('预览',p.delay_target.text())

    def test_actual_sample_backend_has_no_delay_error(self):
        from ui.sample_backend import SampleBackend
        backend=SampleBackend();store=Store()
        page=ChartsPage(backend,store);self.widgets.append(page)
        page.resize(760,560);page.show();self.app.processEvents()
        self.assertNotIn('偏移读取失败',page.message.text());self.assertFalse(page.delay_save.isEnabled())

    def test_pages_do_not_subscribe_to_hidden_refresh(self):
        for kind in LIBRARY_PAGES.values():self.page(kind)
        self.assertEqual(self.s._subs,{})

    def test_small_window_content_scroll_and_song_columns(self):
        from qt_shell import stylesheet
        from ui.theme import PALETTES
        old_font=QFont(self.app.font());old_style=self.app.styleSheet()
        self.addCleanup(self.app.setFont,old_font);self.addCleanup(self.app.setStyleSheet,old_style)
        self.app.setFont(QFont('Microsoft YaHei',10))
        for theme in ('light','dark'):
            self.app.setStyleSheet(stylesheet(PALETTES[theme]))
            p=self.page(ChartsPage);p.resize(760,560);p.show()
            # Child viewport geometry and scrollbar ranges settle after the
            # stylesheet/layout event, not merely the first top-level resize.
            for _ in range(3):self.app.processEvents()
            self.assertEqual(p.width(),760)
            self.assertTrue(p.songs.isColumnHidden(2));self.assertTrue(p.songs.isColumnHidden(4))
            self.assertEqual(p.songs.horizontalScrollBar().maximum(),0)
            settings=self.page(SettingsPage);settings.resize(760,560);settings.show();self.app.processEvents()
            self.assertTrue(settings.tabs.isHidden());self.assertIsNotNone(settings.settings_scroll);self.assertLess(settings.save.geometry().bottom(),settings.height())
            micro=self.page(MicroPage);micro.resize(760,560);micro.show();self.app.processEvents()
            self.assertTrue(micro.tabs.isHidden());self.assertLess(micro.calculate.geometry().bottom(),micro.height())

    def test_mouse_events_reach_restored_difficulty_controls(self):
        p=self.page(ChartsPage);p.resize(1100,760);p.show();self.app.processEvents()
        QTest.mouseClick(p.diff_buttons[1],Qt.MouseButton.LeftButton)
        self.assertEqual(p.difficulties.currentData(),'special')
        QTest.mouseClick(p.apply,Qt.MouseButton.LeftButton)
        self.assertIn(('select',359,'special'),self.b.calls)

    def test_design_difficulty_rows_and_extension_clicks(self):
        p=self.page(ChartsPage)
        self.assertEqual(len(p.diff_buttons),2)
        p.diff_buttons[1].click();self.assertEqual(p.difficulties.currentData(),'special')
        p.delay_expand.click();self.assertTrue(p.delay_expand.isChecked())
        p.apply.click();self.assertIn(('select',359,'special'),self.b.calls)
        settings=self.page(SettingsPage);settings.extra_expand.click();self.assertTrue(settings.extra_expand.isChecked())
        settings.fields['delay_ms'].setText('-19');self.assertIn('未保存',settings.dirty.text())
        settings.save.click();self.assertTrue(any(c[0]=='settings' and c[1]['delay_ms']==-19 for c in self.b.calls))

    def test_sensitivity_slider_tracks_draft_without_saving(self):
        p=self.page(SettingsPage)
        self.assertEqual(p.sensitivity_slider.value(),300)
        p.sensitivity_slider.setValue(425)
        self.assertEqual(p.fields['sensitivity'].text(),'0.425')
        self.assertFalse(any(c[0]=='settings' for c in self.b.calls))
        p.fields['sensitivity'].setText('.6');self.assertEqual(p.sensitivity_slider.value(),600)
        p.fields['sensitivity'].setText('invalid');self.assertEqual(p.sensitivity_slider.value(),600)

    def test_settings_refresh_preserves_draft_then_loads_external_save(self):
        p=self.page(SettingsPage);p.fields['delay_ms'].setText('-17');p.refresh()
        self.assertEqual(p.fields['delay_ms'].text(),'-17')
        self.s.settings={'delay_ms':5};p.refresh();self.assertEqual(p.fields['delay_ms'].text(),'5')

    def test_settings_unrelated_updates_preserve_each_draft_but_actual_saved_changes_sync(self):
        saved=dict(tap_hold_ms='45',delay_ms='-24',center='.5',gesture_engine='SSM',backend='scrcpy',
                   source='MuMu 模拟器',serial='emulator-a',region='cn',mumu_sdk=dict(root='C:/MuMu',index='2'))
        self.s.settings=dict(saved);p=self.page(SettingsPage)
        self.assertEqual(p.fields['tap_hold_ms'].text(),'45');self.assertEqual(p.gesture.currentText(),'SSM')
        p.fields['tap_hold_ms'].setText('55');p.fields['delay_ms'].setText('-31');p.fields['center'].setText('.49')
        p.gesture.setCurrentText('标准');p.sdk_index.setText('3');p.sdk_confirm.setChecked(True);p.flags['precise_wait'].setChecked(True)
        self.s.settings={**saved,'song':'570','theme':'深色','tap_hold_ms':45.0,'center':.5};p.refresh()
        self.assertEqual(p.fields['tap_hold_ms'].text(),'55');self.assertEqual(p.fields['delay_ms'].text(),'-31');self.assertEqual(p.fields['center'].text(),'.49')
        self.assertEqual(p.gesture.currentText(),'标准');self.assertEqual(p.sdk_index.text(),'3');self.assertTrue(p.sdk_confirm.isChecked());self.assertTrue(p.flags['precise_wait'].isChecked())
        self.assertEqual(p.theme.currentText(),'深色')
        # A newly saved tap value updates only that field; unrelated edits survive.
        self.s.settings={**self.s.settings,'tap_hold_ms':60};p.refresh()
        self.assertEqual(p.fields['tap_hold_ms'].text(),'60');self.assertEqual(p.fields['delay_ms'].text(),'-31')
        # A different real device revokes SDK approval without deleting its draft.
        self.s.settings={**self.s.settings,'serial':'emulator-b'};p.refresh()
        self.assertFalse(p.sdk_confirm.isChecked());self.assertEqual(p.sdk_index.text(),'3');self.assertEqual(p.fields['center'].text(),'.49')
        p.revert.click();self.assertEqual(p.fields['delay_ms'].text(),'-24');self.assertEqual(p.fields['center'].text(),'0.5');self.assertEqual(p.sdk_index.text(),'2');self.assertEqual(p.gesture.currentText(),'SSM')

    def test_ssm_standard_only_parameters_are_labelled_but_can_be_prepared(self):
        self.s.settings=dict(gesture_engine='SSM',tap_hold_ms=45,slide_head_hold_ms=12,slide_release_ms=22,slide_settle_ms=16)
        p=self.page(SettingsPage)
        for key in ('tap_hold_ms','slide_head_hold_ms','slide_release_ms'):
            self.assertIn('仅标准',p.field_labels[key].text());self.assertTrue(p.fields[key].isEnabled())
            self.assertIn('SSM',p.fields[key].toolTip())
        self.assertIn('标准 / SSM',p.field_labels['slide_settle_ms'].text())
        for condition in ('向彼此靠近','不同终点','一起上甩','其余滑尾保持上游原样'):
            self.assertIn(condition,p.engine_note.text());self.assertIn(condition,p.fields['slide_settle_ms'].toolTip())
        self.assertIn('微操',p.engine_note.text());self.assertIn('JSON',p.engine_note.text());self.assertIn('提前设置',p.engine_note.text())
        p.fields['tap_hold_ms'].setText('50');values=p.values()
        self.assertEqual(values['gesture_engine'],'SSM');self.assertEqual(values['tap_hold_ms'],50)
        self.assertEqual(values['slide_head_hold_ms'],12);self.assertEqual(values['slide_release_ms'],22);self.assertEqual(values['slide_settle_ms'],16)

    def test_settings_real_controls_save_and_restore(self):
        p=self.page(SettingsPage);p.fields['delay_ms'].setText('-24');p.gesture.setCurrentText('SSM');p.flags['precise_wait'].setChecked(True)
        p.save.click();values=[c[1] for c in self.b.calls if c[0]=='settings'][-1]
        self.assertEqual(values['delay_ms'],-24);self.assertEqual(values['gesture_engine'],'SSM');self.assertIs(values['precise_wait'],True)
        p.fields['delay_ms'].setText('not-a-number');before=len(self.b.calls);p.save.click();self.assertEqual(before,len(self.b.calls));self.assertIn('未保存',p.message.text())
        p.revert.click();self.assertEqual(p.fields['delay_ms'].text(),'0')

    def test_settings_sdk_explicit_and_busy(self):
        p=self.page(SettingsPage);p.backend_choice.setCurrentText('mumu_sdk');p.sdk_root.setText('C:/MuMu');p.sdk_index.setText('2');p.sdk_confirm.setChecked(True)
        p.apply_backend.click();self.assertIn(('sdk','C:/MuMu','2',True),self.b.calls);self.assertIn(('backend','mumu_sdk'),self.b.calls)
        self.b.active=True;p.refresh();self.assertFalse(p.save.isEnabled())

    def test_settings_form_sends_binding_with_values_without_partial_configure(self):
        p=self.page(SettingsPage);p.backend_choice.setCurrentText('mumu_sdk');p.sdk_root.setText('C:/MuMu');p.sdk_index.setText('2');p.sdk_confirm.setChecked(True)
        p.save.click()
        self.assertFalse(any(c[0]=='sdk' for c in self.b.calls))
        saved=next(c for c in self.b.calls if c[0]=='settings')
        self.assertEqual(saved[2],{'sdk_binding':dict(root='C:/MuMu',index='2',confirmed=True)})

    def test_tap_hold_range_matches_production_and_is_visible_on_field(self):
        from engine import Options
        p=self.page(SettingsPage);field=p.fields['tap_hold_ms'];validator=field.validator()
        self.assertEqual((validator.bottom(),validator.top()),(25,100))
        self.assertIn('25',field.placeholderText());self.assertIn('100',field.toolTip())
        self.assertEqual(float(field.text()),25)
        for value in (25,45,99.5,100):
            field.setText(str(value));self.assertEqual(p.values()['tap_hold_ms'],value)
            Options(tap_hold_ms=value).validate()
        for value in (10,24.9,100.1,500):
            field.setText(str(value))
            with self.assertRaises(ValueError):p.values()
            with self.assertRaises(ValueError):Options(tap_hold_ms=value).validate()
        field.setText('10');p.save.click();self.assertFalse(any(call[0]=='settings' for call in self.b.calls))

    def add_plan(self,sid=359):
        plan=MicroPlan('p','real plan',sid,'expert',1,[NoteOffset(1,-2.)]);self.s.micro.plans=[plan];return plan

    def test_library_displays_precheck_and_keeps_activation_on_perform(self):
        self.add_plan();p=self.page(MicroPage)
        self.assertIn('-2 / -33.33',p.notes_table.item(0,4).text())
        self.assertFalse(hasattr(p,'toggle'))
        self.s.micro.active='p';self.b.active=True;p.refresh()
        self.assertEqual(p.active_badge.text(),'已启用')
        self.assertFalse(p.delete.isEnabled())

    def test_micro_wrong_song_shows_reason(self):
        self.add_plan(570);p=self.page(MicroPage)
        self.assertIn('其他歌曲',p.checks.text())

    def test_micro_current_song_selection_switch_and_real_row_click(self):
        other=MicroPlan('other','other song',123,'expert',1,[NoteOffset(1,-1)])
        current=self.add_plan();self.s.micro.plans=[other,current]
        p=self.page(MicroPage);p.resize(1100,900);p.show();self.app.processEvents()
        self.assertEqual(p.selected_id,'p');self.assertEqual(p.plans.currentRow(),1)
        rect=p.plans.visualItemRect(p.plans.item(0,0))
        QTest.mouseClick(p.plans.viewport(),Qt.MouseButton.LeftButton,pos=rect.center())
        self.assertEqual(p.selected_id,'other')
        p.refresh();self.assertEqual(p.selected_id,'other')
        self.s.chart=ChartRef(self.b.songs[1],'expert');p.refresh()
        self.assertEqual(p.selected_id,'other')
        self.s.chart=ChartRef(self.b.songs[0],'expert');p.refresh()
        self.assertEqual(p.selected_id,'p')

    def test_library_displays_preview_and_missing_chart_reasons(self):
        plan=self.add_plan();plan.preview=True;p=self.page(MicroPage)
        self.assertIn('预览',p.checks.text())
        plan.preview=False;self.b.chart_notes=lambda *args:[]
        p._notes_cache.clear();p._render_signature=None;p.refresh()
        self.assertIn('缺少',p.checks.text())

    def test_paste_multiline_backslash_saves_actual_target_without_enabling(self):
        p=self.page(MicroPage);d=p.create_paste_dialog();self.widgets.append(d);d.show();self.app.processEvents()
        saved=[]
        def save(plan):saved.append(plan);self.s.micro.plans.append(plan);return True
        self.b.save_micro_plan=save
        d.summary_input.setPlainText('分数 1,234,567'+'\\'+'\n综合力 250000'+'\\'+'\n技能发动次序 3>2>4>1>5>3'+'\\'+'\n-2 @ 1'+'\\')
        QTest.mouseClick(d.save_button,Qt.MouseButton.LeftButton)
        self.assertEqual(len(saved),1);self.assertEqual(saved[0].score,1234567)
        self.assertEqual(saved[0].power,250000);self.assertEqual(saved[0].skill_order,'3>2>4>1>5>3')
        self.assertEqual(saved[0].offsets[0].offset_frames,-2);self.assertIsNone(self.s.micro.active)
        self.assertEqual(p.selected_id,saved[0].id)

    def test_paste_async_prepare_deduplicates_and_closed_dialog_drops_result(self):
        p=self.page(MicroPage);d=p.create_paste_dialog();self.widgets.append(d);d.show();d.summary_input.setPlainText('-2 @ 1')
        pending=[];saved=[]
        self.b.prepare_micro_chart=lambda sid,diff,ready,failed:pending.append((ready,failed)) or True
        self.b.save_micro_plan=lambda plan:saved.append(plan) or True
        d.save_button.click();d.save_button.click();self.assertEqual(len(pending),1)
        self.assertEqual(d.summary_input.toPlainText(),'-2 @ 1');self.assertFalse(d.save_button.isEnabled())
        pending[0][1]('官方数据下载失败');self.assertIn('官方数据下载失败',d.status.text());self.assertTrue(d.save_button.isEnabled())
        d.save_button.click();self.assertEqual(len(pending),2)
        d.reject();pending[1][0]([ChartNote(1,2.,'tap',3)]);self.assertEqual(saved,[])

    def test_paste_async_success_uses_ready_notes_and_failure_keeps_text(self):
        p=self.page(MicroPage);d=p.create_paste_dialog();self.widgets.append(d);d.show();d.summary_input.setPlainText('-2 @ 1')
        pending=[];saved=[]
        self.b.prepare_micro_chart=lambda sid,diff,ready,failed:pending.append(ready) or True
        self.b.save_micro_plan=lambda plan:saved.append(plan) or False
        self.b.micro_error='偏移范围校验拒绝';d.save_button.click();pending[0]([ChartNote(1,2.,'tap',3)])
        self.assertEqual(saved[0].notes_total,1);self.assertIn('偏移范围校验拒绝',d.status.text())
        self.assertEqual(d.summary_input.toPlainText(),'-2 @ 1');self.assertTrue(d.save_button.isEnabled())

    def test_paste_success_keeps_saved_selection_until_store_event_arrives(self):
        self.add_plan();p=self.page(MicroPage);d=p.create_paste_dialog();self.widgets.append(d);d.show();d.summary_input.setPlainText('-2 @ 1')
        saved=[];self.b.save_micro_plan=lambda plan:saved.append(plan) or True
        d.save_button.click();self.assertEqual(p.selected_id,saved[0].id)
        p.refresh();self.assertEqual(p.selected_id,saved[0].id)
        self.s.micro.plans.append(saved[0]);p.refresh()
        self.assertEqual(p.selected_id,saved[0].id);self.assertEqual(p.plans.currentRow(),1)

    def prepare_backend_host(self):
        """Real desktop worker/completion bridge, without initialization or disk writes."""
        import queue
        from ui_backend import DesktopBackend
        class Host:
            prepare_micro_chart=DesktopBackend.prepare_micro_chart
            worker=DesktopBackend.worker
            _poll_completions=DesktopBackend._poll_completions
            active=False
        host=Host();host._closing=False;host._worker_busy=False
        host.book=SimpleNamespace(_online_charts={});host._notes={};host._songs={};host.selected_chart=None
        host.cancel_event=threading.Event();host._completions=queue.Queue()
        host.root=SimpleNamespace(after=lambda *args:None)
        host.log=lambda *args:None;host._catalog_event=lambda:None
        return host

    def test_real_prepare_chart_worker_returns_ready_on_gui_thread_and_keeps_input(self):
        host=self.prepare_backend_host();p=self.page(MicroPage);d=p.create_paste_dialog();self.widgets.append(d)
        content='分数 12345\\\n-2 @ 1\\';d.summary_input.setPlainText(content)
        ready=[];failed=[];workers=[]
        def fetch(*args):workers.append(QThread.currentThread());return Path('isolated-mocked-chart.json')
        def done(notes):ready.append((notes,QThread.currentThread(),d.summary_input.toPlainText()))
        notes=[ChartNote(1,2.,'tap',3)]
        with patch('ui_backend.fetch_chart',side_effect=fetch),patch('ui_micro._chart_source'),patch('ui_micro._official_notes',return_value=notes):
            self.assertTrue(host.prepare_micro_chart(359,'expert',done,failed.append))
            host._worker_thread.join(3);self.assertFalse(host._worker_thread.is_alive())
            self.assertEqual(ready,[]);host._poll_completions()
        self.assertEqual(failed,[]);self.assertEqual(ready,[(notes,self.app.thread(),content)])
        self.assertNotEqual(workers[0],self.app.thread());self.assertEqual(d.summary_input.toPlainText(),content)
        self.assertIn((359,'expert'),host.book._online_charts)

    def test_real_prepare_chart_network_error_returns_failed_on_gui_thread_keeps_input(self):
        host=self.prepare_backend_host();original=host.book;p=self.page(MicroPage)
        # Connect the real async bridge to the paste interaction; no real window is opened.
        self.b.prepare_micro_chart=host.prepare_micro_chart
        d=p.create_paste_dialog();self.widgets.append(d);content='-2 @ 1\\';d.summary_input.setPlainText(content)
        failures=[];base_prepare=self.b.prepare_micro_chart
        def prepare(sid,diff,ready,failed):
            def error(message):failures.append((message,QThread.currentThread()));failed(message)
            return base_prepare(sid,diff,ready,error)
        self.b.prepare_micro_chart=prepare
        with patch('ui_backend.fetch_chart',side_effect=OSError('isolated network unavailable')):
            d.save_button.click();self.assertFalse(d.save_button.isEnabled())
            host._worker_thread.join(3);self.assertFalse(host._worker_thread.is_alive());host._poll_completions()
        self.assertEqual(failures,[('isolated network unavailable',self.app.thread())])
        self.assertEqual(d.summary_input.toPlainText(),content);self.assertTrue(d.save_button.isEnabled())
        self.assertIn('isolated network unavailable',d.status.text());self.assertIs(host.book,original)

    def test_optimizer_request_and_callback_is_gui_thread(self):
        p=self.page(MicroPage);d=OptimizerDialog(p);self.widgets.append(d)
        for i,c in enumerate(d.cards):c.setText(str((i+1)*4))
        d.power.setText('250000');d.order.setText('3,2,4,1,5,3');request=d.request()
        self.assertEqual(request['skill_order_slots'],[3,2,4,1,5]);self.assertEqual(request['team'][2],{'card_id':12,'skill_level':5})
        result=dict(score=1433686,baseline_score=1400000,offsets=[],unit='bestdori_frame_60',semantics='bestdori-83867b14-v1')
        with patch('optimizer_official.calculate',return_value=result):
            d.start_button.click()
            import time
            until=time.monotonic()+3
            while not any(c[0]=='optimizer_saved' for c in self.b.calls) and time.monotonic()<until:self.app.processEvents();time.sleep(.005)
        saved=next(c for c in self.b.calls if c[0]=='optimizer_saved')
        self.assertEqual(saved[2:5],(359,'expert','abc'));self.assertEqual(saved[-1],self.app.thread());self.assertIsNone(self.s.micro.active)
        self.assertIn('未自动启用',d.status.text())

    def test_closed_optimizer_drops_late_result(self):
        p=self.page(MicroPage);d=OptimizerDialog(p);self.widgets.append(d)
        d.reject();d.completed(dict(score=123,offsets=[]))
        self.assertFalse(any(c[0]=='optimizer_saved' for c in self.b.calls))


class OptimizerDialogPresetTests(unittest.TestCase):
    """Focused optimizer-form checks; no product backend, files or devices."""
    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QFontDatabase
        cls.app=QApplication.instance() or QApplication([])
        font=Path('C:/Windows/Fonts/msyh.ttc')
        cls.font_id=QFontDatabase.addApplicationFont(str(font)) if font.exists() else -1

    @classmethod
    def tearDownClass(cls):
        from PySide6.QtGui import QFontDatabase
        if cls.font_id>=0:QFontDatabase.removeApplicationFont(cls.font_id)

    def setUp(self):
        from PySide6.QtWidgets import QWidget
        self.host=QWidget();self.host.s=Store();self.host.b=FakeBackend(self.host.s)
        song=Song(789,'WHAT AN EXPLOSION','RAISE A SUILEN',[Difficulty('expert',28,880,True)])
        self.host.s.chart=ChartRef(song,'expert');self.host.refresh=lambda:None
        self.dialog=OptimizerDialog(self.host)
        self.dialog.setFont(QFont('Microsoft YaHei UI',10))
        for i,card in enumerate(self.dialog.cards):card.setText(str(100+i));self.dialog.levels[i].setValue(i+1)
        self.dialog.power.setText('610840');self.dialog.order.setText('4,1,5,2,3,3');self.dialog.server.setCurrentText('TW')

    def tearDown(self):
        self.dialog.close();self.dialog.deleteLater();self.host.close();self.host.deleteLater();self.app.processEvents()

    def test_conservative_preserves_team_order_and_both_sources_of_note_limits(self):
        import json
        d=self.dialog;d.restrictions={'2':[-.5,.5]}
        d.advanced.setPlainText(json.dumps({'ranges':{'tap':[-8,8]},'restrictions':{'1':[0,.5]},'other':'keep'}))
        before=d.request();d.ap.setChecked(False);d.step.setCurrentText('1');d.conservative_button.click();after=d.request()
        self.assertEqual(len(after['ranges']),10)
        for key,value in after['ranges'].items():self.assertEqual(value,[0,1.5] if key in ('slideTick','slideFlick') else [-1.5,1.5])
        for key in ('team','skill_order_slots','server','total_power','restrictions','song_id','difficulty','chart'):
            self.assertEqual(after[key],before[key])
        self.assertEqual(d.restrictions,{'2':[-.5,.5]});self.assertTrue(after['ap_only']);self.assertEqual(after['step'],.5)
        self.assertNotIn('ranges',json.loads(d.advanced.toPlainText()));self.assertIn('other',d.advanced.toPlainText())
        self.assertIn('本地保守',d.range_summary.text());self.assertIn('官网计分',d.range_summary.text())
        self.assertEqual(self.host.b.calls,[])

    def test_restore_original_custom_keeps_new_note_limits_and_can_begin_new_cycle(self):
        import json
        d=self.dialog;d.ranges={'flick':[-2,2]};d.ap.setChecked(False);d.step.setCurrentText('1')
        d.advanced.setPlainText(json.dumps({'ranges':{'tap':[-1,1]},'restrictions':{'1':[0,1]}}))
        d.conservative_button.click();d.official_button.click()
        self.assertEqual(d.request()['ranges'],{});self.assertEqual(d.request()['restrictions'],{'1':[0,1]})
        d.advanced.setPlainText(json.dumps({'restrictions':{'1':[0,.5]}}));d.custom_button.click()
        restored=d.request();self.assertEqual(restored['ranges'],{'tap':[-1,1]})
        self.assertEqual(restored['restrictions'],{'1':[0,.5]});self.assertFalse(restored['ap_only']);self.assertEqual(restored['step'],1)
        self.assertFalse(d.custom_button.isEnabled());d.ranges={'tap':[-.5,.5]}
        d.conservative_button.click();d.custom_button.click();self.assertEqual(d.request()['ranges'],{'tap':[-.5,.5]})

    def test_type_editor_reads_effective_advanced_range_and_clears_hidden_override(self):
        import json
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog,QComboBox,QDoubleSpinBox,QPushButton
        d=self.dialog;d.restrictions={'2':[-.5,.5]}
        d.advanced.setPlainText(json.dumps({'ranges':{'tap':[-1,1]},'restrictions':{'1':[0,.5]}}))
        seen=[]
        def edit():
            child=next(w for w in d.findChildren(QDialog) if w is not d)
            lo,hi=child.findChildren(QDoubleSpinBox);seen.append((lo.value(),hi.value()))
            hi.setValue(.5);next(w for w in child.findChildren(QPushButton) if w.text()=='添加 / 替换').click()
        QTimer.singleShot(0,edit);d.edit_range_button.click()
        self.assertEqual(seen,[(-1,1)]);self.assertEqual(d.request()['ranges'],{'tap':[-1,.5]})
        self.assertEqual(d.request()['restrictions'],{'1':[0,.5]});self.assertNotIn('ranges',json.loads(d.advanced.toPlainText() or '{}'))
        self.assertEqual(d.restrictions,{'2':[-.5,.5]})
        d.official_button.click()
        def inspect_official():
            child=[w for w in d.findChildren(QDialog) if w.isVisible()][0]
            lo,hi=child.findChildren(QDoubleSpinBox);seen.append((lo.value(),hi.value()))
            child.findChild(QComboBox).setCurrentIndex(7);seen.append((lo.value(),hi.value()));child.reject()
        QTimer.singleShot(0,inspect_official);d.edit_range_button.click()
        self.assertEqual(seen[-2:],[(-3.5,3.5),(0,12.5)])

    def test_invalid_advanced_json_blocks_preset_without_destroying_input(self):
        d=self.dialog
        for text in ('{"ranges":', '[]', '{"ranges":[]}'):
            d.advanced.setPlainText(text);before=dict(d.ranges);d.conservative_button.click()
            self.assertEqual(d.advanced.toPlainText(),text);self.assertEqual(d.ranges,before)
            self.assertIn('未更改范围',d.status.text())
            with self.assertRaises(ValueError):d.request()
        self.assertEqual(self.host.b.calls,[])

    def test_normal_calculation_entry_receives_visible_conservative_parameters(self):
        d=self.dialog;received=[]
        d.conservative_button.click()
        result=dict(score=100,baseline_score=90,offsets=[],unit='bestdori_frame_60',semantics='bestdori-83867b14-v1')
        def calculate(request,*args,**kwargs):received.append(request);return result
        def run(signals,fn):signals.done.emit(fn())
        with patch('optimizer_official.calculate',side_effect=calculate),patch('qt_library_pages.background',side_effect=run):d.start_button.click()
        self.assertEqual(len(received),1);self.assertEqual(received[0]['ranges']['tap'],[-1.5,1.5])
        self.assertEqual(received[0]['skill_order_slots'],[4,1,5,2,3]);self.assertIn('未自动启用',d.status.text())
        self.assertTrue(d.start_button.isEnabled());self.assertIsNone(self.host.s.micro.active)
        self.assertTrue(any(c[0]=='optimizer_saved' for c in self.host.b.calls))

    def test_same_preset_preserves_each_of_the_three_chart_identities(self):
        d=self.dialog
        for sid,title,level,count in ((448,'Invincible Fighter',27,856),(570,'第ゼロ感',25,637),(789,'WHAT AN EXPLOSION',28,880)):
            with self.subTest(song=sid):
                d.chart=ChartRef(Song(sid,title,'Band',[Difficulty('expert',level,count,True)]),'expert')
                d.conservative_button.click();request=d.request()
                self.assertEqual((request['song_id'],request['song_level'],request['difficulty']),(sid,level,'expert'))
                self.assertEqual(request['ranges']['slideFlick'],[0,1.5]);self.assertEqual(request['ranges']['tap'],[-1.5,1.5])
                self.assertEqual(request['team'][0],{'card_id':100,'skill_level':1})

    def test_scroll_keeps_actions_visible_and_presets_fit_compact_window(self):
        d=self.dialog;d.resize(690,740);d.show();self.app.processEvents()
        self.assertTrue(d.start_button.isVisible());self.assertLessEqual(d.start_button.geometry().bottom(),d.height())
        self.assertEqual(d.scroll.horizontalScrollBar().maximum(),0)
        d.scroll.ensureWidgetVisible(d.conservative_button);self.app.processEvents()
        self.assertTrue(d.conservative_button.isVisibleTo(d));self.assertTrue(d.custom_button.isVisibleTo(d))
        d.resize(610,500);self.app.processEvents()
        self.assertEqual(d.scroll.horizontalScrollBar().maximum(),0)
        self.assertLessEqual(d.status.geometry().bottom(),d.start_button.geometry().top())


if __name__=='__main__':unittest.main()
