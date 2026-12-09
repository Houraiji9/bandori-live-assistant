"""CN AutoBangDream interruption branch, adapted to user-captured anchors.

Original encrypted PNGs cannot be read by PIL. Only the invariant return line
and OK label are retained from the observed popup; no player names are stored.
Rules: interruption ROI, then ok/reward OK ROI, threshold .7, five-second poll.
"""
import re
import time
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np
from PIL import Image

INTERRUPT_ROI = (426, 312, 415, 72)
INTERRUPT_BODY_ROI = (340, 190, 600, 260)
OK_ROI = (377, 288, 542, 423)
# Both originals use this same CN configured ROI. Original encrypted labels
# cannot be visually compared: these are existing observed CN OK/确定 controls,
# not a claim that encrypted source pixels have been recovered.
BUTTON_CANDIDATES = ('coop-achievement-item-ok.png','public-interrupt-ok.png')

_DENIED_MODAL_WORDS = (
    '匹配中', '寻找房间', '搜索房间', '正在寻找', '正在匹配',
    '购买', '购入', '星石', '消耗', '消费', '有偿', '充值', '支付',
    '付费', '钻石', '道具', '续关', '兑换', '礼包',
    '恢复体力', '回复体力', '恢复live', '回复live', '恢复演出', '体力恢复', '生命恢复', '生命回复',
    'boost', '火罐', '体力', '复活',
    '继续演出', '单人演出', '演出暂停', '重新开始', '退出游戏', '确认中断',
    '前往阅读', '获得报酬', '达成报酬',
)
_INTERRUPT_MODAL_WORDS = (
    '返回房间', '房间选择', '房间列表', '解散', '无法与其他玩家', '其他玩家',
    '成员不足', '人数不足', '离开房间', '退出房间', '房间不存在', '无法进入房间',
    '匹配失败', '匹配超时', '协力已中断', '通信已中断', '通信错误', '通信失败',
    '连接错误', '连接失败', '连接中断', '连接超时', '连接已断开', '断开连接',
    '无法连接', '无法与服务器', '网络异常', '网络错误',
    '服务器连接', '服务器异常', '服务器超时', '服务器繁忙',
    '返回大厅', '返回主页', '返回主界面',
)
_NETWORK_RETRY_WORDS = (
    '连接失败', '通信失败', '通信错误', '连接错误', '连接超时',
    '网络异常', '网络错误', '连接中断', '断开连接',
    '无法连接', '无法与服务器', '服务器连接', '服务器异常', '服务器超时', '服务器繁忙',
)
_SAFE_DISMISS_BUTTONS = frozenset(('确定', 'OK', 'ok', 'Ok', '返回', '确认', '关闭', '返回房间', '返回选房', '返回大厅'))
_RETRY_BUTTONS = frozenset(('重试', '再试一次', '重试一次'))
_RETRY_VETO_BUTTONS = frozenset(('继续', '中断', '放弃', '确定', '确认', '购买', '使用'))
_CHOICE_VETO_BUTTONS = frozenset(('取消', '否', '返回标题', '不', '放弃', '继续', '中断', '重试', '再试一次', '购买', '使用'))


def _norm_modal_btn(text):
    return re.sub(r'[\s\[\]【】()（）]+', '', str(text or ''))


@lru_cache(maxsize=2)
def _template(name):
    with Image.open(Path(__file__).parent/'presets/cn/buttons'/name) as im:
        return np.asarray(im.convert('L')).copy()


def _find(pixels, name, roi):
    x,y,w,h=roi
    crop=cv2.cvtColor(pixels[y:y+h,x:x+w],cv2.COLOR_RGB2GRAY)
    ref=_template(name)
    if crop.shape[0]<ref.shape[0] or crop.shape[1]<ref.shape[1]:return None
    _,score,_,(dx,dy)=cv2.minMaxLoc(cv2.matchTemplate(crop,ref,cv2.TM_CCOEFF_NORMED))
    if score<.7:return None
    return x+dx+ref.shape[1]/2,y+dy+ref.shape[0]/2


def _find_centered_white_modal(pixels):
    """Return canonical (left, top, right, bottom) of centered white modal box, or None."""
    white = cv2.inRange(pixels[::4, ::4], (232, 232, 232), (255, 255, 255))
    stats = cv2.connectedComponentsWithStats(white, connectivity=8)[2]
    for x, y, w, h, area in stats[1:]:
        if 115 <= w <= 265 and 46 <= h <= 175 and abs(2 * x + w - 320) <= 18 and abs(2 * y + h - 180) <= 24:
            if area >= 0.45 * w * h:
                return int(4 * x), int(4 * y), min(1280, int(4 * (x + w))), min(720, int(4 * (y + h)))
    return None


