"""Locate the foreground reward and its actual action on canonical game frames.

The localized title anchors come from the bundled MaaBanG settlement nodes
and MaaBanGDream achievement overview. Existing CN controls cover both the
single-reward and list layouts. Reward count changes the dialog height.
"""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parent
PRESETS = ROOT / 'presets/cn/buttons'
UPSTREAM = ROOT / 'vendor/maabang'


@lru_cache(maxsize=1)
def _anchors():
    paths = {
        '获得报酬': UPSTREAM / 'RewardModal.png',
        '角色评级报酬': UPSTREAM / 'RankReward.png',
        '达成报酬': PRESETS / 'coop-achievement-item-title.png',
        '达成报酬一览': PRESETS / 'coop-achievement-overview-title.png',
        '确定': PRESETS / 'coop-achievement-item-confirm.png',
        'OK': PRESETS / 'coop-achievement-item-ok.png',
        '关闭': PRESETS / 'coop-achievement-overview-close.png',
    }
    templates = {}
    for key, path in paths.items():
        with Image.open(path) as image:
            templates[key] = np.array(image.convert('RGB'))
    return templates


def _matching_center(pixels, label, rect):
    left, top, right, bottom = rect
    template = _anchors()[label]
    height, width = template.shape[:2]
    crop = pixels[top:bottom, left:right]
    if crop.shape[0] < height or crop.shape[1] < width:
        return None
    _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(
        crop, template, cv2.TM_CCOEFF_NORMED))
    if score < .86:
        return None
    patch = crop[dy:dy+height, dx:dx+width]
    if cv2.absdiff(patch, template).mean() > 15:
        return None
    return left + dx + (width + 1)//2, top + dy + (height + 1)//2


def settlement_popup_scan(image, profile=None):
    """Return (foreground label, canonical point or None while unlit)."""
    if not isinstance(image, (np.ndarray, Image.Image)):
        return None
    pixels = np.asarray(image)
    if pixels.shape != (720, 1280, 3) or pixels.dtype != np.uint8:
        return None
    # Segment the bright foreground panel first. A second reward dialog can
    # leave a perfectly matching title visible on the dimmed page behind it.
    white = cv2.inRange(pixels[::4, ::4], (235, 235, 235), (255, 255, 255))
    stats = cv2.connectedComponentsWithStats(white, connectivity=8)[2]
    for x, y, w, h, area in stats[1:]:
        if not (115 <= w <= 275 and 55 <= h <= 174
                and abs(2*x+w-320) <= 12 and abs(2*y+h-180) <= 14
                and area >= .57*w*h):
            continue
        left, top, right, bottom = 4*x, 4*y, 4*(x+w), 4*(y+h)
        controls = (504, bottom-125, 776, bottom-12)
        if w >= 205:
            header = (left+22, top+5, right-22, top+80)
            titles = ('达成报酬一览',)
        else:
            header = (left+20, top+5, left+310, top+83)
            titles = ('获得报酬', '角色评级报酬', '达成报酬')
        for title in titles:
            if _matching_center(pixels, title, header) is None:
                continue
            labels = ('关闭',) if title == '达成报酬一览' else ('确定', 'OK', '关闭')
            for label in labels:
                point = _matching_center(pixels, label, controls)
                if point and abs(point[0]-640) <= 12:
                    return title + ' · ' + label, point
            return title, None
        # Other result notices can offer a single explicit Close control.
        # Only dismiss that control. Unknown affirmative/choice dialogs do
        # not establish whether the action is a reward or spends a resource.
        point = _matching_center(pixels, '关闭', controls)
        if point and abs(point[0]-640) <= 12:
            return '结算提示 · 关闭', point
    return None


@lru_cache(maxsize=1)
def _public_ocr():
    from vision import Vision
    return Vision()


import threading

_PUBLIC_DIALOG_CACHE = {}
_NETWORK_RETRY_CACHE = {}
_NETWORK_RETRY_LOCK = threading.Lock()

