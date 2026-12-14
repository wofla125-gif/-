"""Keep the previous bytes under their last work date before replacing a file."""
import argparse,hashlib,json,shutil
from datetime import datetime,timedelta,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SEOUL=timezone(timedelta(hours=9))

def digest_file(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def backup_before_write(path, *, root=ROOT, move=False):
    root=Path(root).resolve();source=Path(path)
    if not source.is_absolute():source=root/source
    if not source.exists():return None
    if source.is_symlink() or (hasattr(source,'is_junction') and source.is_junction()):raise ValueError('Linked source is not supported')
    source=source.resolve()
    if not source.is_relative_to(root) or source==root or source.is_relative_to(root/'백업') or source.is_relative_to(root/'.git'):
        raise ValueError('Backup source must be a working file inside the project')
    if not source.is_file():raise ValueError('Pass individual files, not directories')
    relative=source.relative_to(root);stamp=source.stat().st_mtime
    if 'data' in relative.parts and source.suffix in {'.db','.sqlite3'}:raise ValueError('Use SQLite backup API for a live database')
    digest=digest_file(source)
    date=datetime.fromtimestamp(stamp,SEOUL).strftime('%Y-%m-%d')
    target=root/'백업'/date/relative
    if target.exists() and digest_file(target)!=digest:
        target=root/'백업'/date/'추가버전'/digest[:16]/relative
    if not target.resolve().is_relative_to((root/'백업').resolve()):raise ValueError('Backup target escapes archive')
    target.parent.mkdir(parents=True,exist_ok=True)
    # Even an identical previous backup is retained; moving uses a distinct slot
    # so no source file is removed without a recoverable destination.
    if move and target.exists():
        target=root/'백업'/date/'정리이동'/datetime.now(SEOUL).strftime('%H%M%S%f')/relative
        target.parent.mkdir(parents=True,exist_ok=True)
    if move:source.replace(target)
    elif not target.exists():shutil.copy2(source,target)
    if digest_file(target)!=digest:raise IOError('Backup hash mismatch')
    return {'source':relative.as_posix(),'backup':target.relative_to(root).as_posix(),'sha256':digest,'bytes':target.stat().st_size,'original_mtime':stamp,'mode':'MOVE' if move else 'COPY'}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('paths',nargs='+');args=p.parse_args()
    print(json.dumps([backup_before_write(n) for n in args.paths],ensure_ascii=False,indent=2))