def _run_modal_ocr(vision, roi):
    if type(vision).__name__ == 'Vision' and '_run_ocr' not in vision.__dict__:
        return vision._run_ocr_roi(roi, min_score=0.35)
    runner = getattr(vision, '_run_ocr_roi', None)
    if callable(runner):
        return runner(roi, min_score=0.35)
    runner = getattr(vision, '_run_ocr', None)
    if callable(runner):
        return runner(roi)
    return []


def _ocr_interrupt_control(vision, pixels):
    """Safely locate dismiss/retry button strictly inside a centered CN error/disband modal."""
    rect = _find_centered_white_modal(pixels)
    if rect is None:
        return None
    left, top, right, bottom = rect
    words = _run_modal_ocr(vision, pixels[top:bottom, left:right])
    if not words:
        return None
    # Join OCR lines with newline so unrelated tokens can never fuse into keywords.
    lines = [str(t).replace(' ', '') for t, _, _, s in words if float(s) >= 0.40 and str(t).strip()]
    if not lines:
        return None
    joined = '\n'.join(lines)
    lower_joined = joined.lower()
    if any(word in lower_joined for word in _DENIED_MODAL_WORDS):
        return None
    if not any(word in joined for word in _INTERRUPT_MODAL_WORDS):
        return None

    btn_top = max(360, top + round((bottom - top) * 0.55))
    # Use the low 0.40 threshold for veto/button-cluster checks, 0.65 for positive clicks.
    veto_buttons = []
    buttons = []
    for t, fx, fy, s in words:
        score = float(s)
        if score < 0.40:
            continue
        tok = _norm_modal_btn(t)
        if not tok:
            continue
        cx = left + round(float(fx) * (right - left))
        cy = top + round(float(fy) * (bottom - top))
        if cy >= btn_top:
            veto_buttons.append((tok, cx, cy))
            if score >= 0.65:
                buttons.append((tok, cx, cy))
    if not buttons:
        return None

    # 1. Explicit network-error modal with [重试] (e.g. 连接失败，是否重试？ [取消]/[返回标题] + [重试]).
    retry_hits = [(cx, cy) for tok, cx, cy in buttons
                  if tok in _RETRY_BUTTONS or (tok.startswith('重试') and len(tok) <= 4)]
    if (retry_hits and any(word in joined for word in _NETWORK_RETRY_WORDS)
            and not any(tok in _RETRY_VETO_BUTTONS for tok, _, _ in veto_buttons)):
        pt = max(retry_hits, key=lambda p: p[0])
        other_left = [tok for tok, cx, _ in veto_buttons if pt[0] - cx >= 120]
        if not other_left or all(tok in ('取消', '返回标题', '返回', '关闭') for tok in other_left):
            return (float(pt[0]), float(pt[1])), '网络错误重试'

    # 2. Single-action room-disband / return-to-room-select notice ([确定]/[OK]/[返回]/[关闭]).
    #    Reject any yes/no question ('是否'), return-to-title, or multi-button dialog on this branch.
    xs = sorted(cx for _, cx, _ in veto_buttons)
    two_clusters = bool(xs) and (xs[-1] - xs[0]) >= 120
    if ('是否' in joined or '返回标题' in joined or two_clusters
            or any(tok in _CHOICE_VETO_BUTTONS for tok, _, _ in veto_buttons)):
        return None
    dismiss_hits = [(cx, cy) for tok, cx, cy in buttons if tok in _SAFE_DISMISS_BUTTONS and 520 <= cx <= 760]
    if len(dismiss_hits) == 1:
        pt = dismiss_hits[0]
        return (float(pt[0]), float(pt[1])), '房间解散/网络中断确认'
    return None


def _interrupt_control_with_label(vision, image):
    if not isinstance(image,Image.Image):return None
    pixels=vision._prepare(image)
    if pixels.shape[:2]!=(720,1280):return None
    if _find(pixels,'public-interrupt-return.png',INTERRUPT_ROI) or _find(pixels,'public-interrupt-return.png',INTERRUPT_BODY_ROI):
        for name in BUTTON_CANDIDATES:
            point=_find(pixels,name,OK_ROI)
            if point is not None:return point, '游戏中断返回房间确认'
    return _ocr_interrupt_control(vision, pixels)


def interrupt_control(vision,image):
    found=_interrupt_control_with_label(vision, image)
    return found[0] if found is not None else None


