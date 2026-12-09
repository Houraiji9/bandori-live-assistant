"""Visible judged hits vs hidden slide geometry; fully offline."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from judgment_count import judgment_count, _catalog
from songbook import bestdori_hit_nodes
from ui_runs import RunsMixin
from ui_backend import DesktopBackend


class JudgmentCountTest(unittest.TestCase):
    def test_bundled_special_counts_do_not_use_ssmc_rows(self):
        for sid,expected in [(586,1161),(684,1598)]:
            entry=_catalog()[str(sid)]
            book=SimpleNamespace(_metadata={str(sid):{'musicTitle':entry['musicTitle']}},_charts={(sid,'special'):Path('offline.ssmc')})
            self.assertEqual(judgment_count(book,sid,'special'),expected)
            backend=SimpleNamespace(book=book,_notes={})
            self.assertEqual(DesktopBackend._chart_notes(backend,sid,'special'),expected)
            sample=Path(__file__).parent/'验证/正式演出跨曲/谱面对照'/('%s-special.json'%sid)
            if sample.exists():
                raw=json.loads(sample.read_bytes())
                self.assertEqual(len(bestdori_hit_nodes(raw)),expected)
                self.assertTrue(any(point.get('hidden') for e in raw for point in e.get('connections',[])))

    def test_offline_unknown_private_chart_is_not_guessed(self):
        book=SimpleNamespace(_metadata={'586':{'musicTitle':['private user chart']}},_charts={(586,'special'):Path('private.ssmc')})
        self.assertIsNone(judgment_count(book,586,'special'))

    def test_current_song_metadata_count_is_supported(self):
        book=SimpleNamespace(_metadata={'1':{'notes':{'3':42}}})
        self.assertEqual(judgment_count(book,1,'expert'),42)
        book._metadata['1']['notes']['3']=True
        self.assertIsNone(judgment_count(book,1,'expert'))

    def test_json_only_chart_counts_hidden_motion_correctly(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'expert.json'
            raw=[{'type':'BPM','beat':0,'bpm':120},{'type':'Slide','connections':[
                {'beat':1,'lane':0},{'beat':2,'lane':1,'hidden':True},{'beat':3,'lane':2}]}]
            path.write_text(json.dumps(raw))
            book=SimpleNamespace(_online_charts={(99999,'expert'):path},_metadata={})
            self.assertEqual(judgment_count(book,99999,'expert'),2)
            raw.append({'type':'UnrecognizedNote','beat':4})
            path.write_text(json.dumps(raw))
            self.assertIsNone(judgment_count(book,99999,'expert'))

    def test_real_history_counts_override_old_incorrect_row_total(self):
        row=RunsMixin._round(None,{'round':1,'ap':True,'counts':{'PERFECT':1161,'GREAT':0,'GOOD':0,'BAD':0,'MISS':0}},
                            {'song':586,'difficulty':'special','notes':1926},Path.cwd())
        self.assertEqual(row.notes,1161)
        self.assertEqual(row.perfect,1161)
        self.assertTrue(row.ap)


if __name__=='__main__':unittest.main()
