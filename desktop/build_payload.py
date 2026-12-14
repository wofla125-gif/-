"""Assemble a reproducible allowlisted Windows payload; never include user data."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import urllib.request
import zipfile
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / 'desktop/package/stage'
BASE = Path(sys.base_prefix)


def copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def tree(source, target, *, ignore=()):
    for path in source.rglob('*'):
        relative = path.relative_to(source)
        if path.is_file() and not set(relative.parts).intersection(ignore):
            copy(path, target / relative)


def package_stdlib(base, runtime):
    """Keep SSL and its file-relative trust policy outside the stdlib ZIP."""
    library = Path(base) / 'Lib'
    runtime = Path(runtime)
    physical = {'ssl.py'}
    ssl_source = (library / 'ssl.py').read_text(encoding='utf-8')
    certificate = 'codex-rejected-cas.pem'
    if certificate in ssl_source:
        if not (library / certificate).is_file():
            raise RuntimeError('SSL trust policy resource is missing from the source runtime')
        physical.add(certificate)
    for name in physical:
        copy(library / name, runtime / 'Lib' / name)
    with zipfile.ZipFile(runtime / 'python312.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in library.rglob('*'):
            relative = path.relative_to(library)
            if (path.is_file() and relative.as_posix() not in physical
                    and not set(relative.parts).intersection({'site-packages','test','tests','__pycache__','ensurepip','idlelib','tkinter','turtledemo'})):
                archive.write(path, relative.as_posix())
    (runtime / 'python312._pth').write_text('Lib\npython312.zip\nDLLs\nLib/site-packages\n..\nimport site\n', encoding='utf-8')


def verify_runtime_tls(runtime):
    """Use the delivered interpreter; a development-venv test cannot cover this."""
    probe = ('import ssl,httpx,pathlib; '
             'assert pathlib.Path(ssl.__file__).is_file(); '
             'c=ssl.create_default_context(); '
             'assert c.verify_mode==ssl.CERT_REQUIRED and c.check_hostname; '
             'client=httpx.Client(trust_env=False); client.close(); print("TLS_RUNTIME_OK")')
    result = subprocess.run([str(Path(runtime)/'python.exe'), '-B', '-c', probe],
                            capture_output=True, text=True, timeout=30)
    if result.returncode or 'TLS_RUNTIME_OK' not in result.stdout:
        raise RuntimeError('Packaged HTTPS initialization failed; payload not released')


def build():
    # Always start from an empty verified path. Removed code and test artifacts
    # must never survive into a later distributable through an old staging tree.
    expected = (ROOT/'desktop/package/stage').resolve()
    if STAGE.is_symlink() or (hasattr(STAGE,'is_junction') and STAGE.is_junction()) or STAGE.resolve() != expected:
        raise RuntimeError('Unsafe staging path')
    if STAGE.exists():
        stamp=datetime.now(timezone(timedelta(hours=9)))
        archive_root=(ROOT/'백업'/stamp.strftime('%Y-%m-%d')/'desktop-build').resolve()
        archive=archive_root/(stamp.strftime('%H%M%S%f')+'-stage')
        if not expected.is_relative_to(ROOT.resolve()) or not archive.resolve().is_relative_to((ROOT/'백업').resolve()):
            raise RuntimeError('Unsafe staging backup path')
        archive.parent.mkdir(parents=True,exist_ok=True)
        STAGE.rename(archive)
    STAGE.mkdir(parents=True, exist_ok=True)
    tree(ROOT / 'desktop/host/dist', STAGE)
    # Python runtime from the same pinned interpreter as the locked venv.
    for name in ['python.exe','pythonw.exe','python3.dll','python312.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt']:
        copy(BASE/name, STAGE/'runtime'/name)
    tree(BASE/'DLLs', STAGE/'runtime/DLLs', ignore={'__pycache__'})
    package_stdlib(BASE, STAGE/'runtime')
    packages = ROOT/'.venv/Lib/site-packages'
    excluded = ('pip','pytest','_pytest','iniconfig','pluggy','pygments')
    for path in packages.iterdir():
        if path.name == '__pycache__' or path.name.lower().startswith(excluded): continue
        if path.is_file():
            if path.suffix == '.pth': continue
            copy(path,STAGE/'runtime/Lib/site-packages'/path.name)
        else:
            tree(path, STAGE/'runtime/Lib/site-packages'/path.name, ignore={'__pycache__','tests','test','direct_url.json'})
    verify_runtime_tls(STAGE/'runtime')
    for path in (ROOT/'app').glob('*.py'): copy(path,STAGE/'app'/path.name)
    tree(ROOT/'app/static',STAGE/'app/static',ignore={'__pycache__'})
    for path in (ROOT/'config').glob('*.json'): copy(path, STAGE/'config'/path.name)
    tree(ROOT/'node_modules/leaflet/dist',STAGE/'node_modules/leaflet/dist')
    copy(ROOT/'node_modules/leaflet/LICENSE',STAGE/'licenses/Leaflet-LICENSE')
    for name in ['requirements.lock.txt','THIRD_PARTY_NOTICES.md']:
        copy(ROOT/name,STAGE/name)
    npm = Path(os.environ['APPDATA'])/'npm/node_modules/@openai/codex'
    meta = json.loads((npm/'package.json').read_text('utf-8'))
    binaries = list((npm/'node_modules/@openai/codex-win32-x64/vendor').rglob('codex.exe'))
    if len(binaries) != 1: raise RuntimeError('Missing official public Codex CLI')
    # Preserve the official vendor layout and companion runtimes/licenses.
    # The execution adapter still disables all local tools for legal lookup.
    tree(binaries[0].parents[1], STAGE/'tools')
    license_path=ROOT/'desktop/package/Codex-LICENSE'
    if not license_path.exists():
        with urllib.request.urlopen(f'https://raw.githubusercontent.com/openai/codex/rust-v{meta["version"]}/LICENSE',timeout=30) as response:
            license_path.write_bytes(response.read())
    copy(license_path, STAGE/'licenses/Codex-LICENSE')
    notice=ROOT/'desktop/package/Codex-NOTICE'
    if not notice.exists():
        with urllib.request.urlopen(f'https://raw.githubusercontent.com/openai/codex/rust-v{meta["version"]}/NOTICE',timeout=30) as response:
            notice.write_bytes(response.read())
    copy(notice,STAGE/'licenses/Codex-NOTICE')
    files = []
    for path in sorted(STAGE.rglob('*')):
        if not path.is_file() or path.name == 'payload-manifest.json': continue
        relative = path.relative_to(STAGE).as_posix()
        expected_proj = relative == 'runtime/Lib/site-packages/pyproj/proj_dir/share/proj/proj.db'
        if relative.startswith('data/') or any(part in {'accounts','profiles','.codex','__pycache__'} for part in path.relative_to(STAGE).parts) or path.suffix in {'.sqlite3','.dpapi'} or (path.suffix == '.db' and not expected_proj) or path.name in {'auth.json','accounts.json','desktop.json'}:
            raise RuntimeError('Non-distributable data in payload: '+relative)
        files.append({'path':relative,'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    (STAGE/'payload-manifest.json').write_text(json.dumps({'version':1,'python':sys.version.split()[0], 'codex':meta['version'],'files':files},ensure_ascii=False,indent=2),'utf-8')
    output=ROOT/'desktop/package/payload.zip'
    if output.exists():
        sys.path.insert(0,str(ROOT))
        from research.file_history import backup_before_write
        backup_before_write(output,move=True)
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for path in sorted(STAGE.rglob('*')):
            if path.is_file(): archive.write(path,path.relative_to(STAGE).as_posix())
    print(json.dumps({'zip':str(output),'files':len(files),'bytes':output.stat().st_size,'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'codex':meta['version']}))


if __name__ == '__main__': build()
