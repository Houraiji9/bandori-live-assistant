"""Drive the original CN settlement loop with independent screen and input paths."""
from collections import deque
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

import cv2


def bundled_runtime():
    directory = Path(__file__).resolve().parent / 'vendor' / 'original-settlement'
    if (directory / 'runtime' / 'python.exe').is_file():
        return directory
    if not getattr(sys, 'frozen', False):
        generated = Path(__file__).resolve().parent / 'packaging' / 'generated'
        for name in ('personal-modes', 'personal-settlement'):
            staged = generated / name
            if (staged / 'runtime' / 'python.exe').is_file():
                return staged
    return None


def continue_settlement(flow, runtime, mode, *, finishing=False, timeout=100):
    deadline = time.monotonic() + timeout
    resumes = 0
    last_image = None
    while time.monotonic() < deadline:
        page, image = _run_worker(flow, runtime, mode, finishing, deadline)
        last_image = image
        if page != 'resume':
            return page, image
        resumes += 1
        if resumes > 4:
            break
        flow.runner.log('结算画面仍在继续，重启原版连点（第 %d 次续接）' % resumes)
    _save_timeout_frame(flow.runner, last_image)
    raise TimeoutError('结算连点结束前未观察到目标画面')


def _save_timeout_frame(runner, image):
    if image is None:
        return
    folder = getattr(runner, 'run_directory', None)
    if not isinstance(folder, (str, Path)):
        return
    try:
        base = Path(folder) / '结算超时画面.png'
        target = base
        if target.exists():
            idx = 2
            while (Path(folder) / f'结算超时画面-{idx}.png').exists():
                idx += 1
            target = Path(folder) / f'结算超时画面-{idx}.png'
        image.save(target)
        runner.log('已留存结算超时画面 · ' + target.name)
    except (OSError, ValueError, TypeError):
        pass