_NETWORK_RETRY_DENIED_WORDS = (
    '匹配中', '寻找房间', '搜索房间', '正在寻找', '正在匹配',
    '购买', '购入', '星石', '消耗', '消费', '有偿', '充值', '支付',
    '付费', '钻石', '道具', '续关', '兑换', '礼包',
    '恢复体力', '回复体力', '恢复live', '回复live', '恢复演出', '体力恢复', '生命恢复', '生命回复',
    'boost', '火罐', '体力', '复活',
    '继续演出', '单人演出', '演出暂停', '重新开始', '退出游戏', '确认中断',
    '前往阅读', '获得报酬', '达成报酬',
)
_NETWORK_RETRY_WORDS = (
    '连接失败', '通信失败', '通信错误', '连接错误', '连接超时',
    '网络异常', '网络错误', '连接中断', '断开连接',
    '无法连接', '无法与服务器', '服务器连接', '服务器异常', '服务器超时', '服务器繁忙',
)
_RETRY_BUTTONS = frozenset(('重试', '再试一次', '重试一次'))
_RETRY_VETO_BUTTONS = frozenset(('继续', '中断', '放弃', '确定', '确认', '购买', '使用'))


def _find_retry_white_modal(pixels):
    """Return canonical (left, top, right, bottom) of centered white CN modal panel, or None."""
    white = cv2.inRange(pixels[::4, ::4], (232, 232, 232), (255, 255, 255))
    stats = cv2.connectedComponentsWithStats(white, connectivity=8)[2]
    for x, y, w, h, area in stats[1:]:
        if 115 <= w <= 265 and 46 <= h <= 175 and abs(2 * x + w - 320) <= 18 and abs(2 * y + h - 180) <= 24:
            if area >= 0.45 * w * h:
                return int(4 * x), int(4 * y), min(1280, int(4 * (x + w))), min(720, int(4 * (y + h)))
    return None


def network_retry_popup_scan(image, *, ocr=None):
    """Detect a centered CN network-error modal offering an explicit [重试] button.

    Safe across ALL pages (settlement, room select, voting, difficulty, post-play):
    strictly rejects spending/boost/revive/story/room-exit dialogs and only returns
    the rightmost [重试] control (never [取消] or [返回标题]).
    Returns ('网络错误重试', (cx, cy)) when lit, ('网络错误重试', None) when dimmed, or None.
    """
    if not isinstance(image, (np.ndarray, Image.Image)):
        return None
    pixels = np.asarray(image)
    if pixels.shape != (720, 1280, 3) or pixels.dtype != np.uint8:
        return None
    rect = _find_retry_white_modal(pixels)
    if rect is None:
        return None
    left, top, right, bottom = rect
    roi = pixels[top:bottom, left:right]
    import hashlib
    import re
    quant = (roi[::4, ::4] >> 4).tobytes()
    key = (rect, hashlib.blake2b(quant, digest_size=16).digest())
    with _NETWORK_RETRY_LOCK:
        cached = _NETWORK_RETRY_CACHE.get(key, False)
    if cached is False:
        reader = ocr if ocr is not None else _public_ocr()
        if type(reader).__name__ == 'Vision' and '_run_ocr' not in reader.__dict__:
            words = reader._run_ocr_roi(roi, min_score=.35)
        elif callable(getattr(reader, '_run_ocr_roi', None)):
            words = reader._run_ocr_roi(roi, min_score=.35)
        elif callable(getattr(reader, '_run_ocr', None)):
            words = reader._run_ocr(roi)
        else:
            words = []
        lines = [str(t).replace(' ', '') for t, _, _, s in words if float(s) >= .40 and str(t).strip()]
        joined = '\n'.join(lines)
        lower_joined = joined.lower()
        pt = None
        if (lines and not any(w in lower_joined for w in _NETWORK_RETRY_DENIED_WORDS)
                and any(w in joined for w in _NETWORK_RETRY_WORDS)):
            btn_top = max(360, top + round((bottom - top) * 0.55))
            veto_buttons = []
            buttons = []
            for t, fx, fy, s in words:
                score = float(s)
                if score < .40:
                    continue
                tok = re.sub(r'[\s\[\]【】()（）]+', '', str(t or ''))
                if not tok:
                    continue
                cx = left + round(float(fx) * (right - left))
                cy = top + round(float(fy) * (bottom - top))
                if cy >= btn_top:
                    veto_buttons.append((tok, cx, cy))
                    if score >= .65:
                        buttons.append((tok, cx, cy))
            retry_hits = [(cx, cy) for tok, cx, cy in buttons if tok in _RETRY_BUTTONS]
            if retry_hits and not any(tok in _RETRY_VETO_BUTTONS for tok, _, _ in veto_buttons):
                cand = max(retry_hits, key=lambda p: p[0])
                other_left = [tok for tok, cx, _ in veto_buttons if cand[0] - cx >= 120]
                if not other_left or all(tok in ('取消', '返回标题', '返回', '关闭') for tok in other_left):
                    pt = cand
        with _NETWORK_RETRY_LOCK:
            if len(_NETWORK_RETRY_CACHE) > 32:
                _NETWORK_RETRY_CACHE.clear()
            _NETWORK_RETRY_CACHE[key] = pt
    else:
        pt = cached
    if pt is None:
        return None
    if _ocr_button_lit(pixels, pt[0], pt[1]):
        return '网络错误重试', pt
    return '网络错误重试', None

