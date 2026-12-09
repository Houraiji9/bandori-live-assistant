"""Pinned upstream startup detection for the noncommercial personal helper.

Required Notice: Copyright (c) 2026 coatcn1 and MaaBanGDream contributors.
License: PolyForm Noncommercial License 1.0.0
https://polyformproject.org/licenses/noncommercial/1.0.0
Source: https://github.com/coatcn1/MaaBanGDream/tree/36e02bdf44f854430110a0ad0d646507c21ca32a

The selected source definitions below are copied verbatim. Integration additions
are imports, Python 3.9 dataclass(slots) compatibility, provenance and factory.
Optional configure_early_start() retains its original lazy imports and is not
called by cooperative_start_gate(); its trial-only dependencies are not bundled.
No device, native engine, MaaFramework or tmp imports occur on the default path.
"""
from __future__ import annotations
from typing import Any, Callable
from collections import deque
import sys
from dataclasses import dataclass as _dataclass
import cv2
import numpy as np

def dataclass(*args, **kwargs):
    # slots has no effect on gate policy values; unavailable on Python 3.9.
    if sys.version_info < (3, 10):
        kwargs.pop("slots", None)
    return _dataclass(*args, **kwargs)

UPSTREAM_COMMIT = "36e02bdf44f854430110a0ad0d646507c21ca32a"

# Verbatim definitions from agent/realtime/life_monitor.py
class LifePresenceDetector:
    """只确认生命条控件存在，不读取或估算具体生命值。"""

    ROI = (965, 24, 1190, 82)

    def detect(self, image: np.ndarray) -> bool:
        x1, y1, x2, y2 = self.ROI
        if (
            not isinstance(image, np.ndarray)
            or image.ndim != 3
            or image.shape[0] < y2
            or image.shape[1] < x2
            or image.shape[2] < 3
        ):
            return False
        roi = image[y1:y2, x1:x2]
        icon = image[29:58, 936:970]
        icon_hsv = cv2.cvtColor(icon, cv2.COLOR_BGR2HSV)
        icon_pixels = np.count_nonzero(
            cv2.inRange(icon_hsv, (35, 70, 55), (95, 255, 255))
        )
        if icon_pixels < 30:
            return False
        return bool(
            np.count_nonzero(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) > 160)
            >= 100
        )



# Verbatim definitions from agent/realtime/playfield_monitor.py
LANE_CENTERS = (190, 340, 490, 640, 790, 940, 1090)


class PlayfieldDetector:
    """同时确认生命条控件与至少六轨白色判定标记。"""

    _REFERENCE_WIDTH = 1280
    _REFERENCE_HEIGHT = 720
    _LINE_TOP = 570
    _LINE_BOTTOM = 611
    _LANE_HALF_WIDTH = 40
    _MIN_WHITE_PIXELS = 200

    def __init__(self) -> None:
        self._life_presence = LifePresenceDetector()

    def __call__(self, image: Any) -> bool:
        if (
            not isinstance(image, np.ndarray)
            or image.ndim != 3
            or image.shape[2] < 3
            or not self._life_presence.detect(image)
        ):
            return False
        height, width = image.shape[:2]
        x_scale = width / self._REFERENCE_WIDTH
        y_scale = height / self._REFERENCE_HEIGHT
        top = max(0, min(height - 1, round(self._LINE_TOP * y_scale)))
        bottom = max(top + 1, min(height, round(self._LINE_BOTTOM * y_scale)))
        minimum = max(
            50,
            round(self._MIN_WHITE_PIXELS * x_scale * y_scale),
        )
        visible_lanes = 0
        for center in LANE_CENTERS:
            lane_x = round(center * x_scale)
            half_width = max(1, round(self._LANE_HALF_WIDTH * x_scale))
            left = max(0, lane_x - half_width)
            right = min(width, lane_x + half_width + 1)
            hsv = cv2.cvtColor(
                image[top:bottom, left:right, :3],
                cv2.COLOR_BGR2HSV,
            )
            white_pixels = int(
                ((hsv[:, :, 1] < 70) & (hsv[:, :, 2] > 170)).sum()
            )
            if white_pixels >= minimum:
                visible_lanes += 1
        return visible_lanes >= 6



