"""Run a clean PyInstaller build, with one isolated retry for analyzer faults."""
from collections import deque
import os
from pathlib import Path
import subprocess
import sys


def transient_analysis_error(code, tail):
    # Windows native faults. Cancellation and ordinary non-zero exits propagate.
    if (code & 0xffffffff) in (0xc0000005, 0xc0000374, 0xc0000409):
        return True
    if code != 1:
        return False
    text = ''.join(tail).replace('\\', '/')
    error = text.rstrip().split('\n')[-1].strip()
    if 'modulegraph/util.py' in text:
        if error in ("AttributeError: 'str' object has no attribute 'opname'",
                     "TypeError: 'Instruction' object is not iterable"):
            return True
    if 'modulegraph_wordcode.py' in text:
        if error.startswith(('ValueError: Incomplete instruction stream in ',
                             'ValueError: Unexpected instruction at ')):
            return True
    return ('pefile.py' in text and
            error == "AttributeError: 'bool' object has no attribute 'VirtualAddress_adj'")


def run_attempt(output, work, spec):
    env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work / 'cache'))
    args = [sys.executable, '-X', 'faulthandler', '-m', 'PyInstaller', '--clean',
            '--noconfirm', '--workpath', str(work / 'work'), '--distpath', str(output), str(spec)]
    tail = deque(maxlen=100)
    analyzing = False
    with subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        for raw in child.stdout:
            sys.stdout.buffer.write(raw)
            sys.stdout.buffer.flush()
            line = raw.decode('utf-8', errors='replace')
            tail.append(line)
            if 'INFO: Running Analysis ' in line:
                analyzing = True
            elif 'INFO: checking PYZ' in line:
                analyzing = False
        code = child.wait()
    return code, analyzing and transient_analysis_error(code, tail)


def build(output, work, spec):
    code, retry = run_attempt(output, work / 'first', spec)
    if code and retry:
        print(f'PyInstaller dependency analysis failed (0x{code & 0xffffffff:08X}). '
              'Retrying once with a new process, work directory and cache.', flush=True)
        code, _ = run_attempt(output, work / 'retry', spec)
    return code


if __name__ == '__main__':
    status = build(*(Path(arg) for arg in sys.argv[1:]))
    sys.exit(status - 2**32 if status > 0x7fffffff else status)
