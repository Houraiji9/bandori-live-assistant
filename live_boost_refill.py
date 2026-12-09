"""Automatic CN Live Boost refill when remaining Live Boost drops below threshold.

Grounded in live 1280x720 CN captures:
- Top-right header pill: x=936..1165, y=22..56, flame + `cur /cap` + pink `+` at (1147, 39).
- Entry modal (`LIVE BOOST回复`): left `道具`, right `星石`, bottom `关闭`.
- Item modal (`回复量选择`):
  - `小型live boost饮料` (+1 / bottle), `live boost饮料` (+10 / bottle), each with `-`, qty, `+`, `>>`.
  - Footer `所持数 cur ▶ target`, `取消`, pink `回复` (dark maroon when disabled).
- Star modal (`回复量选择`):
  - Row 1 `x3 / 50`, Row 2 `x10 / ☆100`, `取消`.
"""
from refill_journal import RefillJournal, apply_payment, refill_lock
from uuid import uuid4
import copy
import json
from pathlib import Path
import re
import time

import cv2
import numpy as np
from PIL import Image
from captured_controls import matches_capture


REFILL_METHODS = ('小火罐', '大火罐', '100星石')
REFILL_THRESHOLD = 3
REFILL_CAP = 99
HEADER_PLUS_FALLBACK = (1147, 39)


class RefillRecord:
    """One run's transactions, saved before spending and after reading the new balance."""

    def __init__(self, runner, journal=None):
        self.journal = journal
        self._runner = runner
        directory = getattr(runner, 'run_directory', None)
        self.path = Path(directory) / '补火记录.json' if isinstance(directory, (str, Path)) else None
        self.data = dict(boost=0, small_cans=0, large_cans=0, stars=0, transactions=[], pending=None)
        if self.path and self.path.exists():
            self.data = json.loads(self.path.read_text(encoding='utf-8'))

    def save(self):
        if self.path is not None:
            from product_updates import _atomic_json
            _atomic_json(self.path, self.data)
        notify = getattr(self._runner, 'on_refill_change', None)
        if callable(notify):
            notify(copy.deepcopy(self.data))

    def begin(self, method, units, gain, before):
        if self.data['pending']:
            raise RuntimeError('本场还有一笔补火待核对，已停止继续提交')
        self.data['pending'] = dict(method=method, units=units, boost=gain, before=before, token=uuid4().hex,
                                    started_at=time.strftime('%Y-%m-%d %H:%M:%S'))
        if self.journal:
            self.journal.add(self.path, self.data['pending'])
        self.save()

    def confirm(self, after):
        apply_payment(self.data, self.data['pending'], after)
        self.save()
        if self.journal:
            self.journal.completed()


