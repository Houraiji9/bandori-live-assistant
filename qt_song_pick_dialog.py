"""国服公开协力准备页曲名未识别时的快速手动定位弹窗。

设计原则：
* 非模态、置顶显示，不阻塞主窗口事件循环与紧急停止按钮。
* 展示当前准备页曲名与等级截图、15 秒实时倒计时、自动候选与全曲库模糊搜索。
* 支持键盘极速操作：打开即聚焦搜索框，↑/↓ 选曲，Enter 确认并自动记住该曲名图。
* Esc 仅清空搜索框，绝不误触发主窗口全局紧急停止。
* 超时或点击「立即关闭游戏并重启」时，由引擎直接关闭游戏退房并重启续刷。
"""
from __future__ import annotations

from difflib import SequenceMatcher
import re
import time
from typing import Any, Dict, List, Optional, Sequence

from PySide6.QtCore import Qt, QEvent, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QProgressBar, QPushButton, QVBoxLayout,
)

from coop_line_recognition import contains_kana, normalize_kana_title
from qt_style import set_tone
from songbook import DIFFICULTIES
from vision import normalize_catalog_title

_LEVEL_TOKEN_RE = re.compile(r'^(?:lv\.?\s*)?(\d{1,2})$', re.IGNORECASE)


def _fold_kana_search(text: str) -> str:
    """Fold katakana (ァ-ヶ) into hiragana plus kana normalization for fuzzy search."""
    base = normalize_kana_title(text)
    return ''.join(
        chr(ord(ch) - 0x60) if '\u30a1' <= ch <= '\u30f6' else ch
        for ch in base
    )


def _is_subsequence(needle: str, haystack: str) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    it = iter(haystack)
    return all(ch in it for ch in needle)


def _subsequence_span_score(needle: str, haystack: str) -> float:
    """Ordered subsequence score in [0, 1], higher when matched chars are tightly grouped."""
    if not needle or len(needle) > len(haystack):
        return 0.0
    pos = -1
    first = -1
    for ch in needle:
        pos = haystack.find(ch, pos + 1)
        if pos < 0:
            return 0.0
        if first < 0:
            first = pos
    span = max(len(needle), pos - first + 1)
    density = len(needle) / span
    coverage = len(needle) / max(len(haystack), 1)
    return 0.55 * density + 0.45 * coverage


