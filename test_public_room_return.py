"""Replay the public-queue handoff on captured screens, with a recording-only device."""
import unittest
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageEnhance
from coop_results import CoopResultReader
from public_room_return import PublicRoomReturn
from settlement_popups import settlement_popup_scan
from vision import Vision


class PublicRoomReturnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        root = Path(__file__).parent / "验证"
        cls.room = root / "自由房EXIST实测/free-easy-20261115T064615/room-free-selected.png"
        cls.results = root / "车队不指定歌曲实测/convoy-hard-resume-1794728278218"
        cls.live = root / "车队不指定歌曲实测/convoy-pair-1794728976594"
        cls.group = root / "私人房不指定歌曲实测/private-hard-20261115T072912/nav-0073.jpg"
        cls.public_final = Path(__file__).parent / 'verification/1.0.1-public-result/public-replay-result-live.png'
        cls.public_again_destination = Path(__file__).parent / 'verification/1.0.1-public-result/public-after-user-replay-live.png'
        cls.reigning_reward = Path(__file__).parent / 'verification/1.0.2-public-anomaly/current-result.png'

    def setUp(self):
        # These fixtures cover the standalone fallback without the personal runtime.
        fallback = patch('original_settlement.bundled_runtime', return_value=None)
        fallback.start()
        self.addCleanup(fallback.stop)
        self.runner = Mock()
        self.runner.vision = self.vision
        self.runner.stop = threading.Event()
        self.flow = PublicRoomReturn(self.runner, CoopResultReader(self.vision, mode="协力"))

    def screen(self, path):
        with Image.open(path) as im:
            return im.convert("RGB")

    def milestone(self):
        return self.screen(Path(__file__).parent / 'verification/1.0.4-result-popups/event-milestone.png')

    def test_milestone_real_position_misses_old_roi_and_fixed_click(self):
        pixels = self.vision._prepare(self.milestone())
        node = self.flow.reward_nodes['LV_RewardModal']
        self.assertIsNone(self.flow.find(pixels, 'LV_RewardModal', node['roi'], node['threshold']))
        label, (x, y) = settlement_popup_scan(pixels)
        self.assertEqual(label, '获得报酬 · 确定')
        self.assertTrue(630 < x < 650 and 530 < y < 553)
        self.assertGreater(node['point'][1]-y, 50)

    def test_stacked_rewards_before_both_replay_and_final_exit(self):
        folder = Path(__file__).parent / '验证/公开自由房双局/free-easy-handoff-20261115-0111'
        frames = [self.milestone(), self.screen(folder/'reward-first-level.png'),
                  self.screen(folder/'reward-overview.png'), self.screen(self.public_final),
                  self.screen(self.public_again_destination)]
        for finishing in (True, False):
            with self.subTest(finishing=finishing):
                taps = []
                self.runner.frame.side_effect = lambda **kw: frames[min(len(taps), 4)]
                self.runner.device.tap.side_effect = lambda x,y,**kw: taps.append((x,y))
                (self.flow.finish_run if finishing else self.flow.return_to_room_selection)()
                self.assertEqual(len(taps), 4)
                self.assertTrue(all(abs(x-.5)<.015 for x,y in taps[:3]))
                self.assertEqual(taps[-1][0]>.74, finishing)

    def test_unlit_milestone_waits_and_never_taps_the_result_below(self):
        frame = self.milestone()
        frame.paste('white', (510,490,770,584))
        self.assertEqual(settlement_popup_scan(frame), ('获得报酬', None))
        self.runner.frame.return_value = frame
        self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=0)
        self.runner.device.tap.assert_not_called()
        self.assertIn('等待按钮亮起', self.runner.room_status.call_args.args[1])

    def test_resuming_a_milestone_requires_the_multiplayer_result_in_the_background(self):
        frame = self.milestone()
        self.assertTrue(self.flow.can_resume_reward(self.vision._prepare(frame)))
        frame.paste('gray', (1040, 0, 1280, 180))
        self.assertIsNotNone(settlement_popup_scan(frame))
        self.assertFalse(self.flow.can_resume_reward(self.vision._prepare(frame)))

    def test_late_modal_blocks_both_stale_confirmation_directions(self):
        popup, event = self.milestone(), self.screen(self.public_final)
        for before, after in ((popup, event), (event, popup)):
            self.runner.frame.side_effect = [before, after]
            self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=0)
            self.runner.device.tap.assert_not_called()

    def test_footer_is_rearmed_when_reward_interrupts_the_requested_transition(self):
        event, popup = self.screen(self.public_final), self.milestone()
        for observed in (event, popup, event):
            self.runner.frame.side_effect = lambda **kw: observed
            self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=0)
        coords = [call.args[0] for call in self.runner.device.tap.call_args_list]
        self.assertEqual(len(coords), 3)
        self.assertTrue(.56 < coords[0] < .74 and abs(coords[1]-.5)<.01)
        self.assertEqual(coords[0], coords[2])

    def test_reward_arriving_after_replay_is_dismissed_before_room_navigation(self):
        event, reward, room = self.screen(self.public_final), self.milestone(), self.screen(self.room)
        self.runner.frame.side_effect = [event, reward, reward, room]
        with patch.object(self.flow, 'destination', side_effect=['live_entry', 'room_search']):
            self.flow.navigate_to_cooperative_room_selection('live_entry')
        self.runner.device.tap.assert_called_once_with(639/1280, 542/720, hold_seconds=.045)

    def test_ignored_footer_can_retry_only_after_settling(self):
        self.runner.frame.return_value = self.screen(self.public_final)
        with patch('public_room_return.time.perf_counter', return_value=0) as clock:
            for now in (0., .1, 1.3):
                clock.return_value = now
                self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=0)
        self.assertEqual(self.runner.device.tap.call_count, 2)
        self.assertTrue(all(call.args[0] < .74 for call in self.runner.device.tap.call_args_list))

    def test_real_room_is_exit_but_results_and_private_lobby_are_not(self):
        names = ("room_search", "live_entry")
        for path, expected in [(self.room, "room_search"), (self.group, None),
                               (self.results / "after-event.png", None),
                               (self.live / "nav-0001.jpg", None)]:
            frame = self.screen(path)
            self.assertEqual(self.flow.destination(frame, self.vision._prepare(frame), names), expected)

    def test_real_results_advance_to_room_without_entering_it(self):
        current = [self.screen(self.group)]
        self.runner.frame.side_effect = lambda **kw: current[0]
        def next_page(*args, **kwargs):
            current[0] = self.screen(self.room)
        self.runner.device.tap.side_effect = next_page
        self.flow.return_to_room_selection()
        self.runner.device._adb.assert_not_called()
        self.assertEqual(self.runner.device.tap.call_count, 1)

    def test_final_confirm_actual_event_then_stable_exit_without_reentering(self):
        current=[self.screen(self.group)]
        event=self.screen(self.public_final)
        room=self.screen(self.public_again_destination)
        self.runner.frame.side_effect=lambda **kwargs:current[0]
        def advance(x,y,**kwargs):
            current[0]=event if current[0] is not event else room
        self.runner.device.tap.side_effect=advance
        self.flow.finish_run()
        self.assertEqual(self.runner.device.tap.call_count,2)
        self.assertGreater(self.runner.device.tap.call_args.args[0],.74)
        self.runner.device._adb.assert_not_called()
        self.assertTrue(any('已确认公开协力结算退出' in call.args[0] for call in self.runner.log.call_args_list))
        self.assertFalse(self.flow._finishing)

    def test_continuation_final_confirm_without_again_waits_beyond_twelve_seconds(self):
        self.runner.frame.return_value=self.screen(self.results / 'event-result-stable.png')
        with patch('public_room_return.time.monotonic', return_value=0) as clock:
            self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=.1)
            clock.return_value = 13
            self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=.1)
        self.runner.device.tap.assert_not_called()
        self.runner.device._adb.assert_not_called()

    def test_real_voting_page_is_returned_to_continuation_without_input(self):
        vote = self.screen(Path(__file__).parent / '验证/传说房EXIST实测/legend-exist-20261115063136/nav-0007.jpg')
        self.runner.frame.return_value = vote
        self.assertEqual(self.vision.coop_fast_page(vote), 'vote')
        self.assertIs(self.flow.return_to_room_selection(), vote)
        self.runner.device.tap.assert_not_called()

    def test_real_voting_page_is_not_a_final_exit(self):
        vote = self.screen(Path(__file__).parent / '验证/传说房EXIST实测/legend-exist-20261115063136/nav-0007.jpg')
        self.flow._finishing = True
        self.assertIsNone(self.flow.destination(vote, self.vision._prepare(vote), ('room_search','live_entry')))
        self.runner.device.tap.assert_not_called()

    def test_persistent_real_modal_retries_before_any_replay_control(self):
        popup = self.milestone()
        self.runner.frame.return_value = popup
        for _ in range(3):
            self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=0)
        self.assertEqual(self.runner.device.tap.call_count, 3)
        self.assertTrue(all(abs(call.args[0]-.5) < .01
                            for call in self.runner.device.tap.call_args_list))

    def test_dimmed_voting_controls_do_not_end_settlement(self):
        vote = self.screen(Path(__file__).parent / '验证/传说房EXIST实测/legend-exist-20261115063136/nav-0007.jpg')
        dimmed = ImageEnhance.Brightness(vote).enhance(.55)
        self.assertIsNone(self.flow.destination(dimmed, self.vision._prepare(dimmed), ('room_search','live_entry')))

    def test_reigning_reward_and_frames_without_buttons_continue_to_real_room(self):
        stage = ['group']
        images = {
            'group': self.screen(self.group),
            'unlit': self.screen(self.group.with_name('nav-0062.jpg')),
            'reward': self.screen(self.reigning_reward),
            'event': self.screen(self.public_final),
            'room': self.screen(self.public_again_destination),
        }
        taps = []
        def tap(x, y, **kwargs):
            taps.append((stage[0], x, y))
            stage[0] = {'group': 'unlit', 'reward': 'event', 'event': 'room'}[stage[0]]
        def wait(seconds=0):
            if stage[0] == 'unlit' and seconds == .16:
                stage[0] = 'reward'
        self.runner.frame.side_effect = lambda **kwargs: images[stage[0]]
        self.runner.device.tap.side_effect = tap
        self.runner.wait.side_effect = wait
        page = self.flow.results.group_result(self.vision._prepare(images['reward']))
        self.assertEqual((page['kind'], page['confirmed'], page['hit'][0]), ('reward', False, '下一步'))
        self.flow.return_to_room_selection()
        self.assertEqual([s for s, x, y in taps], ['group','reward','event'])
        self.assertTrue(.80 < taps[1][1] < .86 and .85 < taps[1][2] < .95)
        self.assertLess(taps[2][1], .74)
        self.runner.device._adb.assert_not_called()
        self.assertTrue(any('等待「下一步」' in c.args[0] for c in self.runner.log.call_args_list))

    def test_replay_can_light_after_final_confirm_without_ever_tapping_confirm(self):
        self.runner.frame.return_value = self.screen(self.results / 'event-result-stable.png')
        self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=.1)
        self.runner.device.tap.assert_not_called()
        self.runner.frame.return_value = self.screen(self.public_final)
        self.flow.advance_post_score_once(('room_search','live_entry'), inspect_timeout=.1)
        self.runner.device.tap.assert_called_once()
        self.assertLess(self.runner.device.tap.call_args.args[0], .74)

    def test_ss_reward_lettering_survives_shine_but_requires_all_ui_markers(self):
        path = self.reigning_reward.with_name('reward-alternate-frame.png')
        im = self.screen(path)
        page = self.flow.results.group_result(self.vision._prepare(im))
        self.assertEqual((page['kind'], page['hit'][0]), ('reward', '下一步'))
        for region in ((1055,115,1270,166), (95,414,245,472), (945,600,1200,705)):
            changed = im.copy()
            changed.paste('gray',region)
            self.assertIsNone(self.flow.results.group_result(self.vision._prepare(changed)))

    def test_actual_public_again_two_rounds_controlled_replay(self):
        # Both pages are real captures; navigation between them is simulated.
        # This verifies recognition/actions, not a real click's destination.
        event=self.screen(self.public_final)
        room=self.screen(self.public_again_destination)
        current=[event]
        self.runner.frame.side_effect=lambda **kwargs:current[0]
        self.runner.device.tap.side_effect=lambda *args,**kwargs:current.__setitem__(0,room)
        for _ in range(2):
            current[0]=event
            self.flow.return_to_room_selection()
        self.assertEqual(self.runner.device.tap.call_count,2)
        self.assertTrue(all(call.args[0]<.74 for call in self.runner.device.tap.call_args_list))
        self.runner.device._adb.assert_not_called()
        from public_room_entry import recognize_public_room
        self.assertEqual(recognize_public_room(self.vision,room),'新手房间')
        self.assertEqual(self.flow.destination(room,self.vision._prepare(room),('room_search','live_entry')),'room_search')

    def test_actual_again_requires_cooperative_context_not_rehearsal(self):
        rehearsal=Path(__file__).parent/'验证/公开自由房双局/gate-rehearsal-1794732783693/actual-judgments.png'
        self.runner.frame.return_value=self.screen(rehearsal)
        self.assertIsNotNone(self.vision.button(self.runner.frame.return_value,['再次演出'],ocr=False))
        self.flow.advance_post_score_once(('room_search','live_entry'),inspect_timeout=.1)
        self.runner.device.tap.assert_not_called()
        self.runner.device._adb.assert_not_called()

    def test_final_exit_timeout_does_not_report_success(self):
        self.runner.frame.return_value=self.screen(self.group)
        with patch('public_room_return.time.monotonic',side_effect=[0,0,61]):
            with self.assertRaisesRegex(RuntimeError,'未确认结算退出'):
                self.flow.finish_run()
        self.assertFalse(any('已确认公开协力结算退出' in call.args[0] for call in self.runner.log.call_args_list))

    def test_final_confirm_stale_screen_is_not_clicked_twice(self):
        self.runner.frame.return_value=self.screen(self.public_final)
        with patch('public_room_return.time.monotonic',side_effect=[0,0,0,61]):
            with self.assertRaisesRegex(RuntimeError,'未确认结算退出'):
                self.flow.finish_run()
        self.runner.device.tap.assert_called_once()
        self.assertGreater(self.runner.device.tap.call_args.args[0],.74)

    def test_result_changes_before_click_sends_no_input(self):
        self.runner.frame.side_effect=[self.screen(self.group),self.screen(self.room)]
        self.flow.advance_post_score_once(('room_search','live_entry'),inspect_timeout=.1)
        self.runner.device.tap.assert_not_called()

    def test_unexpected_home_does_not_silently_reenter_coop(self):
        with self.assertRaisesRegex(RuntimeError,'意外返回主页'):
            self.flow.navigate_to_cooperative_room_selection('home')
        self.runner.device.tap.assert_not_called()

    def test_home_appearing_after_a_live_entry_observation_stops_without_click(self):
        with patch.object(self.flow, 'capture', return_value=(None,None)), \
             patch.object(self.flow, 'destination', side_effect=['live_entry','home','home']), \
             self.assertRaisesRegex(RuntimeError, '意外返回主页'):
            self.flow.navigate_to_cooperative_room_selection('live_entry')
        self.runner.device.tap.assert_not_called()

    def test_again_recheck_tolerates_score_and_center_jitter_but_does_not_repeat(self):
        event=self.screen(self.public_final)
        self.runner.frame.return_value=event
        real_button=self.vision.button
        hits=iter([('再次演出',.637,.895,.998),('再次演出',.639,.898,.991),
                   ('再次演出',.638,.896,.994)])
        def button(image,names,ocr=True):
            return next(hits) if names==['再次演出'] else real_button(image,names,ocr=ocr)
        with patch.object(self.vision,'button',side_effect=button):
            self.flow.advance_post_score_once(('room_search','live_entry'),inspect_timeout=.1)
            self.flow.advance_post_score_once(('room_search','live_entry'),inspect_timeout=.1)
        self.runner.device.tap.assert_called_once_with(.639,.898,hold_seconds=.045)

    def test_again_recheck_rejects_control_moving_out_of_neighborhood(self):
        self.runner.frame.return_value=self.screen(self.public_final)
        real_button=self.vision.button
        hits=iter([('再次演出',.637,.895,.998),('再次演出',.70,.895,.998)])
        def button(image,names,ocr=True):
            return next(hits) if names==['再次演出'] else real_button(image,names,ocr=ocr)
        with patch.object(self.vision,'button',side_effect=button):
            self.flow.advance_post_score_once(('room_search','live_entry'),inspect_timeout=.1)
        self.runner.device.tap.assert_not_called()

    def test_again_recheck_rejects_small_jitter_outside_replay_roi(self):
        self.runner.frame.return_value = self.screen(self.public_final)
        real_button = self.vision.button
        hits = iter([('再次演出', .739, .895, .998),
                     ('再次演出', .741, .895, .998)])
        def button(image, names, ocr=True):
            return next(hits) if names == ['再次演出'] else real_button(image, names, ocr=ocr)
        with patch.object(self.vision, 'button', side_effect=button):
            self.flow.advance_post_score_once(('room_search', 'live_entry'), inspect_timeout=.1)
        self.runner.device.tap.assert_not_called()

    def test_next_does_not_burst_into_next_page_with_same_footer_location(self):
        current = [self.screen(self.group)]
        # Once Next advances, this location belongs to a different page.
        self.runner.frame.side_effect = lambda **kwargs: current[0]
        self.runner.device.tap.side_effect = lambda *args, **kwargs: current.__setitem__(0, self.screen(self.room))
        self.flow.advance_post_score_once(('room_search', 'live_entry'), inspect_timeout=.1)
        self.flow.advance_post_score_once(('room_search', 'live_entry'), inspect_timeout=.1)
        self.runner.device.tap.assert_called_once()

    def test_public_repeat_declines_and_never_confirms_same_room(self):
        current = [self.screen(self.results / "after-event.png")]
        self.runner.frame.side_effect = lambda **kw: current[0]
        def left(*args, **kwargs):
            current[0] = self.screen(self.room)
        self.runner.device.tap.side_effect = left
        self.flow.return_to_room_selection()
        self.assertEqual(self.runner.device.tap.call_count, 1)
        self.assertLess(self.runner.device.tap.call_args.args[0], .50)
        self.runner.device._adb.assert_not_called()

    def test_actual_achievement_item_then_overview_each_use_specific_control(self):
        root = Path(__file__).parent / '验证/公开自由房双局/free-easy-handoff-20261115-0111'
        for filename, expected in [('reward-first-level.png', ('achievement-item', (639, 543))),
                                   ('nav-0064.jpg', ('achievement-item', (639, 543))),
                                   ('../reward-multiple-anonymous.png', ('achievement-item', (640, 603))),
                                   ('reward-overview.png', ('achievement-overview', (639, 621)))]:
            with self.subTest(filename=filename):
                image = self.screen(root / filename)
                self.assertEqual(self.flow.achievement_dialog(self.vision._prepare(image)), expected)
                self.runner.device.tap.reset_mock()
                self.runner.frame.side_effect = lambda **kwargs: image
                self.flow.advance_post_score_once(('room_search', 'live_entry'), inspect_timeout=.1)
                self.runner.device.tap.assert_called_once()
                self.assertAlmostEqual(self.runner.device.tap.call_args.args[0], expected[1][0] / 1280)
                self.assertAlmostEqual(self.runner.device.tap.call_args.args[1], expected[1][1] / 720)

    def test_achievement_requires_both_anchors_and_fresh_same_modal(self):
        root = Path(__file__).parent / '验证/公开自由房双局/free-easy-handoff-20261115-0111'
        image = self.screen(root / 'reward-first-level.png')
        for rectangle in ((380, 128, 535, 178), (510, 500, 770, 585)):
            changed = image.copy()
            changed.paste('white', rectangle)
            self.assertIsNone(self.flow.achievement_dialog(self.vision._prepare(changed)))
        self.assertIsNone(self.flow.achievement_dialog(self.vision._prepare(ImageEnhance.Brightness(image).enhance(.55))))
        overview = self.screen(root / 'reward-overview.png')
        self.runner.frame.side_effect = [image, overview]
        self.flow.advance_post_score_once(('room_search', 'live_entry'), inspect_timeout=.1)
        self.runner.device.tap.assert_not_called()

    def test_unrelated_real_pages_have_no_achievement_control(self):
        for path in (self.room, self.group, self.results / 'after-event.png', self.live / 'nav-0001.jpg'):
            self.assertIsNone(self.flow.achievement_dialog(self.vision._prepare(self.screen(path))))

    def test_upstream_story_nodes_handle_three_real_pages(self):
        root = Path(__file__).parent / '验证/公开自由房双局/free-easy-handoff-20261115-0111'
        for filename, node in [('result-story.png', 'AutoLiveStoryMenu'),
                               ('result-story-menu.png', 'AutoLiveStorySkip'),
                               ('result-story-confirm.png', 'AutoLiveStorySkipConfirmLarge')]:
            with self.subTest(filename=filename):
                image = self.screen(root / filename)
                box = self.flow.story_box(self.vision._prepare(image), node)
                self.assertIsNotNone(box)
                self.runner.device.tap.reset_mock()
                self.runner.device._adb.reset_mock()
                self.runner.frame.side_effect = lambda **kwargs: image
                self.flow.advance_post_score_once(('room_search', 'live_entry'), inspect_timeout=.1)
                self.runner.device.tap.assert_called_once()
                self.assertAlmostEqual(self.runner.device.tap.call_args.args[0], (box.x + box.w // 2) / 1280)
                self.assertAlmostEqual(self.runner.device.tap.call_args.args[1], (box.y + box.h // 2) / 720)
                self.runner.device._adb.assert_not_called()

    def test_story_changed_or_stopped_does_not_click(self):
        root = Path(__file__).parent / '验证/公开自由房双局/free-easy-handoff-20261115-0111'
        menu = self.screen(root / 'result-story-menu.png')
        story = self.screen(root / 'result-story.png')
        self.runner.frame.side_effect = [menu, story]
        self.flow.advance_post_score_once(('room_search', 'live_entry'), inspect_timeout=.1)
        self.runner.device.tap.assert_not_called()
        self.runner.stop.set()
        self.assertFalse(self.flow.advance_story(self.vision._prepare(menu)))
        self.runner.device.tap.assert_not_called()
