"""Own opaque preview windows only: screen presentation sequence, never a device.

Run: .venv\Scripts\python.exe tools/ui_presentation_probe.py OUTPUT_DIR
An opaque owned backdrop ensures minimize frames never capture other programs.
"""
import json
import sys
import threading
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import tkinter as tk
from PIL import ImageGrab, Image
from ui.app import App
from ui.sample_backend import SampleBackend


def main():
    out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
    root=tk.Tk();root.withdraw()
    backend=SampleBackend();app=App(root,backend,page='perform')
    root.title('呈现验收 · 独立示例窗口')
    backdrop=tk.Toplevel(root);backdrop.title('呈现验收背景 · 不连接设备')
    backdrop.configure(bg='#213147');backdrop.geometry('1260x870+10+20')
    backdrop.attributes('-topmost',True)
    root.geometry('1180x780+35+70');root.attributes('-topmost',True)
    root.deiconify();root.update();backdrop.lower(root)
    print('own opaque windows mapped',flush=True)
    bbox=(backdrop.winfo_rootx(),backdrop.winfo_rooty(),backdrop.winfo_rootx()+1260,backdrop.winfo_rooty()+870)
    frames=[];events=[];stop=threading.Event();origin=time.perf_counter()
    def record():
        while not stop.is_set():
            before=time.perf_counter()
            image=ImageGrab.grab(bbox=bbox,all_screens=True).resize((840,580),Image.Resampling.BILINEAR)
            frames.append((time.perf_counter()-origin,before-origin,image))
            stop.wait(max(0,.016-(time.perf_counter()-before)))
    thread=threading.Thread(target=record,name='own-window-presentation');thread.start()
    steps=[('page:charts',lambda:app.show('charts')),
           ('page:results',lambda:app.show('results')),
           ('page:micro',lambda:app.show('micro')),
           ('page:settings',lambda:app.show('settings')),
           ('page:perform',lambda:app.show('perform')),
           ('minimize',root.iconify),('restore',root.deiconify),
           ('page:charts-warm',lambda:app.show('charts')),
           ('page:perform-warm',lambda:app.show('perform'))]
    compact='--compact' in sys.argv
    if compact:
        steps=[('page:charts',lambda:app.show('charts')),('page:perform',lambda:app.show('perform')),
               ('minimize',root.iconify),('restore',root.deiconify),('page:charts-warm',lambda:app.show('charts'))]
    def step(i=0):
        if i==len(steps):root.after(500,finish);return
        name,action=steps[i];started=time.perf_counter();action()
        events.append({'name':name,'start':started-origin,'callback_ms':(time.perf_counter()-started)*1000})
        print(name,events[-1]['callback_ms'],'callback completed',flush=True)
        root.after(650 if name=='restore' else 350 if compact else 600,lambda:step(i+1))
    def finish():
        stop.set();thread.join(2)
        backend.shutdown()
        # Remove topmost only from our two test windows, then close our root.
        root.attributes('-topmost',False);backdrop.attributes('-topmost',False)
        app.close()
    def failed(*exc):
        import traceback
        traceback.print_exception(*exc)
        root.after_idle(finish)
    root.report_callback_exception=failed
    root.protocol('WM_DELETE_WINDOW',finish)
    root.after(600,step)
    try:root.mainloop()
    finally:
        stop.set();thread.join(2)
    paths=[]
    retained=set(range(len(frames)))
    if compact:
        retained=set()
        for event in events:
            for delta in (-.04,.02,.12,.28,.45,.60):
                retained.add(min(range(len(frames)),key=lambda i:abs(frames[i][0]-event['start']-delta)))
    for i,(stamp,before,im) in enumerate(frames):
        name='%04d-%08.3f.png'%(i,stamp)
        if i in retained:im.save(out/name)
        histogram=im.convert('L').resize((64,64),Image.Resampling.NEAREST).histogram()
        paths.append({'file':name if i in retained else None,'time':stamp,'capture_start':before,'black_fraction':sum(histogram[:8])/4096})
    durations=[max(20,round((frames[i+1][0]-f[0])*1000)) if i+1<len(frames) else 100 for i,f in enumerate(frames)]
    if frames and '--no-gif' not in sys.argv:frames[0][2].save(out/'presentation.gif',save_all=True,append_images=[f[2] for f in frames[1:]],duration=durations,loop=0)
    result={'kind':'actual screen frames of two own opaque preview windows; no device',
            'events':events,'frames':paths,'size':[840,580],
            'client_frame_presented':getattr(root,'_client_frame_presented',None)}
    (out/'timing.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'frames':len(frames),'events':events,'output':str(out.resolve())},ensure_ascii=False))


if __name__=='__main__':main()