_PUBLIC_DENIED_WORDS = (
    '错误', '中断', '退出房间', '离开房间', '解散房间', '解散',
    '连接失败', '连接中断', '通信失败', '通信错误', '网络异常', '返回标题', '返回主页', '返回主界面',
    '购买', '购入', '消耗星石', '使用星石', '消费星石', '有偿星石', '星石不足',
    '消耗', '消费', '有偿', '充值', '支付', '确定购买', '购买确认', '放弃',
    '复活', '恢复生命', '恢复火', '恢复音色', '回复liveboost', '恢复liveboost',
    'liveboost不足', 'liveboost回复', 'liveboost恢复', '使用liveboost', '消耗liveboost',
    '体力回复', '体力不足', '取消', 'キャンセル',
    'いいえ', 'はい', '是否', '要不要',
)


def _modal_frame_borders_white(white_small, x, y, w, h):
    """Verify top and bottom edges of a candidate box belong to a white modal frame."""
    top_band = white_small[y:min(white_small.shape[0], y + 3), x:x + w]
    bot_band = white_small[max(y, y + h - 3):y + h, x:x + w]
    if top_band.size == 0 or bot_band.size == 0:
        return False
    return float(top_band.mean()) >= 140.0 and float(bot_band.mean()) >= 140.0


def has_modal_candidate(image):
    """Fast (~0.3ms) check whether a centered white modal candidate is present."""
    if not isinstance(image, (np.ndarray, Image.Image)):
        return False
    pixels = np.asarray(image)
    if pixels.shape != (720, 1280, 3) or pixels.dtype != np.uint8:
        return False
    white = cv2.inRange(pixels[::4, ::4], (235, 235, 235), (255, 255, 255))
    stats = cv2.connectedComponentsWithStats(white, connectivity=8)[2]
    for x, y, w, h, area in stats[1:]:
        if not (115 <= w <= 275 and 55 <= h <= 174 and abs(2 * x + w - 320) <= 12
                and abs(2 * y + h - 180) <= 14):
            continue
        if area >= .57 * w * h or (area >= .40 * w * h and _modal_frame_borders_white(white, x, y, w, h)):
            return True
    return False


def _ocr_button_lit(pixels, cx, cy):
    # Sample strictly inside the button pill interior so the surrounding white
    # modal background cannot falsely light up a disabled dark-gray button.
    patch = pixels[max(0, cy - 10):min(720, cy + 10), max(0, cx - 38):min(1280, cx + 38)]
    if patch.size == 0:
        return False
    return float((patch.max(axis=2) > 190).mean()) >= .50


