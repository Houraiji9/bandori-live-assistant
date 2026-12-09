import unittest
from types import SimpleNamespace
from selection import Selector, SelectionOptions, perform, mode_buttons


class Book:
    def search(self, text):
        return [SimpleNamespace(id=1, title='曲一'), SimpleNamespace(id=2, title='曲二'), SimpleNamespace(id=3, title='曲三')]
    def difficulties(self, sid):
        return ['hard', 'expert'] if sid in (1, 2, 3) else []


class Vision:
    def __init__(self, buttons=(), texts=()):
        self.buttons, self.words = set(buttons), texts
    def button(self, frame, names):
        return next(((n, .6, .4, .99) for n in names if n in self.buttons), None)
    def texts(self, frame):
        return self.words


class SelectionTests(unittest.TestCase):
    def test_explicit_mining_queue_preserves_repeats_and_advances_only_on_result(self):
        s=Selector(SelectionOptions('挖矿',mining_songs=(2,2,1,2),mining_filter=''),Book())
        observed=[]
        for sid in (2,2,1,2):
            self.assertEqual(s.target_id,sid)
            s.adopt_current(sid,confirmed=True)
            s.reset_selection()  # Retry/recovery must not advance the queue.
            self.assertEqual(s.target_id,sid)
            s.adopt_current(sid,confirmed=True);s.completed(sid);observed.append(sid)
        self.assertEqual(observed,[2,2,1,2]);self.assertEqual(s.completed_count,4)
        self.assertIsNone(s.target_id);self.assertTrue(s.exhausted)

    def test_visible_unachieved_mining_still_skips_completed_song(self):
        s=Selector(SelectionOptions('挖矿',visible_mining=True,mining_filter=''),Book())
        s.adopt_current(2,confirmed=True);s.completed(2)
        self.assertFalse(s.adopt_current(2,confirmed=True))
        self.assertEqual(s.step(None,Vision(['歌曲2','歌曲1']),'song_list').song_id,1)
    def test_convoy_random_auto_song_does_not_require_an_unrelated_chart(self):
        Selector(SelectionOptions('车队',song=999,pick='不指定歌曲',auto_song=True),Book())
        with self.assertRaises(ValueError):
            Selector(SelectionOptions('车队',song=999,pick='不指定歌曲',auto_song=False),Book())
    def test_room_two_line_label_selects_card_but_never_confirms_it(self):
        selector=Selector(SelectionOptions('协力',room='传说房间'),Book())
        vision=Vision(texts=[('首席',.5,.35,.99),('房间',.5,.40,.99),
                             ('传说',.76,.40,.99),('房间',.76,.46,.99)])
        decision=selector.step(None,vision,'room')
        self.assertEqual(decision.kind,'tap')
        self.assertEqual(decision.hit[0],'传说房间')
        self.assertAlmostEqual(decision.hit[1],.76)
        self.assertFalse(selector.room_ready)
        self.assertEqual(selector.step(None,vision,'room').kind,'wait')

    def test_ambiguous_or_misaligned_two_line_rooms_are_not_clicked(self):
        for words in ([('传说',.76,.40,.99),('房间',.5,.46,.99)],
                      [('传说',.76,.40,.99),('房间',.76,.46,.99),('传说',.5,.34,.99),('房间',.5,.40,.99)]):
            selector=Selector(SelectionOptions('协力',room='传说房间'),Book())
            self.assertEqual(selector.step(None,Vision(texts=words),'room').kind,'wait')

    def test_mining_advances_after_result_and_scrolls_then_confirms(self):
        s = Selector(SelectionOptions('挖矿', mining_songs=(1, 2), mining_filter=''), Book())
        self.assertEqual(s.step(None, Vision(['歌曲1']), 'song_list').kind, 'tap')
        self.assertEqual(s.current_song, None)
        self.assertEqual(s.step(None, Vision(['选中歌曲1']), 'song_list').kind, 'ready')
        s.completed(1)
        self.assertEqual(s.target_id, 2)
        self.assertEqual(s.step(None, Vision(['选中歌曲1']), 'song_list').kind, 'swipe')
        self.assertEqual(s.step(None, Vision(['歌曲2']), 'song_list').kind, 'tap')
        self.assertEqual(s.step(None, Vision(['选中歌曲1']), 'song_list').kind, 'wait')
        self.assertEqual(s.step(None, Vision(['选中歌曲2']), 'song_list').song_id, 2)
        s.completed(2)
        self.assertTrue(s.exhausted)
        self.assertIsNone(s.step(None, Vision(), 'song_list').song_id)

    def test_mining_requires_specific_unachieved_filter(self):
        s = Selector(SelectionOptions('挖矿'), Book())
        self.assertEqual(s.step(None, Vision(['歌曲1']), 'song_list').kind, 'wait')
        for name in ('筛选', '未达成', '筛选确定'):
            self.assertEqual(s.step(None, Vision([name]), 'song_list').hit[0], name)
        self.assertEqual(s.step(None, Vision(['歌曲1']), 'song_list').kind, 'tap')

    def test_cp_keeps_same_song_and_unconfirmed_result_refused(self):
        s = Selector(SelectionOptions('清 CP', song=2), Book())
        with self.assertRaises(ValueError):
            s.completed(2)
        s.step(None, Vision(['选中歌曲2']), 'song_list')
        s.completed(2)
        self.assertEqual(s.target_id, 2)

    def test_ocr_requires_bounds_exact_one_context_item(self):
        o = SelectionOptions('清 CP', row_box=(.1, .1, .8, .8), selected_box=(.8, .1, 1, .8))
        s = Selector(o, Book())
        words = [('曲一', .4, .3, .99), ('曲二', .4, .5, .99)]
        self.assertEqual(s.step(None, Vision(texts=words), 'song_list').hit[0], '曲一')
        self.assertIsNone(s.current_song)
        self.assertEqual(s.step(None, Vision(texts=[('曲一', .9, .3, .99)]), 'song_list').kind, 'ready')
        s = Selector(o, Book())
        self.assertEqual(s.step(None, Vision(texts=[('曲一', .4, .3, .99), ('曲一', .5, .4, .99)]), 'song_list').kind, 'swipe')

    def test_difficulty_and_room_need_selected_confirmation(self):
        s = Selector(SelectionOptions('协力', room='高手房间'), Book())
        self.assertEqual(s.step(None, Vision(['EXPERT']), 'difficulty').kind, 'wait')
        self.assertEqual(s.step(None, Vision(['选中歌曲1', 'EXPERT']), 'difficulty').kind, 'tap')
        self.assertEqual(s.step(None, Vision(['选中歌曲1']), 'difficulty').kind, 'wait')
        self.assertEqual(s.step(None, Vision(['选中歌曲1', 'expert已选中']), 'difficulty').kind, 'ready')
        self.assertEqual(s.step(None, Vision(['高手房间']), 'room').kind, 'tap')
        self.assertEqual(s.step(None, Vision(['高手房间已选中']), 'room').kind, 'ready')

    def test_suite_cycles_three_explicit_songs(self):
        s = Selector(SelectionOptions('组曲', same_song=False, suite_songs=(2, 1, 3)), Book())
        for number, sid in zip(('第一', '第二', '第三'), (2, 1, 3)):
            self.assertEqual(s.target_id, sid)
            hit = s.step(None, Vision(['选中歌曲%s' % sid, '开始%s首' % number]), 'suite')
            self.assertEqual(hit.hit[0], '开始%s首' % number)
            s.completed(sid)
        self.assertEqual(s.target_id, 2)

    def test_multiplayer_match_is_explicit_and_region_checked(self):
        for region in ('cn', 'jp'):
            Selector(SelectionOptions('对邦', region=region), Book())
        with self.assertRaises(ValueError):
            Selector(SelectionOptions('5v5', region='jp'), Book())
        s = Selector(SelectionOptions('协力', pick='不指定歌曲'), Book())
        self.assertEqual(s.step(None, Vision(['不指定歌曲']), 'pick').kind, 'tap')
        self.assertEqual(s.step(None, Vision(), 'pick').kind, 'wait')
        with self.assertRaises(ValueError):
            s.accept_matched(3)
        s.accept_matched(3, confirmed=True)
        self.assertEqual(s.target_id, 3)
        s.completed(3)
        self.assertEqual(mode_buttons(s.o)['entry'], ('协力演出', '公开房间'))

    def test_ui_pick_values_are_supported_and_scoped(self):
        s = Selector(SelectionOptions('协力', pick='直接点确定'), Book())
        self.assertEqual(s.step(None, Vision(['确定']), 'pick').hit[0], '确定')
        self.assertEqual(mode_buttons(s.o)['pick'], ('选曲确定', '确认选曲', '确定'))
        s = Selector(SelectionOptions('5v5', pick='单人匹配'), Book())
        self.assertEqual(s.step(None, Vision(['单人匹配']), 'pick').hit[0], '单人匹配')

    def test_bounded_scroll_and_cancel_releases_contact(self):
        s = Selector(SelectionOptions('清 CP', max_scrolls=1), Book())
        decision = s.step(None, Vision(), 'song_list')
        with self.assertRaises(TimeoutError):
            s.step(None, Vision(), 'song_list')
        class Device:
            released = False
            def touch(self, *args): pass
            def commit(self): pass
            def release(self): self.released = True
        d = Device()
        def cancel(seconds): raise InterruptedError()
        with self.assertRaises(InterruptedError): perform(d, decision, cancel)
        self.assertTrue(d.released)


if __name__ == '__main__':
    unittest.main()
