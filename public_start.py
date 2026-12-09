"""Adapt the pinned MaaBanGDream cooperative first-note gate to our RGB capture and touch clock."""
import numpy as np
from collections import deque
from pathlib import Path
import json

from vendor.maabangdream.start_gate import PHOTOGATE_LATENCY_MS, cooperative_start_gate, _frame_is_black_transition


def public_loading_transition(frame):
    return _frame_is_black_transition(np.asarray(frame)[:, :, ::-1])


class PublicPerformanceStart:
    def __init__(self, make_lane_detector, dispatch_lead):
        self.gate = cooperative_start_gate()
        self.make_lane_detector = make_lane_detector
        self.dispatch_lead = max(0., dispatch_lead)
        self.lanes = None
        self.crossing = None
        self.anchor = None
        self.source = None
        self.frames = deque(maxlen=12)
        self.last_sample = None

    def save_diagnostics(self, directory, song, difficulty):
        """Write only after observation stops; never encode images in the hot loop."""
        if directory is None or self.source is not None:
            return
        from PIL import Image
        target = Path(directory) / ('开场-%s-%s' % (song, difficulty))
        target.mkdir(parents=True, exist_ok=True)
        samples = []
        for index, (stamp, pixels) in enumerate(self.frames):
            name = 'frame-%02d.jpg' % index
            Image.fromarray(pixels).save(target / name, quality=85)
            samples.append(dict(stamp=stamp, file=name))
        report = dict(anchor=self.anchor, crossing=self.crossing, source=self.source,
                      dispatch_lead=self.dispatch_lead, frames=samples,
                      upstream=self.gate.report())
        (target / 'diagnostics.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')

    def observe(self, frame, stamp, now=None):
        if self.last_sample is None or stamp - self.last_sample >= .04:
            self.frames.append((stamp, np.asarray(frame).copy()))
            self.last_sample = stamp
        if self.anchor is None:
            self.anchor = self.gate.observe(np.asarray(frame)[:, :, ::-1], stamp)
        if not self.gate.frozen and self.anchor is None:
            # The upstream gate discarded its baseline (e.g. a new prepare popup).
            self.lanes = None
            self.crossing = None
            return None
        if self.lanes is None:
            self.lanes = self.make_lane_detector()
        if (self.anchor is None and self.crossing is not None
                and stamp - self.crossing > self.lanes.horizon):
            # A decoration can look like an earlier note while the colour gate
            # is still idle. Keep watching the chart lane until both agree.
            self.lanes = self.make_lane_detector()
            self.crossing = None
        if self.crossing is None:
            self.crossing = self.lanes.feed_at(frame, stamp)
        if self.anchor is None:
            return None

        # Both timestamps refer to the first DOWN, in the same capture clock.
        # A geometric crossing before the upstream band's actual change belongs
        # to a previous transition. Do not use it to start this chart.
        band_change = self.anchor - PHOTOGATE_LATENCY_MS / 1000
        if self.crossing is not None and self.crossing < band_change:
            # A latched decoration must not starve the actual first-note track.
            # Reset only this pre-band candidate; the fixed opening deadline
            # below still forbids extending observation into later chart notes.
            self.lanes = self.make_lane_detector()
            self.crossing = self.lanes.feed_at(frame, stamp)
        # Real-time callers sample the clock after image processing, while
        # recorded replays can supply the timestamp of the recorded frame.
        live_time = now() if callable(now) else now
        now = stamp if live_time is None else max(stamp, live_time)
        if self.crossing is not None and band_change <= self.crossing <= self.anchor + self.lanes.horizon:
            if self.crossing < now + self.dispatch_lead:
                raise RuntimeError('已错过首拍发送时机，本局未发送演奏触控')
            self.source = '首轨过线'
            return self.crossing
        # 190 ms is an upstream speed-5.0 calibration, not a hard deadline
        # for our geometric detector. Honor the same bounded crossing window
        # checked above; a later candidate still needs its full dispatch budget.
        if now >= self.anchor + self.lanes.horizon - self.dispatch_lead:
            raise RuntimeError('首拍未确认，本局未发送演奏触控')
        return None
