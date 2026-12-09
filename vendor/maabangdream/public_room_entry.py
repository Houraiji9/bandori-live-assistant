"""Pinned public-room selection from coatcn1/MaaBanGDream.
Required Notice: Copyright (c) 2026 coatcn1 and MaaBanGDream contributors.
Commit: 36e02bdf44f854430110a0ad0d646507c21ca32a. See LICENSE.
classify_room_tier/ensure_room_page/select_normal_room below are unmodified.
Only the Maa swipe bridge is adapted; verification/input are provided by caller.
"""
from __future__ import annotations
import time
import cv2
import numpy as np

def _maa_swipe(context,start,end,duration):
    return context.swipe(start,end,duration)

ROOM_TIER_INDEX = {
    "free": 0,
    "beginner": 1,
    "chief": 2,
    "legend": 3,
}

ROOM_CONFIRM_POINT = (1060, 650)

def classify_room_tier(image: np.ndarray) -> str | None:
    """Classify the selected centre room card by its stable saturated colour."""
    if (
        not isinstance(image, np.ndarray)
        or image.shape[0] < 487
        or image.shape[1] < 753
    ):
        return None
    card = image[194:487, 525:753]
    hsv = cv2.cvtColor(card, cv2.COLOR_BGR2HSV)
    mask = (hsv[:, :, 1] >= 90) & (hsv[:, :, 2] >= 80)
    hues = hsv[:, :, 0][mask]
    if hues.size < 300:
        return None
    histogram = np.bincount(hues, minlength=180)
    hue = int(np.argmax(histogram))
    if 84 <= hue <= 96:
        return "free"
    if 165 <= hue <= 179:
        return "beginner"
    if 97 <= hue <= 112:
        return "chief"
    if 10 <= hue <= 28:
        return "legend"
    return None

class CooperativeLiveFlow:
    def ensure_room_page(self, timeout: float = 15.0) -> np.ndarray:
        state, image = self.wait_for(("room_search",), timeout=timeout)
        if state is None:
            raise RuntimeError("未识别协力房间选择页")
        return image
    def select_normal_room(self) -> None:
        started = time.monotonic()
        image = self.ensure_room_page()
        target = str(self.settings["room_tier"])
        if target not in ROOM_TIER_INDEX:
            raise ValueError(f"不支持的协力房间档位：{target}")
        actual = classify_room_tier(image)
        print(
            "CooperativeLive select_room reached_selection "
            f"target={target} actual={actual or 'unknown'} "
            f"elapsed={time.monotonic() - started:.2f}s",
            flush=True,
        )

        # Never reset the carousel to Free before selecting another room.
        # Free and Legend are the two endpoints, so swipe straight toward that
        # endpoint.  If the game snaps only one card per gesture, repeat in the
        # same direction and re-read the centre card; never traverse the wrong
        # way first.  Middle tiers use the current classified index directly.
        swipes = 0
        for _ in range(4):
            if actual == target:
                break
            if target == "free":
                start, end, duration = (250, 360), (1050, 360), 500
            elif target == "legend":
                start, end, duration = (1050, 360), (250, 360), 500
            elif actual in ROOM_TIER_INDEX:
                moving_right = (
                    ROOM_TIER_INDEX[target] > ROOM_TIER_INDEX[actual]
                )
                start, end, duration = (
                    ((820, 360), (455, 360), 280)
                    if moving_right
                    else ((455, 360), (820, 360), 280)
                )
            else:
                # Unknown centre card: move toward the nearest known endpoint
                # once, then let the next classified frame choose direction.
                if ROOM_TIER_INDEX[target] <= 1:
                    start, end, duration = (250, 360), (1050, 360), 500
                else:
                    start, end, duration = (1050, 360), (250, 360), 500
            _maa_swipe(self.context, start, end, duration)
            swipes += 1
            time.sleep(0.45)
            image = self.capture()
            actual = classify_room_tier(image)

        if actual != target:
            raise RuntimeError(
                f"协力房间档位复核失败：期望 {target}，识别为 {actual or 'unknown'}"
            )
        if target == "legend":
            self.close_sss_guide()
        print(
            "CooperativeLive select_room ready_to_click "
            f"target={target} swipes={swipes} "
            f"elapsed={time.monotonic() - started:.2f}s",
            flush=True,
        )
        self.click(ROOM_CONFIRM_POINT)
        failure_reason = "点击所选协力房间后仍停留在房间选择页，未开始匹配"
        self.verify_room_entry(failure_reason, confirm_point=ROOM_CONFIRM_POINT)
        print(
            "CooperativeLive select_room room_entry_confirmed "
            f"elapsed={time.monotonic() - started:.2f}s",
            flush=True,
        )
