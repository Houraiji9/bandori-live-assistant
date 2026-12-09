"""Connect MaaBanGDream's private-room continuation to the existing screen and touch interfaces."""
import time
from pathlib import Path

import numpy as np
from PIL import Image

from vendor.maabangdream.cooperative_flow import CooperativeLiveFlow, TEMPLATE_POSITIONS
from vendor.maabangdream.result_navigation import accelerated_back


class ConvoyReturn(CooperativeLiveFlow):
    def stay_in_room(self):
        from original_settlement import bundled_runtime, continue_settlement
        runtime = bundled_runtime()
        if runtime:
            continue_settlement(self, runtime, 'team')
            return
        super().stay_in_room()

    @staticmethod
    def original_button_lit(pixels, point):
        if not point:
            return False
        import cv2
        x, y = int(point[0]), int(point[1])
        patch = pixels[max(0, y - 15):min(720, y + 15), max(0, x - 60):min(1280, x + 60)]
        if patch.size == 0:
            return False
        hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
        return float((hsv[:, :, 2] > 215).mean()) > .60

    def original_point(self, hit):
        if not hit:
            return None
        left, top, right, bottom = self.runner.vision.content_box
        return (round((hit[1] - left) * 1280 / (right - left)),
                round((hit[2] - top) * 720 / (bottom - top)))

    def original_room_choice(self, pixels, *, stay):
        hit = self.results._match(pixels, 'repeat-yes' if stay else 'repeat-no')
        return 'choice:' + ('同房续演' if stay else '离开原房'), self.original_point(hit)

    @staticmethod
    def _personal_unverified(runner):
        recorder = getattr(runner, 'result_recorder', None)
        current_rec = getattr(recorder, 'current', None) if recorder is not None else None
        return isinstance(current_rec, dict) and not current_rec.get('result_verified')

    def original_screen(self, image, pixels, finishing):
        from settlement_popups import (
            has_modal_candidate,
            network_retry_popup_scan,
            settlement_popup_scan,
            public_settlement_popup_scan,
        )
        self._last_safe_next_point = None
        self._last_result_reward_skip = False
        vision = getattr(self.runner, 'vision', None)
        ocr_reader = vision if type(vision).__name__ == 'Vision' else None
        popup = settlement_popup_scan(pixels)
        if popup and popup[1] is not None:
            return 'extra:' + popup[0], popup[1]
        for name in getattr(self, 'story_nodes', ()):
            box = self.story_box(pixels, name)
            if box:
                return 'extra:' + name, (box.x + box.w // 2, box.y + box.h // 2)
        modal_candidate = has_modal_candidate(pixels)
        conn_failed_visible = self.visible(pixels, 'connect_failed_body')
        if modal_candidate or conn_failed_visible:
            retry_popup = network_retry_popup_scan(pixels, ocr=ocr_reader)
            if retry_popup is not None:
                return 'extra:' + retry_popup[0], retry_popup[1]
        if conn_failed_visible or self.visible(pixels, 'member_exit_title'):
            raise RuntimeError('车队房间连接中断或成员退出')
        result = self.results.group_result(pixels) if callable(getattr(self.results, 'group_result', None)) else None
        extra_rank_page = False
        if not modal_candidate:
            if isinstance(result, dict) and result.get('kind') != 'convoy_repeat':
                hit = result.get('hit')
                point = self.original_point(hit) if hit else None
                if point and hit[0] in ('下一步', '确定') and self.original_button_lit(pixels, point):
                    if hit[0] == '确定' and not finishing and vision and callable(getattr(vision, 'button', None)) and vision.button(image, ['再次演出'], ocr=False):
                        return 'wait:confirm_only', None
                    return 'next:' + result['kind'], point
            # Event-agnostic extra Next/Confirm footer for new event types in Convoy.
            # Private convoy rooms have no 再次演出 button and advance to repeat_room_title
            # via event-confirm; if a shared UI shows 再次演出 during continuation, hold wait.
            if (callable(getattr(self.results, '_has_rank_text', None))
                    and (self.results._has_rank_text(pixels) or self.results._match(pixels, 'event-rank'))):
                extra_rank_page = bool(
                    self.results._match(pixels, 'event-rank')
                    or (getattr(self.results, 'rank_lettering', None) is not None
                        and float(pixels[
                            self.results.rank_lettering[1][1]:self.results.rank_lettering[1][3],
                            self.results.rank_lettering[1][0]:self.results.rank_lettering[1][2]
                        ].max()) >= 210.0)
                )
                next_hit = self.results._match(pixels, 'next')
                next_pt = self.original_point(next_hit) if next_hit else None
                if next_pt and self.original_button_lit(pixels, next_pt):
                    return 'next:coop_extra', next_pt
                confirm_hit = self.results._match(pixels, 'event-confirm')
                confirm_pt = self.original_point(confirm_hit) if confirm_hit else None
                if confirm_pt and self.original_button_lit(pixels, confirm_pt):
                    has_again = bool(vision and callable(getattr(vision, 'button', None))
                                     and vision.button(image, ['再次演出'], ocr=False))
                    if has_again and not finishing:
                        return 'wait:confirm_only', None
                    if finishing or not has_again:
                        return 'next:event_extra', confirm_pt
        if modal_candidate or popup is not None:
            safe_popup = public_settlement_popup_scan(pixels, ocr=ocr_reader, block_denied=False)
            if safe_popup and safe_popup[1] is not None:
                return 'extra:' + safe_popup[0], safe_popup[1]
        if self.visible(pixels, 'repeat_room_title') or (isinstance(result, dict) and result.get('kind') == 'convoy_repeat'):
            return self.original_room_choice(pixels, stay=not finishing)
        if modal_candidate or popup is not None:
            blocked_popup = public_settlement_popup_scan(pixels, ocr=ocr_reader, block_denied=True)
            if blocked_popup:
                return 'extra:' + blocked_popup[0], blocked_popup[1]
            # Unreadable centered white modal must still block destination / worker taps.
            return 'extra:安全拦截弹窗', None
        for name in ('room_search', 'live_entry'):
            if self.visible(pixels, name):
                if finishing:
                    return name, None
                raise RuntimeError('车队续房意外返回公开入口')
        if any(self.visible(pixels, name) for name in ('room_wait', 'song_unspecified', 'ready_button')):
            return 'team_room', None
        if isinstance(result, dict) or extra_rank_page:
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

    def leave_room(self, *, timeout=60.0):
        """Finish settlement, decline the private-room repeat, observe exit."""
        from original_settlement import bundled_runtime, continue_settlement
        runtime = bundled_runtime()
        if runtime:
            continue_settlement(self, runtime, 'team', finishing=True, timeout=timeout)
            self.runner.log('已确认退出车队，自动次数已完成')
            return
        deadline = time.monotonic() + timeout
        names = ("repeat_room_title", "room_search", "live_entry")
        declined = False
        while time.monotonic() < deadline:
            image, pixels = self.capture()
            page = self.destination(image, pixels, names)
            if page in ("room_search", "live_entry"):
                self.runner.log("已确认退出车队，自动次数已完成")
                return
            if page == "repeat_room_title":
                if not declined:
                    # Require the full captured dialog and its actual No control,
                    # then re-read after foreground verification before touching.
                    image, pixels = self.capture()
                    if self.settlement_popup(image, pixels):
                        continue
                    result = self.results.group_result(pixels)
                    hit = self.results._match(pixels, "repeat-no")
                    if (not self.visible(pixels, "repeat_room_title") or not result
                            or result["kind"] != "convoy_repeat" or not hit):
                        raise RuntimeError("车队退队确认框已变化，未发送否")
                    self.runner.device.tap(hit[1], hit[2], hold_seconds=.045)
                    self.runner.log("已发送车队收尾确认 · 否")
                    declined = True
                self.runner.wait(.16)
                continue
            if declined:
                # Loading/unknown screens cannot prove departure or allow input.
                self.runner.wait(.16)
                continue
            self.advance_post_score_once(names, inspect_timeout=min(2., max(0., deadline-time.monotonic())))
        raise RuntimeError("车队次数已完成，但未确认退出车队")

    def __init__(self, runner, results):
        import json
        from types import SimpleNamespace
        self.runner = runner
        self.results = results
        self._last_fg_at = 0.0
        self.settings = {"entry_method": "private"}
        vendor = Path(__file__).parent / "vendor" / "maabangdream"
        folder = vendor / "images"
        self.templates = {}
        for name in TEMPLATE_POSITIONS:
            with Image.open(folder / (name + ".png")) as im:
                self.templates[name] = np.asarray(im.convert("RGB")).copy()
        self.extra = {}
        self.story_nodes = json.loads((vendor / 'story_nodes.json').read_text('utf8'))
        for name, node in self.story_nodes.items():
            with Image.open(folder / node['template']) as im:
                self.extra[name] = np.asarray(im.convert('RGB')).copy()
        self._story_box_ns = SimpleNamespace

    def story_box(self, pixels, name):
        import cv2
        if pixels.shape[:2] != (720, 1280) or name not in self.story_nodes:
            return None
        node = self.story_nodes[name]
        x, y, width, height = node['roi']
        template = self.extra[name]
        crop = pixels[y:y + height, x:x + width]
        h, w = template.shape[:2]
        if crop.shape[0] < h or crop.shape[1] < w:
            return None
        _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED))
        if score < node['threshold']:
            return None
        return self._story_box_ns(x=x + dx, y=y + dy, w=w, h=h)

    def capture(self):
        self.runner.wait()
        self.runner.foreground()
        image = self.runner.frame(fast=True)
        pixels = self.runner.vision._prepare(image)
        if pixels.shape[:2] != (720, 1280):
            raise RuntimeError("车队续房需要已校准的 16:9 游戏画面")
        return image, pixels

    def capture_settlement(self, *, last_sent_perf=0.0, fg_interval=0.8, poll_timeout=0.06):
        """Low-latency settlement capture: avoids 2s static stalls and 25ms ADB dumpsys spam."""
        if ('capture' in self.__dict__
                or type(self).capture is not ConvoyReturn.capture
                or not callable(getattr(type(self.runner), 'frame_latest', None))):
            image, pixels = self.capture()
            return image, pixels, time.perf_counter(), True
        self.runner.wait()
        now = time.monotonic()
        if now - getattr(self, '_last_fg_at', 0.0) >= fg_interval:
            self.runner.foreground()
            self._last_fg_at = now
        image, frame_perf, is_new = self.runner.frame_latest(
            timeout=poll_timeout,
            allow_cached_after=last_sent_perf or None,
        )
        if not is_new:
            # Give the stream a short opportunity to change before asking for a live PNG.
            now = time.perf_counter()
            since = getattr(self, '_settlement_cached_since', None)
            if since is None:
                self._settlement_cached_since = now
            elif now - since >= .35:
                self.runner.foreground()
                image = self.runner.frame(fast=False)
                frame_perf, is_new = time.perf_counter(), True
        if is_new:
            self._settlement_cached_since = None
        pixels = self.runner.vision._prepare(image)
        if pixels.shape[:2] != (720, 1280):
            raise RuntimeError("车队续房需要已校准的 16:9 游戏画面")
        return image, pixels, frame_perf, is_new

    def destination(self, image, pixels, names):
        # An overlaid reward must win over a room marker behind it.
        if self.settlement_popup(image, pixels):
            return "story"
        for name in ("connect_failed_body", "member_exit_title"):
            if self.visible(pixels, name):
                raise RuntimeError("车队房间连接中断或成员退出")
        for name in names:
            if self.visible(pixels, name):
                return name
        if "room_wait" in names and self.runner.vision.button(image, ["协力私人招募"], ocr=False):
            return "room_wait"
        return None

    def settlement_popup(self, image, pixels):
        from settlement_popups import has_modal_candidate, network_retry_popup_scan, settlement_popup_scan
        popup = settlement_popup_scan(pixels)
        if popup is not None:
            label, point = popup
            if point is None:
                self.runner.log("车队结算弹窗等待按钮亮起 · " + label)
                self.runner.wait(.16)
                return True
            # Foreground and screenshot are checked again immediately before input.
            _, fresh = self.capture()
            if settlement_popup_scan(fresh) == popup:
                x, y = self.runner.vision._to_screen(point[0] / 1280, point[1] / 720)
                self.runner.device.tap(x, y, hold_seconds=.045)
                self.runner.log("车队结算弹窗 · " + label)
            self.runner.wait(.16)
            return True
        if has_modal_candidate(pixels) or self.visible(pixels, 'connect_failed_body'):
            vision = getattr(self.runner, 'vision', None)
            ocr_reader = vision if type(vision).__name__ == 'Vision' else None
            retry_popup = network_retry_popup_scan(pixels, ocr=ocr_reader)
            if retry_popup is not None:
                label, point = retry_popup
                if point is None:
                    self.runner.wait(.16)
                    return True
                _, fresh = self.capture()
                fresh_retry = network_retry_popup_scan(fresh, ocr=ocr_reader)
                if fresh_retry is not None and fresh_retry[1] is not None:
                    x, y = self.runner.vision._to_screen(fresh_retry[1][0] / 1280, fresh_retry[1][1] / 720)
                    self.runner.device.tap(x, y, hold_seconds=.045)
                    self.runner.log("车队结算连接失败 · 点击重试")
                self.runner.wait(.45)
                return True
        return False

    def wait_for_post_score_destination(self, names, *, timeout):
        image, pixels = self.capture()
        return self.destination(image, pixels, names)

    def wait_for(self, names, *, timeout):
        deadline = time.monotonic() + timeout
        while True:
            image, pixels = self.capture()
            page = self.destination(image, pixels, names)
            if page != 'story' and (page or time.monotonic() >= deadline):
                return page, image
            if time.monotonic() >= deadline:
                return None, image
            self.runner.wait(.12)

    def click(self, point):
        # This is the affirmative action of the upstream stay_in_room method.
        deadline = time.monotonic() + 12
        while True:
            image, pixels = self.capture()
            if not self.settlement_popup(image, pixels):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("车队同房确认前结算弹窗未消失，未发送续演确认")
        if not self.visible(pixels, "repeat_room_title"):
            raise RuntimeError("车队同房确认框已消失")
        x, y = self.runner.vision._to_screen(point[0] / 1280, point[1] / 720)
        self.runner.device.tap(x, y, hold_seconds=.045)
        self.runner.log("已发送车队同房续演确认 · 是")

    def post_click(self, x, y):
        self.runner.wait()
        x, y = self.runner.vision._to_screen(x / 1280, y / 720)
        self.runner.device.tap(x, y, hold_seconds=.045)
        return self

    def post_click_key(self, key):
        self.runner.wait()
        self.runner.device._adb("shell", "input", "keyevent", str(key))
        return self

    def wait(self):
        self.runner.wait(.16)

    def advance_post_score_once(self, names, *, inspect_timeout):
        # The upstream corner/BACK sequence must end as soon as a destination
        # appears. A fresh frame also prevents input on unrelated dialogs.
        class PageChanged(Exception):
            pass

        def before_input():
            image, pixels = self.capture()
            if self.destination(image, pixels, names):
                raise PageChanged
            page = self.results.group_result(pixels)
            if not page or page["kind"] not in ("group", "personal", "experience", "reward", "event"):
                raise PageChanged

        try:
            accelerated_back(self, before_input=before_input, phase="convoy")
        except PageChanged:
            pass
        self.runner.wait(.2)
        return self.wait_for_post_score_destination(names, timeout=inspect_timeout)
