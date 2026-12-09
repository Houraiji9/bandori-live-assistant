"""One real-backend GUI startup, without connecting or controlling a device."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import json,time
from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase,QFont
from PySide6.QtWidgets import QApplication
from qt_desktop import DesktopStartup
from qt_shell import PAGE_KEYS

app=QApplication([]);QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');app.setFont(QFont('Microsoft YaHei UI',10))
output=Path(sys.argv[1]);output.mkdir(parents=True,exist_ok=True)
startup=DesktopStartup();startup.show();begin=time.perf_counter();ticks=[];switches=[]
timer=QTimer();timer.setInterval(30)
def check():
    ticks.append(time.perf_counter()-begin)
    window=startup.main_window
    if window is None:
        if ticks[-1]>10:startup.close();app.quit()
        return
    timer.stop();window.pump()
    for key in PAGE_KEYS:
        before=time.perf_counter();window.go(key);switches.append(dict(page=key,dispatch_ms=(time.perf_counter()-before)*1000))
    window.go('perform')
    def finish():
        window.grab().save(str(output/'formal-perform.png'))
        data=dict(ready_ms=(time.perf_counter()-begin)*1000,heartbeat_ticks=ticks,
                  device_connected=window.backend.device is not None,active=window.backend.active,
                  songs=len(window.backend.search('')),switches=switches,platform=app.platformName())
        (output/'startup.json').write_text(json.dumps(data,indent=2),encoding='utf8')
        window.close();startup.close();app.quit()
    QTimer.singleShot(100,finish)
timer.timeout.connect(check);timer.start();app.exec()
