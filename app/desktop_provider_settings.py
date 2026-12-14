"""Native desktop provider settings, with a shared per-user encrypted key store."""
import ctypes
from ctypes import wintypes
import hmac
import json
import os
from pathlib import Path
import tempfile
from threading import RLock
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request

from .desktop_server import unprotect


DEFAULT_DOMAIN = 'http://127.0.0.1:8765'


def protect(plain):
    """Windows DPAPI CurrentUser, with all native temporary buffers cleared."""
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = (ctypes.c_ubyte * len(plain)).from_buffer_copy(plain)
    incoming, outgoing = Blob(len(plain), buffer), Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    crypt.CryptProtectData.argtypes = [ctypes.POINTER(Blob), wintypes.LPCWSTR, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    crypt.CryptProtectData.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    try:
        # CRYPTPROTECT_UI_FORBIDDEN; deliberately no LOCAL_MACHINE scope flag.
        if not crypt.CryptProtectData(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
            raise OSError('Windows credential protection failed')
        return ctypes.string_at(outgoing.data, outgoing.size)
    finally:
        ctypes.memset(buffer, 0, len(plain))
        if outgoing.data:
            ctypes.memset(outgoing.data, 0, outgoing.size)
            kernel.LocalFree(outgoing.data)


def _domain(value):
    if not isinstance(value, str) or not value or len(value) > 2048 or any(ord(c) < 33 for c in value):
        raise ValueError()
    url = urlsplit(value)
    if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError()
    # Accessing port also validates malformed/non-numeric/out-of-range ports.
    url.port
    return value.rstrip('/')


def _patch(raw):
    allowed = {'map_key', 'law_key', 'delete_map_key', 'delete_law_key', 'domain'}
    if not isinstance(raw, dict) or set(raw) - allowed:
        raise ValueError()
    for name in ('delete_map_key', 'delete_law_key'):
        if name in raw and not isinstance(raw[name], bool):
            raise ValueError()
    values = {}
    for name in ('map_key', 'law_key'):
        value = raw.get(name)
        if value is not None:
            if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value):
                raise ValueError()
            value = value.strip() or None
        if value and raw.get('delete_' + name):
            raise ValueError()
        values[name] = value
    values.update(delete_map_key=raw.get('delete_map_key', False), delete_law_key=raw.get('delete_law_key', False),
                  domain=_domain(raw['domain']) if raw.get('domain') is not None else None)
    return values


class ProviderSettingsStore:
    def __init__(self, path, get_settings, apply_settings, protect_data=protect, unprotect_data=unprotect):
        self.path = Path(path)
        if not self.path.is_absolute():
            raise ValueError('An absolute credential-store path is required')
        self.get_settings, self.apply_settings = get_settings, apply_settings
        self.protect_data, self.unprotect_data = protect_data, unprotect_data
        self.lock = RLock()

    def _current(self):
        values = self.get_settings()
        return {'map_key': values.get('map_key') or '', 'law_key': values.get('law_key') or '',
                'domain': values.get('domain') or DEFAULT_DOMAIN}

    def view(self):
        with self.lock:
            current = self._current()
            return {'map_configured': bool(current['map_key']), 'law_configured': bool(current['law_key']),
                    'domain': current['domain']}

    def _read(self):
        if not self.path.exists():
            return None
        try:
            if self.path.stat().st_size > 65536:
                raise ValueError()
            cipher = self.path.read_bytes()
            record = json.loads(self.unprotect_data(cipher))
            if (not isinstance(record, dict) or record.get('Version') != 1
                    or not all(isinstance(record.get(name), str) for name in ('MapKey', 'LawOC'))):
                raise ValueError()
            return cipher
        except Exception:
            raise HTTPException(409, '저장한 인증값을 열지 못했습니다. 기존 저장 파일은 보존했습니다.') from None

    def _write(self, cipher):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix='.api-keys-', suffix='.tmp', dir=self.path.parent)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(cipher)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def update(self, patch):
        with self.lock:
            previous = self._read()
            original = self._current()
            current = dict(original)
            for name in ('map_key', 'law_key'):
                if patch['delete_' + name]:
                    current[name] = ''
                elif patch[name] is not None:
                    current[name] = patch[name]
            if patch['domain'] is not None:
                current['domain'] = patch['domain']
            plain = bytearray(json.dumps({'Version': 1, 'MapKey': current['map_key'], 'LawOC': current['law_key'],
                                         'MapDomain': current['domain']}, ensure_ascii=False).encode('utf-8'))
            try:
                cipher = self.protect_data(plain)
                if not isinstance(cipher, bytes) or not cipher:
                    raise ValueError()
                self._write(cipher)
            except Exception:
                raise HTTPException(503, '인증값을 저장하지 못했습니다. Windows 사용자 폴더의 쓰기 권한을 확인하세요.') from None
            finally:
                plain[:] = b'\0' * len(plain)
            try:
                self.apply_settings(current)
            except Exception:
                try:
                    if previous is None:
                        self.path.unlink(missing_ok=True)
                    else:
                        self._write(previous)
                    self.apply_settings(original)
                except Exception:
                    pass
                raise HTTPException(503, '설정을 적용하지 못했습니다. 설정을 다시 열어 상태를 확인하세요.') from None
            return self.view()


def create_provider_settings_router(*, settings_path, token, get_settings, apply_settings,
                                    protect_data=protect, unprotect_data=unprotect):
    router = APIRouter(prefix='/api/desktop/provider-settings')
    store = ProviderSettingsStore(settings_path, get_settings, apply_settings, protect_data, unprotect_data)

    def authorize(request):
        if not token:
            raise HTTPException(404, '데스크톱 API 설정을 사용할 수 없습니다.')
        supplied = request.headers.get('X-Site-Desktop', '')
        if not hmac.compare_digest(supplied.encode('utf-8'), token.encode('utf-8')):
            raise HTTPException(403, '데스크톱 창에서 API를 설정해 주세요.')

    @router.get('')
    def get(request: Request):
        authorize(request)
        return store.view()

    @router.patch('')
    async def patch(request: Request):
        authorize(request)
        try:
            raw = await request.body()
            if len(raw) > 16384:
                raise ValueError()
            values = _patch(json.loads(raw))
        except (ValueError, TypeError):
            # Never reflect Pydantic/JSON input values, even on validation errors.
            raise HTTPException(422, '인증값과 등록 도메인 입력을 확인하세요.') from None
        return store.update(values)

    return router
