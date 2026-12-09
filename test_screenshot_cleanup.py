import json,tempfile,unittest
from pathlib import Path
from screenshot_cleanup import preview,clean

class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.folder=self.root/'演出记录'/'test';self.folder.mkdir(parents=True)
        self.summary=self.folder/'summary.json';self.summary.write_text('{"status":"done","rounds":2}')
    def record(self,n=1,**extra):
        path=self.folder/f'round-{n:04d}-result.json'
        data=dict(round=n,ap=True,counts=dict(perfect=10,great=0,good=0,bad=0,miss=0),max_combo=10,**extra)
        path.write_text(json.dumps(data));path.with_suffix('.png').write_bytes(b'image bytes')
        return path
    def test_scan_is_readonly_and_clean_preserves_numbers_and_time(self):
        path=self.record();before=path.read_bytes();plan=preview(self.root)
        self.assertEqual(before,path.read_bytes());self.assertTrue(path.with_suffix('.png').exists())
        result=clean(self.root,plan);self.assertEqual(result['deleted'],1)
        data=json.loads(path.read_text());self.assertEqual(data['counts']['perfect'],10)
        self.assertGreater(data['created_at'],0);self.assertEqual(clean(self.root,plan)['deleted'],0)
    def test_changed_record_and_new_image_are_not_deleted(self):
        path=self.record();plan=preview(self.root);path.write_text('{"round":1,"ap":true,"changed":true}')
        self.record(2);self.assertEqual(clean(self.root,plan)['deleted'],0)
        self.assertTrue(path.with_suffix('.png').exists())
    def test_failed_unknown_and_pending_round_are_protected(self):
        self.record(1,failure='life_depleted');path=self.record(2)
        data=json.loads(path.read_text());data['ap']=None;path.write_text(json.dumps(data))
        self.assertFalse(preview(self.root)['files'])
        data['ap']=True;path.write_text(json.dumps(data));self.summary.write_text('{"status":"cancelled","rounds":1,"pending":true}')
        self.assertFalse(preview(self.root)['files'])
    def test_outside_session_and_path_are_rejected(self):
        path=self.record();path.with_suffix('.png').unlink()
        outside=self.root/'outside.png';outside.write_bytes(b'keep')
        data=json.loads(path.read_text());data['path']=str(outside);path.write_text(json.dumps(data))
        self.assertFalse(preview(self.root)['files']);self.assertTrue(outside.exists())
        with self.assertRaises(ValueError):preview(self.root,self.root.parent)
    def test_completed_rounds_in_cancelled_session_can_be_cleaned(self):
        self.record(1);self.record(2);self.summary.write_text('{"status":"cancelled","rounds":1,"pending":true}')
        self.assertEqual(len(preview(self.root)['files']),1)
    def test_non_record_category_is_never_a_cleanup_target(self):
        self.folder=self.root/'游戏资源'/'keep';self.folder.mkdir(parents=True)
        (self.folder/'summary.json').write_text('{"status":"done"}')
        self.record()
        self.assertFalse(preview(self.root)['files'])
    def test_normal_insufficient_stop_keeps_completed_results_cleanable(self):
        self.record(1)
        self.summary.write_text('{"status":"insufficient_cp","rounds":1,"pending":false}')
        self.assertEqual(len(preview(self.root)['files']),1)

if __name__=='__main__':unittest.main()
