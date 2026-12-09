"""Production backend settings transaction and import identity. No device I/O."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch,Mock

from ui_backend import DesktopBackend
from ui_device import DeviceMixin
from ui.model import Song,Difficulty,ChartRef
from game_control import PACKAGES


class SettingsHost(DeviceMixin):
    active=False
    save_perform_options=DesktopBackend.save_perform_options
    save_settings=DesktopBackend.save_settings
    runs_options=DesktopBackend.runs_options
    _save=DesktopBackend._save
    import_chart=DesktopBackend.import_chart
    def __init__(self):
        self.settings={'tap_hold_ms':45,'backend':'scrcpy'};self.region='cn';self.selected_chart=None
        self.device=SimpleNamespace(phone=False,serial='emulator-5554');self.game=SimpleNamespace(package=PACKAGES['cn'])
        self.messages=[];self.events=[];self.jobs=[];self._songs={}
    def log(self,*args):self.messages.append(args)
    def emit(self,*args):self.events.append(args)
    def worker(self,name,fn,on_done=None):self.jobs.append(fn);return True
    def _reload_catalog(self,*args):pass


class AtomicSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'settings.json';self.host=SettingsHost()
        self.original=copy.deepcopy(self.host.settings);self.path.write_text(json.dumps(self.original),encoding='utf8')
        self.binding=dict(root=self.temp.name,index='2',confirmed=True)
        patcher=patch('ui_backend.SETTINGS',self.path);patcher.start();self.addCleanup(patcher.stop)

    def test_perform_draft_preserves_settings_and_does_not_toggle_micro(self):
        self.host.settings.update(micro_active='existing',mumu_sdk={'confirmed':True},custom='keep')
        before=copy.deepcopy(self.host.settings)
        draft={'mode':'challenge','cp_cost':'1600','activity_count':3,'activity_drain':True,
               'coop_diff':'HARD','coop_pick':'当前谱面','count':0,'auto_song':False,'micro_active':'bad'}
        self.assertTrue(self.host.save_perform_options(draft))
        saved=json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual({k:saved[k] for k in before},before)
        self.assertNotIn('micro_active',saved['perform_options'])
        self.assertEqual(saved['perform_options']['cp_cost'],'1600')
        self.assertEqual(self.host.events,[])
        with patch.object(self.host,'_save',side_effect=OSError('disk unavailable')):
            previous=copy.deepcopy(self.host.settings)
            self.assertFalse(self.host.save_perform_options({'mode':'single'}))
            self.assertEqual(self.host.settings,previous)

    def test_bad_tap_hold_cannot_leave_partial_sdk_binding(self):
        with patch('mumu_touch_backend.verified_sdk') as verify:
            result=self.host.save_settings({'backend':'mumu_sdk','tap_hold_ms':10},sdk_binding=self.binding)
        self.assertIs(result,False);verify.assert_not_called()
        self.assertEqual(self.host.settings,self.original);self.assertEqual(json.loads(self.path.read_text()),self.original)
        self.assertEqual(self.host.events,[])

    def test_good_settings_and_binding_commit_together_once(self):
        import os
        with patch('mumu_touch_backend.verified_sdk'),patch('ui_backend.os.replace',wraps=os.replace) as replace:
            result=self.host.save_settings({'backend':'mumu_sdk','tap_hold_ms':50},sdk_binding=self.binding)
        self.assertIs(result,True);self.assertEqual(replace.call_count,1)
        disk=json.loads(self.path.read_text());self.assertEqual(disk,self.host.settings)
        self.assertEqual(disk['tap_hold_ms'],50);self.assertEqual(disk['mumu_sdk']['serial'],'emulator-5554');self.assertEqual(disk['mumu_sdk']['index'],2)

    def test_disk_failure_keeps_old_settings_and_binding(self):
        with patch('mumu_touch_backend.verified_sdk'),patch('ui_backend.os.replace',side_effect=OSError('disk failure')):
            result=self.host.save_settings({'backend':'mumu_sdk','tap_hold_ms':50},sdk_binding=self.binding)
        self.assertIs(result,False);self.assertEqual(self.host.settings,self.original)
        self.assertEqual(json.loads(self.path.read_text()),self.original);self.assertEqual(self.host.events,[])

    def test_import_target_is_captured_even_when_performance_selection_changes(self):
        current=Song(359,'current','band',[Difficulty('expert',28,999,True)])
        target=Song(123,'list target','band',[Difficulty('special',30,None,False)])
        self.host._songs={359:current,123:target};self.host.selected_chart=ChartRef(current,'expert')
        self.assertTrue(self.host.import_chart('chosen.ssmc',123,'special'))
        self.host.selected_chart=None
        with patch('ui_backend.read_external') as read:
            self.host.jobs[0]()
        self.assertEqual(read.call_args.args[1:],(123,'special',Path('chosen.ssmc')))


if __name__=='__main__':unittest.main()
