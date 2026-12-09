"""Explicitly authorized, isolated Qt button-path recognition check.

Without --execute-authorized this only prints readiness. Never starts gameplay,
launches/switches applications, sends touches, or alters production settings.
"""
import argparse,hashlib,json,sys,time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--execute-authorized',action='store_true')
    parser.add_argument('--verify-ui-sync',action='store_true')
    args=parser.parse_args()
    if not args.execute_authorized:
        print('Prepared only. Await explicit authorization before running the Qt/device check.');return 0
    from PySide6.QtCore import Qt,QTimer
    from PySide6.QtWidgets import QApplication
    from qt_shell import MainWindow,QtScheduler
    import ui_backend as module
    original_settings=module.SETTINGS
    def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    original_hash=digest(original_settings)
    output=ROOT/'验证'/'Qt正式识曲链路'/time.strftime('%Y%m%d-%H%M%S')
    output.mkdir(parents=True)
    module.LOCAL=output;module.SETTINGS=output/'settings.json'
    # Explicit read-only transport choice, no optional SDK/minitouch session.
    module.SETTINGS.write_text(json.dumps(dict(region='cn',source='MuMu 模拟器',backend='scrcpy',song=1,diff='expert')),encoding='utf-8')
    app=QApplication.instance() or QApplication([])
    scheduler=QtScheduler();backend=module.DesktopBackend(scheduler)
    window=MainWindow(backend,scheduler,page='device')
    window.setWindowTitle('Qt识曲独立核验 · 不操作演出')
    window.setAttribute(Qt.WA_ShowWithoutActivating,True);window.resize(1100,700);window.show()
    record={'started':time.strftime('%Y-%m-%d %H:%M:%S'),'serial':'emulator-5554',
        'expected':{'song':283,'difficulty':'expert'},'isolated_output':str(output),
        'production_settings_sha256_before':original_hash,'actions':[],'status':'running'}
    state={'stage':'initial','since':time.monotonic(),'closing':False}
    def mark(stage):
        state.update(stage=stage,since=time.monotonic())
        record['actions'].append({'stage':stage,'time':time.strftime('%Y-%m-%d %H:%M:%S'),'qpc':time.perf_counter()})
    def save():
        record['production_settings_sha256_after']=digest(original_settings)
        record['production_settings_unchanged']=record['production_settings_sha256_after']==original_hash
        record['logs']=[{'time':e.time,'level':e.level,'text':e.text} for e in window.store.logs]
        (output/'evidence.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    def finish(error=None):
        record['status']='failed' if error else 'passed'
        if error:record['error']=str(error)
        save();mark('disconnect_requested')
        window.nav['device'].click()
        if not backend.active and backend.device is not None:window.pages['device'].disconnect_btn.click()
    def tick():
        try:
            stage=state['stage']
            if stage=='initial':
                window.pages['device'].scan.click();mark('scanning')
            elif stage=='scanning' and not backend.active:
                if not any(d.serial=='emulator-5554' for d in window.store.device.scanned):raise RuntimeError('verified emulator-5554 absent from scan')
                page=window.pages['device'];page.manual.setText('emulator-5554');page.connect_btn.click();mark('connecting')
            elif stage=='connecting' and not backend.active:
                d=window.store.device
                if not d.connected or not d.device or d.device.serial!='emulator-5554':raise RuntimeError('selected device connection failed')
                if d.game!='foreground' or d.game_region!='cn':raise RuntimeError('selected CN game is not the current foreground')
                record['foreground']={'state':d.game,'region':d.game_region,'package':backend.game.package}
                # Parent confirms the visible selection page before this run.
                # Save the frame returned by the *normal* recognition transport
                # call, including when recognizer rejects it; no pre-recognition.
                if window.store.frame is not None:window.store.frame.save(output/'connected-selection.png')
                original_frame=backend.device.frame
                def evidence_frame():
                    image=original_frame()
                    image.save(output/'last-read-frame.png')
                    return image
                backend.device.frame=evidence_frame
                window.nav['charts'].click();window.pages['charts'].recognize.click();mark('recognizing')
            elif stage=='recognizing' and not backend.active:
                mark('waiting_qt_refresh')
            elif stage=='waiting_qt_refresh' and time.monotonic()-state['since']>=.2:
                chart=backend.selected_chart
                window.pump();window.pages['charts'].refresh()
                page=window.pages['charts'];row=page.songs.currentRow()
                record['qt_chart_browser']={'song':page.song.id if page.song else None,
                    'difficulty':page.difficulties.currentData(),'heading':page.heading.text(),
                    'row_song':page.results[row].id if 0<=row<len(page.results) else None,
                    'footer':window.status.text()}
                window.grab().save(str(output/'qt-after-recognition.png'))
                if args.verify_ui_sync:
                    shown=record['qt_chart_browser']
                    if shown['song']!=283 or shown['row_song']!=283 or shown['difficulty']!='expert' or '#283' not in shown['heading']:
                        raise RuntimeError('Qt browser selection/title/difficulty did not follow #283 EXPERT')
                if chart is None or chart.song.id!=283 or chart.diff!='expert':raise RuntimeError('recognition did not return #283 EXPERT')
                record['recognized']={'song':chart.song.id,'difficulty':chart.diff,'title':chart.song.title,'time':time.strftime('%Y-%m-%d %H:%M:%S')}
                window.grab().save(str(output/'qt-recognized.png'))
                if window.store.frame is not None:window.store.frame.save(output/'recognized-selection.png')
                finish()
            elif stage=='disconnect_requested' and not backend.active:
                if backend.device is not None:
                    window.pages['device'].disconnect_btn.click();return
                record['disconnected']=True;record['ended']=time.strftime('%Y-%m-%d %H:%M:%S');save()
                state['closing']=True;timer.stop();window.close()
            if time.monotonic()-state['since']>90 and not state['closing']:
                if stage=='disconnect_requested':
                    record['cleanup_error']='device worker still active';save();timer.stop();window.close()
                else:finish('stage timed out: '+stage)
        except Exception as exc:
            if state['stage']=='disconnect_requested':record['cleanup_error']=str(exc);save();timer.stop();window.close()
            else:finish(exc)
    timer=QTimer();timer.timeout.connect(tick);timer.start(100)
    result=app.exec();save();print(str(output));return 0 if record['status']=='passed' and record.get('disconnected') and record.get('production_settings_unchanged') else 1


if __name__=='__main__':raise SystemExit(main())
