"""Historical score-bar observer for saved footage and compatibility tests."""
from pathlib import Path
from collections import deque
from statistics import median
import json

import numpy as np
import cv2
from PIL import Image

# Exact top-rank tick center inside the 406px bar arr[33:55, 62:468] at 1280x720.
# Measured on real CN captures: Legend/Grand SSS ▼ sits at x=363; Free SS ▼ also sits at x=363.
SSS_TICK_X = 363


def _score_bar_sss_metrics(bar, col_counts, total_cols, *, min_vertical=4):
    """Measure whether the score bar crossed the SSS tick (x=363) and whether the unfilled label is SSS."""
    width = bar.shape[1]
    if width < 390:
        return False, False, 0
    # Require (1) genuine full-bar fill across [0..363] (total_cols >= 310),
    # (2) a continuous colored bridge right across the SSS ▼ tick (358..368,
    # including tick column x=363 itself), and (3) >=4 colored columns immediately
    # past the tick (364..371). Rejects mid-song glows or disconnected blobs.
    bridge_cols = int((col_counts[358:369] >= min_vertical).sum())
    tick_colored = bool(col_counts[SSS_TICK_X] >= min_vertical)
    near_past_cols = int((col_counts[SSS_TICK_X + 1:SSS_TICK_X + 9] >= min_vertical).sum())
    past_sss_cols = int((col_counts[SSS_TICK_X + 1:min(width, 404)] >= min_vertical).sum())
    sss_reached = bool(total_cols >= 310 and tick_colored and bridge_cols >= 10 and near_past_cols >= 4)
    sss_label = False
    if not sss_reached and bar.shape[0] >= 14:
        # Unfilled 'SSS' spans bar_x 353..374 (3rd 'S' extends across 371..376; 1st 'S' covers 350..356),
        # whereas unfilled 'SS' in Free/Private rooms ends at 370 (0 bright pixels in 371..376).
        # Also verify the right cap (377..385) is genuine dark gray so glare/fade frames never arm SSS.
        cap = bar[3:14, 377:385]
        cap_gray = cap.mean(axis=2)
        cap_sat = cap.max(axis=2).astype(np.int16) - cap.min(axis=2).astype(np.int16)
        bg = float(np.median(cap_gray))
        if 45.0 <= bg <= 130.0 and float(np.median(cap_sat)) <= 30.0:
            wing = bar[3:14, 371:377]
            wing_gray = wing.mean(axis=2)
            wing_sat = wing.max(axis=2).astype(np.int16) - wing.min(axis=2).astype(np.int16)
            wing_bright = (wing_gray >= bg + 35.0) & (wing_sat <= 45)
            right_ok = int(wing_bright.sum()) >= 10
            # If the bar has not yet reached bar_x=350, also require the 1st 'S' wing (350..356).
            left_filled = int((col_counts[348:357] >= min_vertical).sum()) >= 2
            if left_filled:
                left_ok = True
            else:
                lwing = bar[3:14, 350:356]
                lgray = lwing.mean(axis=2)
                lsat = lwing.max(axis=2).astype(np.int16) - lwing.min(axis=2).astype(np.int16)
                left_ok = int(((lgray >= bg + 35.0) & (lsat <= 45)).sum()) >= 8
            sss_label = bool(right_ok and left_ok)
    return sss_reached, sss_label, past_sss_cols


# Fixed BanG Dream Multi Live player segment order inside the top-left score bar.
PLAYER_COLORS = (
    ('R', '1P粉'),
    ('B', '2P蓝'),
    ('O', '3P橙'),
    ('G', '4P绿'),
    ('P', '5P紫'),
)
PLAYER_LABELS = dict(PLAYER_COLORS)


