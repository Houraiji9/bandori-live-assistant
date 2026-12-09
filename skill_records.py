"""Read the six CN challenge skill banners from the existing gameplay video."""
import json
import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from songbook import DIFFICULTIES, bestdori_hit_nodes


def text_features(pixels):
    gray = pixels.astype(np.float32)
    high = gray - cv2.GaussianBlur(gray, (0, 0), 1.45)
    return high.ravel() / max(1.0, np.linalg.norm(high))


def title_pixels(image):
    # Match the game's 1280 x 720 layout and the measured banner text rectangle.
    w, h = image.size
    panel = image.resize((660, 248), Image.Resampling.BICUBIC,
                         box=(200*w/1280, 0, 1080*w/1280, 330*h/720))
    return np.asarray(panel.crop((231, 16, 430, 42)).convert('L'))


@lru_cache(maxsize=2)
def load_reference(path, modified):
    with np.load(path, allow_pickle=False) as data:
        names = tuple(str(n) for n in data['names'])
        cards = tuple(int(n) for n in data['cards'])
        levels = tuple(int(n) for n in data['levels'])
        slots = data['slots'].copy()
        images = data['images']
        power = int(data['power'].item())
        if (len(set(names)) != 5 or len(set(cards)) != 5 or len(levels) != 5 or
                images.shape != (len(slots), 26, 199) or set(slots) != {1, 2, 3, 4, 5}):
            raise ValueError('技能名称对照文件无效')
        features = np.stack([text_features(pixels) for pixels in images])
    return names, cards, levels, power, slots, features


def identify(samples, ref):
    if len(samples) < 3:
        return None
    rows = np.stack([text_features(pixels) for pixels in samples])
    # Only tiny image patches; keep scoring outside the touch scheduler.
    similarity = np.einsum('ik,jk->ij', rows, ref[5])
    votes = np.stack([similarity[:, ref[4] == slot].max(axis=1) for slot in range(1, 6)], axis=1)
    medians = np.median(votes, axis=0)
    winner, second = np.argsort(medians)[-2:][::-1]
    if medians[winner] < .55 or medians[winner]-medians[second] < .13:
        return None
    if np.count_nonzero((votes.argmax(axis=1) == winner) & (votes[:,winner] >= .55)) < 3:
        return None
    return int(winner)+1


@lru_cache(maxsize=24)
def order_scores(cache, chart_bytes, song, difficulty, level, cards, levels, power, offsets):
    from optimizer_official import calculate
    request = dict(chart=json.loads(chart_bytes), song_id=song, difficulty=difficulty, song_level=level,
                   server='CN', total_power=power, team=[dict(card_id=c, skill_level=l) for c,l in zip(cards,levels)])
    return calculate(request, cache, timeout=12, download=False, fixed_offsets=offsets)


def evaluate(record, scores):
    key = '>'.join(str(slot) for slot in record['slots'])
    if key not in scores or len(scores) != 120:
        return
    peak = max(scores.values())
    score = scores[key]
    record.update(status='best' if score == peak else 'other', score=score, best_score=peak,
                  difference=peak-score, rank=1+sum(n > score for n in scores.values()),
                  best_orders=[k for k,v in scores.items() if v == peak])


def describe(record):
    if not isinstance(record, dict):
        return ''
    slots = ' → '.join(str(n) if n else '？' for n in record.get('slots', []))
    status = record.get('status')
    if status in ('best', 'other'):
        verdict = ('并列最佳' if len(record['best_orders']) > 1 else '最佳顺序') if status == 'best' else '非最佳'
        return (f"{slots}　{verdict}（第 {record['rank']}/120）\n"
                f"本局顺序理论 {record['score']:,} 分，距最佳 {record['difference']:,} 分")
    return (slots + '　' if slots else '') + '无法判定最佳 · ' + record.get('reason','缺少记录')


class SkillRecorder:
    def __init__(self, device, book, options, root):
        path = root/'技能窗口参考.npz'
        self.ref = load_reference(path, path.stat().st_mtime_ns)
        self.song = int(options.song)
        self.diff = options.diff
        self.chart = Path(book.official_chart_path(self.song, self.diff)).read_bytes()
        self.level = book._metadata[str(self.song)]['difficulty'][str(DIFFICULTIES.index(self.diff))]['playLevel']
        nodes = bestdori_hit_nodes(json.loads(self.chart))
        self.starts = [h['time'] for h in nodes if h['skill']]
        if len(self.starts) != 6:
            raise ValueError('谱面的技能次数不是六次')
        self.cache = root/'官方计算缓存'
        self.reader = device.latest_video_sample
        self.clock = None
        self.stop = threading.Event()
        self.samples = [[] for _ in self.starts]
        self.error = ''
        self.thread = threading.Thread(target=self.capture, daemon=True, name='skill-banner-samples')

    def capture(self):
        last = None
        try:
            while not self.stop.wait(.18):
                if self.clock is None:
                    continue
                frame = self.reader()
                if frame is None or frame[0] == last:
                    continue
                last, image = frame
                t = self.clock.chart(last)
                for start, samples in zip(self.starts, self.samples):
                    if 3.25 <= t-start <= 4.8 and len(samples) < 12:
                        samples.append(title_pixels(image))
        except Exception as error:
            self.error = str(error)

    def result(self, runner):
        names, cards, levels, power, _, _ = self.ref
        slots = [identify(samples, self.ref) for samples in self.samples]
        record = dict(slots=slots, names=[names[s-1] if s else None for s in slots], status='unknown',
                      team=list(cards), skill_levels=list(levels), power=power, samples=[len(v) for v in self.samples])
        proof = getattr(runner, 'completed_micro', None)
        if self.error or None in slots:
            record['reason'] = '技能窗口未读全，请确认游戏内技能窗口已开启'
        elif sorted(slots[:5]) != [1,2,3,4,5] or slots[5] != 3:
            record['reason'] = '发动顺序与对照队伍不符'
        elif proof and (not proof.get('full_schedule') or (proof.get('song_id'),proof.get('diff')) != (self.song,self.diff)):
            record['reason'] = '本局没有完整执行该微操方案'
        elif not proof and (runner.o.profile != 'AP' or getattr(runner.o, 'jitter', 0)):
            record['reason'] = '本局使用额外判定偏移'
        else:
            offsets = tuple(sorted((v['index'],v['frames']) for v in proof['offsets'])) if proof else ()
            record['plan_id'] = proof['plan_id'] if proof else None
            try:
                scores = order_scores(self.cache,self.chart,self.song,self.diff,self.level,cards,levels,power,offsets)
                evaluate(record, scores)
            except Exception as error:
                record['reason'] = '本局理论分未算出 · ' + str(error)
        return record


def run_recorded_round(runner):
    """The recorder may fail independently. Never consume input or retry a paid start."""
    from runtime_paths import USER_ROOT
    options = getattr(runner, 'o', None)
    if getattr(options, 'region', None) != 'cn':
        runner.run()
        return None
    try:
        recorder = SkillRecorder(runner.device, runner.book, options, USER_ROOT)
        recorder.thread.start()
    except Exception as error:
        runner.run()
        return dict(status='unknown', reason='技能对照不可用 · ' + str(error))
    runner.skill_recorder = recorder
    try:
        runner.run()
    finally:
        recorder.stop.set()
        recorder.thread.join()
        runner.skill_recorder = None
    try:
        return recorder.result(runner)
    except Exception as error:
        return dict(status='unknown', reason='读取技能窗口失败 · ' + str(error))
