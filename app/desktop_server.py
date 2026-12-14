"""Private desktop backend. Owns its bound socket; never reuses or stops port 8765."""
import asyncio
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import socket
import sys


def unprotect(cipher):
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = (ctypes.c_ubyte * len(cipher)).from_buffer_copy(cipher)
    incoming, outgoing = Blob(len(cipher), buffer), Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    crypt.CryptUnprotectData.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    crypt.CryptUnprotectData.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    if not crypt.CryptUnprotectData(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise OSError('Saved credentials cannot be opened by this Windows user')
    try:
        return ctypes.string_at(outgoing.data, outgoing.size)
    finally:
        ctypes.memset(outgoing.data, 0, outgoing.size)
        kernel.LocalFree(outgoing.data)


def configure():
    root = Path(__file__).resolve().parents[1]
    data = Path(os.environ.get('SITE_DESKTOP_DATA') or Path(os.environ['LOCALAPPDATA']) / 'SitePlanningWorkspacePublic/desktop')
    if not data.is_absolute() or len(os.environ.get('SITE_DESKTOP_TOKEN','')) < 32:
        raise ValueError('Launch from the native desktop executable')
    data.mkdir(parents=True, exist_ok=True)
    os.environ['SITE_DESKTOP_DATA'] = str(data)
    settings_path = data / 'desktop.json'
    settings = json.loads(settings_path.read_text('utf-8')) if settings_path.exists() else {}
    db = Path(settings.get('database_path') or data / 'projects.sqlite3')
    if not db.is_absolute():
        raise ValueError('The desktop database path must be absolute')
    os.environ['SITE_APP_DB'] = str(db)
    os.environ['SITE_HEIGHT_PROVIDER'] = 'chatgpt'
    os.environ['SITE_AI_HEIGHT_RESEARCH_ENABLED'] = '1'
    os.environ['SITE_AI_ENABLED'] = '0'
    os.environ['SITE_DESKTOP_CODEX'] = str(root / 'tools/bin/codex.exe')
    os.environ.setdefault('VWORLD_DOMAIN', settings.get('vworld_domain') or 'http://127.0.0.1:8765')
    if os.environ.get('SITE_DESKTOP_SKIP_SAVED_KEYS') != '1':
        saved = data.parent / 'api-keys.dpapi'
        if saved.is_file():
            try:
                record = json.loads(unprotect(saved.read_bytes()))
                if isinstance(record, dict) and record.get('Version') == 1:
                    for field, name in [('MapKey','VWORLD_API_KEY'), ('LawOC','KOREAN_LAW_MCP_API_KEY')]:
                        if isinstance(record.get(field),str):
                            os.environ[name] = record[field]
                    if isinstance(record.get('MapDomain'), str) and record['MapDomain'].startswith(('http://','https://')):
                        os.environ['VWORLD_DOMAIN'] = record['MapDomain']
            except (OSError, ValueError, KeyError):
                # No key material or provider responses are logged.
                pass
    return data


async def serve():
    import uvicorn
    from .main import create_app
    ready = Path(os.environ['SITE_DESKTOP_READY'])
    if not ready.is_absolute():
        raise ValueError('Invalid ready path')
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as bound:
        bound.bind(('127.0.0.1', 0))
        bound.listen(128)
        bound.setblocking(False)
        server = uvicorn.Server(uvicorn.Config(create_app(), log_config=None, access_log=False, log_level='critical'))
        task = asyncio.create_task(server.serve(sockets=[bound]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError('Backend did not start')
                await asyncio.sleep(.05)
            value = {'url':f'http://127.0.0.1:{bound.getsockname()[1]}/', 'token':os.environ['SITE_DESKTOP_TOKEN']}
            temporary = ready.with_suffix('.tmp')
            temporary.write_text(json.dumps(value), 'utf-8')
            temporary.replace(ready)
            await task
        finally:
            server.should_exit = True
            if not task.done():
                await task


if __name__ == '__main__':
    configure()
    # pythonw has no console; libraries can still write harmless diagnostics.
    if sys.stdout is None: sys.stdout = open(os.devnull, 'w')
    if sys.stderr is None: sys.stderr = open(os.devnull, 'w')
    asyncio.run(serve())