# Verbatim definitions from agent/realtime/prepare_popup.py
class CooperativePreparePopupDetector:
    """识别协力准备弹窗；返回 ``True`` 表示当前帧存在弹窗。"""

    _REFERENCE_WIDTH = 1280
    _REFERENCE_HEIGHT = 720

    # 弹窗位于演奏场中下部、判定线之上。ROI 保留余量以容纳分辨率与皮肤
    # 差异，但不能覆盖顶部计分板或底部判定线。
    _ROI_LEFT = 0.12
    _ROI_RIGHT = 0.88
    _ROI_TOP = 0.50
    _ROI_BOTTOM = 0.84

    # 快速路径：整块 ROI 的白色占比过低时直接返回 False，普通演奏场
    # 不必逐帧执行连通域分析。
    _FAST_LEFT = 0.25
    _FAST_RIGHT = 0.75
    _FAST_TOP = 0.52
    _FAST_BOTTOM = 0.82
    _MIN_WHITE_FRACTION = 0.02

    # 弹窗主体是横向白色圆角矩形；出现/消失时有缩放动画，可能只在
    # 几帧内达到全尺寸，因此宽度下限要比完整弹窗更宽松。粉色图标与
    # 居中位置继续提供特异性，避免把舞台角色当成弹窗。
    _MIN_BOX_WIDTH = 0.08
    _MAX_BOX_WIDTH = 0.62
    _MIN_BOX_HEIGHT = 0.025
    _MAX_BOX_HEIGHT = 0.24
    _MIN_BOX_ASPECT = 2.0
    _MAX_BOX_ASPECT = 9.0
    _MIN_BOX_CENTER_X = 0.32
    _MAX_BOX_CENTER_X = 0.68
    # 弹窗缩放动画始终以自身中心为锚点，因此尺寸会变化，但主体中心仍在
    # 画面高度约 66% 的位置。判定线附近的白底粉色双 FLICK 位于更下方；
    # 收紧中心范围可在单帧内区分两者，不依赖弹窗是否完整放大。
    _MIN_BOX_CENTER_Y = 0.60
    _MAX_BOX_CENTER_Y = 0.70

    # 弹窗左侧八分音符图标的粉红渐变是强特征。只在白色主体内部左三分之
    # 一统计粉色，避免把舞台角色身上的粉色当成弹窗图标。
    _MIN_PINK_PIXELS = 10
    _PINK_HUE_MIN = 148
    _PINK_HUE_MAX = 178
    _PINK_SAT_MIN = 50
    _PINK_VAL_MIN = 70

    _WHITE_SAT_MAX = 70
    _WHITE_VAL_MIN = 190
    MIN_PANEL_FILL = 0.75

    def __init__(self, *, require_solid_panel: bool = False) -> None:
        self._require_solid_panel = bool(require_solid_panel)

    def __call__(self, image: Any) -> bool:
        if (
            not isinstance(image, np.ndarray)
            or image.ndim != 3
            or image.shape[2] < 3
            or image.shape[0] < 1
            or image.shape[1] < 1
        ):
            return False
        height, width = image.shape[:2]
        left = max(0, round(self._ROI_LEFT * width))
        right = min(width, round(self._ROI_RIGHT * width))
        top = max(0, round(self._ROI_TOP * height))
        bottom = min(height, round(self._ROI_BOTTOM * height))
        if right <= left or bottom <= top:
            return False
        roi = image[top:bottom, left:right, :3]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        # 快速路径只看弹窗最可能出现的中心区域，兼顾缩放动画中的小尺寸
        # 弹窗；普通等待场该区域几乎没有白色。
        fast_left = max(0, round(self._FAST_LEFT * width) - left)
        fast_right = min(
            roi.shape[1],
            round(self._FAST_RIGHT * width) - left,
        )
        fast_top = max(0, round(self._FAST_TOP * height) - top)
        fast_bottom = min(
            roi.shape[0],
            round(self._FAST_BOTTOM * height) - top,
        )
        if fast_right <= fast_left or fast_bottom <= fast_top:
            return False
        white = (
            (hsv[:, :, 1] <= self._WHITE_SAT_MAX)
            & (hsv[:, :, 2] >= self._WHITE_VAL_MIN)
        )
        if (
            float(
                white[fast_top:fast_bottom, fast_left:fast_right].mean()
            )
            < self._MIN_WHITE_FRACTION
        ):
            return False

        count, labels, stats, _centroids = (
            cv2.connectedComponentsWithStats(
                white.astype(np.uint8),
                connectivity=8,
            )
        )
        if count <= 1:
            return False
        # 弹窗是 ROI 内最大的白色连通块；小面积噪点不参与比较。
        largest = int(np.argmax(stats[1:, cv2.CC_STAT_AREA])) + 1
        box_x, box_y, box_w, box_h = (
            int(stats[largest, cv2.CC_STAT_LEFT]),
            int(stats[largest, cv2.CC_STAT_TOP]),
            int(stats[largest, cv2.CC_STAT_WIDTH]),
            int(stats[largest, cv2.CC_STAT_HEIGHT]),
        )
        box_area = box_w * box_h
        if (
            box_w < self._MIN_BOX_WIDTH * width
            or box_w > self._MAX_BOX_WIDTH * width
            or box_h < self._MIN_BOX_HEIGHT * height
            or box_h > self._MAX_BOX_HEIGHT * height
            or box_area <= 0
            or not (
                self._MIN_BOX_ASPECT
                <= box_w / box_h
                <= self._MAX_BOX_ASPECT
            )
        ):
            return False
        # 连通域坐标相对 ROI 左上角，比较前还原为全图坐标。
        center_x = left + box_x + box_w / 2
        center_y = top + box_y + box_h / 2
        if not (
            self._MIN_BOX_CENTER_X * width
            <= center_x
            <= self._MAX_BOX_CENTER_X * width
        ):
            return False
        if not (
            self._MIN_BOX_CENTER_Y * height
            <= center_y
            <= self._MAX_BOX_CENTER_Y * height
        ):
            return False

        # 只统计白色主体左三分之一内的粉色像素，保证“白底 + 粉图标”
        # 同时成立才视为弹窗。
        icon_left = max(0, box_x)
        icon_right = max(
            icon_left + 1,
            min(box_x + box_w, round(box_x + box_w / 3)),
        )
        icon_top = max(0, box_y)
        icon_bottom = min(roi.shape[0], box_y + box_h)
        if icon_right <= icon_left or icon_bottom <= icon_top:
            return False
        icon = hsv[
            icon_top:icon_bottom,
            icon_left:icon_right,
        ]
        pink = (
            (icon[:, :, 0] >= self._PINK_HUE_MIN)
            & (icon[:, :, 0] <= self._PINK_HUE_MAX)
            & (icon[:, :, 1] >= self._PINK_SAT_MIN)
            & (icon[:, :, 2] >= self._PINK_VAL_MIN)
        )
        minimum = max(
            1,
            round(
                self._MIN_PINK_PIXELS
                * (width / self._REFERENCE_WIDTH)
                * (height / self._REFERENCE_HEIGHT)
            ),
        )
        if int(pink.sum()) < minimum:
            return False
        # 轮廓音符和连接线也能围出宽白框；候选要求连通白色主体确实填满面板。
        if self._require_solid_panel:
            area = int(stats[largest, cv2.CC_STAT_AREA])
            if area / box_area < self.MIN_PANEL_FILL:
                return False
        return True



