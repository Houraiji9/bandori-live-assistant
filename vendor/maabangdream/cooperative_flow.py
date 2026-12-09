"""Unmodified methods extracted from coatcn1/MaaBanGDream at 36e02bdf44f854430110a0ad0d646507c21ca32a.
Required Notice: Copyright (c) 2026 coatcn1 and MaaBanGDream contributors. See LICENSE.
Source: agent/realtime/cooperative_action.py, CooperativeLiveFlow.
"""
from __future__ import annotations
import time
import cv2
import numpy as np

POST_SCORE_NAVIGATION_TIMEOUT_SECONDS = 60.0
TEMPLATE_POSITIONS = {'repeat_room_title': (393, 225), 'room_wait': (110, 58), 'song_unspecified': (690, 612), 'ready_button': (1010, 575), 'room_search': (565, 620), 'live_entry': (975, 448), 'connect_failed_body': (580, 345), 'member_exit_title': (399, 158)}
TEMPLATE_POSITIONS['sss_guide_close'] = (856, 610)

class CooperativeLiveFlow:
    def template_box(
        self,
        image: np.ndarray,
        name: str,
        threshold: float = 0.90,
    ) -> tuple[int, int, int, int] | None:
        template = self.templates[name]
        x, y = TEMPLATE_POSITIONS[name]
        padding = 8
        left = max(0, x - padding)
        top = max(0, y - padding)
        right = min(image.shape[1], x + template.shape[1] + padding)
        bottom = min(image.shape[0], y + template.shape[0] + padding)
        search = image[top:bottom, left:right]
        if search.shape[0] < template.shape[0] or search.shape[1] < template.shape[1]:
            return None
        _, score, _, location = cv2.minMaxLoc(
            cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
        )
        if float(score) < threshold:
            return None
        return (
            left + int(location[0]),
            top + int(location[1]),
            int(template.shape[1]),
            int(template.shape[0]),
        )

    def visible(self, image: np.ndarray, name: str, threshold: float = 0.90) -> bool:
        return self.template_box(image, name, threshold) is not None

    def stay_in_room(self) -> None:
        method = str(self.settings.get("entry_method", "normal"))
        if method not in {"friend", "private", "host_invite_all"}:
            raise ValueError("留在房间仅适用于创建并邀请好友、好友邀请或房间号入房")
        deadline = time.monotonic() + POST_SCORE_NAVIGATION_TIMEOUT_SECONDS
        result_back_attempts = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(
                    "协力结算推进60秒后仍未出现是否留在同一房间的提示"
                )
            state = self.wait_for_post_score_destination(
                ("repeat_room_title", "room_search", "live_entry"),
                timeout=min(2.0, remaining),
            )
            if state == "story":
                continue
            if state == "repeat_room_title":
                break
            if state in {"home", "room_search", "live_entry"}:
                raise RuntimeError(
                    "未出现是否留在同一房间的提示，当前房间已经结束"
                )
            # 结算页数量不固定。每次先完整执行三步节拍，再检查最终房间弹窗；
            # 未到终点时继续下一轮，不识别任何中间结算页面。
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(
                    "协力结算推进60秒后仍未出现是否留在同一房间的提示"
                )
            state = self.advance_post_score_once(
                ("repeat_room_title", "room_search", "live_entry"),
                inspect_timeout=min(2.0, remaining),
            )
            result_back_attempts += 1
            print(
                "CooperativeLive state=post-score "
                "action=corner-back-corner-recognise"
                f" attempt={result_back_attempts}",
                flush=True,
            )
            if state == "repeat_room_title":
                break
            if state in {"home", "room_search", "live_entry"}:
                raise RuntimeError(
                    "未出现是否留在同一房间的提示，当前房间已经结束"
                )
        # The exact repeat-room popup is visually identified above.  Its pink
        # “是” button is centred at (768, 447) on the canonical 1280x720 UI.
        self.click((768, 447))
        time.sleep(0.8)
        state, _ = self.wait_for(
            ("room_wait", "song_unspecified", "ready_button"),
            timeout=15.0,
        )
        if state is None:
            raise RuntimeError("已选择留在房间，但未返回协力房间等候界面")
        print("CooperativeLive repeat_room=stay confirmed=true", flush=True)

    def return_to_room_selection(self) -> None:
        deadline = time.monotonic() + POST_SCORE_NAVIGATION_TIMEOUT_SECONDS
        attempts = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("协力结算推进60秒后仍未返回房间选择页面")
            state = self.wait_for_post_score_destination(
                ("room_search", "live_entry"),
                timeout=min(2.0, remaining),
            )
            if state == "story":
                continue
            if state == "room_search":
                print(
                    "CooperativeLive state=room-selection "
                    "result_navigation=complete",
                    flush=True,
                )
                return
            if state in {"home", "live_entry"}:
                self.navigate_to_cooperative_room_selection(state)
                return

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("协力结算推进60秒后仍未返回房间选择页面")
            state = self.advance_post_score_once(
                ("room_search", "live_entry"),
                inspect_timeout=min(2.0, remaining),
            )
            attempts += 1
            print(
                "CooperativeLive state=post-score "
                "action=corner-back-corner-recognise"
                f" attempt={attempts}",
                flush=True,
            )
            if state == "room_search":
                print(
                    "CooperativeLive state=room-selection "
                    "result_navigation=complete",
                    flush=True,
                )
                return
            if state in {"home", "live_entry"}:
                self.navigate_to_cooperative_room_selection(state)
                return
