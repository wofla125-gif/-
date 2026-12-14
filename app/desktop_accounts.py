"""Desktop-only ChatGPT profiles. Credentials are owned exclusively by Codex CLI.

Each named profile uses its own CODEX_HOME and the CLI's file credential store.
This module never reads credential files, handles passwords, or changes the PC login.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hmac
import json
import os
from pathlib import Path
from queue import Queue, Empty, Full
import re
import subprocess
import tempfile
from threading import RLock, Thread
import time
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field


router = APIRouter(prefix='/api/desktop/accounts')
settings_router = APIRouter(prefix='/api/desktop/settings')
_MANAGERS = {}
_MANAGERS_LOCK = RLock()
_FILE_STORE = ['-c', 'cli_auth_credentials_store="file"']
_REQUEST_ENV = ContextVar('desktop_research_environment', default=None)


class DesktopSettingsError(ValueError):
    pass


def _model_catalog(binary, env):
    """Read-only official protocol: no thread/start, turn/start or auth/read calls."""
    args = [binary]
    if env.get('SITE_CODEX_ISOLATED_PROFILE'):
        args.extend(_FILE_STORE)
    for feature in ('apps', 'plugins', 'hooks', 'multi_agent'):
        args.extend(['--disable', feature])
    args.extend(['-c', 'analytics.enabled=false', 'app-server', '--stdio'])
    proc = subprocess.Popen(args, cwd=tempfile.gettempdir(), env=env, shell=False,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    queue = Queue(maxsize=256)
    def read():
        total = 0
        try:
            while line := proc.stdout.readline(1024 * 1024 + 1):
                total += len(line)
                if total > 4 * 1024 * 1024 or len(line) > 1024 * 1024:
                    proc.kill()
                    break
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError('invalid protocol message')
                queue.put_nowait(message)
        except (ValueError, OSError, Full):
            pass
        finally:
            try:
                queue.put_nowait(None)
            except Full:
                pass
    reader = Thread(target=read, daemon=True)
    reader.start()
    deadline = time.monotonic() + 20
    def send(message):
        proc.stdin.write((json.dumps(message) + '\n').encode())
        proc.stdin.flush()
    def request(number, method, params):
        send({'id': number, 'method': method, 'params': params})
        while True:
            timeout = deadline - time.monotonic()
            if timeout <= 0:
                raise ValueError('catalog timeout')
            try:
                message = queue.get(timeout=timeout)
            except Empty:
                raise ValueError('catalog timeout') from None
            if message is None:
                raise ValueError('catalog ended')
            if message.get('id') == number:
                if 'error' in message:
                    raise ValueError('catalog unavailable')
                return message['result']
    try:
        request(1, 'initialize', {'clientInfo': {'name': 'site-scale-desktop', 'version': '1.0'},
                                 'capabilities': {'experimentalApi': False}})
        send({'method': 'initialized', 'params': {}})
        rows = []
        cursor = None
        for page in range(10):
            params = {'limit': 100, 'includeHidden': False}
            if cursor:
                params['cursor'] = cursor
            response = request(2 + page, 'model/list', params)
            for row in response['data']:
                model = row.get('model')
                if row.get('hidden') or not isinstance(model, str) or not re.fullmatch(r'[a-zA-Z0-9._:/-]{1,150}', model):
                    continue
                efforts = list(dict.fromkeys(e['reasoningEffort'] for e in row.get('supportedReasoningEfforts', [])
                           if isinstance(e.get('reasoningEffort'), str) and re.fullmatch(r'[a-z]{1,24}',e['reasoningEffort'])))
                effort = 'high' if 'high' in efforts else row.get('defaultReasoningEffort')
                if effort not in efforts:
                    continue
                tiers = row.get('serviceTiers') or []
                fast = any(t.get('id') in ('fast', 'priority') and str(t.get('name', '')).lower() == 'fast' for t in tiers)
                rows.append({'id': model, 'label': str(row.get('displayName') or model)[:150],
                             'reasoning_effort': effort, 'supported_reasoning_efforts': efforts, 'fast_supported': fast})
            cursor = response.get('nextCursor')
            if not cursor:
                return rows
        raise ValueError('catalog incomplete')
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
        reader.join(timeout=2)
        proc.stdin.close()
        proc.stdout.close()


def enabled():
    root = os.environ.get('SITE_DESKTOP_DATA', '')
    return bool(os.environ.get('SITE_DESKTOP_TOKEN') and root and Path(root).is_absolute())


def _manager():
    if not enabled():
        raise HTTPException(404, '데스크톱 계정 관리를 사용할 수 없습니다.')
    root = Path(os.environ['SITE_DESKTOP_DATA']).resolve()
    with _MANAGERS_LOCK:
        if str(root) not in _MANAGERS:
            _MANAGERS[str(root)] = AccountManager(root)
        return _MANAGERS[str(root)]


def _authorized(request: Request):
    if not enabled():
        raise HTTPException(404, '데스크톱 계정 관리를 사용할 수 없습니다.')
    expected = os.environ['SITE_DESKTOP_TOKEN']
    actual = request.headers.get('X-Site-Desktop', '')
    if not hmac.compare_digest(actual.encode(), expected.encode()):
        raise HTTPException(403, '데스크톱 창에서 계정을 관리해 주세요.')
    return _manager()


class Nickname(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    nickname: str = Field(min_length=1, max_length=60)


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    model: str | None = Field(default=None, min_length=1, max_length=150)
    fast: bool | None = None
    reasoning_effort: str | None = Field(default=None, pattern=r'^[a-z]{1,24}$')


class AccountManager:
    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / 'accounts.json'
        self.lock = RLock()
        self.proc = None
        self.pending = None
        self.leases = {}
        self.cache = {}
        self.catalogs = {}
        self.state = {'version': 1, 'selected_id': 'default', 'accounts': [], 'preferences': {}}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding='utf-8'))
                rows = loaded['accounts']
                if loaded.get('version') != 1 or not isinstance(rows, list) or len(rows) > 20:
                    raise ValueError('invalid account metadata')
                seen = set()
                for row in rows:
                    if (set(row) != {'id', 'nickname'} or not re.fullmatch(r'[0-9a-f]{32}', row['id'])
                            or row['id'] in seen or not isinstance(row['nickname'], str)
                            or not 1 <= len(row['nickname']) <= 60):
                        raise ValueError('invalid account metadata')
                    seen.add(row['id'])
                selected = loaded.get('selected_id')
                if selected not in seen | {'default'}:
                    raise ValueError('invalid selection')
                preferences = loaded.get('preferences', {})
                if not isinstance(preferences, dict) or any(k not in seen | {'default'} for k in preferences):
                    raise ValueError('invalid preferences')
                for pref in preferences.values():
                    if (not isinstance(pref, dict) or set(pref) not in ({'model', 'fast'}, {'model', 'fast', 'reasoning_effort'})
                            or not isinstance(pref['fast'], bool) or not isinstance(pref['model'], str)
                            or not re.fullmatch(r'[a-zA-Z0-9._:/-]{1,150}', pref['model'])
                            or ('reasoning_effort' in pref and (not isinstance(pref['reasoning_effort'], str)
                                or not re.fullmatch(r'[a-z]{1,24}', pref['reasoning_effort'])))):
                        raise ValueError('invalid preferences')
                self.state = {'version': 1, 'selected_id': selected, 'accounts': rows, 'preferences': preferences}
                if loaded.get('pending_id'):
                    self.pending = {'account_id': loaded['pending_id'], 'status': 'INTERRUPTED',
                                    'authorization_url': None, 'error': '앱이 종료되어 로그인을 다시 시작해야 합니다.'}
            except (OSError, ValueError, KeyError, TypeError):
                # Never silently replace a malformed registry or inspect auth files.
                raise HTTPException(409, '계정 목록을 읽을 수 없습니다. 기존 파일을 보존했습니다.')

    def _save(self):
        self.root.mkdir(parents=True, exist_ok=True)
        data = dict(self.state, pending_id=self.pending['account_id'] if self.pending and self.pending['status'] == 'LOGIN_PENDING' else None)
        raw = json.dumps(data, ensure_ascii=False, indent=2)
        # Back up metadata only. Credential files never enter application backups.
        if self.path.exists():
            previous = self.path.read_bytes()
            backup = self.root / 'accounts.previous.json'
            backup.write_bytes(previous)
        temporary = self.root / ('accounts-' + uuid4().hex + '.tmp')
        try:
            temporary.write_text(raw, encoding='utf-8')
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def _account(self, account_id):
        if account_id == 'default':
            return {'id': 'default', 'nickname': '현재 PC의 ChatGPT'}
        row = next((r for r in self.state['accounts'] if r['id'] == account_id), None)
        if row is None:
            raise HTTPException(404, '저장된 계정을 찾을 수 없습니다.')
        return row

    def environment(self, account_id, base):
        self._account(account_id)
        env = dict(base)
        if account_id != 'default':
            folder = self.root / 'chatgpt-profiles' / account_id
            folder.mkdir(parents=True, exist_ok=True)
            env['CODEX_HOME'] = str(folder)
            env['SITE_CODEX_ISOLATED_PROFILE'] = '1'
        return env

    def _status(self, account_id, force=False):
        from .codex_height import _binary, _environment, _chatgpt_login
        cached = self.cache.get(account_id)
        if cached and not force and time.monotonic() - cached[0] < 15:
            return cached[1]
        binary = _binary()
        if not binary:
            return 'CHECK_FAILED'
        try:
            ready = _chatgpt_login(binary, self.environment(account_id, _environment()))
            status = 'READY' if ready else 'LOGIN_REQUIRED'
        except (OSError, ValueError, subprocess.SubprocessError):
            status = 'CHECK_FAILED'
        self.cache[account_id] = (time.monotonic(), status)
        return status

    def view(self):
        from .codex_height import _binary
        with self.lock:
            rows = []
            default_status = self._status('default')
            if default_status == 'READY' or self.state['selected_id'] == 'default':
                rows.append(dict(self._account('default'), implicit=True, status=default_status,
                                 selected=self.state['selected_id'] == 'default'))
            for row in self.state['accounts']:
                rows.append(dict(row, implicit=False, status=self._status(row['id']),
                                 selected=self.state['selected_id'] == row['id']))
            return {'enabled': True, 'cli_available': bool(_binary()),
                    'selected_id': self.state['selected_id'], 'accounts': rows,
                    'pending': dict(self.pending) if self.pending else None,
                    'settings': self.settings()}

    def settings(self):
        from .codex_height import _binary, _environment
        account_id = self.state['selected_id']
        catalog_status = 'LOGIN_REQUIRED'
        models = []
        if self._status(account_id) == 'READY':
            cached = self.catalogs.get(account_id)
            ttl = 300 if cached and cached[2] == 'READY' else 10
            if not cached or time.monotonic() - cached[0] > ttl:
                try:
                    models = _model_catalog(_binary(), self.environment(account_id, _environment()))
                    catalog_status = 'READY'
                except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
                    catalog_status = 'UNAVAILABLE'
                self.catalogs[account_id] = (time.monotonic(), models, catalog_status)
            else:
                _, models, catalog_status = cached
        pref = self.state['preferences'].get(account_id)
        sol_models = [r['id'] for r in models if re.fullmatch(r'gpt-\d+(?:\.\d+)*-sol',r['id'])]
        if pref is None and sol_models:
            newest = max(sol_models,key=lambda m:tuple(map(int,m.split('-')[1].split('.'))))
            pref = {'model': newest, 'fast': False}
            self.state['preferences'][account_id] = pref
            self._save()
        pref = pref or {'model': None, 'fast': False}
        selected = next((r for r in models if r['id'] == pref['model']), None)
        supported = selected.get('supported_reasoning_efforts', [selected['reasoning_effort']]) if selected else []
        effort = pref.get('reasoning_effort')
        if effort not in supported:
            effort = selected['reasoning_effort'] if selected else None
        return dict(pref, unavailable_model=pref['model'] if catalog_status=='READY' and not selected else None,
                    models=models, catalog_status=catalog_status,
                    reasoning_effort=effort, supported_reasoning_efforts=supported,
                    fast_supported=bool(selected and selected['fast_supported']),
                    selection_required=not selected or bool(pref['fast'] and not selected['fast_supported']))

    def update_settings(self, data):
        with self.lock:
            if self.pending and self.pending['status'] == 'LOGIN_PENDING':
                raise HTTPException(409, '로그인을 완료하거나 취소한 뒤 설정해 주세요.')
            settings = self.settings()
            model = data.model if data.model is not None else settings['model']
            selected = next((r for r in settings['models'] if r['id'] == model), None)
            if selected is None:
                raise HTTPException(409, '이 계정에서 사용 가능한 모델을 선택해 주세요.')
            fast = data.fast if data.fast is not None else settings['fast']
            if fast and not selected['fast_supported']:
                raise HTTPException(409, '이 모델의 Fast 사용 가능 여부를 확인하지 못했습니다.')
            supported = selected.get('supported_reasoning_efforts', [selected['reasoning_effort']])
            if data.reasoning_effort is not None and data.reasoning_effort not in supported:
                raise HTTPException(409, '선택한 모델이 지원하는 사고 등급을 선택해 주세요.')
            pref = {'model': model, 'fast': fast}
            effort = data.reasoning_effort or (settings['reasoning_effort'] if model == settings['model'] else None)
            if effort is not None:
                pref['reasoning_effort'] = effort
            self.state['preferences'][self.state['selected_id']] = pref
            self._save()
            return self.view()

    def start(self, account_id=None, nickname=None):
        from .codex_height import _binary, _environment
        with self.lock:
            if self.pending and self.pending['status'] == 'LOGIN_PENDING':
                raise HTTPException(409, '진행 중인 로그인을 완료하거나 취소해 주세요.')
            binary = _binary()
            if not binary:
                raise HTTPException(409, '로그인 도구를 사용할 수 없습니다.')
            if account_id == 'default':
                raise HTTPException(409, '현재 PC의 로그인은 여기서 변경하지 않습니다. 새 계정을 추가해 주세요.')
            if account_id is None:
                nickname = (nickname or '').strip()
                if not nickname or any(ord(c) < 32 for c in nickname):
                    raise HTTPException(422, '계정 이름을 입력해 주세요.')
                if len(self.state['accounts']) >= 20:
                    raise HTTPException(409, '저장 계정은 최대 20개입니다.')
                if any(r['nickname'] == nickname for r in self.state['accounts']):
                    raise HTTPException(409, '같은 이름의 계정이 있습니다.')
                account_id = uuid4().hex
                self.state['accounts'].append({'id': account_id, 'nickname': nickname})
            else:
                self._account(account_id)
            if self.leases.get(account_id):
                raise HTTPException(409, '이 계정의 조사가 끝난 뒤 다시 로그인해 주세요.')
            env = self.environment(account_id, _environment())
            self.pending = {'account_id': account_id, 'status': 'LOGIN_PENDING',
                            'authorization_url': None, 'error': None}
            self._save()
            try:
                proc = subprocess.Popen([binary, *_FILE_STORE, '-c', 'forced_login_method="chatgpt"', 'login'],
                    env=env, cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.proc = proc
                Thread(target=self._complete, args=(proc, account_id), daemon=True).start()
            except OSError:
                self.pending.update(status='FAILED', error='로그인 창을 열 수 없습니다.')
                self._save()
            return self.view()

    def _read_login(self, proc, account_id):
        total = 0
        # Read incrementally so a URL without a final newline is still available.
        buffer = bytearray()
        while chunk := proc.stdout.read(1):
            total += 1
            if total > 128 * 1024:
                proc.kill()
                return
            buffer.extend(chunk)
            if chunk in b'\r\n ':
                text = bytes(buffer).decode('utf-8', errors='ignore')
                buffer.clear()
                for candidate in re.findall(r'https://[^\s\x1b]+', text):
                    try:
                        parts = urlsplit(candidate)
                        allowed = (parts.hostname == 'auth.openai.com' and parts.path == '/oauth/authorize'
                            and not parts.username and not parts.password and parts.port in (None, 443))
                    except ValueError:
                        allowed = False
                    if allowed:
                        with self.lock:
                            if self.proc is proc and self.pending['status'] == 'LOGIN_PENDING':
                                self.pending['authorization_url'] = candidate

    def _complete(self, proc, account_id):
        reader = Thread(target=self._read_login, args=(proc, account_id), daemon=True)
        reader.start()
        try:
            code = proc.wait(timeout=600)
            reader.join(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            code = -1
        with self.lock:
            if self.proc is not proc or self.pending['status'] != 'LOGIN_PENDING':
                return
            self.proc = None
            self.cache.pop(account_id, None)
            self.catalogs.pop(account_id, None)
            if code == 0 and self._status(account_id, force=True) == 'READY':
                self.state['selected_id'] = account_id
                self.pending.update(status='SUCCEEDED', authorization_url=None)
            else:
                self.pending.update(status='FAILED', authorization_url=None,
                                    error='로그인이 완료되지 않았습니다. 다시 로그인해 주세요.')
            self._save()

    def cancel(self, return_state=True):
        with self.lock:
            if self.proc is not None:
                proc = self.proc
                self.proc = None
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
            if self.pending and self.pending['status'] == 'LOGIN_PENDING':
                self.pending.update(status='CANCELLED', authorization_url=None, error=None)
                self._save()
            return self.view() if return_state else None

    def select(self, account_id):
        with self.lock:
            self._account(account_id)
            if self.pending and self.pending['status'] == 'LOGIN_PENDING':
                raise HTTPException(409, '로그인을 완료하거나 취소한 뒤 계정을 선택해 주세요.')
            if self._status(account_id, force=True) != 'READY':
                raise HTTPException(409, '다시 로그인한 뒤 선택해 주세요.')
            if self.catalogs.get(account_id, (None, None, None))[2] != 'READY':
                self.catalogs.pop(account_id, None)
            self.state['selected_id'] = account_id
            self._save()
            return self.view()

    @contextmanager
    def snapshot(self, base, strict=True):
        with self.lock:
            account_id = self.state['selected_id']
            error = None
            if self.pending and self.pending['status'] == 'LOGIN_PENDING' and self.pending['account_id'] == account_id:
                error = 'CHATGPT_LOGIN_REQUIRED'
            settings = self.settings()
            if settings['catalog_status'] == 'LOGIN_REQUIRED':
                error = 'CHATGPT_LOGIN_REQUIRED'
            elif settings['selection_required']:
                error = error or 'MODEL_SELECTION_REQUIRED'
            if strict and error:
                raise DesktopSettingsError(error)
            env = self.environment(account_id, base)
            if error:
                env['SITE_CODEX_ERROR'] = error
            env['SITE_CODEX_PROFILE_ID'] = account_id
            if settings['model'] and settings['reasoning_effort']:
                env['SITE_CODEX_MODEL'] = settings['model']
                env['SITE_CODEX_EFFORT'] = settings['reasoning_effort']
            env['SITE_CODEX_FAST'] = '1' if settings['fast'] else '0'
            self.leases[account_id] = self.leases.get(account_id, 0) + 1
        try:
            yield env
        finally:
            with self.lock:
                self.leases[account_id] -= 1


@contextmanager
def selected_environment(base):
    current = _REQUEST_ENV.get()
    if current is not None:
        yield dict(current)
    elif not enabled():
        yield base
    else:
        with _manager().snapshot(base) as snapshot:
            yield snapshot


@contextmanager
def research_context():
    """Freeze the account/settings for every parcel in one legal dossier."""
    from .codex_height import _environment
    if not enabled():
        yield None
        return
    with _manager().snapshot(_environment(), strict=False) as snapshot:
        token = _REQUEST_ENV.set(snapshot)
        try:
            yield {'account_id': snapshot['SITE_CODEX_PROFILE_ID'],
                   'model': snapshot.get('SITE_CODEX_MODEL'),
                   'reasoning_effort': snapshot.get('SITE_CODEX_EFFORT'),
                   'fast': snapshot['SITE_CODEX_FAST'] == '1'}
        finally:
            _REQUEST_ENV.reset(token)


def shutdown():
    with _MANAGERS_LOCK:
        for manager in _MANAGERS.values():
            manager.cancel(return_state=False)


@router.get('')
def accounts(refresh: bool=False, manager=Depends(_authorized)):
    with manager.lock:
        if refresh:
            manager.catalogs.pop(manager.state['selected_id'],None)
        return manager.view()


@router.post('')
def add_account(data: Nickname, manager=Depends(_authorized)):
    return manager.start(nickname=data.nickname)


@router.post('/login/cancel')
def cancel_login(manager=Depends(_authorized)):
    return manager.cancel()


@router.post('/{account_id}/login')
def login(account_id: str, manager=Depends(_authorized)):
    return manager.start(account_id=account_id)


@router.post('/{account_id}/select')
def select(account_id: str, manager=Depends(_authorized)):
    return manager.select(account_id)


@settings_router.patch('')
def settings(data: SettingsPatch, manager=Depends(_authorized)):
    return manager.update_settings(data)