def _column_color_blocks(bar, *, min_vertical=4, min_cols=5, max_gap=8, min_concentration=0.65):
    """Assign each bar column a single dominant player color via circular mean hue.

    Requires high circular vector concentration so columns mixing a player color
    with FEVER gold or sparkles are discarded rather than averaged into a third hue.
    """
    hsv = cv2.cvtColor(bar, cv2.COLOR_RGB2HSV)
    hue = hsv[:, :, 0].astype(np.float32)
    sat, val = hsv[:, :, 1], hsv[:, :, 2]
    colored = (sat >= 55) & (val >= 95)
    col_counts = colored.sum(axis=0)
    total_cols = int((col_counts >= min_vertical).sum())
    if total_cols < 45:
        return None, total_cols, col_counts

    rad = hue * (2.0 * np.pi / 180.0)
    sin_sum = np.where(colored, np.sin(rad), 0.0).sum(axis=0)
    cos_sum = np.where(colored, np.cos(rad), 0.0).sum(axis=0)
    concentration = np.hypot(sin_sum, cos_sum) / np.maximum(1.0, col_counts.astype(np.float32))
    mean_h = (np.arctan2(sin_sum, cos_sum) * (180.0 / (2.0 * np.pi))) % 180.0

    runs = []
    for x in range(bar.shape[1]):
        if col_counts[x] < min_vertical or float(concentration[x]) < min_concentration:
            continue
        mh = float(mean_h[x])
        if mh >= 160.0 or mh < 8.5:
            label = 'R'
        elif 8.5 <= mh < 36.0:
            label = 'O'
        elif 42.0 <= mh < 90.0:
            label = 'G'
        elif 90.0 <= mh < 126.0:
            label = 'B'
        elif 126.0 <= mh < 160.0:
            label = 'P'
        else:
            continue
        if runs and runs[-1][0] == label and x - runs[-1][2] <= max_gap:
            runs[-1][2] = x
            runs[-1][3] += 1
        else:
            runs.append([label, x, x, 1])

    # Only absorb a narrow warm-hue highlight strictly sandwiched inside R or O
    # (e.g., FEVER warm glow creating R -> O -> R within <=20px inside 1P Pink).
    # Never swallow B, G, or P segments.
    merged = []
    i = 0
    while i < len(runs):
        if (merged and i + 1 < len(runs)
                and merged[-1][0] == runs[i + 1][0]
                and (merged[-1][0], runs[i][0]) in (('R', 'O'), ('O', 'R'))
                and runs[i][3] <= 14
                and runs[i + 1][1] - merged[-1][2] <= 20):
            merged[-1][2] = runs[i + 1][2]
            merged[-1][3] += runs[i + 1][3]
            i += 2
            continue
        merged.append(list(runs[i]))
        i += 1
    blocks = [(c, x0, x1, cnt) for c, x0, x1, cnt in merged if cnt >= min_cols]
    return blocks, total_cols, col_counts


def analyze_coop_score_bar(vision, image, *, require_pause=True):
    """Count active player color segments inside the 1280x720 top-left score bar.

    Returns None when the frame is not an unoccluded active coop gameplay HUD
    or when the score bar has barely started filling.
    """
    if image is None:
        return None
    if require_pause:
        pause_reader = getattr(vision, 'cooperative_pause', None)
        if callable(pause_reader):
            if not pause_reader(image):
                return None
        elif callable(getattr(vision, 'button', None)):
            if not vision.button(image, ['协力暂停', '暂停'], ocr=False):
                return None
    prepare = getattr(vision, '_prepare', None)
    arr = prepare(image) if callable(prepare) else np.asarray(image.convert('RGB') if isinstance(image, Image.Image) else image)
    if not isinstance(arr, np.ndarray) or arr.shape != (720, 1280, 3):
        return None
    # Verify the white top and bottom borders of the score gauge itself so
    # cut-ins, fades, or non-gameplay screens are never misread as disconnects.
    top_rim = float((arr[27:31, 30:465].min(axis=2) >= 185).mean())
    bottom_rim = float((arr[57:61, 30:465].min(axis=2) >= 185).mean())
    if top_rim < 0.78 or bottom_rim < 0.78:
        return None
    bar = arr[33:55, 62:468]
    blocks, total_cols, col_counts = _column_color_blocks(bar)
    if blocks is None:
        return None
    sss_reached, sss_label, past_sss_cols = _score_bar_sss_metrics(bar, col_counts, total_cols)
    # Match disjoint player blocks in strict left-to-right order R -> B -> O -> G -> P.
    present = []
    cols = {key: 0 for key, _ in PLAYER_COLORS}
    cursor = 0
    for key, _ in PLAYER_COLORS:
        hit = next(((x0, x1, cnt) for c, x0, x1, cnt in blocks if c == key and x0 >= cursor), None)
        if hit is not None:
            present.append(key)
            cols[key] = hit[2]
            cursor = hit[1] + 1
    missing = [key for key, _ in PLAYER_COLORS if key not in present]
    # Require a complete, ordered gauge before comparing lengths. Split colors
    # during FEVER and a clipped final segment can still be used for presence.
    widths = None
    if (tuple(b[0] for b in blocks) == tuple(PLAYER_LABELS)
            and blocks[0][1] <= 6 and blocks[-1][2] < bar.shape[1]-6
            and all(b[1]-a[2] <= 9 for a,b in zip(blocks, blocks[1:]))):
        widths = {key: end-start+1 for key,start,end,_ in blocks}
    return {
        'present': tuple(present),
        'missing': tuple(missing),
        'count': len(present),
        'cols': cols,
        'widths': widths,
        'total_cols': total_cols,
        'sss_reached': sss_reached,
        'sss_label': sss_label,
        'past_sss_cols': past_sss_cols,
    }


