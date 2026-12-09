"""Explicit manual cleanup of settled round images. Never scans arbitrary trees."""
import hashlib
import json
import time
from pathlib import Path

RECORD_FOLDERS={'演出记录','活动演出','挑战演出','连续清CP','连续全P排练'}


def read(path):
    try:
        value=json.loads(path.read_text(encoding='utf-8-sig'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


def safe(path,root):
    path,root=Path(path),Path(root).resolve()
    try:
        resolved=path.resolve()
        resolved.relative_to(root)
        return not any(p.is_symlink() or bool(getattr(p.stat(),'st_file_attributes',0)&0x400)
                       for p in [path,*path.parents] if p!=root and root in p.parents)
    except (OSError,ValueError):return False


def preview(root,session=None,days=0):
    root=Path(root).resolve()
    if days not in (0,7,30):raise ValueError('清理范围无效')
    target=Path(session).resolve() if session else None
    if target is not None and (not safe(target,root) or target.parent.parent!=root):raise ValueError('记录目录不在本地数据内')
    result=dict(files=[],protected=0,bytes=0,total_bytes=0,days=days,session=str(target) if target else None)
    cutoff=time.time()-days*86400
    pending_dirs=_pending_refill_dirs(root)
    for summary_path in root.glob('*/*/summary.json'):
        directory=summary_path.parent
        if directory.parent.name not in RECORD_FOLDERS:continue
        if target is not None and directory!=target:continue
        if not safe(directory,root) or not safe(summary_path,root):continue
        summary=read(summary_path)
        clean_session=(summary.get('status') in ('done','goal_reached','complete','completed','stopped','cancelled','insufficient_cp')
                       and not _pending_refill(directory,summary,pending_dirs))
        seen=set()
        for record in sorted(_round_records(directory)):
            if not safe(record,root):continue
            data=read(record)
            path=record.with_suffix('.png')
            if not path.is_file():path=Path(data.get('path') or directory/'missing')
            if path in seen or path.parent!=directory or path.suffix.lower()!='.png' or not path.is_file() or not safe(path,root):continue
            seen.add(path)
            stat=path.stat();result['total_bytes']+=stat.st_size
            eligible=(clean_session and type(data.get('ap')) is bool and not data.get('failure')
                and data.get('status') not in ('round_failed','failed','interrupted','unread')
                and data.get('result_verified') is not False and data.get('balance_reconciled') is not False)
            if any(summary.get(k) for k in ('pending','pending_round','start_uncertain','resume_required')):
                eligible=eligible and type(data.get('round')) is int and type(summary.get('rounds')) is int and data['round']<=summary['rounds'] and data['round']!=summary.get('pending_round')
            if not eligible:
                result['protected']+=1
                continue
            if days and stat.st_mtime>cutoff:continue
            result['files'].append(dict(path=str(path),record=str(record),bytes=stat.st_size,
                mtime_ns=stat.st_mtime_ns,created_at=data.get('created_at',stat.st_mtime),
                record_hash=hashlib.sha256(record.read_bytes()).hexdigest(),
                summary_hash=hashlib.sha256(summary_path.read_bytes()).hexdigest()))
            result['bytes']+=stat.st_size
    return result


def clean(root,plan):
    # Recheck the same whitelist immediately before each removal. Changed or
    # newly created screenshots are never silently added to an approved plan.
    from refill_journal import refill_lock
    root=Path(root).resolve()
    with refill_lock(root):
        return _clean_screenshots(root,plan)


def _clean_screenshots(root,plan):
    current=preview(root,plan.get('session'),plan.get('days',0))
    allowed={row['path']:row for row in current['files']}
    deleted=freed=0;errors=[]
    for row in plan.get('files',[]):
        if allowed.get(row.get('path'))!=row:
            errors.append('已变化，跳过：'+str(row.get('path')));continue
        path,record=Path(row['path']),Path(row['record'])
        try:
            data=read(record)
            data.setdefault('created_at',row['created_at'])
            # Preserve timestamps before unlinking; other judgment fields stay intact.
            temp=record.with_suffix('.json.cleanup-tmp')
            temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
            temp.replace(record)
            if not safe(path,root) or path.stat().st_mtime_ns!=row['mtime_ns'] or path.stat().st_size!=row['bytes']:
                raise ValueError('截图已变化')
            path.unlink()
            deleted+=1;freed+=row['bytes']
        except (OSError,ValueError) as exc:errors.append(str(path)+'：'+str(exc))
    return dict(deleted=deleted,bytes=freed,errors=errors)


def size_text(value):
    return ('%.1f MB'%(value/1024**2)) if value>=1024**2 else ('%.1f KB'%(value/1024))


def _session_mtime_ns(directory):
    summary=directory/'summary.json'
    try:
        if summary.is_file():return summary.stat().st_mtime_ns
        return directory.stat().st_mtime_ns
    except OSError:return 0


def _pending_refill_dirs(root):
    journal=root/'补火核对.json'
    if not journal.exists():
        return set()
    entries=read(journal).get('pending')
    if not isinstance(entries,list):
        raise ValueError('无法读取补火核对记录，暂不能清理历史')
    pending=set()
    for entry in entries:
        if not isinstance(entry,dict) or 'file' not in entry:
            raise ValueError('待核对补火记录格式异常')
        file=entry['file']
        if file is None:
            # RefillJournal.add uses None when the payment has no run ledger.
            # The payment stays in the root journal, outside cleanup targets.
            continue
        if not isinstance(file,str) or not file:
            raise ValueError('待核对补火记录路径无效')
        path=(root/file).resolve()
        if path.name!='补火记录.json' or root not in path.parents:
            raise ValueError('待核对补火记录路径无效')
        pending.add(path.parent)
    return pending


def _pending_refill(directory,summary,pending_dirs):
    if directory in pending_dirs:
        return True
    ledger=directory/'补火记录.json'
    if ledger.exists():
        payment=read(ledger)
        if not payment or payment.get('pending'):
            return True
    refill=summary.get('refill')
    return refill is not None and (not isinstance(refill,dict) or bool(refill.get('pending')))


def _round_records(directory):
    return set(directory.glob('round-*-result.json'))|set(directory.glob('round_*.json'))


def _unsettled(directory,summary,pending_dirs):
    if (not summary or summary.get('status') in ('running','starting','paused','interrupted')
            or (directory/'.resume.lock').exists()
            or any(summary.get(key) for key in ('pending','pending_round','start_uncertain','resume_required'))
            or _pending_refill(directory,summary,pending_dirs)):
        return True
    if directory.parent.name in ('活动演出','挑战演出','连续清CP') or 'spent' in summary or 'submitted_starts' in summary:
        rounds=summary.get('rounds',0)
        cost=summary.get('cost')
        spent=summary.get('spent',0)
        starts=summary.get('submitted_starts',0)
        if any(type(n) is not int or n<0 for n in (rounds,spent,starts)) or starts>rounds:
            return True
        if cost is None and 'cost' not in summary:
            if spent:
                return True
        elif type(cost) is not int or cost<=0 or spent>rounds*cost:
            return True
    for path in _round_records(directory):
        record=read(path)
        if not record or record.get('balance_reconciled') is False:
            return True
    return False


def preview_records(root,session=None,days=0,keep_recent=0):
    """Preview whole history session directories (with all screenshots and logs) for manual deletion."""
    root=Path(root).resolve()
    if days not in (0,7,30):raise ValueError('清理范围无效')
    if type(keep_recent) is not int or keep_recent<0:raise ValueError('保留数量无效')
    target=Path(session).resolve() if session else None
    if target is not None and (not safe(target,root) or target.parent.parent!=root or target.parent.name not in RECORD_FOLDERS):
        raise ValueError('记录目录不在本地数据内')
    entries=[]
    for folder_name in sorted(RECORD_FOLDERS):
        category=root/folder_name
        if not category.is_dir() or not safe(category,root):continue
        for directory in category.iterdir():
            if not directory.is_dir() or not safe(directory,root):continue
            if target is not None and directory.resolve()!=target:continue
            entries.append((_session_mtime_ns(directory),folder_name,directory))
    entries.sort(key=lambda item:item[0],reverse=True)
    cutoff_ns=int((time.time()-days*86400)*1e9) if days else 0
    pending_dirs=_pending_refill_dirs(root)
    sessions=[];total_bytes=0;clean_bytes=0;total_files=0;total_images=0
    for index,(mtime_ns,folder_name,directory) in enumerate(entries):
        dir_bytes=0;file_count=0;image_count=0;unsafe=False
        try:
            for item in directory.rglob('*'):
                if not safe(item,root):unsafe=True;break
                if item.is_file():
                    file_count+=1
                    dir_bytes+=item.stat().st_size
                    if item.suffix.lower()=='.png':image_count+=1
        except OSError:
            continue
        if unsafe:continue
        total_bytes+=dir_bytes
        if target is None and keep_recent and index<keep_recent:continue
        if days and mtime_ns>cutoff_ns:continue
        summary=read(directory/'summary.json')
        if _unsettled(directory,summary,pending_dirs):continue
        rounds=summary.get('rounds')
        if type(rounds) is not int:
            rounds=len(_round_records(directory))
        sessions.append(dict(
            path=str(directory.resolve()),
            category=folder_name,
            name=directory.name,
            rounds=rounds,
            files=file_count,
            images=image_count,
            bytes=dir_bytes,
            mtime_ns=mtime_ns,
        ))
        clean_bytes+=dir_bytes;total_files+=file_count;total_images+=image_count
    return dict(sessions=sessions,bytes=clean_bytes,total_bytes=total_bytes,
                files=total_files,images=total_images,days=days,
                keep_recent=keep_recent,session=str(target) if target else None)


def clean_records(root,plan):
    """Remove only the explicitly previewed record directories inside RECORD_FOLDERS."""
    import shutil
    from refill_journal import refill_lock
    root=Path(root).resolve()
    current=preview_records(root,plan.get('session'),plan.get('days',0),plan.get('keep_recent',0))
    allowed={row['path']:row for row in current['sessions']}
    deleted_sessions=deleted_files=freed=0;errors=[]
    for row in plan.get('sessions',[]):
        path_str=row.get('path')
        if allowed.get(path_str)!=row:
            errors.append('已变化，跳过：'+str(path_str));continue
        directory=Path(path_str)
        if not directory.is_dir() or directory.parent.parent.resolve()!=root or directory.parent.name not in RECORD_FOLDERS or not safe(directory,root):
            errors.append('路径无效，跳过：'+str(path_str));continue
        try:
            with refill_lock(root):
                for item in directory.rglob('*'):
                    if not safe(item,root):raise ValueError('包含受限链接或越界路径')
                if _unsettled(directory,read(directory/'summary.json'),_pending_refill_dirs(root)):
                    raise ValueError('仍有消费待核对')
                shutil.rmtree(directory)
            deleted_sessions+=1;deleted_files+=row['files'];freed+=row['bytes']
        except (OSError,ValueError,RuntimeError) as exc:
            errors.append(directory.name+'：'+str(exc))
    return dict(deleted_sessions=deleted_sessions,deleted_files=deleted_files,bytes=freed,errors=errors)