def _run_worker(flow, runtime, mode, finishing, limit):
    runner = flow.runner
    command = [str(runtime / 'runtime' / 'python.exe'), '-I', '-B', '-u', '-X', 'utf8',
               str(runtime / 'worker.py'), mode]
    proc = subprocess.Popen(command, cwd=str(runtime), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    messages = queue.Queue()
    stopped = threading.Event()
    last_sent_perf = [0.0]

    # Keep one pending observation; control requests and errors retain FIFO order.
    screen_lock = threading.Lock()
    latest_observation = None

    def publish_screen(observation):
        nonlocal latest_observation
        with screen_lock:
            if latest_observation is None:
                messages.put(('screen', None))
            latest_observation = observation

    def read_message(timeout=0):
        nonlocal latest_observation
        source, value = messages.get(timeout=timeout)
        if source == 'screen':
            with screen_lock:
                value = latest_observation
                latest_observation = None
        return source, value

    def receive():
        try:
            for line in proc.stdout:
                messages.put(('request', line.rstrip()))
        finally:
            messages.put(('request', None))

    def observe():
        try:
            fast_cap = getattr(flow, 'capture_settlement', None)
            last_capture = None
            while not stopped.is_set():
                if callable(fast_cap):
                    image, pixels, frame_perf, fresh = fast_cap(last_sent_perf=last_sent_perf[0])
                    if not fresh or (last_capture is not None and frame_perf <= last_capture):
                        if stopped.wait(.015):
                            return
                        continue
                    last_capture = frame_perf
                    if frame_perf <= last_sent_perf[0]:
                        # Cached frame precedes our latest click; never feed it as
                        # a post-click observation. Wait briefly for a new frame
                        # (or frame_latest's fresh PNG verification).
                        if stopped.wait(.015):
                            return
                        continue
                else:
                    image, pixels = flow.capture()
                    frame_perf = time.perf_counter()
                captured = time.monotonic()
                if hasattr(flow, '_last_safe_next_point'):
                    flow._last_safe_next_point = None
                if hasattr(flow, '_last_result_reward_skip'):
                    flow._last_result_reward_skip = False
                kind, point = flow.original_screen(image, pixels, finishing)
                safe_next = point if (kind.startswith('next:') and point) else getattr(flow, '_last_safe_next_point', None)
                reward_skip = bool(getattr(flow, '_last_result_reward_skip', False))
                classified_at = time.monotonic()
                # Capture may reuse its RGB buffer on the next observation.
                snapshot = pixels.copy()
                publish_screen((captured, classified_at, image, snapshot, kind, point, frame_perf, safe_next, reward_skip))
                if stopped.wait(.015):
                    return
        except Exception as exc:
            messages.put(('error', exc))

    def click(point, hold, *, check_fg=False):
        runner.wait()
        x, y = point
        # Hard invariant: finishing settlement may never tap Replay ROI,
        # regardless of mode or whether the coordinate came from the worker or observer.
        if finishing and 695 <= x <= 940 and 604 <= y <= 683:
            return False
        if check_fg and time.monotonic() - getattr(flow, '_last_fg_at', 0.0) >= 0.45:
            runner.foreground()
            flow._last_fg_at = time.monotonic()
        runner.device.tap(*runner.vision._to_screen(x / 1280, y / 720), hold_seconds=hold)
        return True

    def personal_unverified():
        recorder = getattr(runner, 'result_recorder', None)
        current_rec = getattr(recorder, 'current', None) if recorder is not None else None
        return isinstance(current_rec, dict) and not current_rec.get('result_verified')

    reader = threading.Thread(target=receive, daemon=True)
    observer = threading.Thread(target=observe, daemon=True)
    reader.start()
    observer.start()
    deadline = limit
    screen = None
    pending = None
    buffered = deque()
    finished = False
    worker_failed = False
    terminal = False
    last_control = None
    last_sent = 0.
    last_choice_at = 0.
    last_skip_at = 0.
    first_popup_seen = 0.
    previous_kind = None
    next_streak = 0
    dual_next_turn = True
    worker_alt_next = False
    taps = alternating = dual_reward = fast_next = supplement = blocked_replay = 0
    started_at = time.monotonic()
    last_effective_tap = started_at
    last_progress_at = started_at
    last_image = None
    def pulse_result_skip(now_skip, scr):
        nonlocal last_skip_at, last_effective_tap, dual_next_turn, fast_next, dual_reward
        if terminal or finished or scr is None or scr[4] != 'result':
            return
        if now_skip - scr[1] > .40 or now_skip - last_skip_at < .055:
            return
        scr_safe_next, scr_reward_skip = scr[7], scr[8]
        if scr_safe_next is not None:
            target = scr_safe_next if dual_next_turn else REWARD_TAP
        elif scr_reward_skip:
            target = REWARD_TAP
        else:
            target = (1279, 719)
        if 695 <= target[0] <= 940 and 604 <= target[1] <= 683:
            return
        # Never bump last_sent_perf on animating result pulses so incoming lit
        # frames are accepted immediately without a static-frame verification stall.
        if click(target, .012):
            last_skip_at = now_skip
            last_effective_tap = now_skip
            if scr_safe_next is not None:
                dual_next_turn = not dual_next_turn
                if target == scr_safe_next:
                    fast_next += 1
                else:
                    dual_reward += 1
            elif target == REWARD_TAP:
                dual_reward += 1

    try:
        runner.log('调用原版结算模块 · 连点 · ' + ('公开协力' if mode == 'public' else '车队')
                   + (' · 到限退出' if finishing else ' · 续局'))
        while time.monotonic() < deadline:
            runner.wait()
            if buffered:
                source, value = buffered.popleft()
            else:
                try:
                    source, value = read_message(timeout=.03)
                except queue.Empty:
                    now_idle = time.monotonic()
                    if not terminal and screen is not None and screen[4] != 'extra:安全拦截弹窗':
                        if not finished and (now_idle - last_effective_tap >= 12.0 or now_idle - last_progress_at >= 24.0):
                            runner.log('原版结算停滞（无有效点击 %.0f 秒 / 无进度 %.0f 秒，状态=%s，拦截未授权重开 %d 次），准备续接连点' %
                                       (now_idle - last_effective_tap, now_idle - last_progress_at, screen[4], blocked_replay))
                            return 'resume', screen[2]
                        if worker_failed and now_idle - last_effective_tap >= 6.0:
                            runner.log('原版结算失败退出后 %.0f 秒未推进（状态=%s），准备续接连点' %
                                       (now_idle - last_effective_tap, screen[4]))
                            return 'resume', screen[2]
                        pulse_result_skip(now_idle, screen)
                    continue
            if source == 'screen':
                # Always act on the newest frame; drop superseded screen frames
                # while keeping worker requests/errors in order.
                while True:
                    try:
                        nxt_source, nxt_value = read_message()
                    except queue.Empty:
                        break
                    if nxt_source == 'screen':
                        value = nxt_value
                    else:
                        buffered.append((nxt_source, nxt_value))
            if source == 'error':
                raise value
            if source == 'screen':
                # A tap can finish while OCR or the message queue holds this image.
                if value[6] <= last_sent_perf[0]:
                    continue
                screen = value
                captured, classified_at, image, _, kind, point, _, safe_next, reward_skip = screen
                last_image = image
                if kind in DESTINATIONS:
                    if finishing and kind in ('vote', 'team_room'):
                        raise RuntimeError('已到次数上限，但游戏进入了下一局房间')
                    return kind, image
                if (kind == 'result' or kind.startswith('next:')) and terminal and captured > last_sent + .4:
                    if finished:
                        return 'resume', image
                    terminal = False
                    deadline = limit
                if finished and not terminal and captured > last_sent + .5:
                    if kind == 'result' or kind.startswith('next:') or (worker_failed and kind == 'run'):
                        return 'resume', image
                if kind != previous_kind:
                    if kind.startswith('extra:') and (terminal or finished):
                        deadline = min(limit, time.monotonic() + 20)
                    first_popup_seen = captured
                    # Flickering between 'run' and 'result' is not real progress and
                    # must not defeat the 24s no-progress stall watchdog.
                    if not (previous_kind in ('run', 'result') and kind in ('run', 'result')):
                        last_progress_at = time.monotonic()
                    previous_kind = kind
                    next_streak = 1 if kind.startswith('next:') and point else 0
                elif kind.startswith('next:') and point:
                    next_streak += 1
                else:
                    next_streak = 0
                now_frame = time.monotonic()
                if not terminal and kind not in DESTINATIONS and kind != 'extra:安全拦截弹窗':
                    if not finished and (now_frame - last_effective_tap >= 12.0 or now_frame - last_progress_at >= 24.0):
                        runner.log('原版结算停滞（无有效点击 %.0f 秒 / 无进度 %.0f 秒，状态=%s，拦截未授权重开 %d 次），准备续接连点' %
                                   (now_frame - last_effective_tap, now_frame - last_progress_at, kind, blocked_replay))
                        return 'resume', image
                    if worker_failed and now_frame - last_effective_tap >= 6.0:
                        runner.log('原版结算失败退出后 %.0f 秒未推进（状态=%s），准备续接连点' %
                                   (now_frame - last_effective_tap, kind))
                        return 'resume', image
                # Measure delivery freshness from classified_at so slow OCR
                # (>150ms) on a new-event popup OR a next: page scanned after
                # popup OCR is not discarded as stale, while captured >= last_sent
                # still blocks pre-click frames.
                fresh_delivery = now_frame - classified_at <= .18
                # Send only one terminal choice until its own button is seen
                # again on a later frame. Verified lit Next controls fire on
                # the first fresh frame (alternating with reward spot taps).
                if point and kind.startswith('next:') and not terminal and not finished and fresh_delivery:
                    control = kind, point
                    now = time.monotonic()
                    need_personal_wait = kind == 'next:personal' and personal_unverified()
                    settle_wait = .18 if need_personal_wait else .0
                    pending_alt = pending in (b'tap 682 420', b'tap 664 520')
                    early_worker_window = (
                        taps == 0 and fast_next == 0 and supplement == 0
                        and now - started_at < .08
                    )
                    min_streak = 2 if (
                        need_personal_wait
                        or (not worker_alt_next and (pending_alt or early_worker_window))
                    ) else 1
                    if (next_streak >= min_streak
                            and captured - first_popup_seen >= settle_wait
                            and (control != last_control or captured >= last_sent + .08)
                            and captured >= last_sent):
                        if click(point, .022):
                            last_sent = now
                            last_sent_perf[0] = time.perf_counter()
                            last_effective_tap = now
                            first_on_page = control != last_control
                            if first_on_page:
                                last_progress_at = now
                            last_control = control
                            fast_next += 1
                            worker_alt_next = False
                            if first_on_page:
                                runner.log('结算直点下一步 · ' + kind.split(':', 1)[1])
                elif point and (kind.startswith('choice:') or kind.startswith('extra:')) and fresh_delivery:
                    control = kind, point
                    now = time.monotonic()
                    is_choice = kind.startswith('choice:')
                    is_net_retry = kind == 'extra:网络错误重试'
                    is_fast_reward = kind.startswith(('extra:获得报酬', 'extra:达成报酬', 'extra:角色评级报酬', 'extra:等级提升'))
                    native_choice = kind in ('choice:再次演出', 'choice:同房续演')
                    retry_gap = 1.8 if is_choice else (.70 if is_net_retry else (.12 if is_fast_reward else .16))
                    min_seen = .04 if (is_choice or is_net_retry) else .02
                    same_control = (last_control is not None and last_control[0] == kind
                                    and abs(last_control[1][0] - point[0]) <= 24
                                    and abs(last_control[1][1] - point[1]) <= 24)
                    choice_cooling = is_choice and (now - last_choice_at < retry_gap)
                    if finishing and native_choice:
                        pass
                    elif (not choice_cooling
                            and ((is_choice and not native_choice) or captured - first_popup_seen >= min_seen)
                            and (not same_control or captured >= last_sent + retry_gap)
                            and captured >= last_sent):
                        if click(point, .022, check_fg=True):
                            last_sent = now
                            last_sent_perf[0] = time.perf_counter()
                            last_effective_tap = now
                            last_progress_at = now
                            last_control = control
                            if is_choice:
                                terminal = True
                                last_choice_at = now
                                deadline = min(deadline, now + 20)
                            else:
                                worker_alt_next = True
                                if terminal or finished:
                                    deadline = min(limit, now + 20)
                            supplement += 1
                            runner.log('结算' + ('去向' if is_choice else '补点') + ' · ' + kind.split(':', 1)[1])
                elif kind == 'result':
                    if not terminal:
                        last_control = None
                    if fresh_delivery:
                        pulse_result_skip(time.monotonic(), screen)
                elif kind == 'run':
                    if not terminal:
                        last_control = None
            elif value == b'done 0':
                if not terminal and screen is not None:
                    cur_kind, cur_point = screen[4], screen[5]
                    # Never restart worker while an extra/denied modal, wait gate, or active choice is held.
                    hold_without_resume = (
                        cur_kind.startswith(('extra:', 'wait:'))
                        or (cur_point is not None and cur_kind.startswith('choice:'))
                    )
                    if not hold_without_resume:
                        runner.log('原版结算模块报告未完成退出（状态=%s），准备续接连点' % cur_kind)
                        return 'resume', screen[2]
                finished = True
                worker_failed = True
                deadline = min(deadline if terminal else limit, time.monotonic() + 20)
                continue
            elif value == b'done 1':
                finished = True
                deadline = min(deadline, time.monotonic() + (20 if terminal else 15))
                continue
            elif value is None:
                if not finished:
                    raise RuntimeError('原版结算模块提前退出，未确认目标画面')
                continue
            else:
                pending = value

            if pending is None:
                continue
            # Before evaluating any worker tap/frame request, pull any newer
            # screen classifications already sitting behind it in `messages` so
            # a queued tap can never slip past a newly classified `extra:` modal.
            newer_screen = None
            while True:
                try:
                    nxt_source, nxt_value = read_message()
                except queue.Empty:
                    break
                if nxt_source == 'screen':
                    newer_screen = nxt_value
                else:
                    buffered.append((nxt_source, nxt_value))
            if newer_screen is not None:
                buffered.appendleft(('screen', newer_screen))
                continue
            if screen is None or time.monotonic() - screen[1] > .85:
                continue
            scr_captured, _, _, pixels, kind, point, frame_perf, safe_next, _ = screen
            if pending == b'frame':
                proc.stdin.write(cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR).tobytes())
            else:
                fields = pending.split()
                if len(fields) != 3 or fields[0] != b'tap':
                    raise RuntimeError('原版结算发送了未知的操作')
                x, y = map(int, fields[1:])
                if not 0 <= x < 1280 or not 0 <= y < 720:
                    raise RuntimeError('原版结算点击坐标超出游戏画面')
                orig_alt = (x, y) in ALT_TAPS
                native_choice = (kind in ('choice:再次演出', 'choice:同房续演') and point
                                 and abs(x - point[0]) <= 75 and abs(y - point[1]) <= 24)
                if kind.startswith('extra:'):
                    # On any popup/modal (especially 2-button notices like [关闭] [前往阅读]
                    # or blocked/denied modals with point=None), never let native worker
                    # tap blind center coordinates or a sibling button; let the observer
                    # tap the exact verified button center `point`.
                    send = (not finished and not orig_alt and point is not None
                            and abs(x - point[0]) <= 45 and abs(y - point[1]) <= 28)
                elif kind.startswith('wait:'):
                    send = False
                else:
                    send = not finished and not terminal and (
                        kind in ('run', 'result') or kind.startswith('next:') or native_choice
                    )
                # When worker's blind center-tap fires during result/next:
                # - On proven safe Next pages: alternate Reward (640,543) <-> Next button
                #   (sharing last_skip_at rate limit on dimmed result so observer + worker
                #   never double-tap the same pixel back-to-back).
                # - Keep strict frame_perf > last_sent_perf[0] for all page-advancing/modal
                #   taps, while letting harmless REWARD_TAP interleave cleanly on non-modal pages!
                tap_x, tap_y = x, y
                redirected_next = False
                allow_dual_redirect = False
                if send and orig_alt and safe_next is not None:
                    allow_dual_redirect = not (
                        kind == 'next:personal' and personal_unverified()
                        and scr_captured - first_popup_seen < .18
                    )
                    if worker_alt_next and allow_dual_redirect:
                        tap_x, tap_y = safe_next
                        redirected_next = True
                    else:
                        tap_x, tap_y = REWARD_TAP
                elif send and orig_alt and kind == 'result' and screen[8]:
                    tap_x, tap_y = REWARD_TAP
                # The original public replay control starts another match. Only
                # the observed non-finishing terminal choice can authorize that footer.
                if 695 <= tap_x <= 940 and 604 <= tap_y <= 683 and (finishing or (mode == 'public' and not native_choice)):
                    send = False
                    blocked_replay += 1
                # Bottom-right Next/Exit ROI (945..1200, 600..705) is shared with Exit
                # on the final event page. During continuation, never allow native taps
                # in this ROI unless the current frame is a proven safe Next page and
                # the coordinate matches safe_next.
                if (not finishing and 945 <= tap_x <= 1200 and 600 <= tap_y <= 705
                        and (safe_next is None
                             or abs(tap_x - safe_next[0]) > 24
                             or abs(tap_y - safe_next[1]) > 24)):
                    send = False
                # While personal score is still unverified, block any worker footer tap
                # (y >= 600) during the 0.18s settle window.
                if (kind == 'next:personal' and tap_y >= 600 and personal_unverified()
                        and scr_captured - first_popup_seen < .18):
                    send = False
                now_pre = time.monotonic()
                if redirected_next and kind == 'result' and now_pre - last_skip_at < .055:
                    send = False
                if send and frame_perf > last_sent_perf[0] and click((tap_x, tap_y), .012):
                    now_tap = time.monotonic()
                    last_effective_tap = now_tap
                    taps += 1
                    if orig_alt and safe_next is not None and allow_dual_redirect:
                        worker_alt_next = not redirected_next
                    if redirected_next:
                        fast_next += 1
                        last_skip_at = now_tap
                        if kind.startswith('next:'):
                            last_sent = now_tap
                            last_sent_perf[0] = time.perf_counter()
                            control = kind, point
                            if control != last_control:
                                last_progress_at = now_tap
                                last_control = control
                                runner.log('结算直点下一步 · ' + kind.split(':', 1)[1])
                    elif orig_alt:
                        alternating += 1
                    else:
                        last_progress_at = now_tap
                        last_sent = now_tap
                        last_sent_perf[0] = time.perf_counter()
                    if native_choice:
                        terminal = True
                        last_control = kind, point
                        last_sent = now_tap
                        last_sent_perf[0] = time.perf_counter()
                        last_choice_at = now_tap
                        deadline = min(deadline, now_tap + 20)
                        runner.log('原版结算去向 · ' + kind.split(':', 1)[1])
                    elif kind.startswith('extra:'):
                        last_control = kind, point
                        last_sent = now_tap
                        last_sent_perf[0] = time.perf_counter()
                        worker_alt_next = True
                else:
                    send = False
                proc.stdin.write(b'ok\n' if send else b'skip\n')
            proc.stdin.flush()
            pending = None
        _save_timeout_frame(runner, last_image)
        raise TimeoutError('结算连点结束前未观察到目标画面')
    finally:
        stopped.set()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdin.close()
        reader.join()
        observer.join()
        proc.stdout.close()
        runner.log(
            f'结算触控记录 · 双点交替（下一步 {fast_next} 次 / 奖励位 {alternating + dual_reward} 次），'
            f'原版触发 {taps} 次，去向与弹窗补点 {supplement} 次'
        )


REWARD_TAP = (640, 543)
ALT_TAPS = ((682, 420), (664, 520))
DESTINATIONS = {'home', 'live_entry', 'room_search', 'vote', 'team_room'}
