"""Isolated native-widget coverage for the unified performance page; no devices."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from PySide6.QtCore import Qt,QPoint
from PySide6.QtTest import QTest
from PySide6.QtGui import QFontDatabase,QFont
from PySide6.QtWidgets import QApplication,QLabel,QCheckBox,QPushButton,QScrollArea
from ui.model import Store,DeviceInfo,Difficulty,Song,ChartRef,Phase,RoundResult,Session,LogEntry,JUDGMENTS,ROOMS,MODES
from ui.micro import MicroPlan,NoteOffset
from qt_session_pages import SESSION_PAGES,PerformPage,ResultsPage,DevicePage,LogsPage

class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([]);QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');cls.app.setFont(QFont('Microsoft YaHei',10))
    def setUp(self):
        self.s=Store();self.b=Mock();self.ctx=SimpleNamespace(store=self.s,backend=self.b,go=Mock());self.pages=[]
        self.s.device.status='connected';self.s.device.device=DeviceInfo('emulator-test','MuMu','emulator','1280×720','已连接');self.chart(570)
    def chart(self,sid,diff='expert'):
        self.s.chart=ChartRef(Song(sid,'曲目'+str(sid),'乐队',[Difficulty(diff,25,637,True)]),diff)
    def page(self,kind=PerformPage):
        p=kind(self.ctx);self.pages.append(p);return p
    def tearDown(self):
        for p in self.pages:p.close();p.deleteLater()
    def show(self,p,w=1056,h=671):p.resize(w,h);p.show();self.app.processEvents()
    def click_micro(self,p):
        for area in p.findChildren(QScrollArea):
            if area.widget().isAncestorOf(p.micro_toggle):area.ensureWidgetVisible(p.micro_toggle)
        self.app.processEvents();QTest.mouseClick(p.micro_toggle,Qt.LeftButton,pos=QPoint(8,p.micro_toggle.height()//2))
    def plans(self):
        self.s.micro.plans=[MicroPlan('nine','九项优化',570,'expert',637,[NoteOffset(i,0) for i in range(1,10)]),MicroPlan('safe','保守',570,'expert',637,[NoteOffset(1,0)]),MicroPlan('other','另一首',789,'expert',880,[NoteOffset(1,0)]),MicroPlan('hard','HARD方案',570,'hard',400,[])]
    def test_only_unified_session_pages_are_registered(self):
        import qt_session_pages as module
        self.assertEqual(set(SESSION_PAGES),{'device','perform','results','logs'});self.assertFalse(hasattr(module,'APPage'));self.assertFalse(hasattr(module,'ActivityPage'))
        from qt_device_log_pages import DevicePage as D,LogsPage as L
        self.assertIs(DevicePage,D);self.assertIs(LogsPage,L)
    def test_all_pages_construct_and_refresh_without_starting_work(self):
        for cls in SESSION_PAGES.values():self.page(cls).refresh()
        self.b.start_activity.assert_not_called();self.b.start_perform.assert_not_called();self.b.set_active_micro.assert_not_called();self.b.start_ap_streak.assert_not_called()
    def test_every_perform_edit_is_remembered_without_touching_micro(self):
        p=self.page();p.select_mode('challenge');p.cp_cost.setCurrentText('1600')
        p.cp_count.setValue(3);p.cp_drain.setChecked(True);p.controls['auto_restart'].setChecked(True)
        draft=self.b.save_perform_options.call_args.args[0]
        self.assertEqual((draft['mode'],draft['cp_cost'],draft['activity_count'],draft['activity_drain']),('challenge','1600',3,True))
        self.assertTrue(draft['auto_restart']);self.b.set_active_micro.assert_not_called()
        p.select_mode('coop');p.controls['coop_diff'].setCurrentText('HARD')
        self.assertEqual(self.b.save_perform_options.call_args.args[0]['coop_diff'],'HARD')
        self.b.save_perform_options.reset_mock();p.refresh();self.b.save_perform_options.assert_not_called()

    def test_live_coop_never_reuses_library_selection_and_clears_previous_art(self):
        from PySide6.QtGui import QPixmap,QColor
        class Assets:
            def jacket(self,*args):
                image=QPixmap(66,66);image.fill(QColor('red'));return image
            def banner(self,*args):
                image=QPixmap(320,110);image.fill(QColor('blue'));return image
        self.ctx.assets=Assets();p=self.page();self.assertIsNotNone(p.target.cover.pixmap())
        self.s.options['mode']='coop';self.s.run.kind='perform';self.s.run.mode=next(m.label for m in MODES if m.key=='coop');self.s.run.phase=Phase.PLAYING
        self.s.run.live_status='recognizing';self.s.run.live_chart=None;self.s.run.live_detail='正在读取当前歌曲'
        p.refresh();self.assertIsNone(p.target._chart);self.assertIn('正在识曲',p.target.caption.text())
        self.assertNotIn('曲目570',p.target.caption.text());self.assertTrue(p.target.cover.pixmap() is None or p.target.cover.pixmap().isNull())
        self.assertTrue(p.target.pixmap() is None or p.target.pixmap().isNull())
        self.assertEqual(p.perform_detail.text(),'正在读取当前歌曲')
        self.chart(789,'hard');actual=self.s.chart;self.chart(570)
        self.s.run.live_chart=actual;self.s.run.live_status='recognized';p.refresh()
        self.assertIs(p.target._chart,actual);self.assertIn('#789',p.target.caption.text());self.assertIn('HARD',p.target.caption.text())
        self.assertIn('识别成功',p.perform_phase.text());self.assertFalse(p.target.cover.pixmap().isNull())
        self.s.run.live_status='playing';p.refresh();self.assertIn('演奏中',p.perform_phase.text())
        self.s.run.live_status='waiting';self.s.run.live_chart=None;p.refresh()
        self.assertIn('等待识曲',p.target.caption.text());self.assertNotIn('曲目789',p.target.caption.text())

    def test_live_convoy_terminal_reason_overrides_old_playing_status(self):
        p=self.page();self.s.options['mode']='convoy';self.s.run.kind='perform'
        self.s.run.phase=Phase.ERROR;self.s.run.live_status='playing';self.s.run.live_chart=self.s.chart
        self.s.run.reason='当前歌曲没有可用 HARD 谱面';self.s.run.live_detail='旧的演奏提示';p.refresh()
        self.assertEqual(p.perform_detail.text(),self.s.run.reason)
        self.assertIn(Phase.ERROR.label,p.perform_phase.text());self.assertNotIn('演奏中',p.perform_phase.text())
        self.assertIs(p.target._chart,self.s.run.live_chart)

    def test_finished_other_mode_does_not_become_live_coop_when_tile_changes(self):
        p=self.page();self.s.run.phase=Phase.DONE
        for kind,mode in [('perform',next(m.label for m in MODES if m.key=='single')),('activity','CP')]:
            self.s.run.kind=kind;self.s.run.mode=mode;self.s.run.live_status='';self.s.run.live_chart=None
            p.select_mode('coop');p.refresh();self.assertIs(p.target._chart,self.s.chart)

    def test_live_counter_reports_completed_songs_including_zero(self):
        p=self.page();self.s.run.kind='perform';self.s.run.mode=next(m.label for m in MODES if m.key=='coop')
        self.s.run.phase=Phase.WAITING;self.s.run.live_status='waiting';self.s.run.total=2
        for completed in (0,1):
            self.s.run.round=completed;p.refresh()
            self.assertIn('已完成 %s / 2 首'%completed,p.perform_phase.text())
            self.assertNotIn('第 0',p.perform_phase.text())

    def test_selected_mode_only_sends_its_options(self):
        p=self.page();p.select_mode('practice');p.controls['count'].setValue(2);p.start_run()
        self.b.start_perform.assert_called_once_with('practice',dict(count=2,judgment='AP',speed='高能'));self.ctx.go.assert_not_called()

    def test_cp_optional_safe_restart_is_visible_and_passed_explicitly(self):
        p=self.page();p.select_mode('challenge');p.cp_cost.setCurrentText('400')
        self.assertFalse(p.controls['auto_restart'].isHidden())
        p.controls['auto_restart'].setChecked(True);p.start_run()
        self.b.start_activity.assert_called_once_with('cp_challenge',400,1,True,drain=False,auto_restart=True)
    def test_all_modes_have_direct_start_contract(self):
        p=self.page()
        for m in MODES:
            self.b.start_perform.reset_mock();self.b.start_activity.reset_mock();self.s.device.region=m.region or 'cn';p.select_mode(m.key)
            if m.key=='coop':p.controls['coop_diff'].setCurrentText('EXPERT')
            if m.key=='challenge':p.cp_cost.setCurrentText('400')
            p.start_run()
            if m.key=='challenge':self.b.start_activity.assert_called_once_with('cp_challenge',400,1,True,drain=False)
            else:self.assertEqual(self.b.start_perform.call_args.args[0],m.key)
        self.ctx.go.assert_not_called();self.b.start_ap_streak.assert_not_called()
    def test_cp_has_no_default_no_balance_or_confirmation_and_starts_from_same_page(self):
        p=self.page();self.show(p);p.select_mode('challenge');self.assertEqual(p.cp_cost.currentText(),'');self.assertFalse(p.start.isEnabled())
        self.s.activity_pending=dict(path='historical',cost=800);p.cp_cost.setCurrentText('800');p.cp_count.setValue(2);QTest.mouseClick(p.start,Qt.LeftButton)
        self.b.start_activity.assert_called_once_with('cp_challenge',800,2,True,drain=False);self.ctx.go.assert_not_called()
        self.assertFalse(any('确认消费' in c.text() or '核对' in c.text() or '余额' in c.text() for c in p.findChildren(QCheckBox)))
    def test_jp_cp_formal_entry_preserves_explicit_tier_and_count(self):
        self.s.device.region='jp';p=self.page();p.select_mode('challenge')
        p.cp_cost.setCurrentText('400');p.cp_count.setValue(2);p.start_run()
        self.b.start_activity.assert_called_once_with('cp_challenge',400,2,True,drain=False)
        self.assertEqual(self.s.device.region,'jp')

    def test_cp_continuous_and_finite_drafts_survive_modes_and_refresh(self):
        p=self.page();p.select_mode('challenge');p.cp_cost.setCurrentText('1600');p.cp_count.setValue(3);p.cp_drain.setChecked(True);p.refresh();self.assertFalse(p.cp_count.isEnabled());p.start_run()
        self.b.start_activity.assert_called_with('cp_challenge',1600,0,True,drain=True)
        p.select_mode('coop');p.select_mode('challenge');self.assertEqual((p.cp_cost.currentText(),p.cp_count.value()),('1600',3));self.assertTrue(p.cp_drain.isChecked())
        p.cp_drain.setChecked(False);p.start_run();self.b.start_activity.assert_called_with('cp_challenge',1600,3,True,drain=False)
    def test_cp_rejects_invalid_tier_and_busy_without_backend_work(self):
        p=self.page();p.select_mode('challenge')
        for value in ('','abc','0','-1','1000001'):
            p.cp_cost.setCurrentText(value)
            with self.assertRaises(ValueError):p.start_run()
        p.cp_cost.setCurrentText('200');self.b.active=True;p.refresh();self.assertFalse(p.start.isEnabled());self.assertFalse(p.cp_cost.isEnabled())
        with self.assertRaises(ValueError):p.start_run()
        self.b.start_activity.assert_not_called()
    def test_saved_options_and_unfinished_drafts_survive_refresh(self):
        p=self.page();self.s.options.update(mode='coop',coop_diff='HARD',count='0',judgment=JUDGMENTS[-1],speed='摸鱼',room=ROOMS[-1],cp_cost=400,activity_count=7);p.refresh();p.start_run()
        self.b.start_perform.assert_called_with('coop',dict(count=0,judgment=JUDGMENTS[-1],speed='摸鱼',room=ROOMS[-1],coop_diff='HARD',coop_pick='不指定歌曲',coop_bailout=False,coop_bailout_skill=True,coop_bailout_score=False,coop_bailout_min_score=1500,coop_bailout_short=True,auto_refill=False,refill_method='小火罐',refill_amount=10))
        p.select_mode('mining');p.controls['mining_queue'].setText('789, 570');p.refresh();self.assertEqual(p.controls['mining_queue'].text(),'789, 570')
        p.select_mode('challenge');self.assertEqual((p.cp_cost.currentText(),p.cp_count.value()),('400',7))
    def test_coop_exposes_explicit_difficulty_independent_of_special_chart(self):
        self.chart(570,'special');p=self.page();self.show(p);p.select_mode('coop')
        self.assertFalse(p.controls['coop_diff'].isHidden())
        self.assertFalse(p.start.isEnabled())
        with self.assertRaises(ValueError):p.start_run()
        p.controls['coop_diff'].setCurrentText('HARD');p.refresh();p.start_run()
        self.assertEqual(self.b.start_perform.call_args.args[1]['coop_diff'],'HARD')
        self.assertEqual(self.s.chart.diff,'special')
        self.assertEqual(p.controls['coop_diff'].findText('SPECIAL'),-1)
        p.select_mode('single');p.select_mode('coop');p.refresh()
        self.assertEqual(p.controls['coop_diff'].currentText(),'HARD')

    def test_coop_current_chart_vote_is_explicit_and_preserved(self):
        p=self.page();p.select_mode('coop');p.controls['coop_diff'].setCurrentText('EXPERT')
        p.controls['coop_pick'].setCurrentText('当前谱面');p.refresh();p.start_run()
        self.assertEqual(self.b.start_perform.call_args.args[1]['coop_pick'],'当前谱面')
        p.select_mode('single');p.select_mode('coop');p.refresh()
        self.assertEqual(p.controls['coop_pick'].currentText(),'当前谱面')
        self.s.chart=None;p.refresh()
        with self.assertRaises(ValueError):p.start_run()

    def test_convoy_starts_hard_without_local_chart_from_its_own_tile(self):
        self.s.chart=None
        p=self.page();self.show(p);p.select_mode('convoy')
        self.assertFalse(p.start.isEnabled())
        p.controls['convoy_diff'].setCurrentText('HARD')
        self.assertTrue(p.controls['room'].isHidden())
        self.assertTrue(p.start.isEnabled())
        QTest.mouseClick(p.start,Qt.LeftButton)
        self.b.start_perform.assert_called_once_with('convoy',dict(count=1,judgment='AP',speed='高能',convoy_preset='按当前选曲设置',convoy_diff='HARD',pick='不指定歌曲',auto_song=True))
        p.controls['auto_song'].setChecked(False)
        self.assertFalse(p.start.isEnabled())

    def test_region_phone_and_running_guards(self):
        p=self.page();p.select_mode('versus');self.assertFalse(p.warnings());self.s.device.region='jp';p.select_mode('v5');self.assertTrue(p.warnings());self.s.device.source='安卓手机';p.select_mode('practice');self.assertTrue(p.warnings());self.s.run.phase=Phase.PLAYING;p.refresh();self.assertFalse(p.start.isEnabled());self.assertTrue(p.stop_btn.isEnabled())
    def test_real_tile_and_repair_navigation_buttons(self):
        p=self.page();self.show(p);QTest.mouseClick(p.mode_tiles['convoy'],Qt.LeftButton);self.assertEqual(p.mode.currentData(),'convoy')
        self.s.device.status='disconnected';p.refresh();QTest.mouseClick(p.device_link,Qt.LeftButton);self.ctx.go.assert_called_with('device')
        self.s.device.status='connected';p.select_mode('versus');self.assertFalse(p.region_link.isVisible());self.s.device.region='jp';p.select_mode('v5');QTest.mouseClick(p.region_link,Qt.LeftButton);self.b.set_region.assert_called_once_with('cn')
    def test_micro_exact_chart_match_multiple_named_plans_and_no_auto_enable(self):
        self.plans();p=self.page();self.assertEqual(p.micro_plan.count(),2);self.assertIn('9项',p.micro_plan.itemText(0));self.assertIn('保守',p.micro_plan.itemText(1));self.assertFalse(p.micro_toggle.isChecked())
        self.b.set_active_micro.assert_not_called();self.chart(570,'hard');p.refresh();self.assertEqual(p.micro_plan.currentData(),'hard');self.b.set_active_micro.assert_not_called()
    def test_micro_selection_does_not_enable_and_user_toggle_calls_real_contract(self):
        self.plans();p=self.page();self.show(p);p.micro_plan.setCurrentIndex(1);self.b.set_active_micro.assert_not_called();self.click_micro(p);self.b.set_active_micro.assert_called_once_with('safe')
        self.s.micro.active='safe';p.refresh();self.click_micro(p);self.b.set_active_micro.assert_called_with(None)
    def test_micro_chart_change_never_overwrites_another_songs_active_plan(self):
        self.plans();self.s.micro.active='nine';p=self.page();self.chart(789);p.refresh();self.assertEqual(p.micro_plan.currentData(),'other');self.assertFalse(p.micro_toggle.isChecked());self.assertIn('不应用',p.micro_status.text());self.b.set_active_micro.assert_not_called()
        self.chart(570);p.refresh();self.assertEqual(p.micro_plan.currentData(),'nine');self.assertTrue(p.micro_toggle.isChecked())
    def test_running_micro_can_disable_but_cannot_switch_or_enable(self):
        self.plans();self.s.micro.active='nine';self.s.run.phase=Phase.PLAYING;p=self.page();self.show(p);self.assertFalse(p.micro_plan.isEnabled());self.assertTrue(p.micro_toggle.isEnabled())
        self.click_micro(p);self.b.set_active_micro.assert_called_once_with(None)
        self.s.micro.active=None;p.refresh();self.assertFalse(p.micro_toggle.isEnabled())
    def test_default_micro_prefers_latest_conservative_then_manual_and_enabled(self):
        self.plans();self.s.micro.plans += [MicroPlan('safe-old','保守旧版',570,'expert',637,[],created='2026-01-01'),MicroPlan('safe-new','保守新版',570,'expert',637,[],created='2026-11-15')]
        p=self.page();self.assertEqual(p.micro_plan.currentData(),'safe-new');self.assertFalse(p.micro_toggle.isChecked());self.b.set_active_micro.assert_not_called()
        p.micro_plan.setCurrentIndex(p.micro_plan.findData('nine'));p.refresh();self.assertEqual(p.micro_plan.currentData(),'nine');self.b.set_active_micro.assert_not_called()
        self.s.micro.active='safe-old';p.refresh();self.assertEqual(p.micro_plan.currentData(),'safe-old');self.assertTrue(p.micro_toggle.isChecked())
        self.assertEqual(p.micro_plan.itemText(p.micro_plan.findData('nine')),'九项优化 · 9项偏移')
    def test_enabled_micro_dropdown_switches_backend_before_direct_start_and_stays_checked(self):
        self.plans();self.s.micro.active='nine';self.b.micro_active='nine'
        def activate(plan_id):self.b.micro_active=plan_id;return True
        self.b.set_active_micro.side_effect=activate;p=self.page();self.show(p)
        p.micro_plan.setCurrentIndex(p.micro_plan.findData('safe'))
        self.b.set_active_micro.assert_called_once_with('safe');self.assertEqual(self.b.micro_active,'safe');self.assertTrue(p.micro_toggle.isChecked());self.assertEqual(p.micro_plan.currentData(),'safe')
        started=[];self.b.start_perform.side_effect=lambda *args:started.append(self.b.micro_active);QTest.mouseClick(p.start,Qt.LeftButton);self.assertEqual(started,['safe'])
        self.s.micro.active='safe';p.refresh();self.assertEqual(p.micro_plan.currentData(),'safe');self.assertTrue(p.micro_toggle.isChecked())
    def test_unchecked_plan_choice_and_start_do_not_enable_micro(self):
        self.plans();p=self.page();self.show(p);p.micro_plan.setCurrentIndex(p.micro_plan.findData('nine'));QTest.mouseClick(p.start,Qt.LeftButton)
        self.b.set_active_micro.assert_not_called();self.b.start_perform.assert_called_once();self.assertFalse(p.micro_toggle.isChecked())
    def test_disabling_restored_plan_preserves_selection_for_next_enable(self):
        self.plans();self.s.micro.active='nine'
        p=self.page();self.b.set_active_micro.return_value=True
        self.assertEqual(p.micro_plan.currentData(),'nine')
        for draft in (None,'safe'):
            if draft:p._micro_choices[(570,'expert')]=draft
            p.micro_toggle.click();self.b.set_active_micro.assert_called_with(None)
            self.s.micro.active=None;p.refresh()
            self.assertFalse(p.micro_toggle.isChecked())
            self.assertEqual(p.micro_plan.currentData(),'nine')
            p.micro_toggle.click();self.b.set_active_micro.assert_called_with('nine')
            self.s.micro.active='nine';p.refresh()

    def test_failed_enabled_plan_switch_restores_actual_plan_and_backend_error(self):
        self.plans();self.s.micro.active='nine';self.b.set_active_micro.return_value=False;self.b.micro_error='方案来自预览数据，不能用于正式演出'
        p=self.page();p.micro_plan.setCurrentIndex(p.micro_plan.findData('safe'))
        self.assertEqual(p.micro_plan.currentData(),'nine');self.assertTrue(p.micro_toggle.isChecked());self.assertIn(self.b.micro_error,p.micro_status.text())
    def test_first_enable_failure_is_visible_and_does_not_claim_to_be_enabled(self):
        self.plans();self.b.set_active_micro.return_value=False;self.b.micro_error='谱面哈希不一致'
        p=self.page();self.show(p);self.click_micro(p);self.assertFalse(p.micro_toggle.isChecked());self.assertIn('谱面哈希不一致',p.micro_status.text())
    def test_micro_dropdown_shortens_only_current_chart_prefix_and_preserves_tooltips(self):
        self.s.chart=ChartRef(Song(999,'ANOTHER ENGLISH SONG','band',[Difficulty('expert',27,900,True)]),'expert')
        names=['ANOTHER ENGLISH SONG EXPERT · 8 项保守微操','ANOTHER ENGLISH SONG EXPERT · 旧版 17 项','自定义：保守布局','别的歌 EXPERT · 2 项方案']
        self.s.micro.plans=[MicroPlan(str(i),name,999,'expert',900,[NoteOffset(1,0)]) for i,name in enumerate(names)]
        p=self.page();self.assertEqual(p.micro_plan.itemText(0),'8 项保守微操');self.assertEqual(p.micro_plan.itemText(1),'旧版 17 项');self.assertEqual(p.micro_plan.itemText(2),'自定义：保守布局 · 1项偏移');self.assertEqual(p.micro_plan.itemText(3),names[3])
        for i,name in enumerate(names):self.assertEqual(p.micro_plan.itemData(i,Qt.ToolTipRole),name)
        self.assertEqual(p.micro_plan.toolTip(),p.micro_plan.itemData(p.micro_plan.currentIndex(),Qt.ToolTipRole));self.b.set_active_micro.assert_not_called()
    def test_micro_controls_do_not_shrink_in_common_small_and_large_windows(self):
        from qt_shell import stylesheet
        from ui.theme import PALETTES
        old=self.app.styleSheet();self.addCleanup(self.app.setStyleSheet,old);self.app.setStyleSheet(stylesheet(PALETTES['light']))
        self.plans();self.s.micro.plans[1].name='CURRENT SONG EXPERT · 8 项保守微操';p=self.page()
        for width,height in ((1056,671),(876,571)):
            self.show(p,width,height);self.assertGreaterEqual(p.micro_plan.height(),36);self.assertGreaterEqual(p.micro_link.height(),36)
            self.assertGreaterEqual(p.micro_status.height(),p.micro_status.heightForWidth(p.micro_status.width()))
            for control in (p.micro_toggle,p.start):
                pos=control.mapTo(p,QPoint(0,0));self.assertGreaterEqual(pos.y(),0);self.assertLessEqual(pos.y()+control.height(),height)
    def test_micro_controls_and_start_are_visible_without_scrolling_mode_list(self):
        self.plans();p=self.page();self.show(p)
        for control in (p.micro_plan,p.micro_toggle,p.start):
            pos=control.mapTo(p,QPoint(0,0));self.assertGreaterEqual(pos.y(),0);self.assertLessEqual(pos.y()+control.height(),p.height())
        self.assertIs(p.micro_panel.parentWidget(),p.perform_cards[1]);self.assertFalse(hasattr(p,'micro_disable'))
    def test_skill_order_follows_selected_round_in_result_history(self):
        from dataclasses import replace
        record=dict(status='other',slots=[4,2,5,1,3,3],names=['甲','乙','丙','丁','戊','丁'],
                    score=4451400,best_score=4469051,difference=17651,rank=29,best_orders=['3>2>4>1>5>3'])
        old=RoundResult(1,'12:00','活动演出',789,'WHAT AN EXPLOSION','expert',28,880,ap=False)
        self.s.sessions=[Session('one','演出记录','activity','session',Phase.DONE,
                                 rounds=[old,replace(old,round=2,skill_record=record)])]
        p=self.page(ResultsPage)
        self.assertIn('第 29/120',p.skill_order.text())
        self.assertIn('17,651',p.skill_order.text())
        p.records.selectRow(0)
        self.assertTrue(p.skill_order.isHidden())
        p.records.selectRow(1)
        self.assertIn('3→2→4→1→5→3',p.skill_order.toolTip())

    def test_results_show_scores_without_paid_ledger_or_resume_controls(self):
        r=RoundResult(1,'12:00','activity',570,'title','expert',25,637,perfect=637,great=0,ap=True,cost=400,balance_before=1200,balance_after=800,reconciled=False,note='余额待核对')
        self.s.sessions=[Session('one','演出记录','activity','session',Phase.STOPPED,rounds=[r],resumable=True)]
        p=self.page(ResultsPage);self.assertEqual(p.count_values['perfect'].text(),'637');self.assertFalse(hasattr(p,'resume'));self.assertNotIn('balance',p.result_facts)
        self.assertFalse(any('核对' in b.text() or '续验' in b.text() for b in p.findChildren(QPushButton)));self.assertNotIn('余额',p.result_note.text());self.b.resume_pending.assert_not_called()
    def test_historical_unknown_results_and_screenshot_remain_readable(self):
        r=RoundResult(1,'now','challenge',570,'title','expert',25,None,perfect=None,ap=None,screenshot='result.png');self.s.sessions=[Session('old','旧成绩','ap','old',Phase.STOPPED,rounds=[r])]
        p=self.page(ResultsPage);self.assertEqual(p.records.item(0,2).text(),'未知');self.assertEqual(p.records.item(0,1).text(),'未读取');p.open_shot();self.b.open_path.assert_called_with('result.png');item=p.records.item(0,2);p.refresh();self.assertIs(p.records.item(0,2),item)
    def test_results_preserve_real_cp_tier_and_chart_failure_reasons(self):
        r=RoundResult(1,'now','activity',570,'title','expert',25,None,ap=None,note='曲目核对失败\n最新核对余额 800 CP')
        self.s.sessions=[Session('one','演出记录','activity','session',Phase.ERROR,reason='所选CP档位在当前游戏中不可用',rounds=[r])]
        p=self.page(ResultsPage);self.assertEqual(p.reason.text(),'所选CP档位在当前游戏中不可用');self.assertEqual(p.result_note.text(),'曲目核对失败')
    def test_device_and_log_compatibility(self):
        self.s.device.scanned=[self.s.device.device];p=self.page(DevicePage);p.devices.selectRow(0);p.connect();self.b.connect.assert_called_with('emulator-test','MuMu 模拟器')
        self.s.logs=[LogEntry('12:00','error','失败',detail='证据')];log=self.page(LogsPage);log.records.selectRow(0);log.copy();self.assertIn('证据',self.app.clipboard().text())
    def test_dimensions_button_coverage_and_original_mode_ratio(self):
        from qt_shell import stylesheet
        from ui.theme import PALETTES
        old=self.app.styleSheet();self.addCleanup(self.app.setStyleSheet,old)
        for theme in ('light','dark'):
            self.app.setStyleSheet(stylesheet(PALETTES[theme]));p=self.page();self.show(p);left=p.perform_columns.itemAt(0).widget();right=p.perform_columns.itemAt(1).widget();self.assertTrue(.55<left.width()/float(left.width()+right.width())<.60)
            for mode in ('single','convoy','challenge'):
                p.select_mode(mode);self.app.processEvents();self.assertEqual(p.size().width(),1056);self.assertEqual(p.size().height(),671)
                pos=p.start.mapTo(p,QPoint(0,0));self.assertGreaterEqual(pos.y(),0);self.assertLessEqual(pos.y()+p.start.height(),671)
            self.assertFalse(p.stop_btn.isVisible())
            for tile in p.mode_tiles.values():self.assertEqual(tile.height(),72);self.assertFalse(tile.findChildren(QLabel))
            p.hide()

    def test_running_task_shows_live_refill_on_perform_and_results_pages(self):
        perform=self.page(PerformPage);results=self.page(ResultsPage)
        self.s.options['mode']='coop'
        self.s.run.kind='perform';self.s.run.mode='coop';self.s.run.phase=Phase.PLAYING;self.s.run.live_status='playing'
        self.s.run.refill=dict(boost=0,small_cans=0,large_cans=0,stars=0,pending=None,transactions=[])
        perform.refresh();results.refresh()
        self.assertFalse(perform.perform_refill.isHidden())
        self.assertIn('0 火',perform.perform_refill.text())
        self.assertEqual(results.sessions.itemText(0),'当前记录 · 补 0 火')
        self.assertFalse(results.refill_info.isHidden())
        self.assertIn('0 火',results.refill_info.text())

        # Mid-run confirmed refill + pending refill updates both pages immediately!
        self.s.run.refill=dict(
            boost=20,small_cans=0,large_cans=0,stars=200,
            pending=dict(method='100星石',units=1,boost=10,before=2,started_at='2026-11-25 08:05:10'),
            transactions=[
                dict(method='100星石',units=1,boost=10,before=2,after=12,confirmed_at='2026-11-25 07:45:12'),
                dict(method='100星石',units=1,boost=10,before=1,after=11,confirmed_at='2026-11-25 07:55:20'),
            ],
        )
        perform.refresh();results.refresh()
        self.assertIn('累计 20 火',perform.perform_refill.text())
        self.assertIn('星石 200',perform.perform_refill.text())
        self.assertIn('待核对',perform.perform_refill.text())
        self.assertIn('07:55:20',perform.perform_refill.toolTip())
        self.assertEqual(results.sessions.itemText(0),'当前记录 · 补 20 火（另有一笔待核对）')
        self.assertIn('累计 20 火',results.refill_info.text())
        self.assertIn('2 笔',results.refill_info.text())
        self.assertIn('07:45:12',results.refill_info.toolTip())

    def test_manual_bailout_button_visibility_enablement_and_click(self):
        p=self.page(PerformPage);self.show(p)
        # Idle -> hidden
        self.assertTrue(p.manual_bailout_btn.isHidden())
        # Active CN coop in lobby waiting -> visible but disabled
        self.s.options['mode']='coop';self.s.device.region='cn'
        self.s.run.kind='perform';self.s.run.mode='coop';self.s.run.phase=Phase.WAITING;self.s.run.live_status='waiting'
        p.refresh()
        self.assertFalse(p.manual_bailout_btn.isHidden())
        self.assertFalse(p.manual_bailout_btn.isEnabled())
        self.assertIn('开局后可点',p.manual_bailout_btn.text())
        # Active CN coop playing -> enabled and calls backend.trigger_manual_bailout
        self.s.run.phase=Phase.PLAYING;self.s.run.live_status='playing';p.refresh()
        self.assertTrue(p.manual_bailout_btn.isEnabled())
        self.assertIn('主动跳车',p.manual_bailout_btn.text())
        QTest.mouseClick(p.manual_bailout_btn,Qt.LeftButton)
        self.b.trigger_manual_bailout.assert_called_once()
        # Pending -> disabled with busy caption
        self.s.run.manual_bailout_pending=True;p.refresh()
        self.assertFalse(p.manual_bailout_btn.isEnabled())
        self.assertIn('正在主动跳车',p.manual_bailout_btn.text())
        # JP coop -> hidden
        self.s.device.region='jp';p.refresh()
        self.assertTrue(p.manual_bailout_btn.isHidden())

    def test_refill_review_button_only_visible_when_idle_with_pending_journal(self):
        import json, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            self.b.is_preview=False
            self.b.output_root=tmp
            p=self.page(PerformPage);self.show(p)
            p.select_mode('coop');p.refresh()
            # No pending journal -> hidden!
            self.assertTrue(p.refill_review.isHidden())
            # Pending journal while idle -> visible and enabled (NOT trapped inside hidden perform_live!)
            (Path(tmp)/'补火核对.json').write_text(json.dumps({'pending':[{'file':'a','payment':{'method':'100星石','units':1,'started_at':'08:00:00'}}]}),encoding='utf-8')
            p.refresh()
            self.assertFalse(p.refill_review.isHidden())
            self.assertTrue(p.refill_review.isEnabled())
            # While running -> hidden (zero clutter in running state)
            self.s.run.kind='perform';self.s.run.mode='coop';self.s.run.phase=Phase.PLAYING
            p.refresh()
            self.assertTrue(p.refill_review.isHidden())
            # Legacy per-run pending refill (in sessions list without 补火核对.json) -> visible when idle!
            (Path(tmp)/'补火核对.json').unlink()
            self.s.run.phase=Phase.IDLE
            self.s.sessions=[Session(id='legacy',title='legacy',kind='perform',path=tmp,phase=Phase.STOPPED,refill={'pending':{'method':'小火罐','units':1}})]
            p.refresh()
            self.assertFalse(p.refill_review.isHidden())
            self.assertTrue(p.refill_review.isEnabled())

if __name__=='__main__':unittest.main()
