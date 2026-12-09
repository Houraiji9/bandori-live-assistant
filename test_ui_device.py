"""Backend-contract tests with fake transports. Never connects to Android."""
from pathlib import Path
import sys
import tempfile
import threading
import time
import json
import unittest
from unittest.mock import Mock,patch
from PIL import Image

# Read the actual design model during independent development, without editing
# it. After UI installation, the local production ui package is used normally.
if not (Path(__file__).parent/'ui'/'model.py').is_file():
    sys.path.insert(0,str(Path(__file__).parent.parent/'前端重构'))

from ui.model import DeviceState,Template
from ui_device import DeviceMixin
from vision import Vision
from engine import Cancelled
from game_control import PACKAGES


class Host(DeviceMixin):
    def __init__(self,root):
        self.data_root=root/'data';self.transport_root=root/'vendor';self.output_root=root/'local'
        self.settings={'song':'789','backend':'scrcpy','source':'MuMu 模拟器'}
        self.region='cn';self.active=False;self.cancel_event=threading.Event()
        self.device=self.game=self.vision=None;self.book=Mock()
        self.events=[];self.logs=[];self.jobs=[]
        self.init_devices()
    def emit(self,topic,value):self.events.append((topic,value))
    def log(self,text,level='info'):self.logs.append((level,text))
    def worker(self,name,fn,on_done=None,needs_device=False):
        self.jobs.append((name,needs_device));self.active=True;self.cancel_event.clear()
        try:result=fn()
        finally:self.active=False
        if on_done:on_done(result)


class DeviceMixinTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.host=Host(Path(self.temp.name))
        target=patch('ui_device.resolve_mumu_target',side_effect=lambda root,serial:serial)
        target.start();self.addCleanup(target.stop)
        self.addCleanup(self.host.set_live,False)
        self.image=Image.effect_noise((1280,720),45).convert('RGB')
        self.device=Mock()
        self.device.serial='emulator-test';self.device.phone=False
        self.device.touch_backend='scrcpy';self.device.touch_backend_reason='已校验'
        self.device.frame.return_value=self.image
        self.device._frames=threading.Condition();self.device._sequence=1
        self.device._latest=self.image;self.device._taken=71;self.device.frame_time=555
        self.game=Mock();self.game.package=PACKAGES['cn']
        self.game.current_foreground.return_value=PACKAGES['cn']
    def attach(self):
        self.host.device=self.device;self.host.game=self.game
        self.host.vision=Vision(self.host.data_root,'cn',self.host.output_root/'模板'/'cn')
        self.host._device_frame(self.image)

    def test_sdk_binding_requires_explicit_instance_and_exact_device_package(self):
        self.attach()
        with patch('mumu_touch_backend.verified_sdk'):
            with self.assertRaises(ValueError):self.host.configure_mumu_sdk('root',0,False)
            self.host.configure_mumu_sdk('root',2,True)
        self.host.apply_touch_backend('mumu_sdk')
        self.device.enable_mumu_sdk.assert_called_once_with(str(Path('root').resolve()),2,PACKAGES['cn'])
        self.device.enable_mumu_sdk.reset_mock()
        self.device.serial='another'
        with self.assertRaises(ValueError):self.host.apply_touch_backend('mumu_sdk')
        self.device.enable_mumu_sdk.assert_not_called()

    def test_manual_rescue_queues_each_press_while_run_is_busy_without_recognizing(self):
        self.attach()
        self.host.active=True
        self.host.settings.update(center='.48', gap='.1', touch_y='.75', mode='无选曲')
        entered, resume = threading.Event(), threading.Event()
        def send(lanes, y, *, hold_seconds, cancelled):
            entered.set()
            resume.wait(2)
        self.device.tap_lanes.side_effect=send
        self.host.emergency_tap()
        self.assertTrue(entered.wait(1))
        for _ in range(9): self.host.emergency_tap()
        thread=self.host._rescue_thread
        resume.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.device.tap_lanes.call_count,10)
        for call in self.device.tap_lanes.call_args_list:
            self.assertEqual([round(x, 2) for x in call.args[0]], [.18,.28,.38,.48,.58,.68,.78])
            self.assertEqual(call.args[1], .75)
        self.device.frame.assert_not_called()
        self.assertEqual(self.host.jobs, [])

    def test_manual_rescue_discards_stale_presses_on_stop_or_device_change(self):
        self.attach()
        for action in ('stop','reconnect'):
            with self.subTest(action=action):
                entered, resume = threading.Event(), threading.Event()
                delivered=[]
                def send(lanes,y,*,cancelled,**unused):
                    entered.set()
                    resume.wait(2)
                    if not cancelled(): delivered.append(y)
                self.device.tap_lanes.side_effect=send
                self.host.emergency_tap()
                self.assertTrue(entered.wait(1))
                self.host.emergency_tap()
                thread=self.host._rescue_thread
                if action=='stop':
                    self.host.cancel_rescue()
                else:
                    with self.host._ui_device_lock: self.host._ui_generation+=1
                resume.set()
                thread.join(2)
                self.assertEqual(delivered,[])

    def test_sdk_rejects_background_and_different_package(self):
        self.attach()
        self.host.settings['mumu_sdk']=dict(root='root',index=0,serial=self.device.serial,package=PACKAGES['cn'],confirmed=True)
        self.game.current_foreground.return_value='other.app'
        with self.assertRaises(ValueError):self.host.apply_touch_backend('mumu_sdk')
        self.device.enable_mumu_sdk.assert_not_called()
        self.game.package=PACKAGES['jp']
        with self.assertRaises(ValueError):self.host.apply_touch_backend('mumu_sdk')

    def test_recognized_difficulty_does_not_use_saved_difficulty_or_change_mode(self):
        self.attach();self.host.select_chart=Mock()
        self.host.settings.update(diff='special',mode='单曲')
        self.host.vision.recognize_selected_chart=Mock(return_value=dict(song_id=570,difficulty='expert',level=25,mode='challenge'))
        self.host.recognize_current_chart()
        self.host.select_chart.assert_called_once_with(570,'expert')
        intents=[value for topic,value in self.host.events if topic=='chart_recognized']
        self.assertEqual(len(intents),1);self.assertEqual((intents[0]['song_id'],intents[0]['difficulty']),(570,'expert'))
        self.assertTrue(intents[0]['revision'])
        self.assertEqual(self.host.settings['mode'],'单曲')
        self.device.tap.assert_not_called();self.device.touch.assert_not_called()

    def test_recognition_refuses_unknown_and_background_without_selecting(self):
        self.attach();self.host.select_chart=Mock()
        self.host.vision.recognize_selected_chart=Mock(return_value=None)
        with self.assertRaises(ValueError):self.host.recognize_current_chart()
        self.host.select_chart.assert_not_called()
        self.assertFalse(any(topic=='chart_recognized' for topic,value in self.host.events))
        self.game.current_foreground.return_value='other.app'
        with self.assertRaises(ValueError):self.host.recognize_current_chart()
        self.host.select_chart.assert_not_called()

    def test_recognition_does_not_emit_focus_when_selection_is_rejected(self):
        self.attach();self.host.select_chart=Mock(return_value=False)
        self.host.vision.recognize_selected_chart=Mock(return_value=dict(song_id=570,difficulty='expert',level=25,mode='challenge'))
        self.host.recognize_current_chart()
        self.assertFalse(any(topic=='chart_recognized' for topic,value in self.host.events))

    def test_conflict_message_visible_without_switch_and_next_frame_not_sticky(self):
        self.attach();self.host.select_chart=Mock(return_value=True);frames=[]
        def recognize(image,book,region=None,diagnostics=None):
            frames.append(diagnostics)
            if len(frames)==1:
                diagnostics.update(code='selected_title_jacket_conflict',screen_titles=['bravo'],screen_song_ids=[456],jacket_songs=[dict(song_id=123,title='alpha')])
                return None
            if len(frames)==2:return None
            return dict(song_id=570,difficulty='expert',level=25,mode='challenge')
        self.host.vision.recognize_selected_chart=Mock(side_effect=recognize)
        with self.assertRaisesRegex(ValueError,'画面高亮曲名.*bravo.*本地曲绘.*alpha'):
            self.host.recognize_current_chart()
        message=self.host._ui_device_state.message
        self.assertIn('手动选择',message);self.assertIn('已拒绝自动切曲',message)
        self.host.select_chart.assert_not_called()
        self.assertFalse(any(topic=='chart_recognized' for topic,value in self.host.events))
        with self.assertRaisesRegex(ValueError,'未能同时确认'):self.host.recognize_current_chart()
        self.assertNotIn('证据冲突',self.host._ui_device_state.message);self.assertEqual(frames[1],{})
        self.host.recognize_current_chart();self.host.select_chart.assert_called_once_with(570,'expert')
        self.assertIn('已识别 #570',self.host._ui_device_state.message)
        self.assertIsNot(frames[0],frames[1]);self.assertIsNot(frames[1],frames[2])
        self.device.tap.assert_not_called();self.device.touch.assert_not_called()

    def test_contract_model_events_and_scan_source_filter(self):
        self.assertIsInstance(self.host.events[0][1],DeviceState)
        with patch('ui_device.Device.scan',return_value=['USB-device','emulator-5554','127.0.0.1:16384']):
            self.host.scan('MuMu 模拟器')
            self.assertEqual([x.serial for x in self.host._ui_device_state.scanned],
                             ['emulator-5554','127.0.0.1:16384'])
            self.host.scan('安卓手机')
            self.assertEqual([x.serial for x in self.host._ui_device_state.scanned],['USB-device'])

    def test_connect_and_disconnect_keep_real_backend_and_close(self):
        self.host.settings['backend']='minitouch'
        # Simulate an honest fallback, never display an unselected backend as active.
        with patch('ui_device.Device',return_value=self.device),patch('ui_device.GameControl',return_value=self.game):
            self.host.connect('emulator-test','MuMu 模拟器')
        self.device.auto_minitouch.assert_called_once()
        self.assertEqual(self.host._ui_device_state.touch,'scrcpy')
        self.assertEqual(self.host.source,'MuMu 模拟器')
        saved=json.loads((self.host.output_root/'settings.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['source'],'MuMu 模拟器')
        self.assertEqual(saved['serial'],'emulator-test')
        self.assertEqual(saved['backend'],'scrcpy')
        self.assertEqual(self.host.screen_size(),(1280,720))
        self.host.disconnect()
        self.device.close.assert_called_once()
        self.assertIsNone(self.host.device)
        self.assertEqual(self.host.events[-1],('frame',None))

    def test_close_during_connect_cannot_publish_or_leak_late_channel(self):
        self.device.open.side_effect=self.host.shutdown_devices
        with patch('ui_device.Device',return_value=self.device),patch('ui_device.GameControl',return_value=self.game):
            with self.assertRaises(Cancelled):self.host.connect('emulator-test','MuMu 模拟器')
        self.device.close.assert_called_once()
        self.assertIsNone(self.host.device)
        self.assertTrue(self.host._ui_device_closing)

    def test_busy_rejects_manual_input_backend_and_disconnect(self):
        self.attach();self.host.active=True
        self.host.tap(100,100);self.host.drag(100,100,200,200,100)
        self.host.disconnect();self.host.apply_touch_backend('minitouch')
        self.device.tap.assert_not_called();self.device.touch.assert_not_called()
        self.device.close.assert_not_called();self.device.auto_minitouch.assert_not_called()

    def test_pixel_tap_and_drag_release_even_on_cancel(self):
        self.attach();self.host.tap(640,360)
        self.device.tap.assert_called_once_with(.5,.5)
        self.host.drag(0,0,1280,720,30)
        self.assertEqual(self.device.touch.call_args.args,('up',0,1.,1.))
        self.assertEqual(self.device.release.call_count,2)
        self.device.reset_mock()
        cancelled=Mock();cancelled.is_set.return_value=False;cancelled.wait.return_value=True
        self.host.cancel_event=cancelled
        with self.assertRaises(Cancelled):self.host.drag(0,0,100,100,100)
        self.device.release.assert_called_once()
        with self.assertRaises(ValueError):self.host.tap(-1,0)

    def test_live_preview_shares_frame_without_consuming_playback_cursor(self):
        self.attach();before=len(self.host.events);self.host.active=True
        self.host.set_live(True);threading.Event().wait(.20)
        self.assertEqual(len(self.host.events),before)
        self.host.active=False
        end=time.perf_counter()+.5
        while len(self.host.events)==before and time.perf_counter()<end:threading.Event().wait(.02)
        self.host.set_live(False)
        self.assertGreater(len(self.host.events),before)
        self.assertEqual(self.device._taken,71);self.assertEqual(self.device.frame_time,555)
        self.device.frame_fast.assert_not_called();self.device.frame.assert_not_called()
        self.assertIsInstance(self.host.events[-1][1],Image.Image)

    def test_pixel_xywh_calibration_and_template_recording(self):
        self.attach()
        self.host.set_content_region((100,50,300,200))
        self.assertEqual(self.host.content_region(),(100,50,300,200))
        self.assertIn('cn',json.loads((self.host.output_root/'settings.json').read_text(encoding='utf-8'))['content_regions'])
        self.host.reset_content_region()
        self.assertEqual(self.host.content_region(),(0,0,1280,720))
        self.host.record_template('按钮','暂停',(100,50,300,200),'cn')
        self.host.record_template('歌曲识别区','选曲曲名',(200,200,200,100),'cn')
        templates=next(value for topic,value in reversed(self.host.events) if topic=='templates')
        self.assertTrue(all(isinstance(item,Template) for item in templates))
        self.assertTrue(any(t.name=='暂停' and t.rect==(100,50,300,200) for t in templates))
        self.assertTrue((self.host.output_root/'模板/cn/songs/789.png').exists())
        self.assertEqual(set(self.host.asset_dirs()),{'game_data','user'})

    def test_region_selection_never_launches_and_explicit_launch_uses_game_control(self):
        self.attach();self.host.set_region('jp')
        self.game.set_region.assert_called_once_with('jp')
        self.game.switch_region.assert_not_called()
        self.assertEqual(self.host.region,'jp')
        self.assertEqual(json.loads((self.host.output_root/'settings.json').read_text(encoding='utf-8'))['region'],'jp')
        self.host.launch_game('cn')
        self.game.switch_region.assert_called_once_with('cn',launch=True)

    def launch_game_control(self,foreground='other.app',failure=None):
        from game_control import GameControl,DeviceError
        with patch('game_control._assets',return_value=('offline-adb',None)):
            game=GameControl(self.host.transport_root,'offline','cn')
        def adb(*args,**kwargs):
            if args[:3]==('shell','pm','list'):return 'package:'+game.package
            if args[:4]==('shell','cmd','package','resolve-activity'):return game.package+'/.Main'
            if args[:3]==('shell','am','start'):
                if failure:return 'Error: '+failure
                return 'Starting: Intent'
            if args[:3]==('shell','dumpsys','activity'):
                if isinstance(foreground,Exception):raise foreground
                return 'mResumedActivity: ActivityRecord{1 u0 '+foreground+'/.Main t1}'
            raise AssertionError(args)
        game._adb=Mock(side_effect=adb);self.host.game=game
        return game

    def test_failed_launch_restores_target_and_does_not_persist_requested_region(self):
        self.attach();self.host.settings['region']='cn';self.host._device_persist()
        before=(self.host.output_root/'settings.json').read_bytes();vision=self.host.vision
        game=self.launch_game_control(failure='requested activity could not start')
        with self.assertRaisesRegex(RuntimeError,'启动游戏失败'):self.host.launch_game('jp')
        self.assertEqual(game.region,'cn');self.assertEqual(self.host.region,'cn');self.assertIs(self.host.vision,vision)
        self.assertEqual((self.host.output_root/'settings.json').read_bytes(),before)
        self.assertFalse(any(topic=='device' and value.region=='jp' for topic,value in self.host.events))

    def test_accepted_cold_launch_applies_target_separately_from_actual_foreground(self):
        for foreground,expected,actual in [('other.app','not_running',None),(PACKAGES['cn'],'background','cn')]:
            with self.subTest(foreground=foreground):
                self.attach();self.host.region='cn';game=self.launch_game_control(foreground)
                self.host.launch_game('jp')
                self.assertEqual((game.region,self.host.region,self.host.settings['region']),('jp','jp','jp'))
                self.assertEqual(self.host._ui_device_state.game,expected);self.assertEqual(self.host._ui_device_state.game_region,actual)
                self.assertEqual(json.loads((self.host.output_root/'settings.json').read_text(encoding='utf8'))['region'],'jp')

    def test_accepted_launch_with_failed_foreground_query_is_unknown_not_failed_switch(self):
        from device import DeviceError
        self.attach();game=self.launch_game_control(DeviceError('query temporarily unavailable'))
        self.host.launch_game('jp')
        self.assertEqual((game.region,self.host.region),('jp','jp'));self.assertEqual(self.host._ui_device_state.game,'unknown')
        self.assertIsNone(self.host._ui_device_state.game_region);self.assertTrue(any(level=='warn' for level,_ in self.host.logs))

    def test_no_real_published_frame_blocks_tap_drag_and_record(self):
        self.host.device=self.device
        for action in (lambda:self.host.tap(100,100),lambda:self.host.drag(100,100,200,200,100),
                       lambda:self.host.record_template('按钮','测试',(0,0,100,100),'cn')):
            with self.assertRaises(ValueError):action()
        self.assertEqual(self.host.jobs,[])
        self.device.tap.assert_not_called();self.device.touch.assert_not_called()

    def test_connect_disconnect_clear_old_image_and_reject_late_old_publish(self):
        self.attach();old=self.device;new=Mock()
        new.serial='new-device';new.touch_backend='scrcpy';new.touch_backend_reason='standard'
        new.frame.return_value=Image.new('RGB',(1600,900))
        old_generation=self.host._ui_generation
        def opening():
            self.assertIsNone(self.host._ui_image)
            self.assertEqual(self.host.events[-1],('frame',None))
            with self.assertRaises(ValueError):self.host.tap(100,100)
        new.open.side_effect=opening
        with patch('ui_device.Device',return_value=new),patch('ui_device.GameControl',return_value=self.game):
            self.host.connect('new-device','MuMu 模拟器')
        self.assertEqual(self.host.screen_size(),(1600,900))
        count=len(self.host.events)
        self.host._device_frame(self.image,device=old,generation=old_generation)
        self.assertEqual(len(self.host.events),count)
        self.assertEqual(self.host.screen_size(),(1600,900))
        self.host.disconnect()
        self.assertIsNone(self.host._ui_image)
        self.assertIsNone(self.host._ui_image_device)
        with self.assertRaises(ValueError):self.host.drag(0,0,100,100,100)

    def test_queued_manual_action_refuses_replacement_device_generation(self):
        for kind in ('tap','drag','record'):
            self.attach();queued=[]
            def defer(name,fn,on_done=None,needs_device=False):queued.append(fn)
            self.host.worker=defer
            if kind=='tap':self.host.tap(100,100)
            elif kind=='drag':self.host.drag(100,100,200,200,100)
            else:self.host.record_template('按钮','测试',(0,0,100,100),'cn')
            replacement=Mock()
            self.host.device=replacement;self.host._ui_generation+=1
            self.host._device_frame(Image.new('RGB',(1280,720)))
            with self.assertRaises(ValueError):queued[0]()
            replacement.tap.assert_not_called();replacement.touch.assert_not_called()
            self.assertFalse((self.host.output_root/'模板/cn/buttons/测试.png').exists())


if __name__=='__main__':unittest.main()
