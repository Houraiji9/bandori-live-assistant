import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from chart_delays import load,save_one
from songbook import SongBook,ChartError
from ui_backend import DesktopBackend
from ui.pages.charts import ChartsPage


class ChartDelayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/'local/单曲偏移.json'
        self.base=self.root/'data';self.base.mkdir()
        (self.base/'all.5.json').write_text(json.dumps({'1':{'difficulty':{'3':{'playLevel':28},'4':{'playLevel':30}}},'2':{'difficulty':{'3':{'playLevel':27}}}}))
        (self.base/'assets/star/forassetbundle/startapp/musicscore').mkdir(parents=True)
        self.overlay=self.root/'local/曲库'

    def book(self):return SongBook(self.base,self.overlay)

    def test_default_zero_without_creating_file(self):
        b=self.book()
        for region in ('cn','jp'):
            for sid,diff in ((1,'expert'),(1,'special'),(2,'expert')):
                self.assertEqual(b.chart_delay_ms(sid,diff,region),0.)
        self.assertFalse(self.path.exists())

    def test_region_song_difficulty_and_reset_are_independent(self):
        for sid,diff,region,ms in [(1,'expert','cn',12.5),(1,'special','cn',-9),(1,'expert','jp',23),(2,'expert','cn',4)]:
            save_one(self.path,sid,diff,region,ms)
        b=self.book()
        self.assertEqual(b.chart_delay_ms(1,'expert','cn'),12.5)
        self.assertEqual(b.chart_delay_ms(1,'special','cn'),-9)
        self.assertEqual(b.chart_delay_ms(1,'expert','jp'),23)
        save_one(self.path,1,'expert','cn',0)
        updated=b.with_chart_delay_file(self.path)
        self.assertEqual(updated.chart_delay_ms(1,'expert','cn'),0)
        self.assertEqual(updated.chart_delay_ms(1,'special','cn'),-9)
        self.assertEqual(updated.chart_delay_ms(1,'expert','jp'),23)
        self.assertEqual(updated.chart_delay_ms(2,'expert','cn'),4)
        self.assertEqual(b.chart_delay_ms(1,'expert','cn'),12.5)

    def test_snapshot_getter_does_not_read_disk_or_change_when_file_changes(self):
        save_one(self.path,1,'expert','cn',7)
        original=self.book();running=original.with_chart_delay_snapshot()
        save_one(self.path,1,'expert','cn',19)
        updated=original.with_chart_delay_file(self.path)
        with patch.object(Path,'read_text',side_effect=AssertionError('Runtime getter must not do I/O')):
            self.assertEqual(running.chart_delay_ms(1,'expert','cn'),7)
            self.assertEqual(original.chart_delay_ms(1,'expert','cn'),7)
            self.assertEqual(updated.chart_delay_ms(1,'expert','cn'),19)

    def test_invalid_input_or_existing_corruption_never_overwrites(self):
        save_one(self.path,1,'expert','cn',2);before=self.path.read_bytes()
        for number in (True,float('nan'),float('inf'),1001,'12'):
            with self.subTest(number=number),self.assertRaises(ValueError):save_one(self.path,1,'expert','cn',number)
        self.assertEqual(before,self.path.read_bytes())
        self.path.write_text('{"schema":1,"schema":1}',encoding='utf8')
        corrupt=self.path.read_bytes()
        with self.assertRaises(ValueError):save_one(self.path,1,'expert','cn',0)
        self.assertEqual(self.path.read_bytes(),corrupt)
        with self.assertRaises(ChartError):self.book().chart_delay_ms(1,'expert','cn')

    def test_failed_atomic_replace_keeps_old_file_and_cleans_temporary(self):
        save_one(self.path,1,'expert','cn',2);before=self.path.read_bytes()
        with patch('chart_delays.os.replace',side_effect=OSError('offline injected failure')):
            with self.assertRaises(OSError):save_one(self.path,1,'expert','cn',5)
        self.assertEqual(before,self.path.read_bytes())
        self.assertEqual([p.name for p in self.path.parent.iterdir()],[self.path.name])

    def test_backend_save_replaces_book_keeps_running_snapshot_and_global_settings(self):
        b=DesktopBackend.__new__(DesktopBackend)
        b._worker_busy=False;b.run_active=False;b.region='cn';b.book=self.book();b.output_root=self.path.parent
        b.settings={'delay_ms':-24,'diff':'expert'};b.log=Mock();b.emit=Mock()
        def immediate(name,fn,on_done):on_done(fn());return True
        b.worker=immediate
        running=b.book
        self.assertTrue(b.set_chart_delay_ms(1,'expert',6.5))
        self.assertEqual(running.chart_delay_ms(1,'expert','cn'),0)
        self.assertEqual(b.chart_delay_ms(1,'expert'),6.5)
        self.assertEqual(b.settings,{'delay_ms':-24,'diff':'expert'})
        before=self.path.read_bytes();b.run_active=True
        self.assertFalse(b.set_chart_delay_ms(1,'expert',99))
        self.assertEqual(self.path.read_bytes(),before)
        b.run_active=False;b.set_chart_delay_ms(1,'expert',0.)
        self.assertEqual(b.chart_delay_ms(1,'expert'),0)

    def test_schema_unit_duplicate_and_bounds_rejected(self):
        self.path.parent.mkdir(parents=True)
        entry=dict(region='cn',song_id=1,difficulty='expert',delay_ms=2)
        data=dict(schema=1,unit='milliseconds',sign='positive_delays',entries=[entry,entry])
        self.path.write_text(json.dumps(data));
        with self.assertRaises(ValueError):load(self.path)
        data['entries']=[entry];data['unit']='bestdori_frame_60';self.path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):load(self.path)


class ChartDelayControlTests(unittest.TestCase):
    def test_controls_track_selected_difficulty_region_and_running_state(self):
        page=ChartsPage.__new__(ChartsPage)
        page.sel_song=SimpleNamespace(id=1,diff=lambda diff:SimpleNamespace(local=True));page.sel_diff='expert'
        page.b=SimpleNamespace(region='cn',active=False,chart_delay_ms=lambda sid,diff:12 if diff=='expert' else -4,set_chart_delay_ms=Mock(),log=Mock())
        page.s=SimpleNamespace(device=SimpleNamespace(region='cn'),run=SimpleNamespace(phase=SimpleNamespace(active=False)))
        for name in ('delay_target','delay_entry','delay_save','delay_zero','delay_help','delay_var'):setattr(page,name,Mock())
        page._render_delay();page.delay_var.set.assert_called_with('12');page.delay_entry.configure.assert_called_with(state='normal')
        page.sel_diff='special';page.b.region='jp';page._render_delay()
        page.delay_var.set.assert_called_with('-4')
        self.assertIn('日服',page.delay_target.configure.call_args.kwargs['text'])
        self.assertIn('SPECIAL',page.delay_target.configure.call_args.kwargs['text'])
        page._save_delay(0.);page.b.set_chart_delay_ms.assert_called_with(1,'special',0.)
        page.s.run.phase.active=True;page._render_delay()
        page.delay_entry.configure.assert_called_with(state='disabled');page.delay_save.set_enabled.assert_called_with(False)


if __name__=='__main__':unittest.main()