def build_song_catalog(backend) -> List[Dict[str, Any]]:
    """Build an in-memory multi-language search index from backend book/songs."""
    entries: List[Dict[str, Any]] = []
    book = getattr(backend, 'book', None)
    metadata = getattr(book, '_metadata', None) if book is not None else None
    bands = getattr(book, '_bands', None) if book is not None else None
    if isinstance(metadata, dict) and metadata:
        meta_items = None
        for _ in range(2):
            try:
                meta_items = list(metadata.items())
                break
            except RuntimeError:
                meta_items = None
        band_map = {}
        if isinstance(bands, dict):
            try:
                band_map = dict(bands)
            except RuntimeError:
                band_map = {}
        for raw_sid, meta in (meta_items or ()):
            if not str(raw_sid).isdigit() or not isinstance(meta, dict):
                continue
            sid = int(raw_sid)
            raw_titles = [str(t).strip() for t in meta.get('musicTitle', []) if isinstance(t, str) and t.strip()]
            if not raw_titles:
                continue
            music_title = meta.get('musicTitle', [])
            display = (str(music_title[3]).strip() if len(music_title) > 3 and music_title[3]
                       else raw_titles[0])
            band_meta = band_map.get(str(meta.get('bandId')), {}) if isinstance(band_map, dict) else {}
            band_names = [str(b).strip() for b in band_meta.get('bandName', []) if isinstance(b, str) and b.strip()]
            band_display = (str(band_meta.get('bandName', [])[3]).strip()
                            if len(band_meta.get('bandName', [])) > 3 and band_meta.get('bandName', [])[3]
                            else (band_names[0] if band_names else ''))
            levels: Dict[str, Optional[int]] = {}
            diff_dict = meta.get('difficulty', {})
            if isinstance(diff_dict, dict):
                for idx, key in enumerate(DIFFICULTIES):
                    info = diff_dict.get(str(idx))
                    if isinstance(info, dict):
                        lv = info.get('playLevel')
                        levels[key] = int(lv) if isinstance(lv, int) and lv > 0 else None
            norm_titles = list(dict.fromkeys(
                nt for t in raw_titles for nt in (normalize_catalog_title(t),) if nt
            ))
            kana_titles = list(dict.fromkeys(
                kt for t in raw_titles if contains_kana(t) for kt in (_fold_kana_search(t),) if kt
            ))
            entries.append({
                'song_id': sid,
                'title': display,
                'all_titles': list(dict.fromkeys(raw_titles)),
                'lower_titles': [t.casefold() for t in dict.fromkeys(raw_titles)],
                'norm_titles': norm_titles,
                'kana_titles': kana_titles,
                'band': band_display,
                'band_search': ' '.join(b.casefold() for b in band_names),
                'band_norm': [normalize_catalog_title(b) for b in band_names if normalize_catalog_title(b)],
                'levels': levels,
            })
        entries.sort(key=lambda item: item['song_id'])
        return entries

    # Lightweight fallback for preview/mock backends exposing backend.search('').
    songs_map = getattr(backend, '_songs', None)
    songs = list(songs_map.values()) if isinstance(songs_map, dict) and songs_map else []
    if not songs and callable(getattr(backend, 'search', None)):
        try:
            songs = list(backend.search(''))
        except Exception:
            songs = []
    for song in songs:
        sid = int(getattr(song, 'id', 0) or 0)
        title = str(getattr(song, 'title', '') or '').strip()
        if sid <= 0 or not title:
            continue
        band = str(getattr(song, 'band', '') or '').strip()
        levels = {}
        for d in getattr(song, 'diffs', ()) or ():
            key = str(getattr(d, 'key', '') or '').lower()
            lv = getattr(d, 'level', None)
            if key:
                levels[key] = int(lv) if isinstance(lv, int) and lv > 0 else None
        nt = normalize_catalog_title(title)
        kt = _fold_kana_search(title) if contains_kana(title) else ''
        entries.append({
            'song_id': sid,
            'title': title,
            'all_titles': [title],
            'lower_titles': [title.casefold()],
            'norm_titles': [nt] if nt else [],
            'kana_titles': [kt] if kt else [],
            'band': band,
            'band_search': band.casefold(),
            'band_norm': [normalize_catalog_title(band)] if normalize_catalog_title(band) else [],
            'levels': levels,
        })
    entries.sort(key=lambda item: item['song_id'])
    return entries


def _token_match_score(entry: Dict[str, Any], token: str, difficulty: str) -> float:
    """Return >0 score if one whitespace-separated token matches the song entry."""
    tok_cf = token.casefold()
    tok_norm = normalize_catalog_title(token)
    tok_kana = _fold_kana_search(token) if contains_kana(token) else ''
    best = 0.0

    sid_text = str(entry['song_id'])
    if token.isdigit():
        if sid_text == token:
            best = max(best, 5.2)
        elif sid_text.startswith(token):
            best = max(best, 2.3)

    lv_match = _LEVEL_TOKEN_RE.match(token)
    if lv_match:
        target_lv = int(lv_match.group(1))
        cur_lv = entry['levels'].get(difficulty) if difficulty else None
        if cur_lv == target_lv:
            best = max(best, 3.6 if token.lower().startswith('lv') else 2.6)
        elif not difficulty and target_lv in entry['levels'].values():
            best = max(best, 2.4)

    for lt in entry['lower_titles']:
        if tok_cf == lt:
            best = max(best, 5.0)
        elif lt.startswith(tok_cf):
            best = max(best, 3.4)
        elif tok_cf in lt:
            best = max(best, 2.6)

    if tok_norm:
        for nt in entry['norm_titles']:
            if tok_norm == nt:
                best = max(best, 4.8)
            elif nt.startswith(tok_norm):
                best = max(best, 3.2)
            elif tok_norm in nt:
                best = max(best, 2.5)
            elif len(tok_norm) >= 2 and _is_subsequence(tok_norm, nt):
                best = max(best, 1.15 + 0.9 * _subsequence_span_score(tok_norm, nt))
            elif len(tok_norm) >= 2:
                ratio = SequenceMatcher(None, tok_norm, nt).ratio()
                if ratio >= 0.56:
                    best = max(best, ratio * 1.45)

    if tok_kana and len(tok_kana) >= 2:
        for kt in entry['kana_titles']:
            if tok_kana == kt:
                best = max(best, 4.6)
            elif kt.startswith(tok_kana):
                best = max(best, 3.0)
            elif tok_kana in kt:
                best = max(best, 2.4)
            elif _is_subsequence(tok_kana, kt):
                best = max(best, 1.1 + 0.85 * _subsequence_span_score(tok_kana, kt))

    if tok_cf and tok_cf in entry['band_search']:
        best = max(best, 1.8)
    elif tok_norm and any(tok_norm in bn for bn in entry['band_norm']):
        best = max(best, 1.7)

    return best


