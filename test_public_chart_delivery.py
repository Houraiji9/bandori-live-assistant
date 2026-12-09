"""Public-only fresh installs: no original program, device, or user settings."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine import Options, Runner
from selection import SelectionOptions, Selector
from songbook import SongBook, Touch, cache_bestdori_ssmc, compile_bestdori, compile_chart
import updates


CHART = [{'type':'BPM','beat':0,'bpm':120}, {'type':'Single','beat':1,'lane':3},
         {'type':'Slide','connections':[{'beat':2,'lane':1},{'beat':3,'lane':3,'hidden':True},{'beat':4,'lane':5,'flick':True}]}]


class PublicChartDeliveryTests(unittest.TestCase):
    def book(self, root):
        (root / 'all.5.json').write_text(json.dumps({'448':{'musicTitle':['Invincible Fighter']}, '570':{'musicTitle':['第ゼロ感']}}))
        return SongBook(root, root / 'overlay', public_downloads=True)

    def test_download_cache_matches_json_and_rebuilds_after_change(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            book = self.book(root)
            with patch.object(updates, '_fetch', return_value=json.dumps(CHART).encode()) as fetch:
                book.ensure_available_chart(448, 'expert', threading.Event())
                fetch.assert_called_once()
            source = book.official_chart_path(448, 'expert')
            generated = book.upstream_chart_path(448, 'expert')
            self.assertEqual(compile_chart(generated), compile_bestdori(CHART))
            self.assertEqual(book.events(448, 'expert'), compile_bestdori(CHART))
            self.assertEqual(book.difficulties(448), ['expert'])
            self.assertNotIn((448,'expert'), book._charts)
            original = generated.read_bytes()
            generated.write_bytes(b'corrupt')
            self.assertEqual(book.upstream_chart_path(448, 'expert').read_bytes(), original)
            changed = CHART + [{'type':'Single','beat':5,'lane':0}]
            source.write_text(json.dumps(changed))
            self.assertEqual(compile_chart(book.upstream_chart_path(448,'expert')), compile_bestdori(changed))

    def test_one_node_flick_stays_json_only(self):
        chart = [{'type':'BPM','beat':0,'bpm':120}, {'type':'Slide','connections':[{'beat':1,'lane':2,'flick':True}]}]
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);book=self.book(root)
            with patch.object(updates, '_fetch', return_value=json.dumps(chart).encode()):
                book.ensure_available_chart(448,'expert')
            self.assertIsNone(book.upstream_chart_path(448,'expert'))
            self.assertEqual(book.events(448,'expert'), compile_bestdori(chart))

    def test_random_match_can_download_before_accept_and_never_use_old_score(self):
        with tempfile.TemporaryDirectory() as t:
            book=self.book(Path(t))
            selector=Selector(SelectionOptions(mode='协力',pick='不指定歌曲'), book)
            self.assertIn(570, selector._songs)
            with self.assertRaises(ValueError):selector.accept_matched(570, confirmed=True)
            with patch.object(updates, '_fetch', return_value=json.dumps(CHART).encode()):
                book.ensure_available_chart(570,'expert')
            selector.accept_matched(570, confirmed=True)
            runner=Runner.__new__(Runner)
            runner.book=book;runner.stop=threading.Event()
            runner.o=Options(mode='协力',region='cn',diff='expert',gesture_engine='标准',profile='AP')
            runner._prepared_public_score=((448,'expert'), 'old-book', ['old-events'])
            runner.prepare_public_score(570)
            self.assertEqual(runner._prepared_public_score[0], (570,'expert'))
            self.assertEqual(runner._prepared_public_score[2], compile_bestdori(CHART))

    def test_traditional_book_does_not_auto_download(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            (root/'all.5.json').write_text('{}')
            with self.assertRaises(FileNotFoundError):SongBook(root, root/'overlay')
            (root/'assets/star/forassetbundle/startapp/musicscore').mkdir(parents=True)
            book=SongBook(root,root/'overlay')
            with patch.object(updates, '_fetch') as fetch:
                with self.assertRaises(ValueError):book.ensure_available_chart(448,'expert')
                fetch.assert_not_called()

    def test_reviewed_profiles_accept_only_explicit_verified_public_encodings(self):
        from challenge_song import SongChallengeObserver, VERIFIED_PUBLIC_ENCODINGS
        from challenge_streak import ChallengeError
        project=Path(__file__).resolve().parent
        for sid, level, count, title in ((448,27,856,'Invincible Fighter'), (570,25,637,'第ゼロ感')):
            with self.subTest(song=sid), tempfile.TemporaryDirectory() as t:
                root=Path(t)
                (root/'all.5.json').write_text(json.dumps({str(sid):{'musicTitle':[None,None,None,title], 'notes':{'3':count}, 'difficulty':{'3':{'playLevel':level}}}}))
                book=SongBook(root,root/'overlay',public_downloads=True)
                seed=project/'verification/portable-seed-20261115-022841/曲库/charts'/str(sid)/'expert.json'
                raw=json.loads(seed.read_text('utf-8-sig'))
                normalized=json.dumps(raw,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
                self.assertEqual(hashlib.sha256(normalized).hexdigest(), VERIFIED_PUBLIC_ENCODINGS[(sid,'expert')]['json'])
                with patch.object(updates,'_fetch',return_value=normalized):
                    book.ensure_available_chart(sid,'expert')
                observer=SongChallengeObserver(None,project/'presets/cn/challenge_songs'/f'{sid}-expert',book)
                self.assertEqual(observer.identity()['expected_notes'],count)
                source=book.official_chart_path(sid,'expert')
                raw.append({'type':'Single','beat':400,'lane':0})
                source.write_text(json.dumps(raw))
                with self.assertRaises(ChallengeError):
                    SongChallengeObserver(None,project/'presets/cn/challenge_songs'/f'{sid}-expert',book)


if __name__ == '__main__':unittest.main()
