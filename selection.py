"""Deterministic, context-scoped song/room selection for automatic modes.

The caller detects the current screen and retains cancellation/foreground checks.
No generic confirm button or random-song button is pressed by this module.
Recorded row buttons are named 歌曲<ID>; selected-panel confirmations are
选中歌曲<ID>. OCR title matching requires explicit row_box/selected_box bounds.
"""
from dataclasses import dataclass
from typing import Optional, Tuple


def _normal(text):
    return ''.join(str(text).casefold().split())


@dataclass
class SelectionOptions:
    mode: str
    region: str = 'cn'
    song: int = 1
    diff: str = 'expert'
    room: str = '传说房间'
    pick: str = '指定歌曲'
    versus_room: str = '自由选曲'
    mining_songs: tuple = ()
    suite_songs: tuple = ()
    same_song: bool = True
    auto_song: bool = True
    row_box: Optional[Tuple[float, float, float, float]] = None
    selected_box: Optional[Tuple[float, float, float, float]] = None
    max_scrolls: int = 18
    mining_filter: str = '未达成'
    visible_mining: bool = False

    def validate(self):
        if self.region not in ('cn', 'jp'):
            raise ValueError('区服必须为 cn 或 jp')
        if self.mode == '5v5' and self.region != 'cn':
            raise ValueError('5v5仅支持国服预置流程')
        if self.diff not in ('easy', 'normal', 'hard', 'expert', 'special'):
            raise ValueError('无效难度')
        if self.mode in ('协力', '车队') and self.diff == 'special':
            raise ValueError(self.mode+'自动选难度最高 EXPERT')
        if self.pick not in ('指定歌曲', '不指定歌曲', '随机选曲', '同一首歌曲', '车队模式', '直接点确定', '单人匹配'):
            raise ValueError('无效选曲方式')
        if self.mode == '组曲' and not self.same_song and len(self.suite_songs) != 3:
            raise ValueError('组曲不同歌曲必须明确提供三首歌曲')
        if self.max_scrolls < 1:
            raise ValueError('列表搜索页数必须大于零')
        for box in (self.row_box, self.selected_box):
            if box and not (len(box) == 4 and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
                raise ValueError('OCR 范围必须为归一化矩形')


@dataclass(frozen=True)
class Decision:
    kind: str
    song_id: Optional[int] = None
    hit: Optional[tuple] = None
    swipe: Optional[tuple] = None
    message: str = ''


class Selector:
    def __init__(self, options, book):
        options.validate()
        self.o, self.book = options, book
        self.played = set()
        self.completed_count = 0
        self.current_song = None
        self.clicked_song = None
        self.scrolls = 0
        self.filter_done = not bool(options.mining_filter) or options.mode != '挖矿'
        self.filter_open = False
        self.filter_applied = False
        self.diff_clicked = False
        self.room_clicked = False
        self.room_ready = False
        self.pick_clicked = False
        self.matched_song = None
        self.suite_open = None
        self.exhausted = False
        self.visible_target = None
        songs = book.search('', include_unavailable=True) if getattr(book, 'public_downloads', False) is True else book.search('')
        self._songs = {s.id: s.title for s in songs}
        self._unique_titles = {sid: title for sid, title in self._songs.items()
                               if sum(_normal(other) == _normal(title) for other in self._songs.values()) == 1}
        # Explicit queues describe rounds, including intentional repeats.
        # Visible unachieved mining still uses played to avoid revisiting rows.
        self._mining = tuple(options.mining_songs or tuple(sorted(self._songs)))
        if options.mode == '挖矿':
            self._mining = tuple(s for s in self._mining if options.diff in book.difficulties(s))
        planned = self._mining if options.mode == '挖矿' else options.suite_songs if options.mode == '组曲' and not options.same_song else (options.song,)
        if options.mode in ('对邦','5v5') or ((options.mode == '协力' or options.mode == '车队' and options.auto_song) and options.pick in ('不指定歌曲','随机选曲','直接点确定','车队模式')):
            planned = ()
        for sid in planned:
            if options.diff not in book.difficulties(sid):
                raise ValueError('歌曲 #%s 缺少 %s 谱面' % (sid, options.diff))

    @property
    def target_id(self):
        if self.o.mode == '挖矿' and self.o.visible_mining:
            return self.visible_target
        if self.o.mode == '挖矿':
            return self._mining[self.completed_count] if self.completed_count<len(self._mining) else None
        if self.o.mode == '组曲' and not self.o.same_song:
            return self.o.suite_songs[self.completed_count % 3]
        return self.matched_song if self.matched_song is not None else self.o.song

    def adopt_current(self, song_id, confirmed=False):
        """Only a single selected-song details context may establish this ID."""
        if not confirmed or self.o.diff not in self.book.difficulties(song_id):
            raise ValueError('当前选中歌曲未经确认或缺少难度')
        if self.o.mode == '挖矿' and self.o.visible_mining:
            if song_id in self.played:
                return False
            if self.visible_target is not None and self.visible_target != song_id:
                return False
            self.visible_target = song_id
        elif song_id != self.target_id:
            return False
        self.current_song = song_id
        return True

    def accept_matched(self, song_id, confirmed=False):
        if self.o.mode not in ('协力', '车队', '对邦', '5v5') or not confirmed:
            raise ValueError('仅允许明确确认的多人模式匹配歌曲')
        if self.o.diff not in self.book.difficulties(song_id):
            raise ValueError('匹配歌曲缺少配置难度')
        self.matched_song = song_id
        self.current_song = song_id
        self.diff_clicked = False

    def completed(self, song_id):
        """Call once after a confirmed result, never merely after playback ends."""
        if song_id != self.current_song or song_id != self.target_id:
            raise ValueError('结算歌曲未经选中确认或与计划不一致')
        self.played.add(song_id)
        self.visible_target = None
        self.completed_count += 1
        self.reset_selection()
        self.exhausted = self.target_id is None and not self.o.visible_mining

    def reset_selection(self):
        self.current_song = self.clicked_song = self.matched_song = None
        self.scrolls = 0
        self.diff_clicked = self.pick_clicked = self.room_clicked = self.room_ready = False
        self.suite_open = None

    def _wait(self, message):
        return Decision('wait', self.target_id, message=message)

    def _tap(self, hit, message=''):
        return Decision('tap', self.target_id, hit=hit, message=message)

    def _text(self, frame, vision, title, box):
        if not box or not title:
            return None
        l, t, r, b = box
        hits = [(text, x, y, score) for text, x, y, score in vision.texts(frame)
                if score >= .92 and l <= x <= r and t <= y <= b and _normal(text) == _normal(title)]
        return hits[0] if len(hits) == 1 else None

    def _confirmed(self, frame, vision):
        sid = self.target_id
        if sid is None:
            return False
        hit = vision.button(frame, ['选中歌曲%s' % sid])
        if hit or self._text(frame, vision, self._unique_titles.get(sid), self.o.selected_box):
            self.current_song = sid
            return True
        return False

    def _room_label(self, frame, vision):
        hit = vision.button(frame, [self.o.room])
        if hit:
            return hit
        # CN room cards render the name as two separate OCR lines. This only
        # chooses a visible card; it never proves that the card is selected.
        if not self.o.room.endswith('房间'):
            return None
        title = self.o.room[:-2]
        words = [(text, x, y, score) for text, x, y, score in vision.texts(frame)
                 if score >= .92 and .02 <= x <= .98 and .24 <= y <= .52]
        pairs = [(a, b) for a in words for b in words
                 if _normal(a[0]) == _normal(title) and _normal(b[0]) == '房间'
                 and abs(a[1] - b[1]) <= .035 and .015 <= b[2] - a[2] <= .09]
        if len(pairs) != 1:
            return None
        a, b = pairs[0]
        return (self.o.room, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2, min(a[3], b[3]))

    def step(self, frame, vision, context):
        """context: song_list, difficulty, room, pick, suite; unknown screens wait."""
        if self.o.mode == '挖矿' and self.o.visible_mining and self.target_id is None:
            if context != 'song_list':
                return self._wait('等待当前选中详情或可见曲目列表')
            candidates = []
            available = getattr(vision, 'available_buttons', None)
            for sid in self._songs:
                if sid in self.played or self.o.diff not in self.book.difficulties(sid):
                    continue
                name = '歌曲%s' % sid
                if available is not None and name not in available:
                    continue
                hit = vision.button(frame, [name])
                if hit:
                    candidates.append((hit[2], hit[1], sid, hit))
            if self.o.row_box:
                l, t, r, b = self.o.row_box
                titles = {_normal(title): sid for sid, title in self._unique_titles.items()}
                by_id = {}
                for text, x, y, score in vision.texts(frame):
                    sid = titles.get(_normal(text))
                    if sid is not None and sid not in self.played and score >= .92 and l <= x <= r and t <= y <= b and self.o.diff in self.book.difficulties(sid):
                        by_id.setdefault(sid, []).append((text, x, y, score))
                for sid, hits in by_id.items():
                    if len(hits) == 1:
                        hit = hits[0]
                        candidates.append((hit[2], hit[1], sid, hit))
            if candidates:
                _, _, sid, hit = min(candidates)
                self.visible_target = sid
                self.clicked_song = sid
                return self._tap(hit, '按可见列表顺序选择未打歌曲 #%s' % sid)
            if self.scrolls >= self.o.max_scrolls:
                raise TimeoutError('未找到新的可见曲目，已停止；请核对当前游戏筛选')
            self.scrolls += 1
            return Decision('swipe', swipe=(.78, .76, .78, .34), message='已打曲目跳过，向下寻找新的可见曲目')
        if self.target_id is None:
            self.exhausted = True
            return Decision('ready', message='挖矿计划已完成，没有下一首')
        if context == 'pick':
            if self.o.mode == '5v5' and self.o.pick == '车队模式':
                return self._wait('5v5车队已由玩家入房，等待房主开始，不自动切换野排')
            name = self.o.pick
            if name in ('指定歌曲', '同一首歌曲'):
                return self._wait('配置为指定歌曲，请进入曲目列表并确认目标')
            if self.pick_clicked:
                return self._wait('等待房间匹配结果，需 accept_matched 明确确认实际歌曲')
            names = ['选曲确定', '确认选曲', '确定'] if name == '直接点确定' else (['协力随机选曲', '随机选曲'] if name == '随机选曲' else [name])
            hit = vision.button(frame, names)
            if hit:
                self.pick_clicked = True
                return self._tap(hit, '提交配置的选曲方式')
            return self._wait('等待配置的选曲方式按钮')
        if context == 'room':
            reader=getattr(vision,'recognize_coop_room',None)
            confirmed = reader(frame)==self.o.room if self.o.mode=='协力' and callable(reader) else vision.button(frame, ['已选择' + self.o.room, self.o.room + '已选中'])
            if confirmed:
                self.room_ready = True
                return Decision('ready', self.target_id, message='房间已确认')
            if self.room_clicked:
                return self._wait('等待房间选中确认')
            hit = self._room_label(frame, vision)
            if hit:
                self.room_clicked = True
                return self._tap(hit, '选择配置的房间')
            return self._wait('等待房间列表或录制房间模板')
        if context == 'song_list':
            if not self.filter_done:
                if not self.filter_open:
                    hit = vision.button(frame, ['筛选', '絞り込み'])
                    if hit:
                        self.filter_open = True
                        return self._tap(hit, '打开未达成筛选')
                elif not self.filter_applied:
                    hit = vision.button(frame, [self.o.mining_filter, '未クリア'])
                    if hit:
                        self.filter_applied = True
                        return self._tap(hit, '选择未达成条件')
                else:
                    hit = vision.button(frame, ['筛选确定', '筛选应用', '絞り込み決定'])
                    if hit:
                        self.filter_done = True
                        return self._tap(hit, '应用未达成筛选')
                return self._wait('挖矿需要确认未达成筛选；请录制筛选/未达成/筛选确定模板')
            if self._confirmed(frame, vision):
                return Decision('ready', self.target_id, message='指定歌曲已选中确认')
            if self.clicked_song is not None:
                return self._wait('已点击目标歌曲，等待选中面板确认')
            hit = vision.button(frame, ['歌曲%s' % self.target_id])
            if not hit:
                hit = self._text(frame, vision, self._unique_titles.get(self.target_id), self.o.row_box)
            if hit:
                self.clicked_song = self.target_id
                return self._tap(hit, '选择计划歌曲 #%s' % self.target_id)
            if self.scrolls >= self.o.max_scrolls:
                raise TimeoutError('翻页后仍未找到目标歌曲 #%s，请核对筛选、排序与模板' % self.target_id)
            self.scrolls += 1
            # First 2/3 scan down; then reverse to recover from mid-list entry.
            down = self.scrolls <= (self.o.max_scrolls * 2 // 3)
            return Decision('swipe', self.target_id, swipe=(.78, .76 if down else .34, .78, .34 if down else .76), message='翻动曲目列表查找下一首')
        if context == 'difficulty':
            if self.current_song != self.target_id and not self._confirmed(frame, vision):
                return self._wait('难度界面仍需确认歌曲，避免多曲时猜测')
            names = [self.o.diff + '已选中', self.o.diff.upper() + '已选中', '已选择' + self.o.diff.upper()]
            if self.o.mode in ('协力','车队'):
                names.insert(0, '协力' + self.o.diff + '已选中')
            if vision.button(frame, names):
                return Decision('ready', self.target_id, message='歌曲及难度已确认')
            if self.diff_clicked:
                return self._wait('等待难度已选中模板确认')
            hit = vision.button(frame, (['协力'+self.o.diff.upper()] if self.o.mode in ('协力','车队') else []) + [self.o.diff.upper(), self.o.diff + '未选中', '协力' + self.o.diff + '未选中'])
            if hit:
                self.diff_clicked = True
                return self._tap(hit, '选择配置的难度')
            return self._wait('等待配置难度按钮')
        if context == 'suite':
            slot = self.completed_count % 3
            number = ('第一', '第二', '第三')[slot]
            if self._confirmed(frame, vision):
                hit = vision.button(frame, ['开始' + number + '首'])
                if hit:
                    return self._tap(hit, '开始组曲' + number + '首')
            if self.suite_open != slot:
                hit = vision.button(frame, ['组曲' + number + '首选歌', '选择' + number + '首'])
                if hit:
                    self.suite_open = slot
                    return self._tap(hit, '配置组曲' + number + '首')
            return self._wait('等待组曲当前首选歌或选中确认')
        return self._wait('未知选曲上下文，等待明确页面')


def perform(device, decision, wait):
    """Caller checks foreground first. wait(seconds) must support cancellation."""
    if decision.kind == 'tap' and decision.hit:
        device.tap(decision.hit[1], decision.hit[2])
    elif decision.kind == 'swipe' and decision.swipe:
        x1, y1, x2, y2 = decision.swipe
        try:
            device.touch('down', 0, x1, y1)
            device.commit()
            for i in range(1, 16):
                wait(.02)
                f = i / 15
                device.touch('move', 0, x1 + (x2 - x1) * f, y1 + (y2 - y1) * f)
                device.commit()
            device.touch('up', 0, x2, y2)
            device.commit()
        finally:
            device.release()


def mode_buttons(options):
    """Narrow recognition candidates for the explicitly selected mode only."""
    options.validate()
    entries = {'挖矿': ('自由演出', '自由演出2'), '清 CP': ('cp入口', '挑战演出'),
               '协力': ('协力演出', '公开房间'), '车队': ('私人房间', '车队模式'),
               '对邦': ('对邦入口',), '5v5': ('团队演出', '5v5匹配'),
               '组曲': ('自由组曲', '组曲演出')}
    if options.mode == '5v5' and options.pick == '车队模式':
        entries['5v5'] = ()
    if options.region == 'jp':
        entries['挖矿'] = ('自由演出', '自由演出2', 'フリーライブ')
        entries['对邦'] = ('对邦入口', '対バンライブ')
    return {'entry': entries.get(options.mode, ()), 'room': (options.room,),
            'pick': ('选曲确定', '确认选曲', '确定') if options.pick == '直接点确定' else (('协力随机选曲', '随机选曲') if options.pick == '随机选曲' else (options.pick,)), 'difficulty': (options.diff.upper(),),
            'suite': tuple('开始' + n + '首' for n in ('第一', '第二', '第三')) if options.mode == '组曲' else ()}


def selected_song_on_list(frame, vision, song_ids, region='cn'):
    """Identify only an explicit selected template or the CN selected jacket.

    The jacket box is validated for the 16:9 Chinese selection layout; other
    regions/layouts require a recorded selected template. No whole-list OCR.
    """
    available = getattr(vision, 'available_buttons', None)
    hits = []
    for sid in song_ids:
        name = '选中歌曲%s' % sid
        if available is not None and name not in available:
            continue
        hit = vision.button(frame, [name], ocr=False)
        if hit:
            hits.append((sid, hit[3]))
    if len(hits) == 1:
        return hits[0]
    if hits or region != 'cn':
        return None
    vote_reader=getattr(vision,'recognize_coop_vote',None)
    if callable(vote_reader):
        vote=vote_reader(frame)
        if vote:return vote
        if vision.button(frame,['协力投票界面'],ocr=False):
            return None  # Player cards are not selected-song jackets.
    if hasattr(frame, 'crop') and hasattr(frame, 'size'):
        w, h = frame.size
        cropper = lambda box: frame.crop(box)
    elif hasattr(frame, 'shape'):
        h, w = frame.shape[:2]
        cropper = lambda box: frame[box[1]:box[3], box[0]:box[2]]
    else:
        return None
    content = getattr(vision, 'content_box', (0., 0., 1., 1.))
    l, t, r, b = content
    if abs((r-l)*w/((b-t)*h) - 16/9) > .04:
        return None
    box = (.53, .15, .79, .615)
    x1, y1, x2, y2 = box
    crop = cropper((round((l+x1*(r-l))*w), round((t+y1*(b-t))*h),
                    round((l+x2*(r-l))*w), round((t+y2*(b-t))*h)))
    # A copy uses the same public recognizer, with this crop as the entire
    # calibrated content. Original recognizer calibration remains untouched.
    from copy import copy
    scoped = copy(vision)
    scoped.content_box = (0., 0., 1., 1.)
    return scoped.song(crop)
