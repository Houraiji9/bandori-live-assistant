"""Fixed local page anchors for the CN empty-favorites voting page.
Generic title and disabled confirmation only; no player or song identity.
"""
from pathlib import Path
import cv2
import numpy as np

_ROOT = Path(__file__).resolve().parent / 'presets/cn/buttons'
RANDOM_SONG_LABEL = '随机选曲'
DIRECT_CONFIRM_LABEL = '直接确认（当前选曲）'
DIRECT_CONFIRM_ALIASES = (DIRECT_CONFIRM_LABEL, '直接点确定', '直接确认')
COOP_VOTE_CHOICES = ('不指定歌曲', RANDOM_SONG_LABEL, DIRECT_CONFIRM_LABEL, '当前谱面')
VOTE_CONFIRM_CANONICAL = (1070.5, 647.5)
OCCLUDED_VOTE_CONFIRM_SCORE = 0.85


def vote_display(value):
    """Legacy direct-confirm settings keep their meaning and gain a clear label."""
    return DIRECT_CONFIRM_LABEL if value in DIRECT_CONFIRM_ALIASES else value


def vote_engine_pick(value):
    if value in DIRECT_CONFIRM_ALIASES:
        return '直接点确定'
    if value == '当前谱面':
        return '指定歌曲'
    if value in ('不指定歌曲', RANDOM_SONG_LABEL):
        return value
    raise ValueError('请选择本次协力投票方式')


def occluded_vote_confirm_hit(vision, frame, *, page_known=False):
    """Return fixed-position confirm hit when bottom-right Loading covers 确定.

    Requires an un-dimmed CN Coop song-selection page with a highlighted pink
    selected song row, resting bottom-center voting control (不指定歌曲), no
    center modal overlay (via coop_fast_page), and NOT the disabled empty-favorites
    confirm state.
    """
    if getattr(vision, 'region', None) != 'cn':
        return None
    if not page_known and vision.coop_fast_page(frame) != 'vote':
        return None
    prepare = getattr(vision, '_prepare', None)
    to_screen = getattr(vision, '_to_screen', None)
    if not callable(prepare) or not callable(to_screen):
        return None
    pixels = prepare(frame)
    if not occluded_vote_confirm_page(pixels):
        return None
    if not vision.button(frame, ['协力投票界面'], ocr=False):
        return None
    sx, sy = to_screen(VOTE_CONFIRM_CANONICAL[0] / 1280, VOTE_CONFIRM_CANONICAL[1] / 720)
    return ('协力投票确定', sx, sy, OCCLUDED_VOTE_CONFIRM_SCORE)


def public_vote_action(vision, frame, pick, *, page_known=False):
    """Exact voting control only: no song reads, scans, list movement or OCR.

    ``page_known`` must mean this SAME frame passed coop_fast_page == 'vote',
    including its overlay veto. Returned hit uses Vision's usual tuple format.
    Specified-song voting deliberately remains with its existing selector.
    A disabled empty-favorites confirmation never becomes direct-confirm.
    """
    if pick in DIRECT_CONFIRM_ALIASES:
        pick = '直接点确定'
    if pick not in ('直接点确定', '不指定歌曲', RANDOM_SONG_LABEL):
        return None
    if not page_known and vision.coop_fast_page(frame) != 'vote':
        return None
    if pick == '直接点确定':
        names = ['协力投票确定', '车队确定']
    elif pick == RANDOM_SONG_LABEL:
        names = ['协力随机选曲', '随机选曲']
    else:
        names = ['不指定歌曲']
    hit = vision.button(frame, names, ocr=False)
    if hit is not None or pick != '直接点确定':
        return hit
    return occluded_vote_confirm_hit(vision, frame, page_known=True)

def _reference(name, box):
    path = _ROOT / name
    image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError('Unreadable vote anchor: ' + name)
    return box, image

_TITLE_ANCHOR = _reference('coop-empty-vote-title.png', (114, 52, 270, 86))
_DISABLED_CONFIRM_ANCHOR = _reference('coop-vote-confirm-disabled.png', (955, 615, 1183, 676))
_ANCHORS = (_TITLE_ANCHOR, _DISABLED_CONFIRM_ANCHOR)


def _matches_anchor(gray, anchor):
    (left, top, right, bottom), reference = anchor
    current = gray[top:bottom, left:right]
    return current.shape == reference.shape and float(np.abs(current.astype('float32') - reference).mean()) < 10


def _has_selected_song_row(rgb):
    """True iff the left song wheel shows one lit pink selected song row."""
    panel = rgb[130:590, 192:576]
    hsv = cv2.cvtColor(panel, cv2.COLOR_RGB2HSV)
    pink = (hsv[:, :, 0] > 154) & (hsv[:, :, 0] < 179) & (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 115)
    rows = np.flatnonzero(pink.mean(axis=1) > .55)
    if not len(rows):
        return False
    groups = np.split(rows, np.where(np.diff(rows) > 1)[0] + 1)
    bands = [g for g in groups if len(g) >= 43]
    return len(bands) == 1


def empty_favorites_vote_page(rgb):
    if rgb.shape[:2] != (720, 1280):
        return False
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    return all(_matches_anchor(gray, anchor) for anchor in _ANCHORS)


def _confirm_area_gray_disabled(rgb):
    """True when the bottom-right 确定 button box looks like a flat gray disabled control."""
    patch = rgb[615:676, 955:1183]
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    gray_mid = (hsv[:, :, 1] < 25) & (hsv[:, :, 2] >= 60) & (hsv[:, :, 2] <= 155)
    return float(gray_mid.mean()) >= .65


def occluded_vote_confirm_page(rgb):
    """True when on the lit CN Coop voting page with a selected song whose 确定 may be covered by Loading."""
    if not isinstance(rgb, np.ndarray) or rgb.shape[:2] != (720, 1280):
        return False
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if not _matches_anchor(gray, _TITLE_ANCHOR):
        return False
    if _matches_anchor(gray, _DISABLED_CONFIRM_ANCHOR) or _confirm_area_gray_disabled(rgb):
        return False
    return _has_selected_song_row(rgb)