def plan_refill_steps(current_boost, method, amount):
    """Return (units_to_use, expected_boost_gain) respecting the 99 Live Boost cap."""
    cur = int(current_boost)
    amt = int(amount)
    if cur >= REFILL_THRESHOLD or amt <= 0 or cur >= REFILL_CAP:
        return 0, 0
    room = max(0, REFILL_CAP - cur)
    want = min(amt, room)
    if method == '小火罐':
        units = max(1, want)
        return units, units
    if method in ('大火罐', '100星石'):
        max_units = room // 10
        if max_units <= 0:
            return 0, 0
        units = min(max_units, max(1, (want + 9) // 10))
        return units, units * 10
    raise ValueError('不支持的补火形式：' + str(method))


def format_refill_hint(method, amount):
    """Compact human-readable UI summary for the chosen method and boost amount."""
    amt = max(1, min(90, int(amount)))
    if method == '小火罐':
        return f'<3火补{amt}火·{amt}罐'
    units = max(1, (amt + 9) // 10)
    gain = units * 10
    if method == '大火罐':
        return f'<3火补{gain}火·{units}罐'
    return f'<3火补{gain}火·{units * 100}星石'


def _short_clock(stamp, *, with_seconds=True):
    text = str(stamp or '').strip()
    if not text:
        return ''
    part = text.split()[-1]
    return part if with_seconds else part[:5]


def format_refill_session_label(refill, base='当前记录'):
    """Dropdown label for the active run entry on ResultsPage."""
    if not isinstance(refill, dict) or type(refill.get('boost')) is not int:
        return base
    label = f'{base} · 补 {refill["boost"]} 火'
    if refill.get('pending'):
        label += '（另有一笔待核对）'
    return label


def format_refill_summary(refill, *, detailed=False):
    """Single-line live refill summary for PerformPage and ResultsPage."""
    if not isinstance(refill, dict) or type(refill.get('boost')) is not int:
        return ''
    boost = refill['boost']
    small_cans = int(refill.get('small_cans') or 0)
    large_cans = int(refill.get('large_cans') or 0)
    stars = int(refill.get('stars') or 0)
    pending = refill.get('pending')
    txs = [tx for tx in (refill.get('transactions') or []) if isinstance(tx, dict)]

    if boost == 0 and not pending:
        return '本场补火 · 0 火（自动补火已开启）'

    parts = []
    if small_cans > 0:
        parts.append(f'小火罐 {small_cans}')
    if large_cans > 0:
        parts.append(f'大火罐 {large_cans}')
    if stars > 0:
        parts.append(f'星石 {stars}')

    extras = []
    if parts:
        extras.append('、'.join(parts))
    if txs:
        extras.append(f'{len(txs)} 笔')
        last = txs[-1]
        ts = _short_clock(last.get('confirmed_at') or last.get('started_at'), with_seconds=detailed)
        before, after = last.get('before'), last.get('after')
        method = str(last.get('method') or '').strip()
        if ts and before is not None and after is not None:
            extras.append(f'最近 {ts} {method} {before}→{after}' if (detailed and method) else f'最近 {ts} {before}→{after}')
        elif ts:
            extras.append(f'最近 {ts}')

    text = f'本场补火 · 累计 {boost} 火'
    if extras:
        text += f'（{" · ".join(extras)}）'
    if isinstance(pending, dict):
        p_method = str(pending.get('method') or '').strip()
        p_boost = pending.get('boost')
        if p_method and type(p_boost) is int:
            text += f' · 另有 1 笔待核对（{p_method} +{p_boost} 火）'
        else:
            text += ' · 另有 1 笔待核对'
    elif pending:
        text += ' · 另有 1 笔待核对'
    return text


def format_refill_tooltip(refill):
    """Multi-line hover tooltip listing every refill transaction in the session."""
    if not isinstance(refill, dict) or type(refill.get('boost')) is not int:
        return ''
    boost = refill['boost']
    small_cans = int(refill.get('small_cans') or 0)
    large_cans = int(refill.get('large_cans') or 0)
    stars = int(refill.get('stars') or 0)
    pending = refill.get('pending')
    txs = [tx for tx in (refill.get('transactions') or []) if isinstance(tx, dict)]

    lines = [f'本场补火记录 · 累计 {boost} 火（小火罐 {small_cans}、大火罐 {large_cans}、星石 {stars}）']
    for idx, tx in enumerate(txs, 1):
        ts = _short_clock(tx.get('confirmed_at') or tx.get('started_at'), with_seconds=True) or '--:--:--'
        method = str(tx.get('method') or '未知')
        units = tx.get('units', 1)
        gain = tx.get('boost', 0)
        before = tx.get('before', '?')
        after = tx.get('after', '?')
        lines.append(f'#{idx}  {ts}  {method} ×{units}（+{gain} 火，{before} → {after} 火）')
    if isinstance(pending, dict):
        ts = _short_clock(pending.get('started_at'), with_seconds=True) or '--:--:--'
        method = str(pending.get('method') or '未知')
        units = pending.get('units', 1)
        gain = pending.get('boost', 0)
        before = pending.get('before', '?')
        lines.append(f'待核对  {ts}  {method} ×{units}（预计 +{gain} 火，开补前 {before} 火）')
    elif pending:
        lines.append('另有一笔补火待核对')
    if not txs and not pending:
        lines.append('自动补火已开启，本场尚未触发补火')
    return '\n'.join(lines)


def _ocr_roi(vision, roi, *, min_score=0.45):
    if type(vision).__name__ == 'Vision' and '_run_ocr' not in vision.__dict__:
        return vision._run_ocr_roi(roi, min_score=min_score)
    return vision._run_ocr(roi)


def _pink_button_lit(pixels, cx, cy, half_w=55, half_h=18):
    patch = pixels[max(0, cy - half_h):min(720, cy + half_h),
                   max(0, cx - half_w):min(1280, cx + half_w)]
    if patch.size == 0:
        return False
    r = patch[:, :, 0].astype(np.int16)
    g = patch[:, :, 1].astype(np.int16)
    return float(((r > 210) & ((r - g) > 100)).mean()) >= 0.24


def _header_signature_visible(pixels):
    """Fast 0.2ms check for the unoccluded top-right CN Live Boost header pill."""
    pill = pixels[24:54, 940:1135]
    flame = pixels[28:50, 945:968]
    plus = pixels[26:52, 1135:1160]
    dark_ratio = float((pill.max(axis=2) < 115).mean())
    orange_ratio = float(((flame[:, :, 0] > 175) & (flame[:, :, 1] > 65) & (flame[:, :, 2] < 85)).mean())
    plus_r = plus[:, :, 0].astype(np.int16)
    plus_g = plus[:, :, 1].astype(np.int16)
    pink_plus = float(((plus_r > 195) & ((plus_r - plus_g) > 75)).mean())
    return dark_ratio >= 0.55 and orange_ratio >= 0.18 and pink_plus >= 0.22


def read_live_boost_header(vision, image, *, full_read=False):
    """Read `(current, max, plus_point)` from the top-right Live Boost pill, or None."""
    if not isinstance(image, (np.ndarray, Image.Image)):
        return None
    prepare = getattr(vision, '_prepare', None)
    pixels = prepare(image) if callable(prepare) else np.asarray(image)
    if not isinstance(pixels, np.ndarray) or pixels.shape != (720, 1280, 3) or pixels.dtype != np.uint8:
        return None
    if not _header_signature_visible(pixels):
        return None
    line_reader = vars(vision).get('_coop_level_ocr')
    if not full_read and line_reader is not None and '_run_ocr' not in vars(vision):
        try:
            reads, _ = line_reader(pixels[25:53, 973:1044], use_det=False, use_cls=False)
        except (OSError, RuntimeError, ValueError):
            reads = None
        if reads and len(reads)==1 and reads[0][1]>=.90:
            numbers = re.fullmatch(r'(\d{1,2})\s*/\s*(\d{1,2})', str(reads[0][0]).strip())
            if numbers:
                cur, cap = map(int, numbers.groups())
                # Retain the independent full-pill reading before initiating any refill.
                if cur >= REFILL_THRESHOLD and 5 <= cap <= 99:
                    try:
                        digits, _ = line_reader(pixels[23:52, 975:998], use_det=False, use_cls=False)
                    except (OSError, RuntimeError, ValueError):
                        digits = None
                    if (digits and len(digits)==1 and digits[0][1]>=.94
                            and str(digits[0][0]).strip()==str(cur)):
                        return dict(current=cur, max=cap, plus_point=HEADER_PLUS_FALLBACK, line_only=True)
    roi = pixels[16:64, 930:1170]
    words = _ocr_roi(vision, roi, min_score=0.50)
    if not words:
        return None
    left_tokens = sorted(
        [(fx, str(t).strip()) for t, fx, _, s in words if s >= 0.55 and fx < 0.58],
        key=lambda item: item[0],
    )
    blob = ''.join(tok for _, tok in left_tokens).replace(' ', '')
    match = re.search(r'(\d{1,3})/(\d{1,2})', blob)
    if not match:
        return None
    cur, cap = int(match.group(1)), int(match.group(2))
    if not (0 <= cur <= 999 and 5 <= cap <= 99):
        return None
    plus_pt = HEADER_PLUS_FALLBACK
    for t, fx, fy, s in words:
        if s >= 0.60 and str(t).strip() == '+' and fx >= 0.80:
            plus_pt = (930 + round(float(fx) * 240), 16 + round(float(fy) * 48))
            break
    return {'current': cur, 'max': cap, 'plus_point': plus_pt}


def _find_modal_box(pixels):
    white = cv2.inRange(pixels[::4, ::4], (235, 235, 235), (255, 255, 255))
    stats = cv2.connectedComponentsWithStats(white, connectivity=8)[2]
    best = None
    for x, y, w, h, area in stats[1:]:
        if 115 <= w <= 275 and 55 <= h <= 174 and abs(2 * x + w - 320) <= 16 and abs(2 * y + h - 180) <= 18:
            if area >= 0.45 * w * h:
                if best is None or area > best[4]:
                    best = (4 * x, 4 * y, 4 * (x + w), 4 * (y + h), area)
    return best[:4] if best else None


def classify_refill_modal(vision, pixels):
    """Classify the active Live Boost refill modal and extract exact button coordinates."""
    if not isinstance(pixels, np.ndarray) or pixels.shape != (720, 1280, 3):
        return None
    box = _find_modal_box(pixels)
    if box is None:
        return None
    left, top, right, bottom = box
    if matches_capture(pixels, 'refill/entry.png', 355, 129):
        return dict(kind='entry', items_pt=(497,440), star_pt=(782,440), close_pt=(640,545))
    if (matches_capture(pixels, 'refill/star-options.png', 355, 77)
            and matches_capture(pixels, 'refill/star-cancel.png', 518, 566)
            and _pink_button_lit(pixels, 802, 355)):
        return dict(kind='star', star100_pt=(802,355), star100_lit=True, cancel_pt=(639,602))
    roi = pixels[top:bottom, left:right]
    raw = _ocr_roi(vision, roi, min_score=0.45)
    if not raw:
        return None
    words = []
    for t, fx, fy, s in raw:
        cx = left + round(float(fx) * (right - left))
        cy = top + round(float(fy) * (bottom - top))
        words.append((str(t).strip(), cx, cy, float(s)))
    words.sort(key=lambda item: (item[2], item[1]))
    joined = ''.join(t.replace(' ', '') for t, _, _, s in words if s >= 0.50).casefold()

    def find_token(candidates, *, y_min=0, y_max=720, x_min=0, x_max=1280, min_s=0.70):
        hits = []
        for t, cx, cy, s in words:
            norm = t.replace(' ', '').casefold()
            if s >= min_s and y_min <= cy <= y_max and x_min <= cx <= x_max and norm in candidates:
                hits.append((cx, cy, norm, s))
        return hits

    # 1. Insufficient / purchase / error guard FIRST so we always abort cleanly.
    if any(bad in joined for bad in ('不足', '充值', '购买星石', '无法回复', '已达上限', '连接中断', '通信错误')):
        close_hits = find_token(('取消', '关闭'), y_min=bottom - 130, y_max=bottom)
        pt = (close_hits[0][0], close_hits[0][1]) if close_hits else None
        return {'kind': 'insufficient', 'close_pt': pt, 'text': joined}

    # 2. Entry modal: LIVE BOOST回复 (道具 / 星石 / 关闭)
    items_btn = find_token(('道具',), y_min=top + 180, y_max=bottom - 90)
    star_btn = find_token(('星石',), y_min=top + 180, y_max=bottom - 90)
    close_btn = find_token(('关闭',), y_min=bottom - 130, y_max=bottom)
    if items_btn and star_btn and ('liveboost' in joined or '回复' in joined):
        return {
            'kind': 'entry',
            'items_pt': (items_btn[0][0], items_btn[0][1]),
            'star_pt': (star_btn[0][0], star_btn[0][1]),
            'close_pt': (close_btn[0][0], close_btn[0][1]) if close_btn else (640, bottom - 65),
        }

    # 3. Item quantity modal: 回复量选择 + 饮料 + 取消 + 回复
    cancel_btn = find_token(('取消',), y_min=bottom - 130, y_max=bottom)
    reply_btn = find_token(('回复',), y_min=bottom - 130, y_max=bottom, x_min=620)
    if '回复量选择' in joined and ('饮料' in joined or '所持数' in joined) and cancel_btn and reply_btn:
        rows = {}
        for t, cx, cy, s in words:
            norm = t.replace(' ', '').casefold()
            if s < 0.70 or not (top + 40 <= cy <= bottom - 180):
                continue
            if '饮料' in norm or ('liveboost' in norm and '回复' not in norm and '最多' not in norm):
                key = '小火罐' if '小型' in norm else '大火罐'
                if key in rows:
                    continue
                plus_pt = None
                minus_pt = None
                max_btn_x = None
                for pt_t, px, py, ps in words:
                    if ps >= 0.55 and 25 <= py - cy <= 95:
                        tok = pt_t.strip()
                        if tok in ('>>', '>', '»') and px >= 805:
                            max_btn_x = px
                        elif tok == '+' and 710 <= px <= 805:
                            plus_pt = (px, py)
                        elif tok in ('-', '－', '—') and 490 <= px <= 575:
                            minus_pt = (px, py)
                # Guard against '+' colliding with the adjacent '>>' max button.
                if plus_pt is not None and max_btn_x is not None and max_btn_x - plus_pt[0] < 30:
                    plus_pt = None
                if minus_pt is None and plus_pt is not None:
                    # Symmetric '-' pill lies 234px left of verified '+' on the same row.
                    minus_pt = (max(480, plus_pt[0] - 234), plus_pt[1])
                stock = None
                for st_t, sx, sy, ss in words:
                    if ss >= 0.50 and 45 <= sy - cy <= 115 and 380 <= sx <= 515:
                        m = re.search(r'[x×]\s*(\d+)', st_t.casefold())
                        if m:
                            stock = int(m.group(1))
                            break
                rows[key] = {'label_y': cy, 'plus_pt': plus_pt, 'minus_pt': minus_pt, 'stock': stock}
        held_cur = held_target = None
        held_hits = [(cx, cy) for t, cx, cy, s in words if s >= 0.70 and '所持数' in t.replace(' ', '')]
        if held_hits:
            hy = held_hits[0][1]
            modal_w = right - left
            nums = sorted(
                [(cx, int(t.strip())) for t, cx, cy, s in words
                 if s >= 0.50 and abs(cy - hy) <= 22 and cx >= left + modal_w * 0.50 and t.strip().isdigit()],
                key=lambda item: item[0],
            )
            if len(nums) >= 2:
                held_cur, held_target = nums[-2][1], nums[-1][1]
            elif len(nums) == 1 and nums[0][0] >= left + modal_w * 0.72:
                held_target = nums[0][1]
        rep_pt = (reply_btn[0][0], reply_btn[0][1])
        return {
            'kind': 'items',
            'rows': rows,
            'held_cur': held_cur,
            'held_target': held_target,
            'cancel_pt': (cancel_btn[0][0], cancel_btn[0][1]),
            'reply_pt': rep_pt,
            'reply_lit': _pink_button_lit(pixels, rep_pt[0], rep_pt[1]),
        }

    # 4. Star Jewel modal: 回复量选择 + ☆100 / x10 + 取消 (no bottom 回复 button)
    if '回复量选择' in joined and cancel_btn and not reply_btn and '饮料' not in joined:
        star100_pt = None
        # Strictly locate the 100-Star-Jewel (+10 Live Boost) row — NEVER click the 50-Star (+3) row!
        # Require an explicit x10 marker (joined `x10` or split `x` + `10`) on the same row as `100`.
        x10_ys = []
        for t, cx, cy, s in words:
            norm = t.replace(' ', '').casefold()
            if s >= 0.60 and cx < 700 and re.fullmatch(r'[x×]10', norm):
                x10_ys.append(cy)
        # Support OCR splitting `x` and `10` into adjacent tokens on the same line.
        x_marks = [(cx, cy) for t, cx, cy, s in words if s >= 0.55 and cx < 660 and t.replace(' ', '').casefold() in ('x', '×')]
        for t, cx, cy, s in words:
            if s >= 0.65 and cx < 700 and t.strip() == '10':
                if any(0 <= cx - xx <= 45 and abs(cy - xy) <= 18 for xx, xy in x_marks):
                    x10_ys.append(cy)
        row50_ys = [cy for t, cx, cy, s in words
                    if s >= 0.60 and (
                        (cx >= 720 and re.search(r'(?<!\d)50(?!\d)', t.replace(' ', '')))
                        or (cx < 700 and re.fullmatch(r'[x×]3', t.replace(' ', '').casefold()))
                    )]
        reply_row_pts = [(cx, cy) for t, cx, cy, s in words if s >= 0.65 and cx >= 720 and t.replace(' ', '') == '回复']
        if x10_ys:
            for t, cx, cy, s in words:
                norm = t.replace(' ', '')
                if s >= 0.70 and cx >= 720 and re.search(r'(?<!\d)100(?!\d)', norm):
                    matched_xy = [xy for xy in x10_ys if abs(cy - xy) <= 35]
                    if not matched_xy:
                        continue
                    # Must sit cleanly below any 50-star / x3 row.
                    if row50_ys and cy <= max(row50_ys) + 55:
                        continue
                    # Aim at exact button center between closest same-row `回复` and `100`
                    # (never shift upward into row 1; if 50-row wasn't OCR'd, aim directly at `cy`).
                    row_reps = [ry for rx, ry in reply_row_pts if 0 <= cy - ry <= 38 and abs(rx - cx) <= 45]
                    target_y = (max(row_reps) + cy) // 2 if (row_reps and row50_ys) else cy
                    star100_pt = (cx, target_y)
                    break
        return {
            'kind': 'star',
            'star100_pt': star100_pt,
            'star100_lit': bool(star100_pt and _pink_button_lit(pixels, star100_pt[0], star100_pt[1])),
            'cancel_pt': (cancel_btn[0][0], cancel_btn[0][1]),
        }

    # 5. Confirmation modal after clicking 回复 / 回复☆100: has 取消 on left + pink 回复/确定/使用 on right
    if cancel_btn and ('liveboost' in joined or '回复' in joined or '星石' in joined or '饮料' in joined):
        confirm_hits = find_token(('回复', '确定', '确认', '使用', '是'), y_min=bottom - 130, y_max=bottom, x_min=620)
        if confirm_hits:
            cpt = (confirm_hits[0][0], confirm_hits[0][1])
            return {
                'kind': 'confirm',
                'confirm_pt': cpt,
                'confirm_lit': _pink_button_lit(pixels, cpt[0], cpt[1]),
                'cancel_pt': (cancel_btn[0][0], cancel_btn[0][1]),
                'text': joined,
            }

    if not cancel_btn and ('回复' in joined or 'liveboost' in joined):
        success = any(word in joined for word in ('回复完成','已回复','回复成功','成功回复','回复了','回复至'))
        done_hits = find_token(('关闭', '确定', 'ok', '确认') if success else ('关闭',),
                               y_min=bottom - 130, y_max=bottom, x_min=520, x_max=760)
        if done_hits:
            return {'kind': 'done', 'success': success, 'close_pt': (done_hits[0][0], done_hits[0][1])}

    return None


def _tap_canonical(runner, point, *, hold=0.04):
    runner.wait()
    runner.foreground()
    x, y = point
    sx, sy = runner.vision._to_screen(x / 1280, y / 720)
    runner.device.tap(sx, sy, hold_seconds=hold)
    runner._refill_last_input = time.perf_counter()


def _capture_rgb(runner):
    runner.wait()
    if callable(getattr(type(runner), 'frame_latest', None)):
        now = time.perf_counter()
        if now - getattr(runner, '_refill_last_fg', 0.) >= .8:
            runner.foreground()
            runner._refill_last_fg = now
        cutoff = max(getattr(runner, '_refill_last_input', 0.), now - .65)
        image, stamp, _ = runner.frame_latest(timeout=.06, allow_cached_after=cutoff)
        if stamp < cutoff:
            image = runner.frame(fast=False)
        return image, runner.vision._prepare(image)
    runner.foreground()
    from device import DeviceError
    try:
        image = runner.frame(fast=True)
    except DeviceError as exc:
        if str(exc) != '等待新视频帧超时':
            raise
        image = runner.frame(fast=False)
    return image, runner.vision._prepare(image)


def _dismiss_any_refill_modal(runner, *, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _, pixels = _capture_rgb(runner)
        modal = classify_refill_modal(runner.vision, pixels)
        if modal is None:
            return
        pt = modal.get('cancel_pt') or modal.get('close_pt')
        if pt is None:
            return
        _tap_canonical(runner, pt)
        runner.wait(0.35)


def _wait_modal(runner, expected_kinds, *, timeout=4.0, required_control=None):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        _, pixels = _capture_rgb(runner)
        modal = classify_refill_modal(runner.vision, pixels)
        last = modal
        if modal and modal['kind'] in expected_kinds and (
                modal['kind']=='insufficient' or not required_control or modal.get(required_control)):
            return modal
        runner.wait(0.10)
    return last


def _finish_confirmation_and_close(runner, *, method, expected=None, timeout=90.0):
    """Confirm once, then wait through loading and stale balances for the expected header."""
    deadline = time.monotonic() + timeout
    confirmed = False
    receipt = False
    shifted_reads = 0
    last_header = None
    last_close = float('-inf')
    started = time.monotonic()
    waiting_logged = False
    image = None
    while time.monotonic() < deadline:
        if not waiting_logged and time.monotonic() - started >= 8:
            runner.log('补火仍在等待游戏回执或顶栏更新，继续核对余额')
            waiting_logged = True
        image, pixels = _capture_rgb(runner)
        modal = classify_refill_modal(runner.vision, pixels)
        if modal is None:
            header = read_live_boost_header(runner.vision, image)
            if header is not None:
                last_header = header['current']
                shifted = receipt and expected is not None and last_header == expected + 1
                if last_header == expected or shifted:
                    if header.get('line_only') or shifted:
                        header = read_live_boost_header(runner.vision, image, full_read=True)
                    if header and header['current'] == expected:
                        return header
                    if shifted and header and header['current'] == expected + 1:
                        shifted_reads += 1
                        if shifted_reads >= 2:
                            return header
                    else:
                        shifted_reads = 0
                else:
                    shifted_reads = 0
            else:
                shifted_reads = 0
            runner.wait(0.35)
            continue
        kind = modal['kind']
        if kind == 'insufficient':
            _dismiss_any_refill_modal(runner)
            raise RuntimeError(f'自动补火失败：「{method}」数量不足或已达回复上限，已安全取消')
        if kind == 'confirm' and not confirmed:
            txt = modal.get('text', '')
            if method in ('小火罐', '大火罐') and '星石' in txt:
                raise RuntimeError('道具补火时出现星石确认，已停止')
            if method == '100星石':
                # A balance such as “所持数100” cannot establish the purchase price.
                has_100 = bool(re.search(r'(?:消耗|花费|使用|支付)[：:]?(?:100(?:个|颗|枚)?星石|星石[×x*：:]?100(?!\d))'
                                         r'|(?<!\d)100(?:个|颗|枚)?星石(?:来|以|进行)?(?:回复|恢复)', txt))
                other_price = re.search(
                    r'(?:消耗|花费|使用|支付)[：:]?(?:50(?:个|颗|枚)?星石|星石[×x*：:]?50(?!\d))'
                    r'|(?<!\d)50(?:个|颗|枚)?星石(?:来|以|进行)?(?:回复|恢复)'
                    r'|[x×]3(?!\d)', txt)
                if other_price:
                    _dismiss_any_refill_modal(runner)
                    raise RuntimeError('自动补火安全拦截：星石确认弹窗文案与 100 星石不符，已取消')
                if not has_100:
                    runner.wait(0.30)
                    continue
            if modal.get('confirm_lit'):
                _tap_canonical(runner, modal['confirm_pt'])
                runner.log('自动补火 · 已点击消费确认，等待游戏回执')
                confirmed = True
                runner.wait(0.10)
                continue
        if kind == 'done' and time.monotonic() - last_close >= 1.5:
            receipt = receipt or bool(modal.get("success"))
            _tap_canonical(runner, modal['close_pt'])
            last_close = time.monotonic()
            runner.wait(0.10)
            continue
        runner.wait(0.20)
    directory = getattr(runner, 'run_directory', None)
    if isinstance(directory, (str, Path)) and isinstance(image, Image.Image):
        try:
            image.save(Path(directory) / '补火待核对.png')
        except OSError as exc:
            runner.log('未能保存补火现场截图：' + str(exc))
    raise RuntimeError(f'自动补火待核对：预期 {expected} 火，最后读到 {last_header if last_header is not None else "未知"}；已保留记录并停止继续消耗')


def ensure_live_boost(runner, *, threshold=REFILL_THRESHOLD, initial_frame=None,
                      deadline_seconds=90.0, require_header=False, header_timeout=8.0):
    """Check Live Boost on a CN lobby/room screen; auto-refill if `< threshold`.

    Returns True if a refill actually ran and increased Live Boost, False if already
    sufficient (or header not visible when `require_header=False`). Raises RuntimeError
    if refill was explicitly enabled and required (`require_header=True` with unreadable
    header, or `< threshold` refill could not safely complete).
    """
    options = runner.o
    if not getattr(options, 'auto_refill', False):
        return False
    if options.region != 'cn' or options.mode not in ('协力', '组曲', '对邦', '5v5'):
        return False
    runner.wait()
    image = initial_frame if initial_frame is not None else _capture_rgb(runner)[0]
    header = read_live_boost_header(runner.vision, image)
    if header is None and require_header:
        hdr_deadline = time.monotonic() + max(0.0, header_timeout)
        while header is None and time.monotonic() < hdr_deadline:
            runner.wait(0.20)
            image, _ = _capture_rgb(runner)
            header = read_live_boost_header(runner.vision, image)
    if header is None:
        if require_header:
            raise RuntimeError('自动补火已开启，但未能读取顶栏 Live Boost 体力，已安全停止避免误开局')
        runner.log('自动补火提示 · 当前画面未读到顶栏体力，本模式不拦截继续执行')
        return False
    before = header['current']
    if before >= threshold:
        return False

    method = options.refill_method
    amount = options.refill_amount
    units, expected_gain = plan_refill_steps(before, method, amount)
    if units <= 0:
        return False
    directory = getattr(runner, 'run_directory', None)
    root = getattr(runner, 'refill_state_root', None)
    if not isinstance(root, (str, Path)) and isinstance(directory, (str, Path)):
        directory = Path(directory)
        root = directory.parent.parent if directory.parent.name in ('演出记录', '活动演出') else directory
    if not isinstance(root, (str, Path)):
        root = None
    root = Path(root) if root is not None else None
    with refill_lock(root):
        journal = RefillJournal(root) if root is not None else None
        if journal:
            journal.check()
        return _submit_refill(runner, header, before, threshold, method, units, expected_gain, deadline_seconds, journal)


def _submit_refill(runner, header, before, threshold, method, units, expected_gain, deadline_seconds, journal):
    record = RefillRecord(runner, journal)
    if record.data['pending']:
        raise RuntimeError('本场还有一笔补火待核对，已停止继续提交')

    unit_word = '次' if method == '100星石' else '罐'
    runner.log(f'自动补火 · 当前 {before}/{header["max"]} 火（不足 {threshold} 火），'
               f'使用「{method}」补充约 {expected_gain} 火（{units} {unit_word}）')
    deadline = time.monotonic() + deadline_seconds

    try:
        if method in ('小火罐', '大火罐'):
            _tap_canonical(runner, header['plus_point'])
            entry = _wait_modal(runner, ('entry', 'insufficient'), timeout=3.5)
            if not entry or entry['kind'] != 'entry':
                _dismiss_any_refill_modal(runner)
                raise RuntimeError('自动补火失败：点击顶栏「+」后未观察到 LIVE BOOST 回复弹窗')
            _tap_canonical(runner, entry['items_pt'])
            items = _wait_modal(runner, ('items', 'insufficient'), timeout=3.5)
            if not items or items['kind'] != 'items':
                _dismiss_any_refill_modal(runner)
                raise RuntimeError('自动补火失败：未观察到道具回复量选择界面')
            row = items['rows'].get(method)
            if row is None or row.get('stock') == 0 or row.get('plus_pt') is None:
                _dismiss_any_refill_modal(runner)
                raise RuntimeError(f'自动补火失败：未找到可用的「{method}」加号按钮或库存为 0，已安全取消')
            stock = row.get('stock')
            if stock is not None and stock < units:
                runner.log(f'自动补火提示：「{method}」当前库存仅 {stock} 罐，调整本次使用 {stock} 罐')
                units = stock
                expected_gain = units * (1 if method == '小火罐' else 10)
            target_boost = min(REFILL_CAP, before + expected_gain)
            # Tap '+' the planned number of times, then strictly verify via OCR `所持数 cur ▶ target`.
            for _ in range(units):
                if time.monotonic() >= deadline:
                    raise TimeoutError('自动补火操作超时')
                _tap_canonical(runner, row['plus_pt'], hold=0.025)
                runner.wait(0.11)
            runner.wait(0.25)
            for _ in range(6):
                _, px = _capture_rgb(runner)
                items = classify_refill_modal(runner.vision, px)
                if not items or items['kind'] != 'items':
                    break
                cur_row = items['rows'].get(method) or row
                held_target = items.get('held_target')
                if held_target is None or held_target == target_boost:
                    break
                step_delta = 1 if method == '小火罐' else 10
                if held_target < target_boost and (target_boost - held_target) >= step_delta and cur_row.get('plus_pt'):
                    _tap_canonical(runner, cur_row['plus_pt'], hold=0.025)
                    runner.wait(0.18)
                elif held_target > target_boost and (held_target - target_boost) >= step_delta and cur_row.get('minus_pt'):
                    _tap_canonical(runner, cur_row['minus_pt'], hold=0.025)
                    runner.wait(0.18)
                else:
                    break
            # Hard invariant: NEVER press 回复 unless OCR confirmed exact target_boost AND button is lit!
            if (not items or items['kind'] != 'items'
                    or not items.get('reply_lit')
                    or items.get('held_target') != target_boost):
                observed = items.get('held_target') if isinstance(items, dict) else None
                _dismiss_any_refill_modal(runner)
                raise RuntimeError(
                    f'自动补火安全拦截：「{method}」目标火数未对齐（预期 {target_boost}，实读 {observed}），已取消'
                )
            record.begin(method, units, expected_gain, before)
            _tap_canonical(runner, items['reply_pt'])
            runner.wait(0.45)
            after_hdr = _finish_confirmation_and_close(runner, method=method, expected=target_boost, timeout=deadline_seconds)
            record.confirm(after_hdr['current'])
        else:
            after_hdr = header
            for _ in range(units):
                prev_boost = after_hdr['current']
                _tap_canonical(runner, after_hdr['plus_point'])
                entry = _wait_modal(runner, ('entry', 'insufficient'), timeout=min(20., deadline_seconds))
                if not entry or entry['kind'] != 'entry':
                    _dismiss_any_refill_modal(runner)
                    raise RuntimeError('自动补火失败：未观察到 LIVE BOOST 回复弹窗')
                _tap_canonical(runner, entry['star_pt'])
                runner.log('自动补火 · 已打开星石选项')
                star = _wait_modal(runner, ('star', 'insufficient'), timeout=min(20., deadline_seconds),
                                   required_control='star100_lit')
                if not star or star['kind'] != 'star' or not star.get('star100_pt') or not star.get('star100_lit'):
                    _dismiss_any_refill_modal(runner)
                    raise RuntimeError('自动补火失败：未找到亮起的「100星石 / x10」回复按钮，已安全取消')
                record.begin(method, 1, 10, prev_boost)
                _tap_canonical(runner, star['star100_pt'])
                runner.log('自动补火 · 已选择 100 星石档')
                runner.wait(0.10)
                after_hdr = _finish_confirmation_and_close(runner, method=method, expected=prev_boost+10,
                                                          timeout=deadline_seconds)
                record.confirm(after_hdr['current'])
        counts = record.data
        runner.log(f'自动补火完成 · Live Boost {before} → {after_hdr["current"]}/{after_hdr["max"]} · '
                   f'本场累计 {counts["boost"]} 火，小罐 {counts["small_cans"]}、大罐 {counts["large_cans"]}、星石 {counts["stars"]}')
        return True
    except BaseException:
        if not record.data['pending'] and not runner.stop.is_set():
            try:
                _dismiss_any_refill_modal(runner, timeout=2.0)
            except Exception:
                pass
        raise
