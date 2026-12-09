"""Headless regression for production-only UI truthfulness; no Tk/device launch."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PIL import Image
from ui.model import RoundResult,Store,MODE_BY_KEY,Phase
from ui.micro import MicroPlan,MicroState,NoteOffset,ChartNote,check_plan
from ui.pages.perform import PerformPage
from ui.pages.calibrate import CalibratePage
from ui.pages.ap_streak import round_cells,round_tone,ApStreakPage
from ui.pages.cp_drain import _entry_warning
from ui.pages.results import ResultsPage

class Var:
    def __init__(self,value):self.value=value
    def get(self):return self.value
    def set(self,value):self.value=value


def page(frame=None,preview=False,connected=True):
    p=CalibratePage.__new__(CalibratePage)
    p.b=SimpleNamespace(is_preview=preview,tap=Mock(),drag=Mock(),record_template=Mock(),
                        set_content_region=Mock(),reset_content_region=Mock(),content_region=Mock(return_value=(0,0,1280,720)))
    p.s=SimpleNamespace(frame=frame,chart=None,settings={},device=SimpleNamespace(connected=connected,device=None,transport='scrcpy'))
    p.t=SimpleNamespace(c={},px=lambda v:v)
    p.cv=Mock();p.cv.winfo_width.return_value=800;p.cv.winfo_height.return_value=450
    p.W,p.H=1280,720;p.box=(0,0,1280,720);p.drag_from=None;p.sel=None;p.tick=0
    p.tool=Var('view');p.mouse=Var(True);p.ov={};p.live=False
    p._draw_image=Mock();p._refresh_sel=Mock();p._refresh_region=Mock()
    p.mouse_toggle=Mock();p.st_left=Mock();p.st_mouse=Mock();p.st_pos=Mock()
    return p


class ProductionTruthTest(unittest.TestCase):
    def test_no_frame_draws_placeholder_without_generated_game(self):
        p=page()
        with patch('ui.pages.calibrate.draw_game') as generated,patch('ui.pages.calibrate.draw_placeholder') as placeholder:
            p._draw();generated.assert_not_called();placeholder.assert_called_once()
        p.b.content_region.assert_not_called()
    def test_preview_only_keeps_explicit_generated_diagram(self):
        p=page(preview=True)
        with patch('ui.pages.calibrate.draw_game') as generated,patch('ui.pages.calibrate.draw_placeholder') as placeholder:
            p._draw();generated.assert_called_once();placeholder.assert_not_called()
    def test_real_frame_draws_real_image(self):
        image=Image.new('RGB',(1280,720));p=page(frame=image)
        with patch('ui.pages.calibrate.draw_game') as generated:
            p._draw();p._draw_image.assert_called_once_with(image);generated.assert_not_called()
    def test_missing_or_disconnected_frame_never_sends_actions(self):
        for p in (page(),page(frame=Image.new('RGB',(1280,720)),connected=False)):
            event=SimpleNamespace(x=100,y=200)
            p._press(event);self.assertIsNone(p.drag_from)
            p.drag_from=(100,200);p._release(event)
            p.sel=(1,2,20,20);p._record();p._apply_region();p._reset_region()
            for action in ('tap','drag','record_template','set_content_region','reset_content_region'):
                getattr(p.b,action).assert_not_called()
    def test_missing_frame_disables_mouse_authorization(self):
        p=page();p._status()
        self.assertFalse(p.mouse.get());p.mouse_toggle.set_enabled.assert_called_once_with(False)
    def test_real_frame_preserves_explicit_mouse_action(self):
        p=page(frame=Image.new('RGB',(1280,720)))
        event=SimpleNamespace(x=100,y=200);p._press(event)
        with patch('ui.pages.calibrate.ripple'):p._release(event)
        p.b.tap.assert_called_once_with(100,200)
    def test_micro_mismatch_is_blocking_not_silently_skipped(self):
        p=PerformPage.__new__(PerformPage);p.s=Store()
        p.s.device=SimpleNamespace(connected=True,device=SimpleNamespace(name='test'),region='cn',is_phone=False)
        p.s.chart=SimpleNamespace(song=SimpleNamespace(id=1),diff='expert',diff_label='EXPERT',difficulty=SimpleNamespace(local=True))
        plan=MicroPlan('p','local',789,'expert',1,[NoteOffset(1,1.)])
        p.s.micro=MicroState([plan],'p');p.ctx=SimpleNamespace(go=Mock())
        checks=p._checks()
        micro=[entry for entry in checks if '微操' in entry[1]]
        self.assertEqual(micro[0][0],'danger')
        self.assertIn('停用',micro[0][1]);self.assertIn('切换',micro[0][1])
    def test_micro_range_check_does_not_guarantee_ap(self):
        plan=MicroPlan('p','local',789,'expert',1,[NoteOffset(1,1.)])
        messages=check_plan(plan,789,'expert',[ChartNote(1,1.,'tap',1)],0)
        text=' '.join(message for tone,message in messages)
        self.assertNotIn('不改变 AP',text);self.assertIn('不代表已验证 AP',text)
    def test_non_ap_banner_accepts_unknown_counts(self):
        p=ApStreakPage.__new__(ApStreakPage)
        p.t=SimpleNamespace(c={},px=lambda v:v);p.outcome=Mock();p.fix_btn=Mock();p.shot_btn=Mock()
        p.ctx=SimpleNamespace(assets=SimpleNamespace(mascot=Mock(return_value=None)))
        r=RoundResult(1,'','AP 验收',789,'WHAT AN EXPLOSION','expert',28,None,
                      perfect=None,great=None,good=None,bad=None,miss=None,max_combo=None,ap=False)
        p._outcome(True,SimpleNamespace(phase=Phase.NEEDS_FIX,reason='',streak=0),[r])
        message=p.outcome.set.call_args.args[3]
        self.assertIn('GREAT —',message);self.assertIn('连击 — / —',message)
    def test_activity_entry_uses_selected_song_and_difficulty(self):
        s=Store();s.device=SimpleNamespace(connected=True,region='cn',is_phone=False)
        for sid,diff in [(448,'expert'),(789,'hard')]:
            s.chart=SimpleNamespace(song=SimpleNamespace(id=sid),diff=diff)
            self.assertEqual(_entry_warning(s),'')
        s.chart=SimpleNamespace(song=SimpleNamespace(id=789),diff='expert')
        self.assertEqual(_entry_warning(s),'')
    def test_activity_counts_read_remains_distinct_from_unknown_ap(self):
        r=RoundResult(1,'','活动演出',570,'song','hard',20,10,perfect=10,great=0,good=0,bad=0,miss=0,max_combo=10,ap=None,status='counts_read')
        cells=round_cells(r);self.assertEqual(cells[2],'AP未确认');self.assertEqual(cells[3],'10')

    def test_unknown_result_is_not_non_ap(self):
        r=RoundResult(1,'','AP 验收',789,'WHAT AN EXPLOSION','expert',28,880,ap=None,max_combo=None)
        self.assertEqual(round_cells(r)[2],'未读到');self.assertEqual(round_tone(r),'warn')
        r.status='interrupted';self.assertEqual(round_cells(r)[2],'待核对')
        for ap,verdict,tone in [(True,'AP','ok'),(False,'非 AP','bad')]:
            r.status='complete';r.ap=ap
            self.assertEqual(round_cells(r)[2],verdict);self.assertEqual(round_tone(r),tone)
    def test_detail_badge_unknown_and_real_screenshot_branch_preserved(self):
        r=RoundResult(1,'','AP 验收',789,'WHAT AN EXPLOSION','expert',28,880,ap=None,max_combo=None)
        p=ResultsPage.__new__(ResultsPage)
        p.t=SimpleNamespace(c={'text3':'gray','text':'black','warning':'orange','success':'green','danger':'red'})
        p.table=SimpleNamespace(selected=lambda:'1');p._session=lambda:SimpleNamespace(rounds=[r])
        p.det=Mock();p.d_badge=Mock();p.counts={};p.kv=Mock();p.note=Mock();p.shot_btn=Mock();p._draw_shot=Mock()
        p._detail();p.d_badge.set.assert_called_once_with('未读到','warning');p._draw_shot.assert_called_once()

if __name__=='__main__':unittest.main()
