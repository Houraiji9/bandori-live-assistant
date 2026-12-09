"""Offline navigation scenarios. No game/device input is sent."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from engine import Runner, Options


class EndScenario(Exception):
    pass


def frame(*buttons, song=None, words=()):
    return {'buttons': set(buttons), 'song': song, 'words': words}


class Vision:
    # Coordinate adapter capability for mocked final convoy settlement.
    def _prepare(self, image):return image
    def _to_screen(self, x, y):return x,y
    def button(self, image, names, ocr=True):
        return next(((name, .5, .5, .99) for name in names if name in image['buttons']), None)
    def song(self, image):
        return (image['song'], .99) if image['song'] else None
    def texts(self, image):
        return image['words']


class Book:
    def search(self, text):
        return [SimpleNamespace(id=i, title='曲%s' % i) for i in (1, 2, 3)]
    def difficulties(self, sid):
        return ['expert', 'hard'] if sid in (1, 2, 3) else []


class Device:
    phone = False
    def __init__(self): self.actions = []
    def touch(self, *args): self.actions.append(args)
    def commit(self): pass
    def release(self): self.actions.append(('release',))


def make_runner(options, frames):
    r = Runner.__new__(Runner)
    r.o, r.book, r.vision, r.device = options, Book(), Vision(), Device()
    r.done, r.last_phase = 0, ''
    r.logs, r.presses, r.played = [], [], []
    images = iter(frames)
    def capture():
        try: return next(images)
        except StopIteration: raise EndScenario()
    r.frame = capture
    r.wait = lambda seconds=0: None
    r.foreground = lambda: None
    r.log = r.logs.append
    r.press = lambda hit: r.presses.append(hit[0])
    r.play = lambda sid: r.played.append(sid)
    r.game = SimpleNamespace(restart=lambda: None)
    return r


def prepare(song=1, start='演出开始', page='歌曲详情'):
    return [frame(page, 'EXPERT', song=song),
            frame(page, 'expert已选中', start, song=song), frame('暂停按钮')]


class NavigationTests(unittest.TestCase):
    def test_cp_repeat_and_results_are_counted_once(self):
        images = prepare(2) + [frame('演出结算', '下一步'), frame('演出结算', '下一步'), frame('演出结算', '下一步')]
        images += [frame(), frame()] + prepare(2) + [frame('演出结算')]
        r = make_runner(Options(mode='清 CP', song=2, count=2), images)
        r.navigate()
        self.assertEqual(r.played, [2, 2])
        self.assertEqual(r.done, 2)
        self.assertEqual(r.presses.count('下一步'), 1)

    def test_mining_explicit_queue_selects_next_not_previous(self):
        images = [frame('选歌界面', '歌曲2'), frame('选歌界面', '选中歌曲2', '歌曲选择')]
        images += prepare(2) + [frame('演出结算', '下一步'), frame(), frame(), frame('选歌界面', '选中歌曲2', '歌曲1'), frame('选歌界面', '选中歌曲1', '歌曲选择')]
        images += prepare(1) + [frame('演出结算')]
        r = make_runner(Options(mode='挖矿', count=2, mining_queue='2,1'), images)
        r.navigate()
        self.assertEqual(r.played, [2, 1])
        self.assertEqual(r.presses.count('歌曲2'), 1)
        self.assertEqual(r.presses.count('歌曲1'), 1)

    def test_default_mining_starts_current_then_visible_and_scrolls(self):
        images = prepare(2) + [frame('演出结算', '下一步'), frame(), frame(), frame('选歌界面', '歌曲2'), frame('选歌界面', '歌曲2'),
                 frame('选歌界面', '歌曲2', '歌曲3'), frame('选歌界面', '选中歌曲3', '歌曲选择')]
        images += prepare(3) + [frame('演出结算')]
        r = make_runner(Options(mode='挖矿', song=1, count=2), images)
        r.navigate()
        self.assertEqual(r.played, [2, 3])
        self.assertNotIn('歌曲2', r.presses)
        self.assertTrue(any(a[0] == 'move' for a in r.device.actions))

    def test_multiplayer_matching_routes_actual_song(self):
        for mode, region, entry in [('协力', 'cn', '协力演出'), ('对邦', 'jp', '对邦入口'), ('5v5', 'cn', '团队演出'), ('车队', 'cn', '私人房间')]:
            images = [frame(entry), frame('房间列表', '高手房间'), frame('房间列表', '高手房间已选中'),
                      frame('选曲方式', '不指定歌曲'), frame('匹配中')]
            if mode=='车队':images=[frame(entry),frame('选曲方式','不指定歌曲'),frame('匹配中')]
            if mode=='对邦':images=[frame(entry),frame('选择房间','自由选曲','活动歌曲'),frame('选曲方式','不指定歌曲'),frame('匹配中')]
            images += prepare(3, '准备完毕', '匹配歌曲') + [frame('演出结算')]
            r = make_runner(Options(mode=mode, region=region, room='高手房间', count=1), images)
            with patch('convoy_return.ConvoyReturn.leave_room') as leave:
                r.navigate()
            self.assertEqual(leave.call_count, int(mode == '车队'))
            self.assertEqual(r.played, [3], mode)
            expected=[entry,'不指定歌曲'] if mode=='车队' else [entry,'高手房间','不指定歌曲']
            if mode=='对邦':expected=[entry,'自由选曲','不指定歌曲']
            self.assertEqual(r.presses[:len(expected)], expected, mode)

    def test_convoy_public_room_return_stops_before_any_public_action(self):
        for image in (frame('选择房间','传说房间','房间决定'),frame('房间列表','自由房间','进入房间')):
            runner=make_runner(Options(mode='车队'),[image])
            with self.assertRaisesRegex(RuntimeError,'公开选房'):runner.navigate()
            self.assertEqual(runner.presses,[])

    def test_convoy_private_entry_and_wait_do_not_start_public_recruitment(self):
        runner=make_runner(Options(mode='车队'),[frame('私人房间','公开房间'),frame('协力私人招募','立刻开始')])
        with self.assertRaises(EndScenario):runner.navigate()
        self.assertEqual(runner.presses,['私人房间'])
        self.assertEqual(runner.played,[])

    def test_convoy_auto_song_off_requires_the_configured_actual_song(self):
        for song,expected in ((1,[1]),(3,[])):
            images=prepare(song,'准备完毕','匹配歌曲')+[frame('演出结算')]
            runner=make_runner(Options(mode='车队',song=1,auto_song=False),images)
            if expected:
                with patch('convoy_return.ConvoyReturn.leave_room') as leave:
                    runner.navigate()
                leave.assert_called_once_with()
            else:
                with self.assertRaises(RuntimeError):runner.navigate()
            self.assertEqual(runner.played,expected)

    def test_convoy_two_rounds_keep_private_flow_and_play_actual_room_draws(self):
        images=[]
        for actual in (3,2):
            images += [frame('协力私人招募') for _ in range(3)]
            images += [frame('选歌界面','协力投票界面','协力投票确定')]
            images += prepare(actual,'准备完毕','匹配歌曲')
            images += [frame('演出结算','返回房间'),frame(),frame()]
        runner=make_runner(Options(mode='车队',pick='直接点确定',count=2),images)
        with patch('convoy_return.ConvoyReturn.leave_room') as leave:
            runner.navigate()
        leave.assert_called_once_with()
        self.assertEqual(runner.played,[3,2]);self.assertEqual(runner.done,2)
        self.assertEqual(runner.presses.count('协力投票确定'),2)
        self.assertNotIn('立刻开始',runner.presses)

    def test_convoy_final_exit_failure_propagates_after_counting_once(self):
        runner=make_runner(Options(mode='车队',count=1),
                           prepare(3,'准备完毕','匹配歌曲')+[frame('演出结算')])
        with patch('convoy_return.ConvoyReturn.leave_room', side_effect=RuntimeError('未确认退出车队')) as leave:
            with self.assertRaisesRegex(RuntimeError,'未确认退出车队'):
                runner.navigate()
        leave.assert_called_once_with()
        self.assertEqual(runner.done,1)
        self.assertEqual(runner.played,[3])

    def test_convoy_exit_status_orders_reading_then_confirmed_exit(self):
        from unittest.mock import Mock
        runner=make_runner(Options(mode='车队',count=1),
                           prepare(3,'准备完毕','匹配歌曲')+[frame('演出结算')])
        runner.room_status=Mock()
        with patch('convoy_return.ConvoyReturn.leave_room'):
            runner.navigate()
        states=[call.args for call in runner.room_status.call_args_list]
        self.assertEqual(states[-2:],[('reading','次数已完成，等待退出车队',3),
                                      ('waiting','已退出车队',3)])

    def test_convoy_unadapted_exit_keeps_completion_and_requests_manual_no(self):
        for region,adapted in [('jp',True),('cn',False)]:
            runner=make_runner(Options(mode='车队',region=region,count=1),
                               prepare(3,'准备完毕','匹配歌曲')+[frame('演出结算')])
            if not adapted:runner.vision._to_screen=None
            with patch('convoy_return.ConvoyReturn') as flow:
                runner.navigate()
            flow.assert_not_called()
            self.assertEqual(runner.done,1)
            self.assertTrue(any('手动选择否' in line for line in runner.logs))
            self.assertFalse(any('已退出车队' in line for line in runner.logs))

    def test_formal_public_count_finishes_settlement_before_exit_status(self):
        from unittest.mock import Mock
        for failure in (False,True):
            runner=make_runner(Options(mode='协力',count=1),
                               [frame('协力难度界面','准备完毕',song=3),frame('暂停'),frame('演出结算')])
            capture=runner.frame
            runner.frame=lambda **kwargs:capture()
            runner.device.frame_fast=lambda **kwargs:None
            runner.press_coop=lambda image,hit,context:runner.press(hit) or True
            runner.press_public_control=lambda context,sid: True
            runner.vision.recognize_public_draw=lambda image: dict(song_id=image['song'],difficulty='expert',score=1.)
            runner.room_status=Mock()
            with patch('public_room_return.PublicRoomReturn') as flow:
                if failure:flow.return_value.finish_run.side_effect=RuntimeError('未确认结算退出')
                if failure:
                    with self.assertRaisesRegex(RuntimeError,'未确认结算退出'):
                        runner.navigate()
                else:runner.navigate()
            flow.return_value.finish_run.assert_called_once_with()
            flow.return_value.return_to_room_selection.assert_not_called()
            states=[call.args[1] for call in runner.room_status.call_args_list]
            self.assertIn('次数已完成，等待协力结算退出',states)
            self.assertEqual('已退出公开协力' in states,not failure)
            self.assertEqual(runner.done,1)

    def test_coop_ready_control_establishes_matched_context_without_page_alias(self):
        # Real layouts have a recorded ready button but no synthetic 匹配歌曲
        # label. The matched song may differ from the chart selected in Qt.
        images = [frame('准备完毕', 'EXPERT', '暂停按钮', '曲目列表', song=3),
                  frame('准备完毕', 'expert已选中', '暂停按钮', song=3),
                  frame('暂停按钮'), frame('演出结算')]
        r = make_runner(Options(mode='协力', song=1), images)
        r.navigate()
        self.assertEqual(r.played, [3])
        self.assertEqual(r.presses, ['EXPERT', '准备完毕'])
        self.assertEqual(r.done, 1)

    def test_coop_ready_still_requires_song_and_selected_difficulty(self):
        for image in (frame('准备完毕', 'expert已选中'),
                      frame('准备完毕', song=3)):
            r = make_runner(Options(mode='协力'), [image, frame('暂停按钮')])
            with self.assertRaises(RuntimeError):r.navigate()
            self.assertEqual(r.presses, [])
            self.assertEqual(r.played, [])
            self.assertEqual(r.done, 0)

    def test_coop_already_ready_requires_actual_identity_difficulty_and_layout(self):
        class ReadyVision(Vision):
            def button(self,image,names,ocr=True):
                hit=super().button(image,names,ocr)
                return (hit[0],.88,.90,hit[3]) if hit and hit[0]=='协力本方已准备' else hit
        images=[frame('协力难度界面','协力expert已选中','协力本方已准备',song=3),
                frame('暂停按钮'),frame('演出结算')]
        r=make_runner(Options(mode='协力'),images);r.vision=ReadyVision()
        r.navigate()
        self.assertEqual(r.played,[3]);self.assertEqual(r.presses,[])
        for image in (frame('协力本方已准备','expert已选中',song=3),
                      frame('协力难度界面','协力本方已准备',song=3),
                      frame('协力难度界面','协力expert已选中','协力本方已准备')):
            r=make_runner(Options(mode='协力'),[image,frame('暂停按钮')]);r.vision=ReadyVision()
            with self.assertRaises(RuntimeError):r.navigate()
            self.assertEqual(r.played,[]);self.assertNotIn('取消',r.presses)

    def test_coop_easy_click_requires_a_later_confirmed_easy_frame(self):
        class PersonalVision(Vision):
            def recognize_coop_preparation(self,image):return image.get('preparation')
        initial=frame('协力难度界面','协力EASY','准备完毕',song=3)
        initial['preparation']=dict(song_id=3,difficulty='expert',level=26,score=.99)
        confirmed=frame('协力难度界面','准备完毕',song=3)
        confirmed['preparation']=dict(song_id=3,difficulty='easy',level=7,score=.99)
        for frames,expected_play in (([initial,confirmed,frame('暂停按钮'),frame('演出结算')],[3]),
                                     ([initial,frame('暂停按钮')],[])):
            runner=make_runner(Options(mode='协力',diff='easy'),frames)
            runner.vision=PersonalVision();runner.book.difficulties=lambda sid:['easy','expert']
            if expected_play:runner.navigate()
            else:
                with self.assertRaises(RuntimeError):runner.navigate()
            self.assertEqual(runner.played,expected_play)
            self.assertEqual(runner.presses,['协力EASY','准备完毕'] if expected_play else ['协力EASY'])

    def test_coop_unknown_title_can_choose_easy_but_cannot_ready(self):
        class UnknownTitleVision(Vision):
            def coop_personal_difficulty(self,image):return 'expert'
            def recognize_coop_preparation(self,image):raise AssertionError('must choose difficulty first')
        runner=make_runner(Options(mode='协力',diff='easy'),[frame('协力难度界面','协力EASY','准备完毕')])
        runner.vision=UnknownTitleVision();runner.book.difficulties=lambda sid:['easy','expert']
        with self.assertRaises(EndScenario):runner.navigate()
        self.assertEqual(runner.presses,['协力EASY'])
        self.assertEqual(runner.played,[])

    def test_coop_votes_same_requested_song_but_plays_two_different_room_draws(self):
        images=[]
        for actual in (3,2):
            images += [frame('房间列表','传说房间') for _ in range(3)]
            images += [frame('房间列表','传说房间已选中','进入房间'),
                       frame('选歌界面','歌曲1'), frame('选歌界面','选中歌曲1','选曲确定'),
                       frame('匹配中')]
            images += prepare(actual,'准备完毕','匹配歌曲')
            images += [frame('演出结算','返回房间'),frame(),frame(),
                       frame('房间列表'),frame('房间列表')]
        r=make_runner(Options(mode='协力',song=1,pick='指定歌曲',count=2),images)
        r.navigate()
        self.assertEqual(r.played,[3,2])
        self.assertEqual(r.done,2)
        self.assertEqual(r.o.pick,'直接点确定')
        self.assertEqual(r.presses.count('歌曲1'),1)
        self.assertEqual(r.presses.count('选曲确定'),2)
        self.assertEqual(r.presses.count('传说房间'),2)
        self.assertEqual(r.presses.count('返回房间'),1)

    def test_coop_random_vote_does_not_select_local_song_on_list(self):
        images=[frame('选歌界面','歌曲1','不指定歌曲')]
        images+=prepare(3,'准备完毕','匹配歌曲')+[frame('演出结算')]
        r=make_runner(Options(mode='协力',song=1,pick='不指定歌曲'),images)
        r.navigate()
        self.assertEqual(r.presses[0],'不指定歌曲')
        self.assertNotIn('歌曲1',r.presses)
        self.assertEqual(r.played,[3])

    def test_new_room_after_disband_votes_again_and_uses_new_draw(self):
        vote=frame('选歌界面','不指定歌曲')
        room=frame('选择房间','自由房间已选中','房间决定')
        images=[room,vote,frame('匹配歌曲','expert已选中','准备完毕',song=2),room,vote]
        images+=prepare(3,'准备完毕','匹配歌曲')+[frame('演出结算')]
        r=make_runner(Options(mode='协力',room='自由房间',pick='不指定歌曲'),images)
        r.navigate()
        self.assertEqual(r.presses.count('不指定歌曲'),2)
        self.assertEqual(r.played,[3])
        self.assertEqual(r.done,1)

    def test_coop_public_room_entry_is_scoped_to_coop(self):
        r=make_runner(Options(mode='协力'),[frame('公开房间','私人房间')])
        with self.assertRaises(EndScenario):r.navigate()
        self.assertEqual(r.presses,['公开房间'])
        r=make_runner(Options(mode='挖矿'),[frame('公开房间')])
        with self.assertRaises(EndScenario):r.navigate()
        self.assertEqual(r.presses,[])

    def test_suite_uses_three_specific_start_buttons(self):
        images = []
        for n in ('第一', '第二', '第三'):
            images += prepare(1, '开始%s首' % n) + [frame('演出结算', '组曲下一步'), frame(), frame()]
        r = make_runner(Options(mode='组曲', count=3), images)
        r.navigate()
        self.assertEqual(r.played, [1, 1, 1])
        self.assertEqual([x for x in r.presses if x.startswith('开始')], ['开始第一首', '开始第二首', '开始第三首'])

    def test_waits_for_result_does_not_count_pause_or_random_next(self):
        r = make_runner(Options(mode='清 CP'), prepare() + [frame('下一步'), frame('暂停按钮'), frame('确定')])
        with self.assertRaises(EndScenario): r.navigate()
        self.assertEqual(r.done, 0)
        self.assertEqual(r.played, [1])
        self.assertNotIn('下一步', r.presses)

    def test_failure_and_resource_dialog_never_confirmed(self):
        for marker in ('演出失败', '回复Live Boost', '购买星石', '使用道具'):
            r = make_runner(Options(mode='清 CP'), prepare() + [frame(marker, '演出结算', '下一步', '确定')])
            with self.assertRaises(RuntimeError): r.navigate()
            self.assertEqual(r.done, 0)
            self.assertNotIn('下一步', r.presses)
            self.assertNotIn('确定', r.presses)

    def test_no_generic_confirmation_or_repeated_entry_click(self):
        r = make_runner(Options(mode='清 CP'), [frame('挑战演出'), frame('挑战演出'), frame('挑战演出'), frame('确定', '决定')])
        with self.assertRaises(EndScenario): r.navigate()
        self.assertEqual(r.presses, ['挑战演出'])

    def test_missing_identity_or_difficulty_refuses_play(self):
        scenarios = [[frame('暂停按钮')],
                     [frame('歌曲详情', 'EXPERT', song=1), frame('暂停按钮')]]
        for images in scenarios:
            r = make_runner(Options(mode='清 CP'), images)
            with self.assertRaises(RuntimeError): r.navigate()
            self.assertFalse(r.played)

    def test_finite_mining_queue_stops_even_with_unlimited_count(self):
        r = make_runner(Options(mode='挖矿', count=0, mining_queue='2'), prepare(2) + [frame('演出结算')])
        r.navigate()
        self.assertEqual(r.done, 1)
        self.assertEqual(r.played, [2])

    def test_unreadable_details_clear_stale_identity(self):
        r = make_runner(Options(mode='清 CP'), [frame('歌曲详情', 'EXPERT', song=1),
            frame('歌曲详情', 'expert已选中', '演出开始'), frame('暂停按钮')])
        with self.assertRaises(RuntimeError): r.navigate()
        self.assertFalse(r.played)
        self.assertNotIn('演出开始', r.presses)

    def test_pause_needs_actual_start_and_preparation_exit(self):
        r = make_runner(Options(mode='清 CP'), [frame('歌曲详情', 'expert已选中', song=1), frame('暂停按钮')])
        with self.assertRaises(RuntimeError): r.navigate()
        self.assertFalse(r.played)
        r = make_runner(Options(mode='清 CP'), [frame('歌曲详情', 'expert已选中', '演出开始', '暂停按钮', song=1),
            frame('歌曲详情', 'expert已选中', '暂停按钮', song=1), frame('暂停按钮'), frame('结算确定')])
        r.navigate()
        self.assertEqual(r.played, [1])
        self.assertEqual(r.presses, ['演出开始'])

    def test_result_transient_disappearance_does_not_click_entry(self):
        images = prepare() + [frame('演出结算', '下一步'), frame('挑战演出'), frame('演出结算', '下一步')]
        r = make_runner(Options(mode='清 CP', count=2), images)
        with self.assertRaises(EndScenario): r.navigate()
        self.assertEqual(r.done, 1)
        self.assertNotIn('挑战演出', r.presses)
        self.assertEqual(r.presses.count('下一步'), 1)

    def test_swipe_rechecks_page_and_will_not_swipe_a_dialog(self):
        r = make_runner(Options(mode='挖矿'), [frame('选歌界面'), frame('购买星石', '确定')])
        with self.assertRaises(RuntimeError): r.navigate()
        self.assertFalse(r.device.actions)

    def test_pick_direct_confirm_only_on_pick_context(self):
        r = make_runner(Options(mode='协力', pick='直接点确定'), [frame('确定'), frame('选曲方式', '确定')])
        with self.assertRaises(EndScenario): r.navigate()
        self.assertEqual(r.presses, ['确定'])

    def test_restart_checks_foreground_before_launching_game(self):
        from unittest.mock import patch
        r = make_runner(Options(mode='清 CP', auto_restart=True), [frame()])
        launched = []
        r.game.restart = lambda: launched.append(True)
        def not_game(): raise RuntimeError('所选游戏不在前台')
        r.foreground = not_game
        with patch('engine.time.monotonic', side_effect=[0, 101]):
            with self.assertRaises(RuntimeError): r.navigate()
        self.assertEqual(launched, [])

    def test_real_cn_same_page_selected_song_and_expert_confirm(self):
        from pathlib import Path
        from PIL import Image
        from vision import Vision as ActualVision
        from songbook import SongBook
        sample = Path(__file__).parent / 'tmp/practice/确认排练起点.png'
        if not sample.is_file():
            self.skipTest('Captured CN practice frame unavailable')
        image = Image.open(sample).convert('RGB')
        r = make_runner(Options(mode='挖矿', song=24), [image, image])
        r.book = SongBook(Path(__file__).parent.parent / 'AutoBangDream/_internal')
        r.vision = ActualVision(region='cn')
        # This test deliberately exercises recorded templates, independently
        # of the optional OCR runtime and multi-title OCR ambiguity.
        r.vision._ocr_initialized = True
        r.vision._ocr = None
        with self.assertRaises(EndScenario): r.navigate()
        self.assertEqual(r.presses, ['选曲确定'])
        self.assertFalse(r.played)

    def test_invalid_queue_and_wrong_selected_song(self):
        r = make_runner(Options(mode='挖矿', mining_queue='1,x'), [])
        with self.assertRaises(ValueError): r.navigate()
        r = make_runner(Options(mode='挖矿', mining_queue='2'), [frame('歌曲详情', 'EXPERT', '返回选歌', song=1)])
        with self.assertRaises(EndScenario): r.navigate()
        self.assertEqual(r.presses, ['返回选歌'])
        self.assertFalse(r.played)


if __name__ == '__main__':
    unittest.main()
