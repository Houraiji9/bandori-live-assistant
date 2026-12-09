"""Offline-testable preparation controls; no device or engine dependencies.

Original observations: auto_play_panel plain constants 1818 (first-round
three taps, 50 ms), 1832 (0.1 s recheck and reclick while visible).
3D Cut in is NOT treated as the original 3D performance switch.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ControlAction:
    status: str
    hit: tuple | None = None
    taps: int = 0
    interval: float = .05


def should_attempt_difficulty(attempted, observed, target):
    """Session first attempt, then correction only for a visible wrong level.

    Original marks attempted before detection and never retries across rounds.
    Local safety correction is allowed; missing evidence never means mismatch.
    """
    return not attempted or (observed is not None and observed != target)


def difficulty_action(vision, frame, difficulty):
    """Return first-round selection action; caller must verify a later frame.

    Uses only existing exact personal-control templates, never generic text.
    Even an already selected control receives the original three-tap action.
    """
    if difficulty not in ('easy', 'normal', 'hard', 'expert', 'special'):
        raise ValueError('Unknown cooperative difficulty')
    if not vision.button(frame, ['协力难度界面'], ocr=False):
        return ControlAction('not_preparation')
    if vision.button(frame, ['协力本方已准备'], ocr=False):
        return ControlAction('already_ready')
    hit = vision.button(frame, ['协力' + difficulty.upper()], ocr=False)
    return ControlAction('select' if hit else 'unavailable', hit, 3 if hit else 0)


def performance_3d_action(vision, frame):
    """Click only a positively identified original 3D-performance ON control.

    Existing recordings show a separate '3D Cut in模式' checkbox; its checked
    appearance is deliberately not an ON/OFF detector. Without author-provided
    or independently observed templates this returns unknown and never taps.
    """
    if not vision.button(frame, ['协力难度界面'], ocr=False):
        return ControlAction('not_preparation')
    off = vision.button(frame, ['3doff'], ocr=False)
    on = vision.button(frame, ['3D演奏', '3D演奏2'], ocr=False)
    if off and on:
        return ControlAction('ambiguous')
    if off:
        return ControlAction('off')
    if on:
        return ControlAction('turn_off', on, 1)
    return ControlAction('unknown')


class ReadyClickVerifier:
    """Confirm delivery only; disappearance never proves playback has started.

    Call mark_clicked after a real successful tap. Observe independent frames
    at least 0.1 s apart. A visible Ready requests another verified click;
    the first sample without Ready confirms delivery. No internal tapping.
    """
    def __init__(self):
        self.clicked = False
        self.last_sample = None

    def mark_clicked(self):
        self.clicked = True
        self.last_sample = None

    def observe(self, vision, frame, now):
        if not self.clicked:
            return ControlAction('not_clicked')
        if self.last_sample is not None and now - self.last_sample < .1 - 1e-8:
            return ControlAction('waiting_sample')
        self.last_sample = now
        hit = vision.button(frame, ['协力准备完毕', '准备完毕'], ocr=False)
        if not hit:
            return ControlAction('delivered')
        if not vision.button(frame, ['协力难度界面'], ocr=False):
            return ControlAction('waiting')
        return ControlAction('retry', hit, 1, .1)
