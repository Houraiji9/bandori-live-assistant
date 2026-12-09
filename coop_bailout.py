"""Sixth-skill teammate disconnect detection and post-restart recovery for CN coop.

Reads the already-decoded video frame in the background observer thread only:
never blocks touch scheduling and never touches ADB during playback.
"""
from pathlib import Path
import json
import os
import re
import subprocess
import time

import cv2
import numpy as np
from PIL import Image


class CoopTeammateBailout(RuntimeError):
    """Confirmed teammate disconnect (<5 players) or near-end non-SSS in CN coop."""


# Old replay scripts imported these names from here. Load the detector only on demand.
_REPLAY_NAMES = frozenset(('CoopTeammateMonitor', 'analyze_coop_score_bar', 'skill6_check_time',
                           'sss_check_schedule', 'PLAYER_COLORS', 'PLAYER_LABELS', 'SSS_TICK_X',
                           '_column_color_blocks', '_score_bar_sss_metrics'))


def __getattr__(name):
    if name in _REPLAY_NAMES:
        import coop_score_bar_replay
        return getattr(coop_score_bar_replay, name)
    raise AttributeError(name)


SKILL_ACTIVATED_STATUSES = ('看见技能发动横幅', '看见技能返场横幅', '技能时段得分框亮起')
_PLAYER_ORDER = ('R', 'B', 'O', 'G', 'P')
_PLAYER_LABELS = {'R': '1P粉', 'B': '2P蓝', 'O': '3P橙', 'G': '4P绿', 'P': '5P紫'}
_SCORE_DIGITS_RE = re.compile(r'^\d{4,8}$')


def _extract_hud_bar(image, content=(0., 0., 1., 1.)):
    """Crop the 450x90 top-left score HUD after validating 16:9 aspect and white rims."""
    if not isinstance(image, Image.Image):
        return None
    l, t, r, b = content
    if min(r - l, b - t) <= 0 or abs(image.width * (r - l) / (image.height * (b - t)) - 16 / 9) > .035:
        return None
    from coop_skill_count import _part
    bar_frame = np.asarray(_part(image, content, (20, 20, 470, 110), (450, 90)).convert('RGB'))
    if (np.mean(bar_frame[7:11, 10:445].min(axis=2) >= 185) < .78
            or np.mean(bar_frame[37:41, 10:445].min(axis=2) >= 185) < .78):
        return None
    return bar_frame


def read_coop_score(image, content=(0., 0., 1., 1.), ocr=None):
    """Read the numeric team score directly below the top-left score bar.

    Returns ``(score_int, confidence)`` on a clean unoccluded HUD frame, or None.
    """
    bar_frame = _extract_hud_bar(image, content)
    if bar_frame is None or ocr is None:
        return None
    # Stay strictly inside the white score pill: below the top skill-glow rim
    # (y=42..46), above the bottom glow rim (y>=83), and left of the slanted
    # divider / '+xxxx' floating bonus popup (x>=191).
    num_crop = bar_frame[47:82, 42:190]
    if num_crop.ndim != 3 or num_crop.shape[0] < 4 or num_crop.shape[1] < 4 or num_crop.shape[2] < 3:
        return None
    # Reject potentially truncated reads only if true crimson digit ink reaches
    # the crop edge. Yellow/gold skill glow has red-blue>=45 but small red-green,
    # whereas crimson score digits satisfy both red-blue>=45 and red-green>=45.
    red = num_crop[:, :, 0].astype(np.int16)
    green = num_crop[:, :, 1].astype(np.int16)
    blue = num_crop[:, :, 2].astype(np.int16)
    digit_cols = np.flatnonzero((((red - blue) >= 45) & ((red - green) >= 45)).any(axis=0))
    if len(digit_cols) >= 4 and (int(digit_cols[0]) <= 1 or int(digit_cols[-1]) >= num_crop.shape[1] - 2):
        return None
    try:
        result, _ = ocr(num_crop, use_det=False, use_cls=False)
        if not result or len(result) != 1 or len(result[0]) < 2:
            return None
        raw_text, conf = str(result[0][0]), float(result[0][1])
    except (RuntimeError, OSError, ValueError, TypeError, IndexError):
        return None
    digits = raw_text.strip().replace(',', '').replace(' ', '')
    if conf < 0.94 or not _SCORE_DIGITS_RE.match(digits):
        return None
    return int(digits), conf


def _gap_has_rank_glare(bar, x0, x1):
    """True when an uncolored gap inside the bar contains bright low-saturation rank text / sparkles."""
    lo = max(0, int(x0))
    hi = min(bar.shape[1], int(x1))
    if hi - lo < 4:
        return False
    patch = bar[:, lo:hi]
    gray = patch.mean(axis=2)
    sat = patch.max(axis=2).astype(np.int16) - patch.min(axis=2).astype(np.int16)
    return float(((gray >= 145.0) & (sat <= 55)).mean()) >= 0.22


def analyze_coop_player_spans(image, content=(0., 0., 1., 1.)):
    """Measure ordered spans and raw colored widths (in px) for all 5 player slots R/B/O/G/P.

    Uses strict left-to-right order (1P粉 -> 2P蓝 -> 3P橙 -> 4P绿 -> 5P紫) so rank
    letters (S/SS/SSS) painted over 4P green do not falsely shrink 4P's span, while
    rejecting frames where a missing color's gap is occluded by rank-white glare.
    Returns None on darkened/occluded/early/noisy frames.
    """
    bar_frame = _extract_hud_bar(image, content)
    if bar_frame is None:
        return None
    from coop_score_bar_replay import _column_color_blocks
    bar = bar_frame[13:35, 42:448]
    blocks, total_cols, _ = _column_color_blocks(bar)
    if not blocks or total_cols < 200:
        return None
    first_x, last_x, col_sum = {}, {}, {}
    prev_rank = -1
    for label, x0, x1, cnt in blocks:
        if label not in _PLAYER_LABELS:
            return None
        rank = _PLAYER_ORDER.index(label)
        if rank < prev_rank:
            # Out-of-order color noise from sparkles/glare: discard this frame safely.
            return None
        prev_rank = rank
        first_x[label] = min(first_x[label], x0) if label in first_x else x0
        last_x[label] = max(last_x[label], x1) if label in last_x else x1
        col_sum[label] = col_sum.get(label, 0) + cnt
    present = [c for c in _PLAYER_ORDER if c in first_x]
    if not present:
        return None
    # Guard Case A against rank glyphs (S/SS/SSS) or sparkles completely covering one color slot.
    missing = tuple(c for c in _PLAYER_ORDER if c not in first_x)
    occluded_missing = set()
    for mc in missing:
        mrank = _PLAYER_ORDER.index(mc)
        left_neighbors = [c for c in present if _PLAYER_ORDER.index(c) < mrank]
        right_neighbors = [c for c in present if _PLAYER_ORDER.index(c) > mrank]
        if left_neighbors and right_neighbors:
            gap_l = last_x[left_neighbors[-1]] + 1
            gap_r = first_x[right_neighbors[0]]
            if gap_r - gap_l >= 8 and _gap_has_rank_glare(bar, gap_l, gap_r):
                occluded_missing.add(mc)
        elif left_neighbors and not right_neighbors:
            gap_l = last_x[left_neighbors[-1]] + 1
            if _gap_has_rank_glare(bar, gap_l, min(bar.shape[1], gap_l + 24)):
                occluded_missing.add(mc)
        elif right_neighbors and not left_neighbors:
            gap_r = first_x[right_neighbors[0]]
            if _gap_has_rank_glare(bar, max(0, gap_r - 24), gap_r):
                occluded_missing.add(mc)

    boundaries = []
    for idx, c in enumerate(present):
        if idx == 0:
            left = 0.0 if first_x[c] <= 12 else float(first_x[c])
        else:
            prev_c = present[idx - 1]
            left = (float(last_x[prev_c] + 1) + float(first_x[c])) * 0.5
        boundaries.append(left)
    boundaries.append(float(last_x[present[-1]] + 1))
    spans = {c: 0.0 for c in _PLAYER_ORDER}
    raw_widths = {c: 0.0 for c in _PLAYER_ORDER}
    for idx, c in enumerate(present):
        spans[c] = max(0.0, boundaries[idx + 1] - boundaries[idx])
        raw_widths[c] = float(last_x[c] - first_x[c] + 1)
    return dict(
        spans=spans,
        raw_widths=raw_widths,
        cols=col_sum,
        present=tuple(present),
        missing=missing,
        confirmed_missing=tuple(c for c in missing if c not in occluded_missing),
        total_cols=int(total_cols),
    )