def filter_manual_song_catalog(
    catalog: Sequence[Dict[str, Any]],
    query: str,
    *,
    difficulty: str = '',
    observed_level: Optional[int] = None,
    candidates: Sequence[Dict[str, Any]] = (),
    limit: int = 60,
) -> List[Dict[str, Any]]:
    """Rank songs for the manual picker given optional OCR candidates and live query."""
    diff_key = str(difficulty or '').lower()
    by_id = {int(item['song_id']): item for item in catalog}
    cleaned = str(query or '').strip()

    if not cleaned:
        out: List[Dict[str, Any]] = []
        seen = set()
        for cand in candidates:
            sid = int(cand.get('song_id', 0) or 0)
            if sid <= 0 or sid in seen:
                continue
            seen.add(sid)
            meta = by_id.get(sid)
            lv = cand.get('level')
            if lv is None and meta is not None and diff_key:
                lv = meta['levels'].get(diff_key)
            out.append({
                'song_id': sid,
                'title': str(cand.get('title') or (meta['title'] if meta else f'#{sid}')),
                'band': str(cand.get('band') or (meta['band'] if meta else '')),
                'level': lv,
                'reason': str(cand.get('reason') or '系统候选'),
                'is_candidate': True,
                'has_diff': (diff_key in meta['levels']) if (meta is not None and diff_key) else True,
            })
        if observed_level is not None and diff_key and len(out) < limit:
            for item in catalog:
                sid = item['song_id']
                if sid in seen:
                    continue
                if item['levels'].get(diff_key) == observed_level:
                    seen.add(sid)
                    out.append({
                        'song_id': sid,
                        'title': item['title'],
                        'band': item['band'],
                        'level': observed_level,
                        'reason': f'同等级 Lv.{observed_level}',
                        'is_candidate': False,
                        'has_diff': True,
                    })
                    if len(out) >= limit:
                        break
        return out[:limit]

    tokens = [tok for tok in cleaned.split() if tok]
    cand_bonus = {int(c['song_id']): 0.35 for c in candidates if str(c.get('song_id', '')).isdigit()}
    cand_reason = {int(c['song_id']): str(c.get('reason') or '') for c in candidates if str(c.get('song_id', '')).isdigit()}

    scored = []
    for item in catalog:
        cur_lv = item['levels'].get(diff_key) if diff_key else None
        has_diff = (diff_key in item['levels']) if (diff_key and item['levels']) else True
        if diff_key and item['levels'] and not has_diff:
            # Never let manual search bind a song that has no chart for this room's difficulty.
            continue
        total = 0.0
        matched_all = True
        for tok in tokens:
            s = _token_match_score(item, tok, diff_key)
            if s <= 0.0:
                matched_all = False
                break
            total += s
        if not matched_all:
            continue
        if has_diff:
            total += 0.25
        reasons = []
        if observed_level is not None and cur_lv == observed_level:
            total += 0.60
            reasons.append(f'同等级 Lv.{observed_level}')
        if item['song_id'] in cand_bonus:
            total += cand_bonus[item['song_id']]
            if cand_reason.get(item['song_id']):
                reasons.append(cand_reason[item['song_id']])
        scored.append((total, item['song_id'], {
            'song_id': item['song_id'],
            'title': item['title'],
            'band': item['band'],
            'level': cur_lv,
            'reason': ' · '.join(dict.fromkeys(r for r in reasons if r)),
            'is_candidate': True,
            'has_diff': has_diff,
        }))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [pair[2] for pair in scored[:limit]]


