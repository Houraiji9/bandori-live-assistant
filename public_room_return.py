"""Bridge the pinned MaaBanGDream public result loop to CN screenshots/device.

coop-achievement-overview-title.png is the original MaaBanGDream
resource/image/medley_achievement_reward_overview.png, commit
36e02bdf44f854430110a0ad0d646507c21ca32a.
Required Notice: Copyright (c) 2026 coatcn1 and MaaBanGDream contributors.
License: https://polyformproject.org/licenses/noncommercial/1.0.0
The other achievement anchors are generic controls cropped from the local
20261115-0111 uncompressed captured frames; no song or item identity is used.
"""
import json
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image

from convoy_return import ConvoyReturn
from settlement_popups import public_settlement_popup_scan as settlement_popup_scan
from vendor.maabangdream.result_navigation import handle_story_page


RESULT_PAGES = {'group': '团体成绩', 'personal': '个人成绩', 'experience': '经验结算',
                'reward': '演出报酬', 'event': '活动结算'}


class PublicRoomReturn(ConvoyReturn):
    def finish_run(self, *, timeout=60.0):
        from original_settlement import bundled_runtime, continue_settlement
        runtime = bundled_runtime()
        if runtime:
            page, _ = continue_settlement(self, runtime, 'public', finishing=True, timeout=timeout)
            self.runner.log('已确认公开协力结算退出 · ' + page)
            return
        self._navigate_results(True, timeout)

    def return_to_room_selection(self):
        from original_settlement import bundled_runtime, continue_settlement
        runtime = bundled_runtime()
        if runtime:
            page, image = continue_settlement(self, runtime, 'public')
            if page == 'vote':
                return image
            if page == 'room_search':
                return None
            return self.navigate_to_cooperative_room_selection(page)
        return self._navigate_results(False, 60.)

    def original_screen(self, image, pixels, finishing):
        from settlement_popups import (
            has_modal_candidate,
            network_retry_popup_scan,
            settlement_popup_scan as known_popup,
            public_settlement_popup_scan as generic_popup,
        )
        self._last_safe_next_point = None
        self._last_result_reward_skip = False

        # 1. Fast OpenCV checks FIRST (0ms RapidOCR on normal mid/late-event pages!).
        popup = known_popup(pixels)
        if popup and popup[1] is not None:
            return 'extra:' + popup[0], popup[1]
        # Story skip controls (including 「确定跳过这个故事吗？」 with [取消][跳过])
        # MUST precede generic OCR deny checks so 「取消」 never blocks story skipping.
        for name in self.story_nodes:
            box = self.story_box(pixels, name)
            if box:
                return 'extra:' + name, (box.x + box.w // 2, box.y + box.h // 2)
        for name, node in self.reward_nodes.items():
            if name not in ('LV_RewardModal', 'LV_RankReward') and self.find(pixels, name, node['roi'], node['threshold']):
                return 'extra:等级提升', tuple(node['point'])

        # 2. Check centered white modal candidate (~0.3ms, 0 OCR) before trusting
        #    lit footers or destination so an unoccluded-footer modal or unreadable
        #    white modal can never bypass OCR safety checks or exit prematurely.
        modal_candidate = has_modal_candidate(pixels)
        result = self.results.group_result(pixels)
        extra_rank_page = False
        if not modal_candidate:
            if result and result['kind'] == 'event':
                confirm_pt = self.original_point(result['hit']) if result.get('hit') else None
                if confirm_pt and self.original_button_lit(pixels, confirm_pt):
                    if finishing:
                        return 'choice:退出', confirm_pt
                    again_hit = self._again_control(image)
                    if again_hit:
                        return 'choice:再次演出', self.original_point(again_hit)
                    return 'wait:confirm_only', None
            elif result:
                hit = result.get('hit')
                point = self.original_point(hit) if hit else None
                if point and self.original_button_lit(pixels, point):
                    return 'next:' + result['kind'], point

            # Event-agnostic CN coop result footer fallback: new event types
            # (e.g. Live Goals / Band Story / Mission) have different left-side
            # point rows than Challenge Live, yet still show MULTI SCORE RANK
            # plus the exact same lit 结算确定 / 再次演出 or 下一步 footer.
            # Note: original_button_lit is verified on the white 结算确定 pill
            # (pink 再次演出 fails HSV V>215 even when lit, and both dim together).
            if self.results._has_rank_text(pixels) or self.results._match(pixels, 'event-rank'):
                # Only treat as an active un-dimmed result page when the top
                # rank header itself is bright (not a 55% dimmed modal backdrop).
                extra_rank_page = bool(
                    self.results._match(pixels, 'event-rank')
                    or (self.results.rank_lettering is not None
                        and float(pixels[
                            self.results.rank_lettering[1][1]:self.results.rank_lettering[1][3],
                            self.results.rank_lettering[1][0]:self.results.rank_lettering[1][2]
                        ].max()) >= 210.0)
                )
                confirm_hit = self._confirm_control(image)
                confirm_pt = self.original_point(confirm_hit) if confirm_hit else None
                if confirm_pt and self.original_button_lit(pixels, confirm_pt):
                    if finishing:
                        return 'choice:退出', confirm_pt
                    again_hit = self._again_control(image)
                    if again_hit:
                        return 'choice:再次演出', self.original_point(again_hit)
                    # Hold non-permissive wait state so native worker cannot tap
                    # 结算确定 (Exit) during continuation if 再次演出 was missed.
                    return 'wait:confirm_only', None
                next_hit = self.results._match(pixels, 'next')
                next_pt = self.original_point(next_hit) if next_hit else None
                if next_pt and self.original_button_lit(pixels, next_pt):
                    return 'next:coop_extra', next_pt

            if result is None:
                destination = self.destination(image, pixels, ('room_search', 'live_entry'))
                if destination:
                    return destination, None

        # 3. Only run RapidOCR generic modal scan when a centered white modal
        #    candidate (or unlit known title) is present.
        vision = getattr(self.runner, 'vision', None)
        ocr_reader = vision if type(vision).__name__ == 'Vision' else None
        if modal_candidate or popup is not None:
            retry_popup = network_retry_popup_scan(pixels, ocr=ocr_reader)
            if retry_popup is not None:
                return 'extra:' + retry_popup[0], retry_popup[1]
            safe_popup = generic_popup(pixels, ocr=ocr_reader, block_denied=False)
            if safe_popup and safe_popup[1] is not None:
                return 'extra:' + safe_popup[0], safe_popup[1]
        if self.visible(pixels, 'repeat_room_title'):
            return self.original_room_choice(pixels, stay=False)
        if modal_candidate or popup is not None:
            blocked_popup = generic_popup(pixels, ocr=ocr_reader, block_denied=True)
            if blocked_popup:
                return 'extra:' + blocked_popup[0], blocked_popup[1]
            # An unreadable centered white modal must NEVER be treated as a clean
            # destination or permissive result frame; veto native worker taps too.
            return 'extra:安全拦截弹窗', None
        if result or extra_rank_page:
            res_kind = result.get('kind') if isinstance(result, dict) else None
            if res_kind in ('group', 'group_animation', 'reward', 'personal', 'experience'):
                self._last_result_reward_skip = True
                if res_kind in ('group', 'group_animation', 'reward') or (
                        res_kind == 'personal' and not self._personal_unverified(self.runner)):
                    hit = result.get('hit')
                    pt = self.original_point(hit) if (hit and hit[0] == '下一步') else None
                    self._last_safe_next_point = pt or (1072, 650)
            return 'result', None
        return 'run', None

    def _navigate_results(self, finishing, timeout):
        self._finishing = finishing
        started = time.monotonic()
        deadline = started + timeout
        hard_deadline = started + 3 * timeout
        self._last_stage = None
        self._pending_control = None
        self._footer_wait = None
        self._popup_label = None
        self._destination_frame = None
        previous = None
        observed_stage = None
        names = ("room_search", "live_entry")
        try:
            while (now := time.monotonic()) < deadline:
                page = self.advance_post_score_once(names, inspect_timeout=.2)
                if page == 'vote' and not finishing:
                    return self._destination_frame
                if page in ("home", "live_entry", "room_search"):
                    if not finishing:
                        if page != "room_search":
                            return self.navigate_to_cooperative_room_selection(page)
                        return
                    if page == previous:
                        self.runner.log("已确认公开协力结算退出 · " + page)
                        return
                    previous = page
                else:
                    previous = None
                if self._last_stage != observed_stage:
                    observed_stage = self._last_stage
                    deadline = min(hard_deadline, now + timeout)
                self.runner.wait(.12)
        finally:
            self._finishing = False
        msg = "公开协力次数已完成，但未确认结算退出" if finishing else "公开协力结算后未确认再次进入选房页"
        raise RuntimeError(msg + "；最后画面：" + (self._last_stage or "未识别"))

    def __init__(self, runner, results):
        super().__init__(runner, results)
        self._footer_wait = None
        self._popup_label = None
        self.settings = {"entry_method": "normal"}
        vendor = Path(__file__).parent / "vendor"
        self.extra = {}
        directory = vendor / "maabang"
        self.reward_nodes = json.loads((directory / "online_results.json").read_text("utf8"))
        for name, node in self.reward_nodes.items():
            self.load_image(name, directory / node["image"])
        for name in ("home_marker", "home_live"):
            self.load_image(name, vendor / "maabangdream" / "images" / (name + ".png"))
        # Clean interiors of the 乐队 and 故事 home bottom-bar buttons without
        # the exposed scene background gap or the transient NEW badge.
        marker = self.extra["home_marker"]
        self.extra["home_band"] = marker[8:74, 14:114].copy()
        self.extra["home_story"] = marker[18:74, 162:245].copy()
        self.story_nodes = json.loads((vendor / 'maabangdream/story_nodes.json').read_text('utf8'))
        for name, node in self.story_nodes.items():
            self.load_image(name, vendor / 'maabangdream/images' / node['template'])

    def story_box(self, pixels, name):
        if pixels.shape[:2] != (720, 1280):
            return None
        node = self.story_nodes[name]
        point = self.find(pixels, name, node['roi'], node['threshold'])
        if point is None:
            return None
        h, w = self.extra[name].shape[:2]
        return SimpleNamespace(x=point[0] - w // 2, y=point[1] - h // 2, w=w, h=h)

    def advance_story(self, pixels):
        selected = {}

        def recognise(image, name):
            box = self.story_box(image, name)
            if box is not None:
                selected['node'] = name
            return box

        def click(point):
            _, fresh = self.capture()
            box = self.story_box(fresh, selected['node'])
            if box is not None and settlement_popup_scan(fresh) is None:
                self.post_click(box.x + box.w // 2, box.y + box.h // 2).wait()

        return handle_story_page(pixels, recognise=recognise, click=click,
                                 stopping=self.runner.stop.is_set)

    def achievement_dialog(self, pixels):
        popup = settlement_popup_scan(pixels)
        if popup and popup[1] and popup[0].startswith('达成报酬'):
            kind = 'achievement-overview' if '一览' in popup[0] else 'achievement-item'
            return kind, popup[1]
        return None

    def can_resume_reward(self, pixels):
        popup = settlement_popup_scan(pixels)
        if not popup:
            return False
        title = popup[0]
        if title.startswith('达成报酬'):
            return True
        # Outside a known live, a generic reward could belong to the home page.
        return title.startswith(('获得报酬', '角色评级报酬', '通用结算确认', '通用结算关闭')) and self.results._has_rank_text(pixels)

    def _handle_popup(self, popup):
        label, point = popup
        self._last_stage = label
        self._footer_wait = self._pending_control = None
        if label != self._popup_label:
            detail = '结算弹窗 · ' + label + ('，等待按钮亮起' if point is None else '')
            self.runner.log(detail)
            self.runner.room_status('reading', detail, getattr(self, '_result_sid', None))
            self._popup_label = label
        if point is not None:
            _, fresh = self.capture()
            if settlement_popup_scan(fresh) == popup:
                self.post_click(*point).wait()
        self.runner.wait(.16)

    def load_image(self, key, path):
        with Image.open(path) as image:
            self.extra[key] = np.asarray(image.convert("RGB")).copy()

    def find(self, pixels, key, roi, threshold):
        x, y, width, height = roi
        template = self.extra[key]
        crop = pixels[y:y + height, x:x + width]
        h, w = template.shape[:2]
        if crop.shape[0] < h or crop.shape[1] < w:
            return None
        _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED))
        if score >= threshold:
            return (x + dx + w // 2, y + dy + h // 2)
        return None

    def destination(self, image, pixels, names):
        # Original settlement also accepts the random-selection/voting page.
        # Use the existing paired voting controls and overlay rejection rather
        # than guessing a random-selection coordinate or accepting one label.
        if (not getattr(self, '_finishing', False)
                and 'room_search' in names
                and self.runner.vision.coop_fast_page(image) == 'vote'):
            self._pending_control = None
            self._destination_frame = image
            return 'vote'
        if "room_search" in names:
            from public_room_entry import recognize_public_room
            if recognize_public_room(self.runner.vision, image):
                self._pending_control = None
                return "room_search"
        if "live_entry" in names:
            if self.visible(pixels, "live_entry") or self.runner.vision.button(image, ["协力演出"], ocr=False):
                self._pending_control = None
                return "live_entry"
            if self.find(pixels, "home_live", (915, 495, 365, 225), .88):
                if self.find(pixels, "home_marker", (0, 0, 1280, 720), .82):
                    self._pending_control = None
                    return "home"
                band = self.find(pixels, "home_band", (0, 560, 1100, 160), .90)
                story = self.find(pixels, "home_story", (0, 560, 1100, 160), .90)
                if band and story and 80 <= story[0] - band[0] <= 240 and abs(story[1] - band[1]) <= 20:
                    self._pending_control = None
                    return "home"
        return None

    def _wait_for_footer(self, kind, expected):
        page = RESULT_PAGES[kind]
        now = time.monotonic()
        if self._footer_wait is None or self._footer_wait[:2] != (kind, expected):
            self._footer_wait = (kind, expected, now)
            detail = f'{page} · 等待「{expected}」按钮亮起'
            self.runner.log('公开协力结算 · ' + detail)
            self.runner.room_status('reading', detail, getattr(self, '_result_sid', None))
        # The outer navigation loop owns the no-progress and total deadlines.
        # A disabled footer during result animation is not an independent
        # twelve-second failure and never authorizes the adjacent Confirm.
        self.runner.wait(.16)

    def _again_control(self, image):
        """Recognize replay inside its result footer on every observation."""
        hit = self.runner.vision.button(image, ['再次演出'], ocr=False)
        left, top = self.runner.vision._to_screen(.50, .83)
        right, bottom = self.runner.vision._to_screen(.74, .96)
        return hit if hit and left < hit[1] < right and top < hit[2] < bottom else None

    def _confirm_control(self, image):
        """Recognize bottom-right 结算确定 inside its result footer (strictly right of Replay ROI)."""
        hit = self.runner.vision.button(image, ['结算确定'], ocr=False)
        left, top = self.runner.vision._to_screen(.74, .83)
        right, bottom = self.runner.vision._to_screen(.96, .96)
        return hit if hit and left < hit[1] < right and top < hit[2] < bottom else None

    def advance_post_score_once(self, names, *, inspect_timeout):
        # Rank and reward prompts come from MaaBanG's settle_online nodes.
        # Recheck the same modal after foreground verification before input.
        image, pixels = self.capture()
        popup = settlement_popup_scan(pixels)
        if popup:
            self._handle_popup(popup)
            return None
        from settlement_popups import has_modal_candidate, network_retry_popup_scan
        if has_modal_candidate(pixels):
            vision = getattr(self.runner, 'vision', None)
            ocr_reader = vision if type(vision).__name__ == 'Vision' else None
            retry_popup = network_retry_popup_scan(pixels, ocr=ocr_reader)
            if retry_popup is not None:
                label, point = retry_popup
                self._last_stage = label
                if point is not None:
                    _, fresh = self.capture()
                    fresh_retry = network_retry_popup_scan(fresh, ocr=ocr_reader)
                    if fresh_retry is not None and fresh_retry[1] is not None:
                        self.post_click(*fresh_retry[1]).wait()
                        self.runner.log('结算连接失败弹窗 · 点击重试')
                self.runner.wait(.45)
                return None
        self._popup_label = None
        dest = self.destination(image, pixels, names)
        if dest:
            self._footer_wait = None
            return dest
        if self.advance_story(pixels):
            self._last_stage = '结算剧情'
            return None
        for name, node in self.reward_nodes.items():
            # RewardModal and RankReward move with the contents of the panel.
            # Their bundled title templates are used by settlement_popup_scan.
            if name in ('LV_RewardModal', 'LV_RankReward'):
                continue
            if self.find(pixels, name, node["roi"], node["threshold"]):
                image, fresh = self.capture()
                if settlement_popup_scan(fresh) is None and self.find(fresh, name, node["roi"], node["threshold"]):
                    self._last_stage = '等级提升'
                    self.post_click(*node["point"]).wait()
                return None
        if self.visible(pixels, "repeat_room_title"):
            _, fresh = self.capture()
            page = self.results.group_result(fresh)
            if (settlement_popup_scan(fresh) is None and page and page["kind"] == "convoy_repeat"
                    and self.visible(fresh, "repeat_room_title")):
                no = self.results._match(fresh, "repeat-no")
                if no:
                    self.runner.wait()
                    self.runner.device.tap(no[1], no[2], hold_seconds=.045)
                    self.runner.log("公开协力 · 退出原房，重新匹配")
                    self.runner.wait(.45)
            return None
        page = self.results.group_result(pixels)
        if page is None and (self.results._has_rank_text(pixels) or self.results._match(pixels, 'event-rank')):
            confirm_hit = self._confirm_control(image)
            confirm_pt = self.original_point(confirm_hit) if confirm_hit else None
            if confirm_pt and self.original_button_lit(pixels, confirm_pt):
                page = {'kind': 'event', 'hit': ('确定', confirm_hit[1], confirm_hit[2], confirm_hit[3])}
            else:
                next_hit = self.results._match(pixels, 'next')
                next_pt = self.original_point(next_hit) if next_hit else None
                if next_pt and self.original_button_lit(pixels, next_pt):
                    page = {'kind': 'reward', 'hit': ('下一步', next_hit[1], next_hit[2], next_hit[3])}
        if page and page['kind'] in RESULT_PAGES:
            self._last_stage = RESULT_PAGES[page['kind']]
            finishing = getattr(self, '_finishing', False)
            again = self._again_control(image) if not finishing else None
            hit = again or page.get('hit')
            if not hit or (not finishing and hit[0] == '确定'):
                expected = ('确定' if finishing else '再次演出') if page['kind'] == 'event' else '下一步'
                self._wait_for_footer(page['kind'], expected)
                return None
            self._footer_wait = None
            control = (page['kind'], hit[0])
            if (getattr(self, '_pending_control', None) == control
                    and time.perf_counter() - self._submitted_at < 1.2):
                return None
            fresh_image, fresh = self.capture()
            if settlement_popup_scan(fresh) is not None:
                return None
            fresh_page = self.results.group_result(fresh)
            if fresh_page is None and (self.results._has_rank_text(fresh) or self.results._match(fresh, 'event-rank')):
                f_confirm = self._confirm_control(fresh_image)
                f_confirm_pt = self.original_point(f_confirm) if f_confirm else None
                if f_confirm_pt and self.original_button_lit(fresh, f_confirm_pt):
                    fresh_page = {'kind': 'event', 'hit': ('确定', f_confirm[1], f_confirm[2], f_confirm[3])}
                else:
                    f_next = self.results._match(fresh, 'next')
                    f_next_pt = self.original_point(f_next) if f_next else None
                    if f_next_pt and self.original_button_lit(fresh, f_next_pt):
                        fresh_page = {'kind': 'reward', 'hit': ('下一步', f_next[1], f_next[2], f_next[3])}
            if not fresh_page or fresh_page['kind'] != page['kind']:
                return None
            fresh_hit = (self._again_control(fresh_image)
                         if again else fresh_page.get('hit'))
            origin = self.runner.vision._to_screen(0, 0)
            tolerance = self.runner.vision._to_screen(10/1280, 8/720)
            if (not fresh_hit or fresh_hit[0] != hit[0]
                    or abs(fresh_hit[1]-hit[1]) > abs(tolerance[0]-origin[0])
                    or abs(fresh_hit[2]-hit[2]) > abs(tolerance[1]-origin[1])):
                return None
            self.runner.wait()
            # E158 proves the original sends ten blind Next clicks. Keep one
            # verified input here: the next page may reuse this same location.
            self.runner.device.tap(fresh_hit[1], fresh_hit[2], hold_seconds=.045)
            self._pending_control = control
            self._submitted_at = time.perf_counter()
            self.runner.log('公开协力结算 · ' + hit[0])
            self.runner.room_status('reading', '正在退出公开协力' if finishing else
                                    ('已选择再次演出，等待重新匹配' if again else '正在推进协力结算'),
                                    getattr(self, '_result_sid', None))
            self.runner.wait(.2)
            return None
        # During a transition the next frame may already expose the final
        # pair of buttons. Reclassify it through this same public flow.
        self.runner.wait(.2)
        return None

    def navigate_to_cooperative_room_selection(self, origin):
        if origin == 'home':
            raise RuntimeError('协力续演意外返回主页，未自动重新进入；请核对结算再次演出按钮')
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            image, pixels = self.capture()
            popup = settlement_popup_scan(pixels)
            if popup:
                self._handle_popup(popup)
                continue
            dest = self.destination(image, pixels, ("room_search", "live_entry"))
            if dest in ("room_search", "vote"):
                return self._destination_frame if dest == 'vote' else None
            if dest == "home":
                raise RuntimeError('协力续演意外返回主页，未自动重新进入；请核对结算再次演出按钮')
            if dest == "live_entry":
                # Read today's target once more following the foreground check.
                image, pixels = self.capture()
                popup = settlement_popup_scan(pixels)
                if popup:
                    self._handle_popup(popup)
                    continue
                if self.destination(image, pixels, ("room_search", "live_entry")) != dest:
                    continue
                box = self.template_box(pixels, "live_entry")
                hit = self.runner.vision.button(image, ["协力演出"], ocr=False) if not box else None
                if hit:
                    self.runner.wait()
                    self.runner.device.tap(hit[1], hit[2], hold_seconds=.045)
                elif box:
                    self.post_click(box[0] + box[2] // 2, box[1] + box[3] // 2)
            self.runner.wait(.45)
        raise RuntimeError("公开协力结算后未能确认返回选房页")