def skill6_check_time(book, sid, diff, chart_events):
    """Resolve the 6th-skill check timestamp in chart seconds.

    Uses local Bestdori JSON's 6th skill note when already present on disk
    (no network I/O during playback); otherwise falls back to ~85% of chart span,
    clamped early enough before the final note to allow force-stop before results.
    """
    downs = [float(e.t) for e in chart_events if getattr(e, 'action', None) == 'down']
    if not downs:
        return None, 'empty'
    first_t = min(downs)
    last_t = max(float(e.t) for e in chart_events)
    span = last_t - first_t
    if span < 12.0:
        return None, 'too_short'

    raw_t = None
    source = 'ratio85'
    getter = getattr(book, 'official_chart_path', None)
    if callable(getter):
        try:
            path = getter(int(sid), str(diff))
            if path is not None and Path(path).is_file():
                from songbook import bestdori_hit_nodes
                hits = bestdori_hit_nodes(json.loads(Path(path).read_text(encoding='utf-8-sig')))
                skills = sorted(float(h['time']) for h in hits if h.get('skill'))
                if len(skills) >= 6:
                    raw_t = skills[5] + 0.5
                    source = 'skill6'
        except Exception:
            raw_t = None

    if raw_t is None:
        raw_t = first_t + span * 0.85
        source = 'ratio85'

    # Keep enough margin (~6.5s before last note + ~4s clear animation) so the
    # multi-frame confirmation and force-stop finish well before Live Boost settles.
    latest_safe = last_t - 6.5
    earliest_safe = first_t + 10.0
    if latest_safe <= earliest_safe:
        check_at = first_t + span * 0.80
    else:
        check_at = max(earliest_safe, min(raw_t, latest_safe))
    return float(check_at), source


def sss_check_schedule(chart_events, check_at):
    """Resolve the near-end SSS verification window (start, confirm_at, window_end).

    Starts sampling 3.0s before the final chart event and only triggers non-SSS
    bailout once chart time reaches 0.8s before the final event (still leaving
    ~13-16s before multiplayer settlement, preserving Live Boost while giving
    late-climbing rooms full time to cross SSS).
    """
    if not chart_events or check_at is None:
        return None, None, None
    last_t = max(float(e.t) for e in chart_events)
    sss_start = max(float(check_at), last_t - 3.0)
    sss_confirm = min(last_t - 0.2, max(sss_start + 0.6, last_t - 0.8)) if last_t - sss_start >= 0.8 else max(sss_start, last_t - 0.2)
    sss_end = last_t + 1.5
    return float(sss_start), float(sss_confirm), float(sss_end)