class ManualSongPickDialog(QDialog):
    """置顶非模态 15 秒手动定曲弹窗。"""

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self._token: Optional[str] = None
        self._deadline: float = 0.0
        self._timeout_sec: float = 15.0
        self._submitted: bool = False
        self._expired: bool = False
        self._force_closing: bool = False
        self._difficulty: str = ''
        self._observed_level: Optional[int] = None
        self._candidates: List[Dict[str, Any]] = []
        self._catalog: List[Dict[str, Any]] = []
        self._catalog_book_id: Optional[int] = None

        self.setWindowTitle('曲名未识别 · 快速手动定位')
        self.setProperty('_manual_song_pick_dialog', True)
        self.setModal(False)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setMinimumSize(640, 520)
        self.resize(680, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # ---- 顶栏：标题 + 倒计时芯片
        header = QHBoxLayout()
        header.setSpacing(10)
        self.title_label = QLabel('准备页曲名未自动确证，请手动定位本局曲目')
        self.title_label.setObjectName('cardTitle')
        header.addWidget(self.title_label, 1)

        self.countdown_chip = QLabel('剩余 15.0 秒')
        self.countdown_chip.setObjectName('chip')
        set_tone(self.countdown_chip, 'warning')
        header.addWidget(self.countdown_chip)
        root.addLayout(header)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1500)
        self.progress.setValue(1500)
        self.progress.setTextVisible(False)
        root.addWidget(self.progress)

        # ---- 截图预览卡片
        preview_card = QFrame()
        preview_card.setObjectName('soft')
        preview_lay = QVBoxLayout(preview_card)
        preview_lay.setContentsMargins(12, 10, 12, 10)
        preview_lay.setSpacing(6)

        self.crop_label = QLabel('正在加载准备页曲名截图…')
        self.crop_label.setObjectName('shotPreview')
        self.crop_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.crop_label.setMinimumHeight(76)
        preview_lay.addWidget(self.crop_label)

        self.meta_label = QLabel('')
        self.meta_label.setObjectName('hint')
        self.meta_label.setWordWrap(True)
        preview_lay.addWidget(self.meta_label)
        root.addWidget(preview_card)

        # ---- 模糊搜索框
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText('模糊搜索曲名 / 假名 / ID / 乐队 / 等级（如 28 或 燦）…  ↑↓切换，Enter 确认')
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._refresh_list)
        self.search_edit.installEventFilter(self)
        root.addWidget(self.search_edit)

        self.list_hint = QLabel('自动候选与匹配结果（双击或按 Enter 确认）')
        self.list_hint.setObjectName('hint')
        root.addWidget(self.list_hint)

        # ---- 候选 / 搜索结果列表
        self.song_list = QListWidget()
        self.song_list.setAlternatingRowColors(False)
        self.song_list.itemDoubleClicked.connect(lambda _item: self.confirm_selected())
        self.song_list.currentItemChanged.connect(lambda _cur, _prev: self._sync_confirm_enabled())
        root.addWidget(self.song_list, 1)

        # ---- 底部操作区
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.learn_hint = QLabel('确认后自动记住该曲名图，下次同曲免弹窗')
        self.learn_hint.setObjectName('hint')
        footer.addWidget(self.learn_hint, 1)

        self.restart_btn = QPushButton('立即关闭游戏并重启')
        self.restart_btn.setObjectName('danger')
        self.restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restart_btn.clicked.connect(self.request_restart)
        footer.addWidget(self.restart_btn)

        self.confirm_btn = QPushButton('确认并记住（Enter）')
        self.confirm_btn.setObjectName('primary')
        self.confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_btn.clicked.connect(self.confirm_selected)
        footer.addWidget(self.confirm_btn)
        root.addLayout(footer)

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)

    def _ensure_catalog(self):
        book = getattr(self.backend, 'book', None)
        book_id = id(book) if book is not None else None
        if not self._catalog or book_id != self._catalog_book_id:
            self._catalog = build_song_catalog(self.backend)
            self._catalog_book_id = book_id

    def open_request(self, payload: Dict[str, Any]):
        self._ensure_catalog()
        self._token = str(payload.get('token') or '')
        self._submitted = False
        self._expired = False
        self._force_closing = False
        self._timeout_sec = max(1.0, float(payload.get('timeout_sec') or 15.0))
        raw_deadline = payload.get('deadline_mono')
        self._deadline = float(raw_deadline) if isinstance(raw_deadline, (int, float)) else (time.monotonic() + self._timeout_sec)
        self._difficulty = str(payload.get('difficulty') or '').lower()
        lv = payload.get('level')
        self._observed_level = int(lv) if isinstance(lv, int) else None
        self._candidates = list(payload.get('candidates') or [])

        # Load footer PNG crop.
        crop_png = payload.get('crop_png')
        pixmap = QPixmap()
        if isinstance(crop_png, (bytes, bytearray)) and crop_png:
            pixmap.loadFromData(bytes(crop_png), 'PNG')
        if not pixmap.isNull():
            scaled = pixmap.scaled(
                min(580, max(pixmap.width(), 460)),
                92,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.crop_label.setPixmap(scaled)
        else:
            self.crop_label.setPixmap(QPixmap())
            self.crop_label.setText('未取得曲名截图，请按画面中的曲名或等级搜索')

        parts = []
        if self._difficulty:
            parts.append('本方难度：%s' % self._difficulty.upper())
        if self._observed_level is not None:
            parts.append('识别等级：Lv.%d' % self._observed_level)
        ocr_texts = [str(t).strip() for t in (payload.get('ocr_texts') or []) if str(t).strip()]
        if ocr_texts:
            parts.append('OCR 片段：%s' % ' / '.join(ocr_texts[:3]))
        if not parts:
            parts.append('未能读出有效文字片段，请直接输入曲名关键字或曲目 ID 搜索')
        self.meta_label.setText('  ·  '.join(parts))

        self.progress.setRange(0, max(100, int(round(self._timeout_sec * 100))))
        self.progress.setValue(self.progress.maximum())
        self.restart_btn.setEnabled(True)

        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self._refresh_list('')

        self._tick()
        self._timer.start()
        self.show()
        self.raise_()
        self.activateWindow()
        self.search_edit.setFocus(Qt.FocusReason.PopupFocusReason)

    def close_request(self, token: Optional[str] = None, reason: str = ''):
        if token is not None and self._token is not None and token != self._token:
            return
        self._timer.stop()
        self._token = None
        self._submitted = True
        self._expired = True
        self._force_closing = True
        if self.isVisible():
            self.hide()

    def _refresh_list(self, text: Optional[str] = None):
        query = self.search_edit.text() if text is None else text
        results = filter_manual_song_catalog(
            self._catalog,
            query,
            difficulty=self._difficulty,
            observed_level=self._observed_level,
            candidates=self._candidates,
            limit=60,
        )
        self.song_list.clear()
        for item in results:
            lv_text = ('Lv.%d' % item['level']) if isinstance(item.get('level'), int) else 'Lv.—'
            band = item.get('band') or ''
            reason = item.get('reason') or ''
            label = '#%d  %s  ·  %s' % (item['song_id'], item['title'], lv_text)
            if band:
                label += '  ·  %s' % band
            if reason:
                label += '   [%s]' % reason
            row = QListWidgetItem(label)
            row.setData(Qt.ItemDataRole.UserRole, int(item['song_id']))
            self.song_list.addItem(row)
        # Never pre-select an arbitrary same-level filler row when OCR produced 0 candidates!
        if self.song_list.count() > 0 and (str(query).strip() or bool(results[0].get('is_candidate', True))):
            self.song_list.setCurrentRow(0)
        else:
            self.song_list.setCurrentRow(-1)
        if not str(query).strip():
            self.list_hint.setText(
                '系统自动候选（共 %d 项；可直接输入曲名、假名、ID 或等级筛选）' % self.song_list.count()
                if self.song_list.count() and bool(results[0].get('is_candidate', True)) else
                '暂无高相关自动候选（下方为同等级参考，需手动点选或输入关键词搜索后确认）'
                if self.song_list.count() else
                '暂无高相关自动候选，请在上方输入曲名关键字、ID 或等级搜索'
            )
        else:
            self.list_hint.setText(
                '模糊匹配结果（共 %d 项；按 Enter 确认当前高亮曲目）' % self.song_list.count()
                if self.song_list.count() else
                '未匹配到曲目，请尝试更短关键词、歌曲 ID 或等级数字（如 28）'
            )
        self._sync_confirm_enabled()

    def _sync_confirm_enabled(self):
        active = bool(self._token) and not self._submitted and not self._expired and (time.monotonic() < self._deadline)
        current = self.song_list.currentItem()
        self.confirm_btn.setEnabled(active and current is not None)

    def _tick(self):
        if not self._token or self._submitted:
            self._timer.stop()
            return
        remaining = max(0.0, self._deadline - time.monotonic())
        self.progress.setValue(int(round(remaining * 100)))
        if remaining <= 0.0:
            self._expired = True
            self._timer.stop()
            self.countdown_chip.setText('已超时 · 正在关闭游戏重启…')
            set_tone(self.countdown_chip, 'danger')
            self.confirm_btn.setEnabled(False)
            return
        self.countdown_chip.setText('剩余 %.1f 秒 · 超时自动退房重启' % remaining)
        set_tone(self.countdown_chip, 'danger' if remaining <= 5.0 else 'warning')

    def selected_song_id(self) -> Optional[int]:
        item = self.song_list.currentItem()
        if item is None:
            return None
        val = item.data(Qt.ItemDataRole.UserRole)
        return int(val) if isinstance(val, int) and val > 0 else None

    def confirm_selected(self) -> bool:
        if not self._token or self._submitted or self._expired or time.monotonic() >= self._deadline:
            return False
        sid = self.selected_song_id()
        if sid is None:
            return False
        token = self._token
        self._submitted = True
        self._timer.stop()
        submitter = getattr(self.backend, 'submit_manual_song_pick', None)
        ok = bool(submitter(token, sid)) if callable(submitter) else False
        self._token = None
        self.hide()
        return ok

    def request_restart(self) -> bool:
        if not self._token or self._submitted:
            return False
        token = self._token
        self._submitted = True
        self._timer.stop()
        aborter = getattr(self.backend, 'abort_manual_song_pick', None)
        ok = bool(aborter(token)) if callable(aborter) else False
        self._token = None
        self.hide()
        return ok

    def eventFilter(self, watched, event):
        if watched is self.search_edit and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
                count = self.song_list.count()
                if count > 0:
                    row = self.song_list.currentRow()
                    step = 5 if key in (Qt.Key.Key_PageDown, Qt.Key.Key_PageUp) else 1
                    if key in (Qt.Key.Key_Down, Qt.Key.Key_PageDown):
                        row = min(count - 1, row + step) if row >= 0 else 0
                    else:
                        row = max(0, row - step) if row >= 0 else 0
                    self.song_list.setCurrentRow(row)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if self.confirm_btn.isEnabled():
                    self.confirm_selected()
                return True
            if key == Qt.Key.Key_Escape:
                if self.search_edit.text():
                    self.search_edit.clear()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self.search_edit.text():
                self.search_edit.clear()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.confirm_btn.isEnabled():
                self.confirm_selected()
                event.accept()
                return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        # Refuse accidental X-button close while countdown is active so the user never
        # loses visibility of the kill timer; allow close only once finished or forced.
        if self._token and not self._submitted and not self._expired and not self._force_closing:
            self.list_hint.setText('请先选择曲目并按 Enter 确认，或点击「立即关闭游戏并重启」')
            event.ignore()
            return
        self._timer.stop()
        event.accept()