class CoopSkillBailoutMonitor:
    """CN coop bailout supporting three independent user-selectable checks:

    1. ``check_skill`` (少技能): evaluates all 6 skill slots via CoopSkillCounter.
    2. ``check_short`` (少人): inspects ordered 5-player score-bar spans at Encore for
       either a completely missing color (<5 players) or a severely truncated sliver
       (<=22px and <=24% of the other 4 players' median, e.g. 0-HP / post-skill DC).
    3. ``check_score`` (未达到指定分数): reads the top-left team score near song end
       (last_note_t - 4.5s .. last_note_t - 1.5s) against ``min_score``.
    """

    def __init__(self, skill_counter, *, last_note_t=None, required_skills=6,
                 encore_grace=3.0, min_encore_wait=1.5, log=None,
                 check_skill=True, check_score=False, min_score=None,
                 check_short=False, content_box=(0., 0., 1., 1.), score_ocr=None):
        self.skill_counter = skill_counter
        self.last_note_t = float(last_note_t) if last_note_t is not None else None
        self.required_skills = int(required_skills)
        self.encore_grace = float(encore_grace)
        self.min_encore_wait = float(min_encore_wait)
        self.log = log
        self.check_skill = bool(check_skill)
        self.check_score = bool(check_score and min_score is not None and int(min_score) > 0)
        self.min_score = int(min_score) if self.check_score else None
        self.check_short = bool(check_short)
        self.content_box = tuple(content_box) if content_box else (0., 0., 1., 1.)
        self._score_ocr = score_ocr
        self._score_ocr_loaded = score_ocr is not None

        self.decision = None
        self.reason = None
        self.evidence_image = None
        self._last_encore_banner_count = 0
        self._decided_without_schedule = False

        self._skill_done = not self.check_skill
        self._short_done = not self.check_short
        self._score_done = not self.check_score

        self._short_samples = []  # [(chart_t, span_info)]
        self._next_short_t = -1.0
        self._score_samples = []  # [(chart_t, score_int, conf)]
        self._score_attempts = 0
        self._next_score_t = -1.0

    def _starts(self):
        schedule = getattr(self.skill_counter, 'schedule', None)
        starts = getattr(schedule, 'starts', ()) if schedule is not None else ()
        return tuple(starts) if len(starts) == 6 else ()

    def _skill_deadline(self):
        starts = self._starts()
        if starts:
            encore_t = float(starts[5])
            deadline = encore_t + self.encore_grace
            if self.last_note_t is not None:
                safe_end = self.last_note_t - 0.8
                if safe_end >= encore_t + self.min_encore_wait:
                    deadline = min(deadline, safe_end)
                elif self.last_note_t - 0.4 > encore_t:
                    deadline = min(deadline, self.last_note_t - 0.4)
                else:
                    deadline = min(deadline, self.last_note_t)
            return float(deadline)
        if self.last_note_t is not None:
            return float(max(1.0, self.last_note_t - 1.2))
        return None

    def _short_window(self):
        starts = self._starts()
        if self.last_note_t is None:
            if starts:
                return float(starts[5]) + 0.3, float(starts[5]) + 6.5
            return None, None
        safe_end = max(5.0, self.last_note_t - 1.5)
        if starts:
            # Never pull short-bar start backward ahead of Encore (starts[5] + 0.3).
            start = float(starts[5]) + 0.3
            if start > safe_end - 0.8:
                return None, None
            deadline = min(safe_end, max(start + 1.5, float(starts[5]) + 6.5))
            return float(start), float(deadline)
        start = max(8.0, self.last_note_t - 6.0)
        if start > safe_end - 0.8:
            return None, None
        return float(start), float(safe_end)

    def _score_window(self):
        if self.last_note_t is None:
            return None, None
        deadline = max(4.0, self.last_note_t - 1.5)
        start = max(3.0, deadline - 3.0)
        starts = self._starts()
        if starts:
            # Prefer starting after Encore has begun when enough tail remains.
            encore_floor = float(starts[5]) + 1.0
            if deadline - encore_floor >= 1.5:
                start = max(start, encore_floor)
        return float(start), float(deadline)

    @property
    def confirm_deadline(self):
        deadlines = []
        if self.check_skill and not self._skill_done:
            d = self._skill_deadline()
            if d is not None:
                deadlines.append(d)
        if self.check_short and not self._short_done:
            _, d = self._short_window()
            if d is not None:
                deadlines.append(d)
        if self.check_score and not self._score_done:
            _, d = self._score_window()
            if d is not None:
                deadlines.append(d)
        return max(deadlines) if deadlines else None

    @property
    def awaiting_decision(self):
        return self.decision is None and self.confirm_deadline is not None

    # Keep backwards-compatible attribute names if inspected externally.
    awaiting_sss = awaiting_decision

    @property
    def sss_confirm_at(self):
        return self.confirm_deadline

    def _has_encore_banner_nosched(self):
        samples = getattr(self.skill_counter, 'samples', ())
        encores = [t for t, banner, _ in samples if banner == '返场']
        return len(encores) >= 2 and (encores[-1] - encores[0]) >= 0.16

    def _trigger_bailout(self, picture, reason):
        # Populate reason and evidence_image BEFORE publishing decision='bailout' to play thread!
        self.reason = reason
        try:
            self.evidence_image = picture.copy() if picture is not None else None
        except Exception:
            self.evidence_image = None
        self.decision = 'bailout'
        return self.reason

    def _slot6_confirmed_missing(self, starts, chart_seconds):
        """Return True iff Slot 6 (Encore) was cleanly covered up to chart_seconds with zero skill feedback."""
        start = float(starts[5])
        end = min(float(chart_seconds), self.skill_counter._end(5, starts))
        if end < start + 0.9:
            return False
        samples = getattr(self.skill_counter, 'samples', ())
        rows = [s for s in samples if start + 0.12 <= s[0] <= end + 0.05]
        neutral = any(not banner and not glow for t, banner, glow in samples if start - 1.8 <= t <= start + 0.25)
        if not neutral or len(rows) < 4:
            return False
        if any(banner or glow for _, banner, glow in rows):
            return False
        times = [start + 0.12] + [t for t, _, _ in rows] + [end]
        return max(b - a for a, b in zip(times, times[1:])) <= 0.70

    def _get_score_ocr(self):
        if not self._score_ocr_loaded:
            self._score_ocr_loaded = True
            try:
                from coop_line_recognition import RecognitionOnly
                self._score_ocr = RecognitionOnly()
            except (ImportError, RuntimeError, OSError, ValueError):
                self._score_ocr = None
        return self._score_ocr

    def _observe_skill(self, picture, chart_seconds, starts):
        if self._skill_done:
            if self._decided_without_schedule and starts:
                self._skill_done = False
                self._decided_without_schedule = False
            else:
                return None
        if starts:
            encore_start = float(starts[5])
            if chart_seconds < encore_start + 0.25:
                return None
            slots = self.skill_counter._slots(starts, 6)
            slot6_active = slots[5]['status'] in SKILL_ACTIVATED_STATUSES
            activated = sum(1 for s in slots if s['status'] in SKILL_ACTIVATED_STATUSES)
            confirmed_missing_1_to_5 = [
                str(i) for i, s in enumerate(slots[:5], 1) if s['status'] == '覆盖完整，未见发动反馈'
            ]
            uncertain_1_to_5 = [
                str(i) for i, s in enumerate(slots[:5], 1)
                if s['status'] not in SKILL_ACTIVATED_STATUSES and s['status'] != '覆盖完整，未见发动反馈'
            ]
            deadline = self._skill_deadline()

            if slot6_active:
                if activated >= self.required_skills:
                    self._skill_done = True
                    if callable(self.log):
                        self.log('返场技能核对通过 · 已累计 %d/%d 个技能，继续正常打完' %
                                 (activated, self.required_skills))
                    return None
                if (6 - len(confirmed_missing_1_to_5)) < self.required_skills:
                    return self._trigger_bailout(
                        picture,
                        '返场技能处核对未满 %d 个技能（仅累计 %d/%d 个 · 确证缺少第 %s 技能）' % (
                            self.required_skills, activated, self.required_skills,
                            '、'.join(confirmed_missing_1_to_5),
                        ),
                    )
                self._skill_done = True
                if callable(self.log):
                    self.log('返场技能核对通过 · 已确证 %d/%d 个技能，第 %s 技能采样/反馈未达漏技确证标准，避免高分局误跳不触发跳车' % (
                        activated, self.required_skills, '、'.join(uncertain_1_to_5) or '未知'))
                return None

            if deadline is not None and chart_seconds >= deadline:
                if activated >= self.required_skills:
                    self._skill_done = True
                    if callable(self.log):
                        self.log('返场技能核对通过 · 已累计 %d/%d 个技能，继续正常打完' %
                                 (activated, self.required_skills))
                    return None
                if activated == 0 and all(s['status'] in ('本局尚未验证反馈可见', '采样不足') for s in slots):
                    self._skill_done = True
                    if callable(self.log):
                        self.log('返场技能核对 · 全曲未检测到任何技能弹窗（请确认游戏内已开启技能弹窗显示），未触发跳车')
                    return None
                confirmed_missing = list(confirmed_missing_1_to_5)
                if self._slot6_confirmed_missing(starts, chart_seconds):
                    confirmed_missing.append('6')
                if (6 - len(confirmed_missing)) < self.required_skills and activated > 0:
                    return self._trigger_bailout(
                        picture,
                        '返场技能处核对未满 %d 个技能（仅累计 %d/%d 个 · 确证缺少第 %s 技能）' % (
                            self.required_skills, activated, self.required_skills,
                            '、'.join(confirmed_missing),
                        ),
                    )
                self._skill_done = True
                uncertain = [str(i) for i, s in enumerate(slots, 1) if s['status'] not in SKILL_ACTIVATED_STATUSES]
                if callable(self.log):
                    self.log('返场技能核对通过 · 已确证 %d/%d 个技能，第 %s 技能证据未达漏技确证标准，为避免误跳不触发跳车' % (
                        activated, self.required_skills, '、'.join(uncertain) or '未知'))
                return None
            return None

        # Fallback when 6-skill schedule is unavailable (e.g., offline + uncached song):
        encore_seen = self._has_encore_banner_nosched()
        deadline = self._skill_deadline()
        if not encore_seen and (deadline is None or chart_seconds < deadline):
            return None
        count = int(self.skill_counter._separate_banners())
        self._skill_done = True
        self._decided_without_schedule = True
        if count >= self.required_skills:
            if callable(self.log):
                self.log('返场技能核对通过 · 无谱面时刻表已实读 %d/%d 个技能横幅，继续正常打完' %
                         (count, self.required_skills))
            return None
        if count == 0 and not encore_seen:
            if callable(self.log):
                self.log('返场技能核对 · 全曲未检测到任何技能横幅（请确认游戏内已开启技能弹窗显示），未触发跳车')
            return None
        if callable(self.log):
            self.log('返场技能核对通过 · 无谱面时刻表（实读 %d/%d 个技能横幅），缺少技能时刻表无法独立核验金边佐证窗口，为避免误跳不触发跳车' % (
                count, self.required_skills))
        return None

    def _observe_short(self, picture, chart_seconds):
        if self._short_done:
            return None
        start, deadline = self._short_window()
        if start is None:
            # Encore is too close to last note to safely collect a >=0.75s post-Encore window.
            if self.last_note_t is not None and chart_seconds >= self.last_note_t - 1.5:
                self._short_done = True
            return None
        if self._short_samples and self._short_samples[0][0] < start:
            # Drop any earlier pre-Encore samples if the async skill schedule arrived late.
            self._short_samples = [s for s in self._short_samples if s[0] >= start]
        if chart_seconds < start:
            return None
        if chart_seconds >= self._next_short_t:
            self._next_short_t = chart_seconds + 0.22
            info = analyze_coop_player_spans(picture, self.content_box)
            if info is not None:
                self._short_samples.append((chart_seconds, info))

        # Build the exact trailing suffix whose OWN span is >= 0.75s with >= 4 frames.
        suffix = []
        if len(self._short_samples) >= 4:
            end_t = self._short_samples[-1][0]
            for idx in range(len(self._short_samples) - 1, -1, -1):
                suffix.append(self._short_samples[idx])
                if len(suffix) >= 4 and (end_t - self._short_samples[idx][0]) >= 0.75:
                    break
            else:
                suffix = []
            suffix.reverse()

        if suffix:
            recent = [info for _, info in suffix]
            # Case A: same color confirmed missing (not rank-white occluded) on ALL frames in >=0.75s suffix.
            always_missing = [
                c for c in _PLAYER_ORDER
                if all(c in info['confirmed_missing'] and info['total_cols'] >= 200 for info in recent)
            ]
            if always_missing:
                labels = '、'.join(_PLAYER_LABELS[c] for c in always_missing)
                present_n = 5 - len(always_missing)
                return self._trigger_bailout(
                    picture,
                    '检测到房间少人 · 分数条缺少 %s（仅余 %d 色）' % (labels, present_n),
                )
            # Case B: all 5 colors present, but one player is a tiny sliver (dead/0-HP/post-skill DC).
            # Measure candidate sliver width using raw colored width for P/R (uninflated by neighbor gaps),
            # and span for G/B/O (immune to S/SS/SSS text drawn across G), while computing other4_med from spans.
            if all(len(info['missing']) == 0 for info in recent):
                def _eff_width(info, c):
                    return info['raw_widths'][c] if c in ('P', 'R') else info['spans'][c]
                medians_span = {c: float(np.median([info['spans'][c] for info in recent])) for c in _PLAYER_ORDER}
                medians_eff = {c: float(np.median([_eff_width(info, c) for info in recent])) for c in _PLAYER_ORDER}
                min_c = min(_PLAYER_ORDER, key=lambda c: medians_eff[c])
                min_w = medians_eff[min_c]
                other4_med = float(np.median([medians_span[c] for c in _PLAYER_ORDER if c != min_c]))
                consistent_sliver = all(
                    _eff_width(info, min_c) <= 25.0
                    and _eff_width(info, min_c) <= 0.28 * float(np.median([info['spans'][c] for c in _PLAYER_ORDER if c != min_c]))
                    for info in recent
                )
                if other4_med >= 55.0 and min_w <= 22.0 and (min_w / other4_med) <= 0.24 and consistent_sliver:
                    return self._trigger_bailout(
                        picture,
                        '检测到房间少人/队友掉线或死血 · %s 分数条仅 %.0fpx（其余 4 人中位数 %.0fpx，占比 %.0f%%）' % (
                            _PLAYER_LABELS[min_c], min_w, other4_med, 100.0 * min_w / other4_med,
                        ),
                    )
            self._short_done = True
            if callable(self.log):
                medians = {c: float(np.median([info['spans'][c] for info in recent])) for c in _PLAYER_ORDER}
                min_c = min(_PLAYER_ORDER, key=lambda c: medians[c])
                other4_med = float(np.median([medians[c] for c in _PLAYER_ORDER if c != min_c]))
                self.log('人数核对通过 · 5 人分数条正常（最短 %s %.0fpx / 其余中位 %.0fpx）' % (
                    _PLAYER_LABELS[min_c], medians[min_c], other4_med))
            return None

        if deadline is not None and chart_seconds >= deadline:
            self._short_done = True
            if callable(self.log):
                self.log('人数核对 · 有效干净采样不足（%d 帧），为避免误跳未触发少人跳车' % len(self._short_samples))
        return None

    @staticmethod
    def _consistent_scores(readings):
        """Return monotonically plausible score readings, filtering stray single-frame OCR glitches."""
        if not readings:
            return []
        best_chain = []
        for idx in range(len(readings)):
            chain = [readings[idx][1]]
            for later in range(idx + 1, len(readings)):
                prev = chain[-1]
                cur = readings[later][1]
                if prev * 0.99 <= cur <= prev * 1.40 + 400000:
                    chain.append(cur)
            if len(chain) > len(best_chain) or (len(chain) == len(best_chain) and chain[-1] > (best_chain[-1] if best_chain else -1)):
                best_chain = chain
        return best_chain

    def _observe_score(self, picture, chart_seconds):
        if self._score_done or not self.min_score:
            return None
        start, deadline = self._score_window()
        if start is None or chart_seconds < start:
            return None
        if chart_seconds >= self._next_score_t:
            self._next_score_t = chart_seconds + 0.25
            self._score_attempts += 1
            ocr = self._get_score_ocr()
            reading = read_coop_score(picture, self.content_box, ocr=ocr)
            if reading is not None:
                self._score_samples.append((chart_seconds, reading[0], reading[1]))

        consistent = self._consistent_scores(self._score_samples)
        above = [s for s in consistent if s >= self.min_score]
        if len(above) >= 2:
            self._score_done = True
            if callable(self.log):
                self.log('分数核对通过 · 实时得分 %s ≥ 设定 %s（%d 万）' % (
                    format(above[-1], ','), format(self.min_score, ','), self.min_score // 10000))
            return None

        if deadline is not None and chart_seconds >= deadline:
            if len(consistent) >= 2:
                peak = max(consistent)
                if peak < self.min_score:
                    return self._trigger_bailout(
                        picture,
                        '曲末分数未达标 · 当前 %s < 设定 %s（%d 万）' % (
                            format(peak, ','), format(self.min_score, ','), self.min_score // 10000,
                        ),
                    )
                self._score_done = True
                if callable(self.log):
                    self.log('分数核对通过 · 实时得分 %s ≥ 设定 %s（%d 万）' % (
                        format(peak, ','), format(self.min_score, ','), self.min_score // 10000))
                return None
            self._score_done = True
            if callable(self.log):
                self.log('分数核对 · 曲末未能读到连续一致的分数数字（有效 %d 次 / 采样 %d 次），为避免误跳未触发分数跳车' % (
                    len(consistent), self._score_attempts))
        return None

    def observe(self, picture, chart_seconds, wall_stamp):
        if self.skill_counter is not None and chart_seconds is not None:
            self.skill_counter.observe(picture, chart_seconds)
        if self.decision == 'bailout':
            return self.reason
        if chart_seconds is None:
            return None
        if self.check_skill and self.skill_counter is None:
            return None
        starts = self._starts()
        if self.decision == 'pass':
            if self._decided_without_schedule and starts and self.check_skill:
                self.decision = None
                self._skill_done = False
                self._decided_without_schedule = False
            else:
                return None

        if self.check_skill:
            hit = self._observe_skill(picture, chart_seconds, starts)
            if hit is not None:
                return hit
        if self.check_short:
            hit = self._observe_short(picture, chart_seconds)
            if hit is not None:
                return hit
        if self.check_score:
            hit = self._observe_score(picture, chart_seconds)
            if hit is not None:
                return hit

        if self._skill_done and self._short_done and self._score_done:
            self.decision = 'pass'
        return None


def _home_lobby_action(vision, pixels):
    """Detect confirmed CN Home screen (home_live + band + story triple) without popups."""
    to_screen = getattr(vision, '_to_screen', None)
    if not callable(to_screen):
        return None
    vendor = Path(__file__).resolve().parent / 'vendor' / 'maabangdream' / 'images'
    home_live_path = vendor / 'home_live.png'
    home_marker_path = vendor / 'home_marker.png'
    if home_live_path.is_file() and home_marker_path.is_file():
        with Image.open(home_live_path) as im:
            live_tpl = np.asarray(im.convert('RGB'))
        with Image.open(home_marker_path) as im:
            marker_tpl = np.asarray(im.convert('RGB'))
        crop = pixels[495:720, 915:1280]
        lh, lw = live_tpl.shape[:2]
        if crop.shape[0] >= lh and crop.shape[1] >= lw:
            _, live_score, _, (lx, ly) = cv2.minMaxLoc(cv2.matchTemplate(crop, live_tpl, cv2.TM_CCOEFF_NORMED))
            if live_score >= 0.88:
                band_tpl = marker_tpl[8:74, 14:114]
                story_tpl = marker_tpl[18:74, 162:245]
                bottom = pixels[560:720, 0:1100]
                _, b_score, _, (bx, by) = cv2.minMaxLoc(cv2.matchTemplate(bottom, band_tpl, cv2.TM_CCOEFF_NORMED))
                _, s_score, _, (sx_m, sy_m) = cv2.minMaxLoc(cv2.matchTemplate(bottom, story_tpl, cv2.TM_CCOEFF_NORMED))
                band_cx = bx + band_tpl.shape[1] // 2
                band_cy = by + band_tpl.shape[0] // 2
                story_cx = sx_m + story_tpl.shape[1] // 2
                story_cy = sy_m + story_tpl.shape[0] // 2
                if b_score >= 0.90 and s_score >= 0.90 and 80 <= story_cx - band_cx <= 240 and abs(story_cy - band_cy) <= 20:
                    sx, sy = to_screen((915 + lx + lw / 2) / 1280, (495 + ly + lh / 2) / 720)
                    return ('恢复大厅演出', sx, sy, float(live_score))
    return None


def coop_startup_action(vision, image, *, allow_retry=False):
    """Safe post-restart CN login/notice/home action; never clicks spend dialogs.

    Returns a (label, sx, sy, score) hit compatible with Runner.tap_once, or None.
    When ``allow_retry=True``, also handles network-error [重试] modals during
    post-bailout / post-restart recovery (kept False inside lobby-landing checks).
    """
    prepare = getattr(vision, '_prepare', None)
    to_screen = getattr(vision, '_to_screen', None)
    if not callable(prepare) or not callable(to_screen):
        return None
    pixels = prepare(image)
    if not isinstance(pixels, np.ndarray) or pixels.shape != (720, 1280, 3):
        return None

    if allow_retry:
        kind, pt = classify_bailout_modal(vision, image)
        if kind == 'conn_failed' and pt is not None:
            sx, sy = to_screen(pt[0] / 1280, pt[1] / 720)
            return ('恢复网络重试', sx, sy, 0.99)
        if kind == 'return_notice' and pt is not None:
            sx, sy = to_screen(pt[0] / 1280, pt[1] / 720)
            return ('恢复返回确认', sx, sy, 0.99)

    from settlement_popups import public_settlement_popup_scan
    ocr_reader = vision if type(vision).__name__ == 'Vision' else None
    popup = public_settlement_popup_scan(pixels, ocr=ocr_reader, settlement_context=False)
    if popup is not None:
        label, point = popup
        if point is None:
            return None
        sx, sy = to_screen(point[0] / 1280, point[1] / 720)
        return ('恢复弹窗-' + label, sx, sy, 0.99)

    vendor = Path(__file__).resolve().parent / 'vendor' / 'maabangdream' / 'images'
    for name, filename, roi, threshold in (
        ('恢复跳过剧情菜单', 'login_story_menu.png', (1120, 0, 160, 120), 0.85),
        ('恢复跳过剧情', 'login_story_skip.png', (900, 0, 380, 260), 0.85),
    ):
        tpl_path = vendor / filename
        if not tpl_path.is_file():
            continue
        with Image.open(tpl_path) as im:
            tpl = np.asarray(im.convert('RGB'))
        x, y, w, h = roi
        crop = pixels[y:y + h, x:x + w]
        th, tw = tpl.shape[:2]
        if crop.shape[0] < th or crop.shape[1] < tw:
            continue
        _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED))
        if score >= threshold:
            sx, sy = to_screen((x + dx + tw / 2) / 1280, (y + dy + th / 2) / 720)
            return (name, sx, sy, float(score))

    return _home_lobby_action(vision, pixels)


def _bailout_ocr_roi(vision, roi):
    if type(vision).__name__ == 'Vision' and '_run_ocr' not in vision.__dict__:
        return vision._run_ocr_roi(roi, min_score=0.35)
    return vision._run_ocr(roi)


def _find_bailout_white_modal(pixels):
    """Return canonical (left, top, right, bottom) of centered white CN modal panel, or None."""
    if not isinstance(pixels, np.ndarray) or pixels.shape != (720, 1280, 3):
        return None
    white = cv2.inRange(pixels[::4, ::4], (232, 232, 232), (255, 255, 255))
    stats = cv2.connectedComponentsWithStats(white, connectivity=8)[2]
    for x, y, w, h, area in stats[1:]:
        if 115 <= w <= 265 and 46 <= h <= 175 and abs(2 * x + w - 320) <= 18 and abs(2 * y + h - 180) <= 24:
            if area >= 0.45 * w * h:
                return int(4 * x), int(4 * y), min(1280, int(4 * (x + w))), min(720, int(4 * (y + h)))
    return None


def _has_bailout_white_modal(pixels):
    return _find_bailout_white_modal(pixels) is not None


_BAILOUT_DENIED_WORDS = (
    '购买', '购入', '星石', '消耗', '消费', '有偿', '充值', '支付',
    '付费', '钻石', '道具', '续关', '兑换', '礼包',
    '恢复体力', '回复体力', '恢复live', '回复live', '恢复演出', '体力恢复', '生命恢复', '生命回复',
    'boost', '火罐', '体力', '复活',
    '匹配中', '寻找房间', '搜索房间',
)
_BAILOUT_CONN_WORDS = (
    '连接失败', '通信失败', '通信错误', '连接错误', '连接超时',
    '网络异常', '网络错误', '连接中断', '断开连接',
    '无法连接', '无法与服务器', '服务器连接', '服务器异常', '服务器超时', '服务器繁忙',
)


def _norm_btn_token(text):
    return re.sub(r'[\s\[\]【】()（）]+', '', str(text or ''))


def _has_two_button_clusters(bottom_tokens):
    xs = sorted(cx for _, cx, _ in bottom_tokens)
    return bool(xs) and (xs[-1] - xs[0]) >= 120


def classify_bailout_modal(vision, image):
    """Classify the CN in-live pause/disconnect/abort/connection-failed modals.

    Returns (kind, (cx, cy)) in canonical 1280x720 coordinates, or (None, None):
    - 'disconnect_prompt': 通信已中断。是否继续演出？ [中断] [继续] -> left [中断]
    - 'pause_menu': 演出暂停了 / 暂停弹窗 with [返回] left of [继续] -> [返回]
    - 'abort_confirm': 确认中断当前演出返回主页吗？ [取消] [中断] -> right pink [中断]
    - 'conn_failed': 连接失败 / 通信错误 / 网络异常 [取消]/[返回标题] [重试] -> right [重试]
    - 'return_notice': Single centered button return-to-home/room notice -> center [确定]/[返回]
    """
    if image is None:
        return None, None
    prepare = getattr(vision, '_prepare', None)
    pixels = prepare(image) if callable(prepare) else np.asarray(image.convert('RGB') if isinstance(image, Image.Image) else image)
    if not isinstance(pixels, np.ndarray) or pixels.shape != (720, 1280, 3):
        return None, None
    rect = _find_bailout_white_modal(pixels)
    if rect is None:
        return None, None
    left, top, right, bottom = rect
    roi = pixels[top:bottom, left:right]
    words = _bailout_ocr_roi(vision, roi)
    if not words:
        return None, None

    full_text = '\n'.join(str(t).replace(' ', '') for t, _, _, s in words if s >= 0.40 and str(t).strip())
    if not full_text:
        return None, None
    lower_text = full_text.lower()
    if any(w in lower_text for w in _BAILOUT_DENIED_WORDS):
        return None, None

    btn_top = max(360, top + round((bottom - top) * 0.55))
    # Use the low 0.40 threshold for veto/button-count checks, and 0.65 for positive click targets.
    veto_bottom = []
    tokens = []
    for t, fx, fy, s in words:
        score = float(s)
        if score < 0.40:
            continue
        tok = _norm_btn_token(t)
        if not tok:
            continue
        cx = left + round(float(fx) * (right - left))
        cy = top + round(float(fy) * (bottom - top))
        if cy >= btn_top:
            veto_bottom.append((tok, cx, cy))
        if score >= 0.65:
            tokens.append((tok, cx, cy, score))

    # 1. Connection-failed / network-error retry modal: ([取消]/[返回标题]) + [重试]/[再试一次]
    retry_hits = [(cx, cy) for tok, cx, cy, _ in tokens
                  if (tok in ('重试', '再试一次', '重试一次') or (tok.startswith('重试') and len(tok) <= 4))
                  and cy >= btn_top]
    if retry_hits and any(k in full_text for k in _BAILOUT_CONN_WORDS):
        if not any(tok in ('继续', '中断', '确定', '确认', '购买', '使用') for tok, _, _ in veto_bottom):
            target = max(retry_hits, key=lambda pt: pt[0])
            # Reject unexpected 2-button dialogs where the other button is neither cancel nor return-to-title.
            other_left = [tok for tok, cx, _ in veto_bottom if target[0] - cx >= 120]
            if not other_left or all(tok in ('取消', '返回标题', '返回', '关闭') for tok in other_left):
                return 'conn_failed', target

    # 2. Abort confirmation modal: 确认中断当前演出返回主页吗？ [取消] [中断]
    has_cancel_left = any(tok in ('取消', '否') and cx < 640 for tok, cx, _ in veto_bottom)
    if has_cancel_left and any(k in full_text for k in ('确认中断', '不会获得演出报酬', '中断当前演出')):
        confirm_hits = [(cx, cy) for tok, cx, cy, _ in tokens if tok == '中断' and cx > 640 and cy >= btn_top]
        if confirm_hits:
            return 'abort_confirm', max(confirm_hits, key=lambda pt: pt[0])

    # 3. Coop disconnect prompt: 连接错误 · 通信已中断。是否继续演出？ ※本次演出将变为单人演出※ [中断] [继续]
    if any(k in full_text for k in ('通信已中断', '变为单人演出', '是否继续演出')):
        continue_xs = [cx for tok, cx, cy, _ in tokens if tok == '继续' and cy >= btn_top]
        abort_hits = [(cx, cy) for tok, cx, cy, _ in tokens
                      if tok in ('中断', '返回', '退出') and cx < 640 and cy >= btn_top
                      and any(cont_x - cx >= 100 for cont_x in continue_xs)]
        if abort_hits:
            return 'disconnect_prompt', min(abort_hits, key=lambda pt: pt[0])

    # 4. Solo pause menu: 演出暂停了 / 暂停 with [返回] strictly left of [继续]/[重新开始]/[重来]
    if ('暂停' in full_text or any(tok in ('继续', '重新开始', '重来') and cy >= btn_top for tok, _, cy, _ in tokens)):
        resume_xs = [cx for tok, cx, cy, _ in tokens if tok in ('继续', '重新开始', '重来') and cy >= btn_top]
        back_hits = [(cx, cy) for tok, cx, cy, _ in tokens
                     if tok in ('返回', '中断', '退出', '放弃') and cy >= btn_top
                     and any(rx - cx >= 100 for rx in resume_xs)]
        if back_hits:
            return 'pause_menu', min(back_hits, key=lambda pt: pt[0])

    # 5. Single centered-button return-to-home/room notice after disconnect/abort.
    if ('是否' not in full_text
            and '返回标题' not in full_text
            and any(k in full_text for k in ('返回主页', '返回大厅', '返回房间', '房间选择', '房间列表', '解散', '通信已中断', '连接失败', '通信错误'))
            and not _has_two_button_clusters(veto_bottom)
            and not any(tok in ('取消', '否', '继续', '中断', '放弃', '重试', '再试一次', '返回标题', '购买', '使用') for tok, _, _ in veto_bottom)):
        ok_hits = [(cx, cy) for tok, cx, cy, _ in tokens
                   if tok in ('确定', 'OK', 'ok', 'Ok', '返回', '确认', '关闭')
                   and 540 <= cx <= 740 and cy >= btn_top]
        if len(ok_hits) == 1:
            return 'return_notice', ok_hits[0]

    return None, None


def _find_mumu_manager_and_vmindex(serial):
    """Best-effort lookup of MuMuManager.exe + vmindex matching this local ADB port."""
    if not isinstance(serial, str) or ':' not in serial:
        return None, None
    try:
        target_port = int(serial.rsplit(':', 1)[1])
    except ValueError:
        return None, None
    try:
        from mumu_touch_backend import discover_sdk_roots
        roots = discover_sdk_roots()
    except Exception:
        roots = []
    for root in roots:
        root_path = Path(root)
        for rel in ('nx_main/MuMuManager.exe', 'shell/MuMuManager.exe'):
            mgr = root_path / rel
            if not mgr.is_file():
                continue
            try:
                out = subprocess.run(
                    [str(mgr), 'info', '-v', 'all'],
                    capture_output=True, text=True, timeout=5,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
                if out.returncode != 0 or not out.stdout.strip():
                    continue
                payload = json.loads(out.stdout)
                entries = payload.values() if isinstance(payload, dict) else []
                for entry in entries:
                    if isinstance(entry, dict) and entry.get('adb_port') == target_port:
                        return str(mgr), str(entry.get('index', '0'))
            except Exception:
                continue
    return None, None


def _mumu_cancel_bailout_script(manager_path, vm_index, token_path, pid_path):
    """Best-effort out-of-band cancel of atomic_offline_abort before WiFi restore."""
    if not manager_path or vm_index is None or not token_path:
        return False
    cmd = f'rm -f {token_path}; [ -f {pid_path} ] && kill $(cat {pid_path}) 2>/dev/null; rm -f {pid_path}'
    try:
        out = subprocess.run(
            [str(manager_path), 'sh', '-v', str(vm_index), '-c', cmd],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        return out.returncode == 0
    except Exception:
        return False


def _mumu_restore_wifi(manager_path, vm_index):
    """Out-of-band WiFi restore over MuMu VM RPC (works even while wlan0/ADB is down)."""
    if not manager_path or vm_index is None:
        return False
    try:
        out = subprocess.run(
            [str(manager_path), 'sh', '-v', str(vm_index), '-c', 'svc wifi enable'],
            capture_output=True, text=True, timeout=6,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        return out.returncode == 0
    except Exception:
        return False


def _reconnect_device_after_wifi(device, log=None, *, timeout=14.0, stop_event=None):
    """Cleanly reconnect ADB + scrcpy Device after wlan0 toggle drops MuMu TCP ADB."""
    from device import DeviceError, _run, _verify_vendor
    prev_backend = getattr(device, 'touch_backend', 'scrcpy')
    prev_cal = getattr(getattr(device, '_minitouch', None), 'calibration', None)
    sdk_obj = getattr(device, '_mumu_sdk', None)
    prev_sdk = (sdk_obj.root, sdk_obj.index, sdk_obj.package) if sdk_obj is not None else None

    try:
        device.close()
    except Exception:
        pass

    if stop_event is not None and stop_event.is_set():
        return False

    deadline = time.monotonic() + timeout
    connected = False
    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False
        try:
            _verify_vendor(device.data_root)
            try:
                _run([device.adb, 'disconnect', device.serial], timeout=3)
            except DeviceError:
                pass
            if stop_event is not None:
                if stop_event.wait(0.25):
                    return False
            else:
                time.sleep(0.25)
            _run([device.adb, 'connect', device.serial], timeout=4)
            state = _run([device.adb, '-s', device.serial, 'get-state'], timeout=3).strip()
            if state == b'device':
                connected = True
                break
        except DeviceError:
            pass
        if stop_event is not None:
            if stop_event.wait(0.5):
                return False
        else:
            time.sleep(0.5)

    if not connected:
        raise DeviceError('WiFi 恢复后重新连接 ADB 超时')

    # Ensure WiFi is definitely enabled once ADB is back too.
    try:
        device._adb('shell', 'svc', 'wifi', 'enable', timeout=4)
    except Exception:
        pass

    if stop_event is not None and stop_event.is_set():
        return False

    device.open()
    if prev_backend == 'minitouch':
        try:
            if prev_cal is not None and getattr(prev_cal, 'confirmed', False):
                device.enable_minitouch(prev_cal)
            else:
                device.auto_minitouch()
        except Exception as exc:
            if callable(log):
                log('重连后恢复 minitouch 未成功，保留 scrcpy · ' + str(exc))
    elif prev_backend == 'mumu_sdk' and prev_sdk is not None:
        try:
            device.frame_fast(timeout=2.0)
            device.enable_mumu_sdk(*prev_sdk)
        except Exception as exc:
            if callable(log):
                log('重连后恢复 MuMu SDK 未成功，保留 scrcpy · ' + str(exc))
    return True


def _explicitly_offline(device):
    raw = device._adb('shell', 'dumpsys connectivity', timeout=2)
    fields = re.findall(r'^[ \t]*Active default network:[ \t]*([^\r\n]*)\r?$', raw.decode('utf-8', 'replace'), re.M | re.I)
    return bool(fields) and all(f.strip().lower() in ('none', 'null') for f in fields)


def _parse_connectivity_status(raw):
    """Parse dumpsys connectivity -> (has_active_net, is_validated, is_wifi_connected).

    Explicitly ignores NetworkRequest/Listen lines and NOT_VALIDATED / validated=false tokens.
    """
    text = str(raw or '')
    active_vals = [
        m.strip().lower()
        for m in re.findall(r'^[ \t]*Active default network:[ \t]*([^\r\n]*)\r?$', text, re.M | re.I)
    ]
    if active_vals and all(v in ('none', 'null', '') for v in active_vals):
        return False, False, False
    has_active = any(v not in ('none', 'null', '') for v in active_vals)
    is_validated = False
    is_wifi_connected = False
    for line in text.splitlines():
        low = line.lower()
        if 'networkrequest' in low or 'request [' in low or 'trackdefault' in low or 'listen' in low:
            continue
        if 'wifi connected' in low or ('type: wifi' in low and 'state: connected' in low):
            is_wifi_connected = True
        if ('not_validated' not in low
                and 'validated=false' not in low
                and 'evervalidated=false' not in low
                and (re.search(r'(?<![a-z0-9_])(?:is_)?validated(?![a-z0-9_])', low)
                     or 'lastvalidated=true' in low)):
            is_validated = True
    return has_active, is_validated, is_wifi_connected


def _wait_wifi_validated(device, *, timeout=10.0, stop_event=None):
    """Wait until Android reports a genuinely settled active WiFi network."""
    deadline = time.monotonic() + timeout
    val_settle = min(1.0, max(0.25, timeout * 0.15))
    conn_settle = min(2.5, max(0.5, timeout * 0.4))
    seen_validated_at = None
    seen_connected_at = None
    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False
        try:
            raw = device._adb(
                'shell',
                'dumpsys connectivity | grep -E "Active default network:|NetworkAgentInfo|WIFI CONNECTED" | head -n 16',
                timeout=2,
            ).decode('utf-8', 'replace')
        except Exception:
            raw = ''
        has_active, is_validated, is_wifi_connected = _parse_connectivity_status(raw)
        if not has_active:
            seen_validated_at = None
            seen_connected_at = None
        elif is_validated:
            now = time.monotonic()
            if seen_validated_at is None:
                seen_validated_at = now
            elif now - seen_validated_at >= val_settle:
                return True
        else:
            seen_validated_at = None
            if is_wifi_connected:
                now = time.monotonic()
                if seen_connected_at is None:
                    seen_connected_at = now
                elif now - seen_connected_at >= conn_settle:
                    return True
            else:
                seen_connected_at = None
        if stop_event is not None:
            if stop_event.wait(0.35):
                return False
        else:
            time.sleep(0.35)
    return False


def _is_lobby_or_coop_screen(runner, frame, *, allow_title=False):
    prepare = getattr(runner.vision, '_prepare', None)
    if callable(prepare):
        pixels = prepare(frame)
        if isinstance(pixels, np.ndarray) and pixels.shape == (720, 1280, 3):
            if _home_lobby_action(runner.vision, pixels) is not None:
                return True
    btn = getattr(runner.vision, 'button', None)
    targets = ['协力演出', '房间列表', '选择房间']
    if allow_title:
        targets.append('恢复标题开始')
    if callable(btn) and btn(frame, targets, ocr=False):
        return True
    try:
        from public_room_entry import quick_public_room
        if quick_public_room(runner, frame):
            return True
    except Exception:
        pass
    return False


def fast_coop_bailout(runner):
    """Zero-restart CN coop bailout via desktop pause -> offline abort -> online retry.

    Flow:
    1. KEYCODE_HOME -> resume game via am start (preserves PID; triggers disconnect/pause modal).
    2. Dismiss first modal ([中断] on 通信已中断 or [返回] on pause menu) to reach abort confirm.
    3. Launch self-healing in-Android script: disable WiFi -> confirm Active default network: none
       -> tap pink [中断] -> wait 4.5s for 连接失败 dialog -> auto re-enable WiFi.
       Always double-restores WiFi in finally (including MuMuManager out-of-band RPC) and
       cleanly reconnects ADB/scrcpy Device.
    4. Wait for WiFi VALIDATED -> tap [重试] on 连接失败 -> confirm Home/Coop lobby.

    Returns True if cleanly returned to lobby/room without restarting the app;
    returns False if this device does not support the fast path or timed out (caller falls back to restart).
    """
    device = getattr(runner, 'device', None)
    game = getattr(runner, 'game', None)
    vision = getattr(runner, 'vision', None)
    if (device is None or game is None or vision is None
            or not callable(getattr(device, '_adb', None))
            or not hasattr(device, 'adb')
            or not hasattr(device, 'serial')
            or not callable(getattr(game, 'launch', None))):
        return False

    from device import DeviceError

    def _capture_live():
        if callable(getattr(type(runner), 'frame_latest', None)):
            return runner.frame_latest(timeout=0.15)[0]
        return runner.frame(fast=callable(getattr(device, 'frame_fast', None)))

    def _tap_canonical(pt, *, expires=None):
        runner.wait()
        if game.current_foreground() != game.package:
            from engine import Cancelled
            raise Cancelled('游戏已离开前台，协力返回已停止')
        sx, sy = vision._to_screen(pt[0] / 1280, pt[1] / 720)
        runner.wait()
        if expires is not None and time.monotonic() >= expires:
            return False
        device.tap(sx, sy, hold_seconds=0.045)
        return True

    def _switch_home_and_back():
        runner.wait()
        device._adb('shell', 'input', 'keyevent', '3', timeout=4)
        runner.wait(0.9)
        game.launch()
        fg_deadline = time.monotonic() + 6.0
        while time.monotonic() < fg_deadline:
            runner.wait(0.25)
            try:
                if game.current_foreground() == game.package:
                    return True
            except Exception:
                pass
        return False

    # Step 1: Switch to emulator desktop and immediately return to trigger single-player pause modal.
    runner.log('快捷跳车 · 切回模拟器桌面再返回游戏，触发单人暂停弹窗')
    if not _switch_home_and_back():
        runner.log('快捷跳车 · 返回游戏前台超时')
        return False

    # Step 2: Advance to the final abort confirmation modal (or directly handle conn_failed/lobby).
    abort_point = None
    already_conn_failed = False
    modal_deadline = time.monotonic() + 12.0
    home_retried = False
    last_tap_kind = None
    last_tap_at = 0.0
    lobby_streak = 0
    step2_notice_taps = 0
    while time.monotonic() < modal_deadline:
        runner.wait(0.15)
        frame = _capture_live()
        if _is_lobby_or_coop_screen(runner, frame, allow_title=False):
            lobby_streak += 1
            if lobby_streak >= 2:
                runner.log('快捷跳车 · 游戏已返回大厅或协力页面，无需断网步骤')
                return True
            continue
        lobby_streak = 0
        kind, pt = classify_bailout_modal(vision, frame)
        if kind == 'abort_confirm' and pt is not None:
            abort_point = pt
            break
        if kind == 'conn_failed' and pt is not None:
            already_conn_failed = True
            break
        if kind == 'return_notice' and pt is not None:
            now = time.monotonic()
            if step2_notice_taps < 4 and (last_tap_kind != kind or now - last_tap_at >= 1.5):
                step2_notice_taps += 1
                runner.log('快捷跳车 · 识别到返回确认弹窗，点击确认（第 %d 次）' % step2_notice_taps)
                _tap_canonical(pt)
                last_tap_kind, last_tap_at = kind, time.monotonic()
                runner.wait(0.5)
            continue
        if kind in ('disconnect_prompt', 'pause_menu') and pt is not None:
            now = time.monotonic()
            if last_tap_kind != kind or now - last_tap_at >= 1.2:
                runner.log('快捷跳车 · 识别到%s，点击进入中断确认' % ('断连单人提示' if kind == 'disconnect_prompt' else '暂停弹窗'))
                _tap_canonical(pt)
                last_tap_kind, last_tap_at = kind, now
                runner.wait(0.35)
            continue
        # If still on active live HUD after 3.5s, bounce HOME once more.
        if not home_retried and modal_deadline - time.monotonic() < 8.5:
            pause_reader = getattr(vision, 'cooperative_pause', None)
            if callable(pause_reader) and pause_reader(frame):
                home_retried = True
                runner.log('快捷跳车 · 仍在演奏画面，再次切回桌面触发暂停')
                _switch_home_and_back()

    if not already_conn_failed:
        if abort_point is None:
            runner.log('快捷跳车 · 未在预期时间内看到中断确认弹窗')
            return False

        # On MuMu 12 (wlan0-only, no eth0), `svc wifi disable` immediately drops host TCP ADB.
        # Run a self-healing, cancellable in-Android script that:
        # 1) writes its PID and checks a host-cancellable token file,
        # 2) disables WiFi and waits for unambiguous `Active default network: none|null`,
        # 3) immediately before `input tap`, re-verifies token + foreground package + offline state
        #    so an orphaned background tap can NEVER fire after WiFi is restored!
        # 4) waits 4.5s for the game's `连接失败` dialog, then unconditionally re-enables WiFi.
        # Host `finally:` cancels the token/PID out-of-band before restoring WiFi and reconnecting ADB.
        runner.wait()
        if game.current_foreground() != game.package:
            from engine import Cancelled
            raise Cancelled('游戏已离开前台，协力返回已停止')
        dev_w, dev_h = getattr(device, '_size', (1280, 720))
        sx, sy = vision._to_screen(abort_point[0] / 1280, abort_point[1] / 720)
        dev_x, dev_y = int(round(sx * dev_w)), int(round(sy * dev_h))
        pkg = re.sub(r'[^A-Za-z0-9._-]', '', str(getattr(game, 'package', 'com.bilibili.star.bili') or ''))
        if not pkg:
            return False
        mumu_mgr, vm_idx = _find_mumu_manager_and_vmindex(device.serial)
        nonce = '%d_%x' % (os.getpid(), int(time.time() * 1000) & 0xFFFFFF)
        token_path = '/data/local/tmp/bandori_bailout_' + nonce
        pid_path = token_path + '.pid'
        atomic_offline_abort = (
            f"touch {token_path}; nohup sh -c '"
            f"echo $$ > {pid_path}; "
            "svc wifi disable; cmd wifi set-wifi-enabled disabled; "
            "i=0; offline=0; "
            "while [ $i -lt 10 ]; do "
            f"  [ -f {token_path} ] || break; "
            "  net=$(dumpsys connectivity | grep \"Active default network:\" | tr -d \"\\r\" | tr \"A-Z\" \"a-z\" | sed \"s/[[:space:]]*$//\"); "
            "  lines=$(printf \"%s\\n\" \"$net\" | grep -c \"active default network:\"); "
            "  if [ \"$lines\" -eq 1 ]; then "
            "    case \"$net\" in *\"network: none\"|*\"network: null\") offline=1; break;; esac; "
            "  fi; "
            "  sleep 0.3; i=$((i+1)); "
            "done; "
            f"if [ $offline -eq 1 ] && [ -f {token_path} ]; then "
            "  fg=$(dumpsys window | grep -E \"mCurrentFocus|mFocusedApp\"); "
            f"  case \"$fg\" in *{pkg}*) "
            "    sleep 0.35; "
            "    net2=$(dumpsys connectivity | grep \"Active default network:\" | tr -d \"\\r\" | tr \"A-Z\" \"a-z\" | sed \"s/[[:space:]]*$//\"); "
            "    lines2=$(printf \"%s\\n\" \"$net2\" | grep -c \"active default network:\"); "
            f"    if [ -f {token_path} ] && [ \"$lines2\" -eq 1 ]; then "
            f"      case \"$net2\" in *\"network: none\"|*\"network: null\") input tap {dev_x} {dev_y}; sleep 4.5;; esac; "
            "    fi;; "
            "  esac; "
            "fi; "
            f"rm -f {token_path} {pid_path}; "
            "svc wifi enable; cmd wifi set-wifi-enabled enabled"
            "' >/dev/null 2>&1 &"
        )
        runner.log('快捷跳车 · 识别到中断确认弹窗，执行断网中断并自动恢复 WiFi')
        try:
            runner.wait()
            device._adb('shell', atomic_offline_abort, timeout=5)
            # Wait in short responsive slices (8.0s covers offline drop + tap + 4.5s dialog settle).
            wait_until = time.monotonic() + 8.0
            while time.monotonic() < wait_until:
                runner.wait(0.25)
        except DeviceError:
            # Expected on MuMu 12 when wlan0 shuts down before adb shell returns.
            runner.wait()
            wait_until = time.monotonic() + 8.0
            while time.monotonic() < wait_until:
                runner.wait(0.25)
        finally:
            try:
                if mumu_mgr:
                    _mumu_cancel_bailout_script(mumu_mgr, vm_idx, token_path, pid_path)
                    _mumu_restore_wifi(mumu_mgr, vm_idx)
                _reconnect_device_after_wifi(device, log=runner.log, stop_event=runner.stop)
                try:
                    device._adb('shell', f'rm -f {token_path} {pid_path}', timeout=2)
                except Exception:
                    pass
            finally:
                # A cleanup failure must never convert a user stop into a restart.
                runner.wait()

    # Step 4: Wait for settled WiFi, click [重试] on 连接失败 repeatedly until landed in Home/Lobby.
    runner.log('快捷跳车 · WiFi 已恢复，等待网络就绪并点击「重试」')
    wifi_ready_initial = _wait_wifi_validated(device, timeout=10.0, stop_event=runner.stop)
    if not wifi_ready_initial:
        runner.wait()
        runner.log('快捷跳车 · 网络就绪检测超时，再次启用 WiFi 并继续尝试点击「重试」')
        try:
            device._adb('shell', 'svc wifi enable; cmd wifi set-wifi-enabled enabled', timeout=4)
        except Exception:
            pass
        _wait_wifi_validated(device, timeout=3.0, stop_event=runner.stop)
        runner.wait()

    retry_deadline = time.monotonic() + 30.0
    retries_sent = 0
    notice_taps = 0
    last_retry_at = 0.0
    last_notice_at = 0.0
    lobby_streak = 0
    stuck_live_streak = 0
    while time.monotonic() < retry_deadline:
        runner.wait(0.2)
        frame = _capture_live()
        if _is_lobby_or_coop_screen(runner, frame, allow_title=True):
            lobby_streak += 1
            if lobby_streak >= 2:
                runner.log('快捷跳车完成 · 已免重启返回游戏大厅，继续自动回到协力房间')
                return True
            continue
        lobby_streak = 0
        kind, pt = classify_bailout_modal(vision, frame)
        if kind == 'conn_failed' and pt is not None:
            stuck_live_streak = 0
            now = time.monotonic()
            if retries_sent == 0 or now - last_retry_at >= 2.0:
                if retries_sent > 0 or not wifi_ready_initial:
                    try:
                        offline_now = _explicitly_offline(device)
                    except Exception:
                        offline_now = False
                    if offline_now:
                        try:
                            device._adb('shell', 'svc wifi enable; cmd wifi set-wifi-enabled enabled', timeout=4)
                        except Exception:
                            pass
                        _wait_wifi_validated(device, timeout=5.0, stop_event=runner.stop)
                        runner.wait()
                        # If still offline after re-enable wait, skip counting this tap and re-check next loop.
                        try:
                            if _explicitly_offline(device):
                                continue
                        except Exception:
                            pass
                runner.log('快捷跳车 · 检测到网络连接弹窗，点击重试（第 %d 次）' % (retries_sent + 1))
                if _tap_canonical(pt):
                    retries_sent += 1
                    last_retry_at = time.monotonic()
                    runner.wait(0.8)
            else:
                remaining = min(2.0 - (now - last_retry_at), max(0.0, retry_deadline - now))
                if remaining > 0.25:
                    runner.wait(min(remaining, 0.8))
            continue
        if kind == 'return_notice' and pt is not None:
            stuck_live_streak = 0
            now = time.monotonic()
            if notice_taps < 6 and (notice_taps == 0 or now - last_notice_at >= 2.0):
                runner.log('快捷跳车 · 检测到返回确认弹窗，点击确认（第 %d 次）' % (notice_taps + 1))
                if _tap_canonical(pt):
                    notice_taps += 1
                    last_notice_at = time.monotonic()
                    runner.wait(0.8)
            continue
        if kind in ('abort_confirm', 'disconnect_prompt', 'pause_menu'):
            stuck_live_streak += 1
            if stuck_live_streak >= 2:
                # Offline guard refused to tap because WiFi didn't drop in time -> fall back cleanly!
                runner.log('快捷跳车 · 仍停留在中断/暂停弹窗（断网校验未通过），改用重启游戏保体力')
                return False
            continue
        stuck_live_streak = 0

    runner.log('快捷跳车 · 累计重试 %d 次后仍未在 30 秒内确认回到大厅' % retries_sent)
    return False