# Verbatim definitions from agent/realtime/native_play.py
PHOTOGATE_LATENCY_MS = 190.0


@dataclass(frozen=True, slots=True)
class NativeStartGatePolicy:
    """首音门控只区分进入阶段，不引入按模式变化的歌曲偏移。"""

    mode: str
    stable_duration_ms: float
    grace_ms: float


def resolve_native_start_gate_policy(run_mode: str | None) -> NativeStartGatePolicy:
    """协力/竞演已确认生命条出现，因此只需要更短的基线稳定窗口。"""
    normalized = str(run_mode or "realtime").strip().lower()
    if normalized in ("cooperative", "versus"):
        return NativeStartGatePolicy(
            mode="cooperative-playfield-confirmed",
            stable_duration_ms=120.0,
            grace_ms=500.0,
        )
    return NativeStartGatePolicy(
        mode="single-playfield-first-note",
        stable_duration_ms=250.0,
        grace_ms=500.0,
    )


class NativeStartPhotogate:
    """用判定线附近的整行颜色变化定位第一颗音符。"""

    # 弹窗转场可改变整个判定带；同步双键的连接线也可能跨越多数列，
    # 因此协力/竞演须再核每列全部行，不能只凭横向宽度清除首音基线。
    _BROAD_COLUMN_MIN = 45.0
    _BROAD_COLUMN_FRACTION = 0.35

    def __init__(
        self,
        *,
        from_row: int = 510,
        to_row: int = 535,
        reference_height: int = 720,
        stable_duration_ms: float = 250.0,
        grace_ms: float = 500.0,
        change_threshold: float = 3.0,
        latency_ms: float = PHOTOGATE_LATENCY_MS,
        mode: str = "single-playfield-first-note",
        playfield_detector: Callable[[Any], bool] | None = None,
        popup_detector: Callable[[Any], bool] | None = None,
        suppress_prepare_popup: bool | None = None,
        spatial_transition_guard: bool = False,
        broad_shape_guard: bool | None = None,
    ) -> None:
        if not 0 <= from_row <= to_row < reference_height:
            raise ValueError("photogate 行范围无效")
        if stable_duration_ms < 0:
            raise ValueError("stable_duration_ms 不能为负数")
        if grace_ms < 0:
            raise ValueError("grace_ms 不能为负数")
        if change_threshold <= 0:
            raise ValueError("change_threshold 必须大于 0")
        if latency_ms < 0:
            raise ValueError("latency_ms 不能为负数")
        self._from_row = int(from_row)
        self._to_row = int(to_row)
        self._reference_height = int(reference_height)
        self._stable_duration_s = float(stable_duration_ms) / 1000.0
        self._grace_s = float(grace_ms) / 1000.0
        self._change_threshold = float(change_threshold)
        self._latency_s = float(latency_ms) / 1000.0
        if playfield_detector is None:
            self._playfield_detector = PlayfieldDetector()
        else:
            self._playfield_detector = playfield_detector
        self.mode = str(mode)
        self._spatial_transition_guard = bool(spatial_transition_guard)
        # 广域形状保护独立于旧试验的弹窗实心要求；只修默认协力连线误拦，
        # 不改变既有弹窗检测、单人策略或显式旧试验的组合行为。
        self._broad_shape_guard = (
            self._spatial_transition_guard
            or self.mode.startswith(("cooperative", "versus"))
            if broad_shape_guard is None
            else bool(broad_shape_guard)
        )
        # 协力/竞演进入演奏场后可能出现“其他成员正在准备中”弹窗；其出现/消失
        # 会让整行颜色发生大变化，被首拍门控误判成第一颗音符。默认仅对
        # 协力/竞演策略启用弹窗门控，单人/校准/挑战保持原有行为。
        if suppress_prepare_popup is None:
            suppress_prepare_popup = str(mode).startswith(("cooperative", "versus"))
        self._popup_gate_enabled = bool(suppress_prepare_popup)
        self._popup_detector = (
            popup_detector
            if popup_detector is not None
            else (
                CooperativePreparePopupDetector(require_solid_panel=self._spatial_transition_guard)
                if self._popup_gate_enabled
                else None
            )
        )
        self._last_color: Any | None = None
        # 冻结时保存判定带逐列基线，用于区分“整行变暗/弹窗”与“窄列音符”。
        self._frozen_columns: np.ndarray | None = None
        self._frozen_band: np.ndarray | None = None
        self._frozen_frame_shape: tuple[int, int] | None = None
        self._previous_change: float | None = None
        self._previous_frame_s: float | None = None
        self._observed_since_s: float | None = None
        self.stable_since_s: float | None = None
        self.frozen_at_s: float | None = None
        self.waited_frames = 0
        self.frozen = False
        self.triggered = False
        self.last_change_score: float | None = None
        self.trigger_score: float | None = None
        self.trigger_source: str | None = None
        self.ignored_prelude_events = 0
        self.triggered_at_s: float | None = None
        self.playfield_seen_at_s: float | None = None
        self.playfield_waited_frames = 0
        self.playfield_loss_events = 0
        self._playfield_active = False
        self._prepare_popup_active = False
        self.prepare_popup_frames = 0
        self.prepare_popup_blocked_events = 0
        self._significant_events: deque[dict[str, object]] = deque(maxlen=32)
        self._diagnostic_metadata = None
        self._diagnostic_pair = deque(maxlen=2)
        self._diagnostic_warnings = deque(maxlen=2)
        self._trigger_evidence = None
        self._early_gate = None
        self._early_rois = None
        self._life_fallback_enabled = False
        self._life_detector = None
        self._life_peak = None
        self._grace_life_min = None
        self._grace_stream_since_s = None
        self._grace_settle_until_s = None
        self._life_trigger = None
        self._low_confidence_trigger = None

    def configure_early_start(self, environment, actions, *, geometry_supported=True):
        from .early_start_gate import EarlyStartGate
        from .life_monitor import LifeDetector

        self._early_gate = EarlyStartGate(
            environment, actions, geometry_supported=geometry_supported
        )
        if not self._early_gate.eligible:
            return
        self._early_original_guard = self._spatial_transition_guard
        self._early_original_broad_guard = self._broad_shape_guard
        self._early_original_popup_detector = self._popup_detector
        self._life_fallback_enabled = True
        self._life_detector = LifeDetector()
        # 独立新候选复用形状保护，不改变旧环境开关的含义。
        self._spatial_transition_guard = True
        self._broad_shape_guard = True
        if isinstance(self._popup_detector, CooperativePreparePopupDetector):
            self._popup_detector = CooperativePreparePopupDetector(
                require_solid_panel=True
            )

    def _read_start_life(self, image):
        if not self._life_fallback_enabled or self._life_detector is None:
            return None
        try:
            reading = self._life_detector.detect(image)
            value = int(reading.value)
            return value if reading.visible and 0 <= value <= 1000 else None
        except Exception:
            return None

    def _observe_life_peak(self, value):
        if value is not None:
            self._life_peak = (
                value if self._life_peak is None else max(self._life_peak, value)
            )

    def _trigger_start_life(self, frame_s, reference_s, source, value, score):
        self.triggered = True
        self.triggered_at_s = frame_s
        self.trigger_source = source
        self.trigger_score = score
        self._life_trigger = dict(
            source=source,
            confidence="low; observed life drop, not reconstructed first-note time; phase unknown",
            observed_s=frame_s,
            reference_s=reference_s,
            life=value,
            life_peak=self._life_peak,
        )
        self._record_event("trigger", frame_s, score)
        return reference_s + self._latency_s

    def set_frame_metadata(self, metadata):
        self._diagnostic_metadata = dict(metadata)

    def _diagnostic_observation(self, image, now):
        height = image.shape[0]
        start = max(0, min(height - 1, round(self._from_row * height / self._reference_height)))
        end = max(start, min(height - 1, round(self._to_row * height / self._reference_height)))
        roi = image[start:end + 1, :, :3].copy()
        roi.flags.writeable = False
        return roi, {**self._diagnostic_metadata, "observed_s": float(now),
            "roi": [0, start, image.shape[1], end - start + 1],
            "mean_bgr": roi.astype("float64").mean(axis=(0, 1)).tolist(),
            "reference_mean_bgr": self._last_color.tolist() if self._last_color is not None else None,
            "reference_observed_s": self._previous_frame_s,
            "previous_change": self._previous_change,
            "stable_since_s": self.stable_since_s, "frozen_at_s": self.frozen_at_s,
            "frozen": self.frozen, "grace_s": self._grace_s}

    def observe(self, image: Any, now: float) -> float | None:
        observation = None
        if self._diagnostic_metadata is not None and not self.triggered:
            try:
                observation = self._diagnostic_observation(image, now)
            except Exception as exc:
                self._diagnostic_warnings.append(type(exc).__name__)
                self._diagnostic_pair.clear()
        # 诊断异常不能改写或掩盖原门控返回值，Legacy 未开启元数据时不复制图像。
        anchor = self._observe_control(image, now)
        if (
            observation is not None
            and self.trigger_source != "upper-first-pair-crossing"
            and self._life_trigger is None
            and self._low_confidence_trigger is None
        ):
            try:
                roi, data = observation
                data["current_change"] = (sum(abs(a - b) for a, b in zip(data["mean_bgr"],
                    data["reference_mean_bgr"])) if data["reference_mean_bgr"] is not None else None)
                self._diagnostic_pair.append((roi, data))
                pair_matches = (len(self._diagnostic_pair) == 2
                    and self._diagnostic_pair[0][1]["observed_s"] == data["reference_observed_s"]
                    and self._diagnostic_pair[0][1]["mean_bgr"] == data["reference_mean_bgr"])
                if anchor is not None and not pair_matches:
                    self._diagnostic_warnings.append("missing-previous-roi")
                if anchor is not None and pair_matches:
                    prior_s = data["reference_observed_s"]
                    crossing_s = anchor - self._latency_s
                    self._trigger_evidence = {"observations": [item[1] for item in self._diagnostic_pair],
                        "previous_change": data["previous_change"], "current_change": data["current_change"],
                        "threshold": self._change_threshold, "crossing_s": crossing_s,
                        "crossing_fraction": ((crossing_s - prior_s) / (float(now) - prior_s)
                            if prior_s is not None and float(now) > prior_s else None),
                        "latency_ms": self._latency_s * 1000, "stable_duration_s": self._stable_duration_s,
                        "grace_s": self._grace_s, "trigger_source": self.trigger_source,
                        "warnings": list(self._diagnostic_warnings)}
            except Exception as exc:
                self._diagnostic_warnings.append(type(exc).__name__)
        return anchor

    def _reset_band_state(self) -> None:
        """演奏场尚未成立或短暂消失时，丢弃此前加载页颜色基线。"""
        self._last_color = None
        self._frozen_columns = None
        self._frozen_band = None
        self._frozen_frame_shape = None
        self._previous_change = None
        self._previous_frame_s = None
        self.stable_since_s = None
        self.frozen_at_s = None
        self.waited_frames = 0
        self.frozen = False
        self._grace_life_min = None
        self._grace_stream_since_s = None

    def _record_event(
        self,
        event: str,
        frame_s: float,
        change_score: float,
    ) -> None:
        """只保留有界关键事件，避免逐帧日志反过来干扰实时路径。"""
        elapsed_ms = (
            (frame_s - self._observed_since_s) * 1000.0
            if self._observed_since_s is not None
            else 0.0
        )
        self._significant_events.append({
            "event": event,
            "elapsed_ms": elapsed_ms,
            "change_score": change_score,
        })

    def report(self) -> dict[str, object]:
        """输出足够复盘首音误触发或漏触发的状态。"""
        wait_ms = (
            (self.triggered_at_s - self._observed_since_s) * 1000.0
            if self.triggered_at_s is not None
            and self._observed_since_s is not None
            else None
        )
        stable_ms = (
            (self.frozen_at_s - self.stable_since_s) * 1000.0
            if self.frozen_at_s is not None and self.stable_since_s is not None
            else None
        )
        playfield_wait_ms = (
            (self.playfield_seen_at_s - self._observed_since_s) * 1000.0
            if self.playfield_seen_at_s is not None
            and self._observed_since_s is not None
            else None
        )
        return {
            "photogate_mode": self.mode,
            "photogate_playfield_evidence": "life-and-judgement-line",
            "photogate_latency_ms": self._latency_s * 1000.0,
            "photogate_wait_ms": wait_ms,
            "photogate_playfield_wait_ms": playfield_wait_ms,
            "photogate_playfield_waited_frames": self.playfield_waited_frames,
            "photogate_playfield_loss_events": self.playfield_loss_events,
            "photogate_stable_ms": stable_ms,
            "photogate_grace_ms": self._grace_s * 1000.0,
            "photogate_waited_frames": self.waited_frames,
            "photogate_ignored_prelude_events": self.ignored_prelude_events,
            "photogate_trigger_score": self.trigger_score,
            "photogate_trigger_source": self.trigger_source,
            "photogate_last_change_score": self.last_change_score,
            "photogate_prepare_popup_enabled": self._popup_gate_enabled,
            "photogate_spatial_transition_guard": self._spatial_transition_guard,
            "photogate_broad_shape_guard": self._broad_shape_guard,
            "photogate_broad_change_policy": (
                "column-mean-then-all-band-rows" if self._broad_shape_guard else "column-mean"
            ),
            "photogate_broad_pixel_change_min": self._BROAD_COLUMN_MIN,
            "photogate_broad_column_fraction": self._BROAD_COLUMN_FRACTION,
            "photogate_popup_min_panel_fill": (
                CooperativePreparePopupDetector.MIN_PANEL_FILL
                if isinstance(self._popup_detector, CooperativePreparePopupDetector)
                and self._popup_detector._require_solid_panel else None
            ),
            "photogate_early_start": self._early_gate.report() if self._early_gate is not None else None,
            "photogate_life_fallback_enabled": self._life_fallback_enabled,
            "photogate_life_peak": self._life_peak,
            "photogate_life_trigger": self._life_trigger,
            "photogate_low_confidence_trigger": self._low_confidence_trigger,
            "photogate_prepare_popup_frames": self.prepare_popup_frames,
            "photogate_prepare_popup_blocked_events": (
                self.prepare_popup_blocked_events
            ),
            "photogate_events": list(self._significant_events),
        }

    def _observe_control(self, image: Any, now: float) -> float | None:
        """返回第一颗音符的绝对执行时刻；未触发时返回 ``None``。"""
        if self.triggered:
            return None
        if getattr(image, "ndim", 0) != 3 or image.shape[2] < 3:
            raise ValueError("photogate 需要 HxWx3 图像")
        height = int(image.shape[0])
        if height < 1:
            raise ValueError("photogate 图像高度无效")
        scale = height / self._reference_height
        from_row = max(0, min(height - 1, round(self._from_row * scale)))
        to_row = max(
            from_row,
            min(height - 1, round(self._to_row * scale)),
        )
        # 先转浮点，避免 uint8 相减在颜色下降时发生无符号回绕。
        current = image[from_row : to_row + 1, :, :3].astype("float64").mean(
            axis=(0, 1)
        )
        frame_s = float(now)
        if self._observed_since_s is None:
            self._observed_since_s = frame_s
        if not bool(self._playfield_detector(image)):
            self.playfield_waited_frames += 1
            if self._playfield_active:
                self.playfield_loss_events += 1
                self._record_event("playfield-lost", frame_s, 0.0)
            self._playfield_active = False
            self._prepare_popup_active = False
            if self._early_gate is not None:
                self._early_gate.invalidate("playfield-lost")
            self._reset_band_state()
            return None
        if not self._playfield_active:
            self._playfield_active = True
            self.playfield_seen_at_s = frame_s
            self._life_peak = None
            self._reset_band_state()
            self._record_event("playfield-visible", frame_s, 0.0)
        if self._popup_gate_enabled:
            # 弹窗存在时不允许建立颜色基线，也不允许首拍触发；弹窗消失
            # 的那一帧同样只重置基线，避免把弹窗淡出当成第一颗音符。
            if self._popup_detector is None:
                raise RuntimeError("协力弹窗门控缺少检测器")
            popup_visible = bool(self._popup_detector(image))
            if popup_visible:
                # 弹窗遮挡后的生命读数不能与遮挡前峰值直接比较；消失后重新取基线。
                self._life_peak = None
                if self._early_gate is not None:
                    self._early_gate.invalidate("prepare-popup-visible")
                self.prepare_popup_frames += 1
                if not self._prepare_popup_active:
                    self._prepare_popup_active = True
                    self.prepare_popup_blocked_events += 1
                    self._record_event(
                        "prepare-popup-visible",
                        frame_s,
                        0.0,
                    )
                self._reset_band_state()
                return None
            if self._prepare_popup_active:
                self._prepare_popup_active = False
                self.prepare_popup_blocked_events += 1
                self._record_event("prepare-popup-gone", frame_s, 0.0)
                self._reset_band_state()
                self._life_peak = None
                self._grace_settle_until_s = frame_s + 0.120
                return None
        if self._life_fallback_enabled and image.shape[:2] != (720, 1280):
            # Profile 是声明环境；真实帧尺寸变化后撤销本候选，不能继续按未校准几何读生命。
            self._early_gate.disabled = True
            self._early_gate.rejected_reason = "frame-resolution-mismatch"
            self._life_fallback_enabled = False
            self._life_detector = None
            self._life_peak = None
            self._spatial_transition_guard = self._early_original_guard
            self._broad_shape_guard = self._early_original_broad_guard
            self._popup_detector = self._early_original_popup_detector
            self._reset_band_state()
            return None
        start_life = self._read_start_life(image)
        self._observe_life_peak(start_life)
        if (
            self._early_gate is not None
            and self._early_gate.eligible
            and start_life is not None
            and self._life_peak - start_life >= 12
        ):
            self._early_gate.disabled = True
            self._early_gate.rejected_reason = "life-drop-before-trusted-upper-crossing"
        if self._early_gate is not None:
            anchor = self._early_gate.observe(
                image, frame_s, self._diagnostic_metadata or {}
            )
            if anchor is not None:
                self.triggered = True
                self.triggered_at_s = frame_s
                self.trigger_source = "upper-first-pair-crossing"
                self._trigger_evidence = dict(self._early_gate.evidence)
                self._early_rois = self._early_gate.rois
                self._record_event("trigger", frame_s, 0.0)
                return anchor
        if self._last_color is None:
            self._last_color = current
            self._previous_frame_s = frame_s
            return None
        if self._broad_shape_guard and self.frozen:
            band = image[from_row : to_row + 1, :, :3]
            if (
                self._frozen_frame_shape != image.shape[:2]
                or self._frozen_band is None
                or band.shape != self._frozen_band.shape
            ):
                # 不把另一尺寸的帧与旧冻结带插值，也不允许广播运算伪造转场证据。
                self._record_event("broad-shape-mismatch", frame_s, 0.0)
                self._reset_band_state()
                return None
        lower_gap = (
            self._life_fallback_enabled
            and self._previous_frame_s is not None
            and frame_s - self._previous_frame_s > 0.6
        )
        if lower_gap:
            # 候选不跨长时间缺帧插值首拍；仍可明确采用当前帧的低置信接管。
            self._previous_change = None
        change_score = float(abs(current - self._last_color).sum())
        self.last_change_score = change_score

        if not self.frozen:
            life = start_life
            if life is not None and self._life_peak - life >= 12:
                return self._trigger_start_life(
                    frame_s, frame_s, "life-drop-current-frame", life, change_score
                )
            if change_score <= self._change_threshold:
                if self.stable_since_s is None:
                    self.stable_since_s = (
                        self._previous_frame_s
                        if self._previous_frame_s is not None
                        else frame_s
                    )
                    self.waited_frames = 1
                else:
                    self.waited_frames += 1
                if frame_s - self.stable_since_s >= self._stable_duration_s:
                    self.frozen = True
                    self.frozen_at_s = frame_s
                    self._frozen_columns = image[
                        from_row : to_row + 1, :, :3
                    ].astype("float64").mean(axis=0)
                    if self._broad_shape_guard:
                        self._frozen_band = image[from_row : to_row + 1, :, :3].astype("uint8", copy=True)
                        self._frozen_frame_shape = image.shape[:2]
                    self._record_event("stable", frame_s, change_score)
            else:
                # 必须连续稳定；开场动画的任一显著变化都会重新计时。
                self._record_event("stability-reset", frame_s, change_score)
                self.stable_since_s = None
                self.waited_frames = 0
            self._previous_change = change_score
            self._previous_frame_s = frame_s
            self._last_color = current
            return None

        assert self.frozen_at_s is not None
        if frame_s - self.frozen_at_s < self._grace_s:
            if change_score >= self._change_threshold:
                if self._life_fallback_enabled:
                    life = start_life
                    if life is not None:
                        self._grace_life_min = (
                            life
                            if self._grace_life_min is None
                            else min(self._grace_life_min, life)
                        )
                    columns = (
                        image[from_row : to_row + 1, :, :3]
                        .astype("float64")
                        .mean(axis=0)
                    )
                    broad = (
                        self._frozen_columns is not None
                        and columns.shape == self._frozen_columns.shape
                        and int(
                            (
                                np.abs(columns - self._frozen_columns).sum(axis=1)
                                >= self._BROAD_COLUMN_MIN
                            ).sum()
                        )
                        >= self._BROAD_COLUMN_FRACTION * image.shape[1]
                    )
                    settled = (
                        self._grace_settle_until_s is None
                        or frame_s >= self._grace_settle_until_s
                    )
                    if broad or not settled:
                        self._grace_stream_since_s = None
                    if not broad and settled and self._grace_stream_since_s is None:
                        self._grace_stream_since_s = frame_s
                    if (life is not None and self._life_peak is not None and self._grace_life_min is not None
                            and self._life_peak-self._grace_life_min>=30):
                        reference = self._grace_stream_since_s
                        return self._trigger_start_life(frame_s,frame_s if reference is None else reference,
                            "grace-life-drop-current-frame" if reference is None else "grace-life-drop-observed-candidate",life,change_score)
                self.ignored_prelude_events += 1
                self._record_event("ignored-prelude", frame_s, change_score)
            self._previous_change = change_score
            self._previous_frame_s = frame_s
            self._last_color = current
            return None

        if (self._life_fallback_enabled and start_life is not None
                and self._life_peak - start_life >= 12):
            return self._trigger_start_life(
                frame_s, frame_s, "after-grace-life-drop-current-frame", start_life, change_score
            )

        if (
            change_score >= self._change_threshold
            and self._popup_gate_enabled
            and self._frozen_columns is not None
        ):
            # 先按原列均值筛出广域变化，再区分全高度转场和局部高度连接线。
            # 弹窗本身仍由前面的原检测器处理，不与广域形状策略耦合。
            current_columns = image[
                from_row : to_row + 1, :, :3
            ].astype("float64").mean(axis=0)
            if self._broad_shape_guard and current_columns.shape != self._frozen_columns.shape:
                # 冻结参考不能跨分辨率复用；尺寸不一致时保守重新建立基线。
                self._record_event("broad-shape-mismatch", frame_s, change_score)
                self._reset_band_state()
                return None
            column_change = np.abs(
                current_columns - self._frozen_columns
            ).sum(axis=1)
            broad_columns = int(
                (column_change >= self._BROAD_COLUMN_MIN).sum()
            )
            broad = broad_columns >= self._BROAD_COLUMN_FRACTION * image.shape[1]
            if broad and self._broad_shape_guard:
                band = image[from_row : to_row + 1, :, :3]
                if self._frozen_band is None or band.shape != self._frozen_band.shape:
                    self._record_event("broad-shape-mismatch", frame_s, change_score)
                    self._reset_band_state()
                    return None
                # 列均值只能筛出疑似转场；连接线/双音符也会跨越多数列。
                # 仅整列所有行均显著变化才计入二维转场，先转有符号数避免回绕。
                pixels = np.abs(band.astype("int16") - self._frozen_band.astype("int16")).sum(axis=2)
                broad = int((pixels >= self._BROAD_COLUMN_MIN).all(axis=0).sum()) >= self._BROAD_COLUMN_FRACTION * image.shape[1]
            if broad:
                self._record_event(
                    "broad-change-blocked",
                    frame_s,
                    change_score,
                )
                self._reset_band_state()
                return None

        trigger_s: float | None = None
        trigger_source: str | None = None
        if (
            self._previous_change is not None
            and self._previous_change < self._change_threshold <= change_score
            and self._previous_frame_s is not None
        ):
            fraction = (self._change_threshold - self._previous_change) / max(
                change_score - self._previous_change, 1e-9
            )
            trigger_s = self._previous_frame_s + fraction * (
                frame_s - self._previous_frame_s
            )
            trigger_source = "interpolated-threshold-crossing"
        elif change_score >= self._change_threshold:
            trigger_s = frame_s
            trigger_source = "direct-threshold"

        if trigger_s is not None:
            if lower_gap:
                trigger_source = "lower-gap-direct-current-frame"
                self._low_confidence_trigger = {
                    "source": trigger_source,
                    "confidence": "low; current observed frame; phase unknown",
                    "observed_s": frame_s,
                }
            self.triggered = True
            self.triggered_at_s = frame_s
            self.trigger_score = change_score
            self.trigger_source = trigger_source
            self._record_event("trigger", frame_s, change_score)
            self._last_color = current
            return trigger_s + self._latency_s

        self._previous_change = change_score
        self._previous_frame_s = frame_s
        self._last_color = current
        return None



def cooperative_start_gate():
    """Return the exact upstream default cooperative gate used in offline replay."""
    policy = resolve_native_start_gate_policy("cooperative")
    return NativeStartPhotogate(
        mode=policy.mode,
        stable_duration_ms=policy.stable_duration_ms,
        grace_ms=policy.grace_ms,
    )


# From agent/realtime/cooperative_action.py, same pinned commit.
def _frame_is_black_transition(image: np.ndarray) -> bool:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(gray.mean()) < 6.0 and float(gray.std()) < 6.0