class CoopTeammateMonitor:
    """Two-stage read-only observer for CN coop bailout:
    1) ~6th skill: confirm 5 active player color segments; bail out if <5.
    2) Near song end (optional check_sss): confirm score bar crossed SSS tick; bail out if not.
    """

    def __init__(self, vision, check_at, *, min_samples=4, min_span=.65,
                 sample_interval=.20, window_seconds=5.5, required_players=5,
                 min_color_confirm=2, require_pause=True, log=None,
                 check_sss=False, sss_check_at=None, sss_confirm_at=None,
                 sss_window_end=None, require_sss_label=False,
                 sss_min_samples=3, sss_min_span=.50, sss_sample_interval=.18,
                 min_sss_confirm=2, on_short_bar=None, skill_counter=None):
        self.vision = vision
        self.check_at = float(check_at)
        self.min_samples = max(1, int(min_samples))
        self.min_span = float(min_span)
        self.sample_interval = float(sample_interval)
        self.window_seconds = float(window_seconds)
        self.required_players = int(required_players)
        self.min_color_confirm = max(1, min(int(min_color_confirm), self.min_samples))
        self.require_pause = bool(require_pause)
        self.log = log
        self.check_sss = bool(check_sss and sss_check_at is not None)
        self.sss_check_at = float(sss_check_at) if sss_check_at is not None else None
        self.sss_confirm_at = (
            float(sss_confirm_at) if sss_confirm_at is not None
            else (self.sss_check_at + 1.5 if self.sss_check_at is not None else None)
        )
        self.sss_window_end = (
            float(sss_window_end) if sss_window_end is not None
            else (self.sss_confirm_at + 2.5 if self.sss_confirm_at is not None else None)
        )
        self.require_sss_label = bool(require_sss_label)
        self.sss_min_samples = max(1, int(sss_min_samples))
        self.sss_min_span = float(sss_min_span)
        self.sss_sample_interval = float(sss_sample_interval)
        self.min_sss_confirm = max(1, int(min_sss_confirm))
        self.decision = None
        self.reason = None
        self.evidence_image = None
        self._stage1_done = False
        self._last_sample = -1e18
        self._samples = []
        self._color_hits = {key: 0 for key, _ in PLAYER_COLORS}
        self._sss_hits = 0
        self._sss_label_hits = 0
        self._sss_samples = []
        self._sss_recent_misses = 0
        self.on_short_bar = on_short_bar
        self.skill_counter = skill_counter
        self._trend_at = float('-inf')
        self._trend = deque(maxlen=15)
        self._stalled = set()
        self._short_key = None
        self._short_since = None

    def _track_widths(self, info, seconds):
        widths = info.get('widths') if info else None
        if self._trend and seconds - self._trend[-1][0] > 2.6:
            self._trend.clear()
            self._short_key = None
            self._short_since = None
        if not widths:
            self._short_key = None
            self._short_since = None
            return
        key = min(widths, key=widths.get)
        peers = [k for k in widths if k != key]
        reference = median(widths[k] for k in peers)
        if reference < 32 or widths[key] > 0.30 * reference:
            key = None
        if key != self._short_key:
            self._short_key, self._short_since = key, seconds
        if not self._trend or seconds-self._trend[-1][0] >= .70:
            self._trend.append((seconds, widths))
        if key is None or key in self._stalled or seconds-self._short_since < 2.0:
            return
        recent = [(t,w) for t,w in self._trend if seconds-t <= 12.0]
        # Compare an interval, not two adjacent video packets. The gauge has
        # to advance for at least three peers while the short segment stays put.
        for i,(t,first) in enumerate(recent):
            if seconds-t < 6.0 or len(recent)-i < 6:
                break
            segment = [w[key] for _,w in recent[i:]] + [widths[key]]
            if (max(segment)-min(segment) <= 3
                    and sum(widths[k]-first[k] >= 6 for k in peers) >= 3):
                self._stalled.add(key)
                detail = ('%s色段疑似停分 · 谱面 %.1f 秒，%.1f 秒内 %d→%d 像素，'
                          '另有至少三人各增长 ≥6 像素；可能少吃技能' %
                          (PLAYER_LABELS[key], seconds, seconds-t, first[key], widths[key]))
                if callable(self.log):
                    self.log(detail)
                if callable(self.on_short_bar):
                    self.on_short_bar(detail)
                break

    @property
    def awaiting_sss(self):
        return bool(self.check_sss and self.decision is None and self.sss_confirm_at is not None)

    def _finish_stage1(self, reason_prefix):
        self._stage1_done = True
        self._last_sample = -1e18
        if not self.check_sss or self._sss_hits >= self.min_sss_confirm:
            self.decision = 'pass'
            if callable(self.log):
                suffix = '，且总分条已过 SSS 线' if self.check_sss and self._sss_hits >= self.min_sss_confirm else ''
                self.log(reason_prefix + suffix)
            return
        # Require Stage 2 to independently confirm SSS (never combine a single stray Stage 1 hit with Stage 2).
        self._sss_hits = 0
        if callable(self.log):
            self.log(reason_prefix + '；当前尚未到 SSS，将于谱面 %.1f 秒后复核 SSS 线' % self.sss_check_at)

    def _observe_stage2(self, picture, chart_seconds, wall_stamp):
        if chart_seconds < self.sss_check_at:
            return None
        if self.sss_window_end is not None and chart_seconds > self.sss_window_end:
            self.decision = 'pass'
            if callable(self.log):
                self.log('临近结束 SSS 复核窗口结束（有效样本 %d 帧），未确认未达 SSS，继续正常打完' % len(self._sss_samples))
            return None
        if wall_stamp - self._last_sample < self.sss_sample_interval:
            return None
        self._last_sample = float(wall_stamp)
        info = analyze_coop_score_bar(self.vision, picture, require_pause=self.require_pause)
        if info is None:
            return None
        if info.get('sss_label'):
            self._sss_label_hits += 1
        if info.get('sss_reached'):
            self._sss_hits += 1
            self._sss_recent_misses = 0
            if self._sss_hits >= self.min_sss_confirm:
                self.decision = 'pass'
                if callable(self.log):
                    self.log('临近结束复核通过 · 总分条已过 SSS 线，继续正常打完')
            return None
        self._sss_samples.append((float(wall_stamp), info))
        self._sss_recent_misses += 1
        span = self._sss_samples[-1][0] - self._sss_samples[0][0]
        label_ok = (not self.require_sss_label) or (self._sss_label_hits >= 2)
        recent_ok = self._sss_recent_misses >= min(2, self.sss_min_samples)
        if (chart_seconds >= self.sss_confirm_at
                and len(self._sss_samples) >= self.sss_min_samples
                and span >= self.sss_min_span
                and recent_ok
                and label_ok):
            self.decision = 'bailout'
            self.reason = '临近结束仍未达到 SSS 评级（总分条未过 SSS 线）'
            try:
                self.evidence_image = picture.copy()
            except Exception:
                self.evidence_image = None
            return self.reason
        return None

    def observe(self, picture, chart_seconds, wall_stamp):
        if self.skill_counter is not None and chart_seconds is not None:
            self.skill_counter.observe(picture, chart_seconds)
        if self.decision == 'bailout':
            return self.reason
        if self.decision == 'pass':
            return None
        if chart_seconds is None:
            return None
        if self._stage1_done:
            return self._observe_stage2(picture, chart_seconds, wall_stamp) if self.check_sss else None
        if chart_seconds < self.check_at:
            if chart_seconds >= 10 and wall_stamp - self._trend_at >= .95:
                self._trend_at = float(wall_stamp)
                info = analyze_coop_score_bar(self.vision, picture, require_pause=self.require_pause)
                self._track_widths(info, chart_seconds)
            return None
        if chart_seconds > self.check_at + self.window_seconds:
            self._finish_stage1('协力缺人检测窗口结束（有效样本 %d 帧），未确认缺人' % len(self._samples))
            if self.decision is None and self.check_sss and chart_seconds >= self.sss_check_at:
                return self._observe_stage2(picture, chart_seconds, wall_stamp)
            return None
        if wall_stamp - self._last_sample < self.sample_interval:
            return None
        self._last_sample = float(wall_stamp)
        info = analyze_coop_score_bar(self.vision, picture, require_pause=self.require_pause)
        self._track_widths(info, chart_seconds)
        if info is None:
            return None
        self._samples.append((float(wall_stamp), info))
        if info.get('sss_reached'):
            self._sss_hits += 1
        if info.get('sss_label'):
            self._sss_label_hits += 1
        for key in info['present']:
            self._color_hits[key] = self._color_hits.get(key, 0) + 1
        confirmed = [key for key, _ in PLAYER_COLORS if self._color_hits.get(key, 0) >= self.min_color_confirm]
        if len(confirmed) >= self.required_players:
            detail = '协力检查 · 五人均有得分记录'
            if self._short_key is not None:
                if chart_seconds-self._short_since < self.min_span:
                    return None
                width = info['widths'][self._short_key]
                detail += '，%s仅 %d 像素，技能次数未确认' % (PLAYER_LABELS[self._short_key],width)
                if self._short_key not in self._stalled and callable(self.on_short_bar):
                    self.on_short_bar(detail)
            self._finish_stage1(detail)
            return None
        span = self._samples[-1][0] - self._samples[0][0]
        if len(self._samples) >= self.min_samples and span >= self.min_span:
            missing_names = '、'.join(
                PLAYER_LABELS[k] for k, _ in PLAYER_COLORS if k not in confirmed
            )
            self.decision = 'bailout'
            self.reason = '第 6 技能检测到队友进度条仅 %d/5 人（缺少 %s）' % (
                len(confirmed), missing_names or '未知色段'
            )
            try:
                self.evidence_image = picture.copy()
            except Exception:
                self.evidence_image = None
            return self.reason
        return None
