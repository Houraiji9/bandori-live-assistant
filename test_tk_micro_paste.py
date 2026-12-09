"""Isolated Tk dialog save callbacks: no Tk window, transport, or network."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock
from ui.pages.micro import PasteDialog
from ui.micro import NoteOffset


class PasteSaveTest(unittest.TestCase):
    def dialog(self, asynchronous=True):
        chart=NS(song=NS(id=448),diff='expert')
        backend=NS(save_micro_plan=Mock(return_value=True),chart_notes=Mock(return_value=[1,2]))
        if asynchronous:backend.prepare_micro_chart=Mock(return_value=True)
        d=object.__new__(PasteDialog)
        d.page=NS(s=NS(chart=chart),b=backend,sel_plan=None)
        d.t=NS(c={'warning':'red','text2':'gray'});d._pending=False;d._open=True
        d.parsed=([NoteOffset(1,1.5)],{});d.name=NS(get=lambda:'imported');d.save=NS(set_enabled=Mock());d.result=NS(configure=Mock())
        def close():d._open=False
        d.destroy=Mock(side_effect=close)
        return d,backend

    def test_async_wait_then_save_exact_prepared_notes(self):
        d,b=self.dialog();d._save();d._save()
        self.assertEqual(b.prepare_micro_chart.call_count,1);b.save_micro_plan.assert_not_called()
        success=b.prepare_micro_chart.call_args.args[2]
        d.parsed=([NoteOffset(2,2)],{})
        success([1,2,3]);plan=b.save_micro_plan.call_args.args[0]
        self.assertEqual(plan.notes_total,3);self.assertEqual(plan.offsets[0].index,1);d.destroy.assert_called_once()

    def test_failure_retains_input_allows_retry_ignores_old_callback(self):
        d,b=self.dialog();original=d.parsed;d._save();old=b.prepare_micro_chart.call_args.args
        old[3]('offline');self.assertIs(d.parsed,original);self.assertFalse(d._pending);d.destroy.assert_not_called()
        d._save();old[2]([1]);b.save_micro_plan.assert_not_called()
        b.prepare_micro_chart.call_args.args[2]([1,2]);b.save_micro_plan.assert_called_once()

    def test_close_ignores_success_and_failure(self):
        d,b=self.dialog();d._save();args=b.prepare_micro_chart.call_args.args;d.destroy()
        args[2]([1]);args[3]('closed');b.save_micro_plan.assert_not_called()

    def test_rejected_request_and_save_failure_retry(self):
        d,b=self.dialog();b.prepare_micro_chart.return_value=False;d._save();self.assertFalse(d._pending)
        b.prepare_micro_chart.return_value=True;d._save();b.save_micro_plan.return_value=False
        b.prepare_micro_chart.call_args.args[2]([1]);self.assertFalse(d._pending);d.destroy.assert_not_called()

    def test_preview_without_prepare_and_changed_target(self):
        d,b=self.dialog(False);d._save();b.chart_notes.assert_called_once_with(448,'expert');d.destroy.assert_called_once()
        d,b=self.dialog();d._save();d.page.s.chart=NS(song=NS(id=570),diff='expert')
        b.prepare_micro_chart.call_args.args[2]([1]);b.save_micro_plan.assert_not_called();self.assertFalse(d._pending)

    def test_prepare_exception_preserves_retry(self):
        d,b=self.dialog();b.prepare_micro_chart.side_effect=RuntimeError('download failed');d._save()
        self.assertFalse(d._pending);d.destroy.assert_not_called();self.assertIn('download failed',d.result.configure.call_args.kwargs['text'])

if __name__=='__main__':unittest.main()
