"""One compact presentation probe over exclusively our own sample windows."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import ctypes,json,os,time
from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtWidgets import QApplication,QWidget
from qt_shell import MainWindow,PAGE_KEYS
from ui.sample_backend import SampleBackend

app=QApplication([]);QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');app.setFont(QFont('Microsoft YaHei UI',10))
output=Path(sys.argv[1]);output.mkdir(parents=True,exist_ok=True)
back=QWidget();back.setWindowTitle('Qt presentation probe background');back.setStyleSheet('background:#d5d0dd');back.setGeometry(15,15,1320,900);back.show()
window=MainWindow(SampleBackend());window.resize(1100,700);window.move(25,25);window.show()
start=time.perf_counter();records=[];switches=[]
def shot(tag):
    if window.isMinimized():return
    rect=window.frameGeometry();screen=window.screen()
    image=screen.grabWindow(0,rect.x(),rect.y(),rect.width(),rect.height()).toImage()
    image.save(str(output/(tag+'.png')))
    # Sample only the center content, excluding deliberately dark sidebar/footer.
    black=total=0
    for y in range(130,image.height()-130,8):
        for x in range(270,image.width()-30,8):
            color=image.pixelColor(x,y);black+=max(color.red(),color.green(),color.blue())<16;total+=1
    records.append(dict(tag=tag,t=(time.perf_counter()-start),black_fraction=black/max(total,1)))
def switch(key):
    before=time.perf_counter();window.go(key);switches.append(dict(page=key,dispatch_ms=(time.perf_counter()-before)*1000))
def finish():
    handles=[]
    if sys.platform=='win32':
        from ctypes import wintypes
        user=ctypes.windll.user32;user.GetWindowTextW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
        user.IsWindowVisible.argtypes=[wintypes.HWND];user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
        user.IsIconic.argtypes=[wintypes.HWND];user.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        callback=ctypes.WINFUNCTYPE(ctypes.c_bool,wintypes.HWND,wintypes.LPARAM)
        def each(hwnd,param):
            pid=wintypes.DWORD();user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
            if pid.value==os.getpid() and user.IsWindowVisible(hwnd):
                text=ctypes.create_unicode_buffer(256);user.GetWindowTextW(hwnd,text,256)
                rect=wintypes.RECT();user.GetWindowRect(hwnd,ctypes.byref(rect))
                handles.append(dict(hwnd=int(hwnd),title=text.value,iconic=bool(user.IsIconic(hwnd)),rect=[rect.left,rect.top,rect.right,rect.bottom]))
            return True
        user.EnumWindows(callback(each),0)
    (output/'timing.json').write_text(json.dumps(dict(pid=os.getpid(),platform=app.platformName(),records=records,switches=switches,visible_hwnds=handles),indent=2),encoding='utf8')
    window.close();back.close();app.quit()
QTimer.singleShot(400,lambda:shot('initial'))
for i,key in enumerate(PAGE_KEYS):QTimer.singleShot(500+i*80,lambda k=key:switch(k))
QTimer.singleShot(1400,lambda:switch('charts'))
QTimer.singleShot(1500,lambda:shot('charts'))
QTimer.singleShot(1650,window.showMinimized)
QTimer.singleShot(2050,lambda:(window.showNormal(),window.raise_()))
for i,delay in enumerate((0,35,70,110,160,230,320,450,600)):
    QTimer.singleShot(2050+delay,lambda n=i:shot('restore-%02d'%n))
QTimer.singleShot(2800,lambda:switch('micro'))
QTimer.singleShot(2850,lambda:shot('switch-micro'))
QTimer.singleShot(2950,window.showMinimized)
QTimer.singleShot(3150,finish)
app.exec()