def public_settlement_popup_scan(image, *, ocr=None, settlement_context=True, block_denied=False):
    """Original generic confirmation policy inside proven CN public settlement.

    No reward-title allowlist. Added local safeguards require a bright modal,
    readable non-button body text, reject spending/error/room-exit/yes-no text,
    and accept either:
    - a single safe centered OK/确定/确认/关闭 control, or
    - an explicit 关闭 dismiss control on non-denied multi-button notices
      (such as new-event story unlock [关闭] [前往阅读]).
    When `settlement_context=False` (e.g. startup recovery), only high-white
    modals with template-verified controls are accepted.
    When `block_denied=True`, a centered modal rejected by OCR safety policy
    returns `('安全拦截弹窗', None)` so callers veto native worker taps too.
    This is never authorization to accept a modal outside settlement context.
    Original CN OK/reward ROI: (377,288,542,423); Close: (249,421,998,298).
    """
    known = settlement_popup_scan(image)
    if known is not None and known[1] is not None:
        return known
    if not isinstance(image, (np.ndarray, Image.Image)):
        return known
    pixels = np.asarray(image)
    if pixels.shape != (720, 1280, 3) or pixels.dtype != np.uint8:
        return known
    white = cv2.inRange(pixels[::4, ::4], (235, 235, 235), (255, 255, 255))
    stats = cv2.connectedComponentsWithStats(white, connectivity=8)[2]
    blocked_modal = False
    for x, y, w, h, area in stats[1:]:
        if not (115 <= w <= 275 and 55 <= h <= 174 and abs(2 * x + w - 320) <= 12
                and abs(2 * y + h - 180) <= 14):
            continue
        if area < .57 * w * h:
            if not settlement_context or area < .40 * w * h or not _modal_frame_borders_white(white, x, y, w, h):
                continue
        left, top, right, bottom = 4 * x, 4 * y, 4 * (x + w), 4 * (y + h)
        roi = pixels[top:bottom, left:right]
        import hashlib
        # Downsample + quantize ROI for the OCR cache key so subtle sparkle/shine
        # animation inside a reward modal does not force OCR on every single frame.
        quant = (roi[::4, ::4] >> 4).tobytes()
        key = hashlib.blake2b(quant, digest_size=16).digest()
        if key not in _PUBLIC_DIALOG_CACHE:
            reader = ocr if ocr is not None else _public_ocr()
            if type(reader).__name__ == 'Vision' and '_run_ocr' not in reader.__dict__:
                words = reader._run_ocr_roi(roi, min_score=.35)
            else:
                words = reader._run_ocr(roi)
            text = ''.join(str(t).replace(' ', '') for t, _, _, s in words if s >= .40).casefold()
            denied = any(word in text for word in _PUBLIC_DENIED_WORDS)
            controls = []
            footer_controls = []
            has_binary_choice = False
            body_chars = 0
            for t, fx, fy, s in words:
                token = str(t).strip().casefold()
                if s >= .40 and token in ('取消', '是', '否'):
                    has_binary_choice = True
                if s >= .80 and token in ('确定', '确认', 'ok', '关闭', '取消', '是', '否'):
                    cx = left + round(float(fx) * (right - left))
                    cy = top + round(float(fy) * (bottom - top))
                    controls.append(token)
                    if bottom - 125 <= cy <= bottom - 12:
                        footer_controls.append((token, cx, cy))
                elif s >= .75:
                    body_chars += len(token.replace(' ', ''))
            # Require readable non-button body text (>=2 chars) so an unreadable
            # warning dialog that only OCR'd its '确定' button is never auto-clicked.
            has_body = body_chars >= 2
            safe_tokens = ('确定', '确认', 'ok', '关闭')
            single_ok = (bool(words) and has_body and not denied and not has_binary_choice
                         and len(controls) == 1 and controls[0] in safe_tokens)
            close_hits = [(cx, cy) for tok, cx, cy in footer_controls if tok == '关闭' and cx <= 685]
            close_only_ok = (bool(words) and has_body and not denied and not has_binary_choice
                             and len(close_hits) == 1)
            is_blocked = (
                (denied and (bool(controls) or has_binary_choice or body_chars >= 2))
                or has_binary_choice
                or (bool(controls) and not single_ok and not close_only_ok)
            )
            entry = (single_ok, close_only_ok, is_blocked, tuple(footer_controls))
            if len(_PUBLIC_DIALOG_CACHE) > 32:
                _PUBLIC_DIALOG_CACHE.clear()
            _PUBLIC_DIALOG_CACHE[key] = entry
        single_ok, close_only_ok, is_blocked, footer_controls = _PUBLIC_DIALOG_CACHE[key]
        if is_blocked:
            blocked_modal = True
        if single_ok:
            tpl_labels = ('关闭', 'OK') if not settlement_context else ('OK', '确定', '关闭')
            for label in tpl_labels:
                # Restrict each original ROI further to the foreground modal's footer.
                original = (249, 421, 1247, 719) if label == '关闭' else (377, 288, 919, 711)
                controls_box = (max(original[0], left + 20), max(original[1], bottom - 125),
                                min(original[2], right - 20), min(original[3], bottom - 12))
                point = _matching_center(pixels, label, controls_box)
                if point and abs(point[0] - 640) <= 12:
                    return '通用结算确认 · ' + label, point
            # Fallback to the single OCR-verified centered footer button only inside
            # proven settlement context when a new-event modal restyles its button.
            if settlement_context and len(footer_controls) == 1:
                tok, cx, cy = footer_controls[0]
                if tok in ('ok', '确定', '确认', '关闭') and abs(cx - 640) <= 45:
                    if _ocr_button_lit(pixels, cx, cy):
                        display = 'OK' if tok == 'ok' else tok
                        return '通用结算确认 · ' + display, (cx, cy)
                    if not close_only_ok:
                        return '通用结算确认', None
            if not close_only_ok:
                # Off-center / unmatched single button: veto worker when block_denied=True,
                # otherwise do not shadow underlying footers.
                if len(footer_controls) == 1 and abs(footer_controls[0][1] - 640) > 45:
                    blocked_modal = True
                continue
        if settlement_context and close_only_ok:
            full_footer = (max(249, left + 20), max(380, bottom - 125),
                           min(1247, right - 20), min(719, bottom - 12))
            point = _matching_center(pixels, '关闭', full_footer)
            if point and point[0] <= 685:
                return '通用结算关闭 · 关闭', point
            close_ocr = [(cx, cy) for tok, cx, cy in footer_controls if tok == '关闭' and cx <= 685]
            if len(close_ocr) == 1:
                cx, cy = close_ocr[0]
                if _ocr_button_lit(pixels, cx, cy):
                    return '通用结算关闭 · 关闭', (cx, cy)
                return '通用结算关闭', None
    if known is not None:
        return known
    if block_denied and blocked_modal:
        return '安全拦截弹窗', None
    return None


def drain_settlement_popups(image, *, capture, wait, check, normalize,
                            click, log, error=RuntimeError, timeout=12, clock=None):
    """Clear a continuous stack with one deadline and a fresh pre-click match.

    Callers enable this only within their own proven settlement context. Their
    callbacks retain foreground, cancellation, geometry and exception policies.
    """
    import time
    clock = clock or time.monotonic
    deadline = clock() + timeout
    while True:
        popup = settlement_popup_scan(normalize(image))
        if popup is None:
            return image
        if clock() >= deadline:
            raise error('结算弹窗未消失或按钮尚未亮起，保留进度停止')
        label, point = popup
        wait(.2)
        check()
        fresh = capture()
        if clock() >= deadline:
            raise error('结算弹窗未消失或按钮尚未亮起，保留进度停止')
        if point is not None and settlement_popup_scan(normalize(fresh)) == popup:
            check()
            click(point)
            log('结算弹窗 · ' + label)
            wait(.2)
            check()
            fresh = capture()
        image = fresh
