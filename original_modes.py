"""Connect the original event loops to this client's device, song library and playback."""
import base64
import json
import queue
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from original_settlement import bundled_runtime


def available(runner):
    runtime = bundled_runtime()
    return (runtime is not None and (runtime / 'mode_worker.py').is_file()
            and callable(getattr(getattr(runner, 'device', None), 'frame_fast', None))
            and callable(getattr(getattr(runner, 'vision', None), '_to_screen', None)))


def run_mode(runner, mode, selection=None):
    from engine import playback_book_for_song
    from live_sync import LivePhaseUnhealthy

    runtime = bundled_runtime()
    options = runner.o
    config = dict(mode=mode, region=options.region, diff=options.diff, song=options.song,
                  limit=options.count, room='activity' if options.versus_room == '活动歌曲' else 'free',
                  vote='confirm' if options.pick == '直接点确定' else 'random',
                  third_miss=options.third_miss,
                  finishing=bool(options.count and runner.done + 1 >= options.count))
    runner.wait()
    if mode in ('medley','mining_auto') and options.auto_restart and runner.game.recovery_surface() == 'launcher_closed':
        runner.game.launch()
        runner.wait(8)
    runner.foreground()
    command = [str(runtime/'runtime/python.exe'), '-I', '-B', '-u', '-X', 'utf8', str(runtime/'mode_worker.py')]
    directory = getattr(runner, 'run_directory', None)
    log_file = (Path(directory)/'原版演出.log').open('ab') if directory else None
    try:
        process = subprocess.Popen(command, cwd=str(runtime), stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=log_file or subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except BaseException:
        if log_file:
            log_file.close()
        raise
    messages = queue.Queue()

    def receive():
        try:
            for line in process.stdout:
                messages.put(line)
        finally:
            messages.put(None)

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    last_image = None
    restarts = 0
    settled = 0
    last_guard = 0
    last_progress = time.monotonic()
    last_status = None
    last_net_retry = 0.0
    net_retry_veto_until = 0.0
    retry_modal_active = False

    def reply(value):
        process.stdin.write(json.dumps(value, ensure_ascii=True).encode('ascii') + b'\n')
        process.stdin.flush()

    def selected(image):
        page = selection.kind(image)
        if page in ('cost', 'final', 'insufficient'):
            raise RuntimeError('结算期间出现 CP 消费页面，已停止')
        if page == 'selection' and not selection.identity(image, page):
            raise RuntimeError('已回到选曲页，但曲目或活动身份改变，已停止')
        return page == 'selection'

    try:
        if mode in ('medley', 'versus', 'f5_solo', 'f5_team') and options.auto_refill and options.region == 'cn':
            from live_boost_refill import ensure_live_boost
            ensure_live_boost(runner, require_header=(mode != 'f5_team'))
            last_progress = time.monotonic()
        runner.phase('运行原版演出流程 · ' + mode)
        reply(config)
        while True:
            runner.wait()
            try:
                line = messages.get(timeout=.12)
            except queue.Empty:
                line = b''
            now = time.monotonic()
            if now - last_progress > 240:
                raise TimeoutError('原版演出流程四分钟无阶段变化，已停止')
            if line is None:
                raise RuntimeError('原版演出模块意外退出')
            if not line:
                continue
            message = json.loads(line)
            op = message['op']
            if op in ('frame', 'tap', 'identify') and now - last_guard >= .5:
                runner.foreground()
                last_guard = now
            if op == 'frame':
                last_image = runner.frame(fast=True)
                if selection and selected(last_image):
                    return last_image
                rgb = runner.vision._prepare(last_image)
                if rgb.shape[:2] != (720, 1280):
                    raise ValueError('原版演出模板使用 16:9，请检查游戏画面校准')
                if options.region == 'cn':
                    from settlement_popups import has_modal_candidate, network_retry_popup_scan
                    if has_modal_candidate(rgb):
                        ocr_reader = runner.vision if type(runner.vision).__name__ == 'Vision' else None
                        retry_hit = network_retry_popup_scan(rgb, ocr=ocr_reader)
                        if retry_hit is not None:
                            retry_modal_active = True
                            net_retry_veto_until = max(net_retry_veto_until, now + 1.0)
                            if retry_hit[1] is not None and now - last_net_retry >= .90:
                                runner.wait()
                                runner.foreground()
                                last_guard = time.monotonic()
                                fresh_img = runner.frame(fast=True)
                                if selection and selected(fresh_img):
                                    return fresh_img
                                fresh_rgb = runner.vision._prepare(fresh_img)
                                if fresh_rgb.shape[:2] == (720, 1280):
                                    last_image, rgb = fresh_img, fresh_rgb
                                    confirmed = network_retry_popup_scan(fresh_rgb, ocr=ocr_reader)
                                    if confirmed is not None and confirmed[1] is not None:
                                        runner.wait()
                                        runner.device.tap(*runner.vision._to_screen(confirmed[1][0] / 1280, confirmed[1][1] / 720), hold_seconds=.045)
                                        last_net_retry = time.monotonic()
                                        last_progress = last_net_retry
                                        net_retry_veto_until = last_net_retry + 1.0
                                        runner.log('原版流程识别到连接失败弹窗，点击「重试」')
                                    elif confirmed is None:
                                        retry_modal_active = False
                        else:
                            retry_modal_active = False
                    else:
                        retry_modal_active = False
                process.stdin.write(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR).tobytes())
                process.stdin.flush()
            elif op == 'tap':
                x, y = message['x'], message['y']
                if not (0 <= x < 1280 and 0 <= y < 720):
                    raise ValueError('原版点击超出游戏画面')
                if retry_modal_active or now < net_retry_veto_until:
                    reply(False)
                    continue
                # Spending stays exclusively in the CP controller.
                if selection:
                    last_image = runner.frame(fast=True)
                    if selected(last_image):
                        return last_image
                runner.wait()
                runner.device.tap(*runner.vision._to_screen(x/1280, y/720), hold_seconds=.012)
                reply(True)
            elif op == 'foreground':
                if now - last_guard >= .5:
                    runner.foreground()
                    last_guard = now
                reply(True)
            elif op == 'identify':
                image = runner.frame(fast=True)
                ready = runner.vision.recognize_coop_preparation(image)
                if ready:
                    sid = ready['song_id']
                else:
                    found = runner.vision.song(image)
                    sid = found[0] if found else None
                if sid:
                    book = playback_book_for_song(runner.book, sid, options.diff)
                    events = book.events(sid, options.diff)
                    if not events:
                        raise ValueError('已识别歌曲缺少所选难度谱面')
                    runner._prepared_public_score = ((sid, options.diff), book, events)
                reply(sid)
            elif op == 'play':
                runner.original_medley_slot = message['slot']
                previous_detector = getattr(runner, 'activity_failure_detector', None)
                if mode == 'medley' and 'hp' in message:
                    hp = message['hp']
                    tpl = cv2.imdecode(np.frombuffer(base64.b64decode(hp['png']), np.uint8), cv2.IMREAD_COLOR)
                    x, y, w, h = hp['roi']
                    def medley_loss(picture):
                        pixels = runner.vision._prepare(picture)[y:y+h, x:x+w]
                        scores = cv2.matchTemplate(cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR), tpl, cv2.TM_CCOEFF_NORMED)
                        return float(scores.max()) >= .7
                    runner.activity_failure_detector = medley_loss
                try:
                    runner.play(message['song'])
                except (LivePhaseUnhealthy, TimeoutError):
                    if mode not in ('medley','mining_auto'):
                        raise
                    reply('interrupted')
                else:
                    reply('done')
                finally:
                    runner.activity_failure_detector = previous_detector
                last_progress = time.monotonic()
            elif op == 'status':
                if message['text'] != last_status:
                    runner.phase(message['text'])
                    last_progress = now
                    last_status = message['text']
                reply(True)
            elif op == 'recover':
                if not options.auto_restart or mode not in ('medley','mining_auto') or restarts >= 2:
                    raise RuntimeError('组曲恢复停止 · '+message['reason'])
                surface = runner.game.recovery_surface()
                if surface == 'game':
                    runner.game.restart()
                elif surface == 'launcher_closed':
                    runner.game.launch()
                else:
                    raise RuntimeError('恢复时游戏前台状态改变')
                restarts += 1
                runner.wait(8)
                last_progress = time.monotonic()
                reply(True)
            elif op == 'settled':
                settled += 1
                runner.done += 1
                last_progress = now
                runner.log('已完成 %d %s' % (runner.done, '轮组曲' if mode == 'medley' else '首'))
                if (mode in ('medley', 'versus', 'f5_solo', 'f5_team')
                        and options.auto_refill and options.region == 'cn'
                        and not (options.count and settled >= options.count)):
                    from live_boost_refill import ensure_live_boost
                    ensure_live_boost(runner, require_header=(mode != 'f5_team'))
                    last_progress = time.monotonic()
                reply(True)
            elif op == 'terminal_choice' and mode in ('jp_public','jp_team') and config['finishing']:
                runner.log('日服本次首数已到，结算已连点至续演选择，请在游戏中选择去向')
                return last_image
            elif op == 'done':
                if mode == 'mining_auto' and message.get('reason') == 'done_all':
                    runner.log('原版已确认当前歌单全部完成')
                    return last_image
                if selection:
                    last_image = runner.frame(fast=True)
                    if not selected(last_image):
                        raise RuntimeError('未确认回到本次挑战的选曲页')
                elif mode not in ('cp','mining','jp_public','jp_team') and settled != options.count:
                    raise RuntimeError('本次回房记录与设定次数不一致')
                return last_image
            elif op in ('error','fault'):
                raise RuntimeError('原版演出流程 · ' + message['message'])
            else:
                raise ValueError('未知的原版演出请求 · ' + op)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        reader.join(2)
        process.stdin.close()
        process.stdout.close()
        if log_file:
            log_file.close()
        runner.__dict__.pop('original_medley_slot', None)
        runner.device.release()

