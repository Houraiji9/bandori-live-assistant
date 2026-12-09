"""Offline recovery and room boundaries for mining, medley and team lives."""
import unittest
import tempfile
from unittest.mock import Mock
from engine import Options
from selection import SelectionOptions, Selector, mode_buttons
from test_navigation import frame, make_runner, prepare, EndScenario, Book


class OtherModeRecoveryTests(unittest.TestCase):
    def test_failed_mining_restarts_and_counts_only_completed_attempt(self):
        r=make_runner(Options(mode='挖矿',auto_restart=True),
                      [frame('演出失败')]+prepare(2)+[frame('演出结算')])
        r.game.restart=Mock()
        r.navigate()
        r.game.restart.assert_called_once()
        self.assertEqual(r.done,1)
        self.assertEqual(r.played,[2])

    def test_failed_medley_at_group_boundary_recovers(self):
        r=make_runner(Options(mode='组曲',auto_restart=True),[frame('演出失败')])
        r.game.restart=Mock()
        with self.assertRaises(EndScenario):r.navigate()
        r.game.restart.assert_called_once()
        self.assertEqual(r.done,0)

    def test_restart_is_opt_in_and_bounded(self):
        r=make_runner(Options(mode='挖矿'),[frame('演出失败')]);r.game.restart=Mock()
        with self.assertRaises(RuntimeError):r.navigate()
        r.game.restart.assert_not_called()
        r=make_runner(Options(mode='挖矿',auto_restart=True),[frame('演出失败')]*3);r.game.restart=Mock()
        with self.assertRaises(RuntimeError):r.navigate()
        self.assertEqual(r.game.restart.call_count,2)

    def test_v5_crew_cannot_start_solo_or_enter_public_rooms(self):
        opts=Options(mode='5v5',pick='车队模式')
        r=make_runner(opts,[frame('团队演出','5v5匹配','单人匹配','车队模式')])
        with self.assertRaises(EndScenario):r.navigate()
        self.assertEqual(r.presses,[])
        r=make_runner(opts,[frame('房间列表','高手房间')])
        with self.assertRaisesRegex(RuntimeError,'手动进入车队'):r.navigate()
        self.assertEqual(r.presses,[])

    def test_matched_modes_do_not_validate_unrelated_selected_song(self):
        for mode,region in [('对邦','jp'),('5v5','cn')]:
            selector=Selector(SelectionOptions(mode=mode,region=region,song=999),Book())
            selector.accept_matched(3,confirmed=True)
            self.assertEqual(selector.target_id,3)

    def test_japanese_entries_stay_mode_specific(self):
        versus=mode_buttons(SelectionOptions(mode='对邦',region='jp'))['entry']
        mining=mode_buttons(SelectionOptions(mode='挖矿',region='jp'))['entry']
        self.assertIn('対バンライブ',versus)
        self.assertNotIn('フリーライブ',versus)
        self.assertIn('フリーライブ',mining)

    def test_frontend_routes_match_only_to_v5_and_keeps_chart(self):
        from test_ui_runs import Host
        with tempfile.TemporaryDirectory() as root:
            host=Host(root);host._launch=Mock()
            host.start_perform('convoy',dict(convoy_diff='HARD',pick='直接点确定',match='单人匹配'))
            self.assertEqual(host._launch.call_args.args[4]['pick'],'直接点确定')
            for key in ('versus','v5','mining'):
                host.start_perform(key,{key+'_diff':'NORMAL','match':'车队模式','pick':'直接点确定'})
                options=host._launch.call_args.args[4]
                self.assertEqual(options['diff'],'normal')
                if key=='v5':self.assertEqual(options['pick'],'车队模式')
                if key=='versus':self.assertEqual(options['pick'],'不指定歌曲')
            self.assertEqual(host.selected_chart.diff,'expert')

    def test_launcher_closed_recovers_and_title_click_is_not_repeated(self):
        r=make_runner(Options(mode='挖矿',auto_restart=True),
                      [frame('恢复标题开始'),frame('恢复标题开始'),frame('恢复大厅演出')]+prepare(2)+[frame('演出结算')])
        r.game.recovery_surface=Mock(side_effect=['launcher_closed','launcher_closed']+['game']*20)
        r.game.launch=Mock();r.game.restart=Mock()
        r.navigate()
        r.game.launch.assert_called_once();r.game.restart.assert_not_called()
        self.assertEqual(r.presses.count('恢复标题开始'),1)
        self.assertEqual(r.played,[2]);self.assertEqual(r.done,1)

    def test_other_application_never_launches_or_clicks(self):
        r=make_runner(Options(mode='挖矿',auto_restart=True),[frame('恢复标题开始')])
        r.game.recovery_surface=Mock(return_value='other');r.game.launch=Mock()
        with self.assertRaisesRegex(RuntimeError,'其他应用'):r.navigate()
        r.game.launch.assert_not_called();self.assertEqual(r.presses,[])

    def test_versus_room_choices_use_their_actual_labels(self):
        for selected,label,other in [('活动歌曲','イベント楽曲ルーム','みんなで選曲ルーム'),('自由选曲','みんなで選曲ルーム','イベント楽曲ルーム')]:
            r=make_runner(Options(mode='对邦',region='jp',versus_room=selected),[frame(label,other)])
            with self.assertRaises(EndScenario):r.navigate()
            self.assertEqual(r.presses,[label])

    def test_jp_title_requires_both_logo_and_exact_start(self):
        from recovery_navigation import japanese_title_control
        from types import SimpleNamespace
        for words,expected in [([('TAP TO START',.5,.8,.99)],False),
                               ([('BanG Dream!',.5,.2,.99),('TAP TO START',.5,.8,.99)],True),
                               ([('BanG Dream!',.5,.2,.99),('START',.5,.8,.99)],False)]:
            hit=japanese_title_control(SimpleNamespace(texts=lambda image:words),None)
            self.assertEqual(bool(hit),expected)

    def test_failure_observer_recovers_only_after_visible_failure(self):
        from live_sync import LivePhaseUnhealthy
        r=make_runner(Options(mode='挖矿',auto_restart=True),
                      prepare(2)+[frame('演出失败')]+prepare(2)+[frame('演出结算')])
        r.play=Mock(side_effect=[LivePhaseUnhealthy('paused'),None])
        r.game.recovery_surface=Mock(return_value='game');r.game.restart=Mock()
        r.navigate()
        r.game.restart.assert_called_once();self.assertEqual(r.done,1)

    def test_medley_partial_group_never_restarts_or_recounts(self):
        images=prepare(1,'开始第一首')+[frame('演出结算'),frame(),frame(),frame('演出失败')]
        r=make_runner(Options(mode='组曲',auto_restart=True,count=3),images);r.game.restart=Mock()
        with self.assertRaisesRegex(RuntimeError,'首序'):r.navigate()
        r.game.restart.assert_not_called();self.assertEqual(r.done,1)


if __name__=='__main__':unittest.main()
