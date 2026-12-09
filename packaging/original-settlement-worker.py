"""Private CPython 3.13 host for the unmodified settlement functions."""
import os
from pathlib import Path
import sys
import threading


def main():
    base = Path(__file__).resolve().parent
    lib = base / 'lib'
    import ctypes
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    sys.path.insert(0, str(lib))
    sys._MEIPASS = str(lib)
    handles = [os.add_dll_directory(str(path)) for path in
               (lib, lib / 'PySide6', lib / 'shiboken6', lib / 'numpy.libs', lib / 'cv2')
               if path.is_dir()]
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    from app.widgets import nav_worker
    import numpy as np

    lock = threading.Lock()
    stopping = threading.Event()

    class Device:
        def screencap(self):
            with lock:
                output.write(b'frame\n')
                output.flush()
                length = 1280 * 720 * 3
                data = sys.stdin.buffer.read(length)
                if len(data) != length:
                    stopping.set()
                    raise EOFError('Frame stream closed')
                return np.frombuffer(data, dtype=np.uint8).reshape(720, 1280, 3)

        def click(self, x, y):
            with lock:
                output.write(f'tap {int(x)} {int(y)}\n'.encode('ascii'))
                output.flush()
                response = sys.stdin.buffer.readline()
                if not response:
                    stopping.set()
                    raise EOFError('Touch stream closed')
                return response == b'ok\n'

    function = {'public': nav_worker.run_settlement, 'team': nav_worker.run_settlement_team}[sys.argv[1]]
    try:
        completed = function(Device(), None, stopping.is_set)
        with lock:
            output.write(b'done 1\n' if completed else b'done 0\n')
            output.flush()
    finally:
        stopping.set()


if __name__ == '__main__':
    main()
