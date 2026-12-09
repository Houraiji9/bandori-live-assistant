import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image

from coop_skill_count import CoopSkillCounter, skill_signals
from coop_bailout import CoopTeammateMonitor, analyze_coop_score_bar
from test_1_0_21_features import _synthetic_coop_bar_frame

ROOT = Path(__file__).parent
STARTS = (10,22,34,46,58,70)


def make_counter(starts=STARTS):
    schedule = SimpleNamespace(key=(784,'expert'), starts=starts, source='test')
    return CoopSkillCounter(schedule,(0.,0.,1.,1.),Mock())


class CoopSkillsTests(unittest.TestCase):
    def test_distinguish_direct_effect_absent_sparse_and_static_feedback(self):
        c=make_counter()
        for i,start in enumerate(STARTS):
            for j in range(-8,30):
                t=start+j*.2
                if i==3 and 0<j<22:continue
                glow=(i==1 and 4<=j<=18) or i==4
                banner=i in (0,5) and 3<=j<=12
                c.samples.append((t,banner,glow))
        slots=c._slots(STARTS,6)
        self.assertEqual([s['status'] for s in slots],['看见技能发动横幅','技能时段得分框亮起',
                         '覆盖完整，未见发动反馈','采样不足','反馈不足以确认','看见技能发动横幅'])
        with tempfile.TemporaryDirectory() as d:
            c.finish(d)
            c.finish(d)
            self.assertEqual(len(list(Path(d).glob('*.json'))),1)

    def test_absent_display_does_not_claim_six_misses(self):
        c=make_counter()
        c.samples=[(i*.2,False,False) for i in range(400)]
        self.assertEqual({s['status'] for s in c._slots(STARTS,6)}, {'本局尚未验证反馈可见'})

    def test_missing_chart_only_counts_separate_explicit_banners(self):
        c=make_counter(())
        c.samples=[(i*.2, i<9 or 12<=i<21 or i>45, True) for i in range(60)]
        self.assertEqual(c._separate_banners(),2)
        c.samples=[(1.,True,False),(1.2,True,False),(9.,True,False),(9.2,True,False)]
        self.assertEqual(c._separate_banners(),1)

    def test_coop_rank_pass_does_not_stop_skill_observation(self):
        c=Mock()
        m=CoopTeammateMonitor(None,88,skill_counter=c)
        m.decision='pass'
        m.observe('frame',91,101)
        c.observe.assert_called_once_with('frame',91)

    def test_stalled_short_player_requires_other_players_to_advance(self):
        notify=Mock()
        m=CoopTeammateMonitor(None,88,on_short_bar=notify)
        for i in range(15):
            m._track_widths({'widths':dict(R=46,B=12,O=44,G=45,P=49)},12+i)
        notify.assert_not_called()
        for i in range(10):
            m._track_widths({'widths':dict(R=46+2*i,B=12,O=44+2*i,G=45+2*i,P=49+2*i)},27+i)
        notify.assert_called_once()
        self.assertIn('2P蓝',notify.call_args.args[0])
        m=CoopTeammateMonitor(None,88,on_short_bar=Mock())
        for i in range(16):
            m._track_widths({'widths':dict(R=80+3*i,B=12+i,O=78+3*i,G=82+3*i,P=79+3*i)},12+i)
        m.on_short_bar.assert_not_called()

    def test_gauge_on_interruption_popup_cannot_emit_skill_or_short_bar(self):
        path=next((ROOT/'verification/coop-short-bar-1.0.28').glob('留存现场-*.png'),None)
        if path is None:self.skipTest('incident capture absent')
        with Image.open(path) as im:
            self.assertIsNone(skill_signals(im,(0,0,1,1)))
            self.assertIsNone(analyze_coop_score_bar(None,im,require_pause=False))
        self.assertEqual(skill_signals(_synthetic_coop_bar_frame(),(0,0,1,1)),(False,False))

    def test_isolated_glow_blips_seconds_apart_do_not_confirm_slot(self):
        c=make_counter()
        # Slot 0: two isolated glow blips 3.0s apart -> must NOT confirm as 技能时段得分框亮起.
        c.samples.append((STARTS[0]-0.5, False, False))
        c.samples.append((STARTS[0]+0.4, False, True))
        c.samples.append((STARTS[0]+3.4, False, True))
        # Slot 1: two continuous glow frames 0.2s apart -> DOES confirm.
        c.samples.append((STARTS[1]-0.5, False, False))
        c.samples.append((STARTS[1]+0.4, False, True))
        c.samples.append((STARTS[1]+0.6, False, True))
        slots=c._slots(STARTS, 2)
        self.assertEqual(slots[0]['status'], '反馈不足以确认')
        self.assertEqual(slots[1]['status'], '技能时段得分框亮起')