def _modal_body_ink(vision, image):
    """Canonical binary text-ink mask of a centered modal's body band (excludes title/buttons)."""
    if not isinstance(image, Image.Image):
        return None
    pixels = vision._prepare(image)
    if pixels.shape[:2] != (720, 1280):
        return None
    rect = _find_centered_white_modal(pixels)
    if rect is not None:
        left, top, right, bottom = rect
        h, w = bottom - top, right - left
        y0 = top + round(h * 0.22)
        y1 = top + round(h * 0.66)
        x0 = left + round(w * 0.08)
        x1 = right - round(w * 0.08)
        crop = pixels[y0:y1, x0:x1]
    elif (_find(pixels, 'public-interrupt-return.png', INTERRUPT_ROI)
          or _find(pixels, 'public-interrupt-return.png', INTERRUPT_BODY_ROI)):
        crop = pixels[260:420, 380:900]
    else:
        return None
    if crop.size == 0:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    resized = cv2.resize(gray, (480, 120), interpolation=cv2.INTER_AREA)
    return resized < 160


def _is_new_modal_body(old_ink, new_ink):
    """True only when new_ink introduces substantial ink OUTSIDE old_ink (ignores fade/noise)."""
    if old_ink is None or new_ink is None or old_ink.shape != new_ink.shape:
        return False
    new_count = int(new_ink.sum())
    if new_count < 20:
        return False
    new_only = int((new_ink & ~old_ink).sum())
    return new_only >= 40 and (new_only / new_count) >= 0.12


class PublicRoomInterrupt:
    def __init__(self):
        self.last_check = None
        self.last_dismiss_ink = None
        self.last_dismiss_at = None
        self.last_dismiss_label = ''

    def reset_throttle(self):
        self.last_check = None
        self.last_dismiss_ink = None
        self.last_dismiss_at = None
        self.last_dismiss_label = ''

    def note_retry_sent(self, now=None):
        """Sync retry throttle when engine startup_recovery taps a network retry modal."""
        stamp = time.monotonic() if now is None else float(now)
        self.last_check = stamp
        self.last_dismiss_at = stamp + 0.5
        self.last_dismiss_label = '网络错误重试'

    def dismiss(self, runner, image, *, force=False):
        now = time.monotonic()
        # Expire stacked-modal baseline 5s after the post-tap settle timestamp.
        if self.last_dismiss_at is not None and now - self.last_dismiss_at >= 5.0:
            self.last_dismiss_ink = None
            self.last_dismiss_label = ''
        bypassed = False
        new_body = False
        retry_ready = False
        if self.last_check is not None and now - self.last_check < 5:
            if self.last_dismiss_ink is not None and (now - self.last_check >= 1.0):
                cur_ink = _modal_body_ink(runner.vision, image)
                new_body = _is_new_modal_body(self.last_dismiss_ink, cur_ink)
            # Network-error [重试] modals often need repeated clicks when WiFi/server is slow.
            retry_ready = (
                self.last_dismiss_label == '网络错误重试'
                and self.last_dismiss_at is not None
                and now - self.last_dismiss_at >= 1.5
                and now - self.last_check >= 1.5
            )
            # Hard 1.5s floor AFTER the post-tap wait(1.) for same-ink / forced retries,
            # and at most once per 1.5s when force=True is called on idle occluded spins.
            force_ready = (
                force
                and (now - self.last_check >= 1.5)
                and (self.last_dismiss_at is None or now - self.last_dismiss_at >= 1.5)
            )
            if not (new_body or retry_ready or force_ready):
                return False
            bypassed = True
        if not bypassed:
            self.last_check = now
        if _interrupt_control_with_label(runner.vision, image) is None:
            if bypassed:
                self.last_check = now
                # If a white modal is visible and was rejected (e.g. spend/non-error modal),
                # drop the fast-retry label immediately so it stays on the full 5s backoff.
                if retry_ready and isinstance(image, Image.Image):
                    px = runner.vision._prepare(image)
                    if px.shape[:2] == (720, 1280) and _find_centered_white_modal(px) is not None:
                        self.last_dismiss_label = ''
            return False
        runner.wait(); runner.foreground()
        fresh = runner.frame(fast=True) if callable(getattr(runner.device, 'frame_fast', None)) else runner.frame()
        found = _interrupt_control_with_label(runner.vision, fresh)
        if found is None:
            self.last_check = now
            return False
        point, label = found
        runner.wait()
        x, y = runner.vision._to_screen(point[0] / 1280, point[1] / 720)
        runner.device.tap(x, y, hold_seconds=.045)
        # Update dismiss baseline ONLY after tap succeeds so Cancelled/DeviceError never leaves stale state.
        self.last_check = now
        self.last_dismiss_ink = _modal_body_ink(runner.vision, fresh)
        self.last_dismiss_label = label
        # Stamp post-wait settle time (wait(1.) below) without extra monotonic() calls.
        self.last_dismiss_at = now + 1.0
        runner.log('公开协力：点击' + label + '；本局不计数')
        runner.wait(1.)
        return True
