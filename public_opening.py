"""CN public co-op DETECT/PLAY rules from the verified AutoBangDream sample."""
import numpy as np


def decoded_plane(frame):
    """Borrow the visible 8-bit first plane, excluding FFmpeg row padding."""
    components = [c for c in frame.format.components if c.plane == 0]
    if len(components) != 1 or not components[0].is_luma or components[0].bits != 8:
        raise ValueError('协力首拍无法读取该解码格式的八位亮度平面 · ' + frame.format.name)
    plane = frame.planes[0]
    image = np.frombuffer(plane, dtype=np.uint8, count=frame.height * plane.line_size)
    image = image.reshape(frame.height, plane.line_size)[:, :frame.width]
    return np.rot90(image, k=-1) if frame.width < frame.height else image


def detect_lane(plane, options, *, reference_size=None, origin=(0, 0)):
    """Full decoded screen by default. Cropped streams use full-screen reference coordinates."""
    h, w = plane.shape
    if w < 50 or h < 14:
        return None
    ref_w, ref_h = reference_size or (w, h)
    cy = int(options.detect_y * ref_h) - origin[1]
    cx = int(options.center * ref_w) - origin[0]
    gap = int(options.gap * ref_w)
    if reference_size and (cy - 7 < 0 or cy + 7 > h or cx - 3*gap - 7 < 0 or cx + 3*gap + 7 > w):
        raise ValueError('协力首拍检测窗口超出采集区域')
    for lane in range(7):
        x = cx + (lane - 3) * gap
        window = plane[max(0, cy - 7):min(h, cy + 7), max(0, x - 7):min(w, x + 7)]
        if window.size:
            hits = int(np.count_nonzero(window > 220))
            if hits / window.size > options.sensitivity:
                return lane, hits, window.size
    return None


def save_unstarted(directory, sid, options, samples, plane, stamp):
    """Persist the actual detector input if the run ends before sending a chart touch."""
    from pathlib import Path
    import json
    from PIL import Image
    target = Path(directory) / ('开场-%s-%s' % (sid, options.diff))
    target.mkdir(parents=True, exist_ok=True)
    evidence = dict(source='decoder_plane_0', samples=samples, last_frame_time=stamp,
                    detect_y=options.detect_y, center=options.center, gap=options.gap,
                    sensitivity=options.sensitivity, detect_delay_ms=max(0., options.delay_ms))
    if plane is not None:
        Image.fromarray(plane).save(target / 'last-plane.png')
        evidence['frame_file'] = 'last-plane.png'
    (target/'diagnostics.json').write_text(json.dumps(evidence, indent=2), encoding='utf8')
