"""Persistent, serialized refill transactions for the CN account used by this data directory."""
from contextlib import contextmanager
import json
import os
from pathlib import Path

from product_updates import _atomic_json


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


@contextmanager
def refill_lock(root):
    if root is None:
        yield
        return
    root.mkdir(parents=True, exist_ok=True)
    with (root / '补火核对.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('另一个任务正在操作补火记录，请在它结束后核对') from exc
        yield


class RefillJournal:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.path = self.root / '补火核对.json'
        self.state = _read(self.path) if self.path.is_file() else {'pending': []}
        # The user can roll back to a build which only writes per-run ledgers.
        # Check on each spend, even after the first migration.
        tracked = {entry['file'] for entry in self.state['pending']}
        changed = False
        from screenshot_cleanup import RECORD_FOLDERS
        for folder in sorted(RECORD_FOLDERS):
            for file in sorted((self.root / folder).glob('*/补火记录.json')):
                if file.relative_to(self.root).as_posix() in tracked:
                    continue
                pending = _read(file).get('pending')
                if pending:
                    self.add(file, pending, save=False)
                    changed = True
        if changed:
            self.save()

    def save(self):
        _atomic_json(self.path, self.state)

    def add(self, file, payment, save=True):
        rel = file.resolve().relative_to(self.root).as_posix() if file else None
        self.state['pending'].append({'file': rel, 'payment': dict(payment)})
        if save:
            self.save()

    def ledger(self, entry):
        if not entry['file']:
            return None
        file = (self.root / entry['file']).resolve()
        if self.root not in file.parents or file.name != '补火记录.json':
            raise ValueError('补火记录路径无效')
        return file

    def completed(self):
        self.state['pending'].pop(0)
        self.save()

    def check(self):
        while self.state['pending']:
            entry = self.state['pending'][0]
            file = self.ledger(entry)
            token = entry['payment'].get('token')
            if file and file.exists() and token:
                data = _read(file)
                if any(t.get('token') == token for t in data.get('transactions', [])):
                    self.completed()
                    continue
            raise RuntimeError('还有一笔补火待核对，请先在「演出控制 → 核对补火」中核实消费')


def apply_payment(data, payment, after):
    import time
    entry = dict(payment, after=after, confirmed_at=time.strftime('%Y-%m-%d %H:%M:%S'))
    data['transactions'].append(entry)
    data['boost'] += entry['boost']
    key = {'小火罐': 'small_cans', '大火罐': 'large_cans', '100星石': 'stars'}[entry['method']]
    data[key] += entry['units'] * (100 if key == 'stars' else 1)
    data['pending'] = None


def pending_payment(root):
    with refill_lock(root):
        journal = RefillJournal(root)
        return next(iter(journal.state['pending']), None)


def reconcile_payment(root, selected, received):
    with refill_lock(root):
        journal = RefillJournal(root)
        if not journal.state['pending'] or journal.state['pending'][0] != selected:
            raise RuntimeError('待核对记录已经变化，请重新打开核对')
        file = journal.ledger(selected)
        if file and file.exists():
            data = _read(file)
            payment = selected['payment']
            if data.get('pending') == payment:
                if received:
                    apply_payment(data, dict(payment, manually_verified=True), None)
                else:
                    data['pending'] = None
                _atomic_json(file, data)
            elif data.get('pending'):
                raise ValueError('原局待核对记录已经变化')
            summary = file.with_name('summary.json')
            if summary.is_file():
                saved = _read(summary)
                saved['refill'] = data
                _atomic_json(summary, saved)
        journal.state['last_review'] = dict(selected, received=received)
        journal.completed()
