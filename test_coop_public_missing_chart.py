"""Recognized convoy draws must acquire a public chart before adoption."""
import unittest
from unittest.mock import Mock
from test_navigation import Options, make_runner, frame, EndScenario


class PublicConvoyChartTests(unittest.TestCase):
    def runner(self, **options):
        r = make_runner(Options(**options), [frame('匹配歌曲', 'EXPERT', song=3)])
        r.book.public_downloads = True
        search = r.book.search
        r.book.search = lambda text, **kwargs: search(text)
        r.stop = object()
        available = {(1, 'expert')}
        def ensure(sid, difficulty, stop):
            available.add((sid, difficulty))
        r.book.ensure_available_chart = Mock(side_effect=ensure)
        r.book.difficulties = lambda sid: ['expert'] if (sid, 'expert') in available else []
        return r

    def test_cn_auto_convoy_acquires_actual_draw_before_selector_adoption(self):
        r = self.runner(mode='车队', region='cn', song=1, auto_song=True)
        with self.assertRaises(EndScenario):
            r.navigate()
        r.book.ensure_available_chart.assert_called_once_with(3, 'expert', r.stop)
        self.assertNotIn('准备完毕', r.presses)

    def test_cn_public_coop_also_acquires_without_fast_capture(self):
        r = self.runner(mode='协力', region='cn', song=1)
        with self.assertRaises(EndScenario):
            r.navigate()
        r.book.ensure_available_chart.assert_called_once_with(3, 'expert', r.stop)

    def test_fixed_convoy_does_not_adopt_or_download_other_song(self):
        r = self.runner(mode='车队', region='cn', song=1, auto_song=False)
        with self.assertRaises(ValueError):
            r.navigate()
        r.book.ensure_available_chart.assert_not_called()
        self.assertEqual(r.played, [])

    def test_jp_retains_existing_local_chart_requirement(self):
        r = self.runner(mode='车队', region='jp', song=1, auto_song=True)
        with self.assertRaises(ValueError):
            r.navigate()
        r.book.ensure_available_chart.assert_not_called()

    def test_failed_actual_chart_acquisition_cannot_ready_or_play_old_song(self):
        r = self.runner(mode='车队', region='cn', song=1, auto_song=True)
        r.book.ensure_available_chart.side_effect = ValueError('actual chart unavailable')
        with self.assertRaisesRegex(ValueError, 'actual chart unavailable'):
            r.navigate()
        self.assertEqual(r.played, [])
        self.assertNotIn('准备完毕', r.presses)


if __name__ == '__main__':
    unittest.main()
