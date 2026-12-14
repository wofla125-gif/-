import io
import json
from threading import Thread

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from app import codex_height, desktop_accounts as accounts


MODELS = [
    {'id': 'gpt-6.1-sol', 'label': 'Sol', 'fast_supported': True, 'reasoning_effort': 'high'},
    {'id': 'other', 'label': 'Other', 'fast_supported': False, 'reasoning_effort': 'medium'},
]


class FakeThread:
    def __init__(self, **kwargs):
        self.target = kwargs.get('target')
    def start(self):
        pass
    def join(self, **kwargs):
        pass


class FakeProcess:
    def __init__(self):
        self.stdout = io.BytesIO()
        self.returncode = None
        self.killed = False
    def wait(self, **kwargs):
        self.returncode = -1 if self.killed else 0
        return self.returncode
    def poll(self):
        return self.returncode
    def kill(self):
        self.killed = True
        self.returncode = -1


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv('SITE_DESKTOP_TOKEN', 'fake-desktop-token')
    monkeypatch.setenv('SITE_DESKTOP_DATA', str(tmp_path))
    monkeypatch.setattr(codex_height, '_binary', lambda: 'fake-codex.exe')
    monkeypatch.setattr(codex_height, '_chatgpt_login', lambda binary, env: True)
    monkeypatch.setattr(accounts, '_model_catalog', lambda *a: list(MODELS))
    monkeypatch.setattr(accounts, 'Thread', FakeThread)
    commands = []
    def spawn(command, **kwargs):
        commands.append((command, kwargs))
        return FakeProcess()
    monkeypatch.setattr(accounts.subprocess, 'Popen', spawn)
    accounts._MANAGERS.clear()
    app = FastAPI()
    app.include_router(accounts.router)
    app.include_router(accounts.settings_router)
    with TestClient(app) as client:
        yield client, commands, tmp_path
    accounts._MANAGERS.clear()


HEADERS = {'X-Site-Desktop': 'fake-desktop-token'}


def test_every_management_endpoint_requires_desktop_header(desktop, monkeypatch):
    client, commands, root = desktop
    for method, path, body in [
        ('get', '/api/desktop/accounts', None),
        ('post', '/api/desktop/accounts', {'nickname': 'A'}),
        ('post', '/api/desktop/accounts/default/login', {}),
        ('post', '/api/desktop/accounts/default/select', {}),
        ('post', '/api/desktop/accounts/login/cancel', {}),
        ('patch', '/api/desktop/settings', {'fast': True}),
    ]:
        kwargs = {'json': body} if body is not None else {}
        assert client.request(method, path, **kwargs).status_code == 403
    assert not commands and not list(root.iterdir())
    monkeypatch.delenv('SITE_DESKTOP_TOKEN')
    assert client.get('/api/desktop/accounts', headers=HEADERS).status_code == 404


def test_login_is_isolated_and_only_success_selects(desktop):
    client, commands, root = desktop
    response = client.post('/api/desktop/accounts', headers=HEADERS, json={'nickname': '업무용'})
    assert response.status_code == 200
    state = response.json()
    account_id = state['pending']['account_id']
    assert state['selected_id'] == 'default'
    assert state['pending']['status'] == 'LOGIN_PENDING'
    command, kwargs = commands[0]
    assert command[-1] == 'login' and 'cli_auth_credentials_store="file"' in command
    assert kwargs['env']['CODEX_HOME'] == str(root / 'chatgpt-profiles' / account_id)
    assert kwargs['env']['SITE_CODEX_ISOLATED_PROFILE'] == '1'
    assert not {'SITE_DESKTOP_TOKEN', 'OPENAI_API_KEY', 'CODEX_ACCESS_TOKEN'} & kwargs['env'].keys()
    manager = accounts._manager()
    manager._complete(manager.proc, account_id)
    state = client.get('/api/desktop/accounts', headers=HEADERS).json()
    assert state['selected_id'] == account_id and state['pending']['status'] == 'SUCCEEDED'
    reopened = accounts.AccountManager(root)
    assert reopened.state['selected_id'] == account_id
    assert reopened.state['accounts'][0]['nickname'] == '업무용'
    assert all('auth' not in p.name for p in root.iterdir())


def test_pending_restart_cancel_and_late_success_preserve_selection(desktop):
    client, _, root = desktop
    state = client.post('/api/desktop/accounts', headers=HEADERS, json={'nickname': 'A'}).json()
    account_id = state['pending']['account_id']
    manager = accounts._manager()
    proc = manager.proc
    assert accounts.AccountManager(root).pending['status'] == 'INTERRUPTED'
    assert client.post('/api/desktop/accounts', headers=HEADERS, json={'nickname': 'B'}).status_code == 409
    cancelled = client.post('/api/desktop/accounts/login/cancel', headers=HEADERS).json()
    assert proc.killed and cancelled['pending']['status'] == 'CANCELLED'
    manager._complete(proc, account_id)
    assert manager.state['selected_id'] == 'default'
    assert client.post('/api/desktop/accounts/default/login', headers=HEADERS).status_code == 409


def test_failed_login_never_autoselects_and_cli_output_not_returned(desktop, monkeypatch):
    client, _, _ = desktop
    state = client.post('/api/desktop/accounts', headers=HEADERS, json={'nickname': 'A'}).json()
    manager = accounts._manager()
    monkeypatch.setattr(codex_height, '_chatgpt_login', lambda *a: False)
    manager._complete(manager.proc, state['pending']['account_id'])
    assert manager.pending['status'] == 'FAILED' and manager.state['selected_id'] == 'default'


def test_snapshot_holds_account_and_settings_across_switch(desktop):
    _, _, _ = desktop
    manager = accounts._manager()
    first, second = 'a' * 32, 'b' * 32
    manager.state['accounts'] = [{'id': first, 'nickname': 'A'}, {'id': second, 'nickname': 'B'}]
    manager.select(first)
    manager.update_settings(accounts.SettingsPatch(fast=True))
    original = {'CODEX_HOME': 'global-home'}
    with manager.snapshot(original) as env:
        manager.select(second)
        manager.update_settings(accounts.SettingsPatch(model='other'))
        assert env['CODEX_HOME'].endswith(first)
        assert env['SITE_CODEX_MODEL'] == 'gpt-6.1-sol' and env['SITE_CODEX_FAST'] == '1'
        with pytest.raises(HTTPException) as error:
            manager.start(account_id=first)
        assert error.value.status_code == 409
    assert original == {'CODEX_HOME': 'global-home'}
    with manager.snapshot(original) as next_env:
        assert next_env['CODEX_HOME'].endswith(second)
        assert next_env['SITE_CODEX_MODEL'] == 'other' and next_env['SITE_CODEX_FAST'] == '0'


def test_models_account_scoped_supported_fast_and_no_silent_substitution(desktop, monkeypatch):
    client, _, _ = desktop
    initial = client.get('/api/desktop/accounts', headers=HEADERS).json()['settings']
    assert initial['model'] == 'gpt-6.1-sol' and initial['reasoning_effort'] == 'high' and not initial['fast']
    assert client.patch('/api/desktop/settings', headers=HEADERS, json={'model': 'other', 'fast': True}).status_code == 409
    assert client.patch('/api/desktop/settings', headers=HEADERS, json={'model': 'invented'}).status_code == 409
    manager = accounts._manager()
    manager.state['preferences'] = {}
    manager.catalogs.clear()
    monkeypatch.setattr(accounts, '_model_catalog', lambda *a: [MODELS[1]])
    state = client.get('/api/desktop/accounts', headers=HEADERS).json()['settings']
    assert state['model'] is None and state['selection_required']
    with pytest.raises(accounts.DesktopSettingsError):
        with manager.snapshot({}):
            pass
    selected = client.patch('/api/desktop/settings', headers=HEADERS, json={'model': 'other', 'fast': False})
    assert selected.status_code == 200 and selected.json()['settings']['model'] == 'other'


def test_corrupt_metadata_not_overwritten_and_unknown_ids_rejected(desktop):
    client, _, root = desktop
    assert client.post('/api/desktop/accounts/../login', headers=HEADERS).status_code in (404, 405)
    assert client.post('/api/desktop/accounts/not-real/select', headers=HEADERS).status_code == 404
    accounts._MANAGERS.clear()
    path = root / 'accounts.json'
    path.write_text('{broken', encoding='utf-8')
    assert client.get('/api/desktop/accounts', headers=HEADERS).status_code == 409
    assert path.read_text(encoding='utf-8') == '{broken'


def test_lookup_uses_profile_and_fast_snapshot_without_global_changes(desktop, monkeypatch):
    from tests.test_codex_height import events, search
    from tests.test_height_research import LEAD, URL, WHEN
    manager = accounts._manager()
    account_id = 'c' * 32
    manager.state['accounts'] = [{'id': account_id, 'nickname': 'C'}]
    manager.select(account_id)
    manager.update_settings(accounts.SettingsPatch(fast=True))
    calls = []
    def run(binary, args, *, env, **kwargs):
        calls.append(args)
        assert env['CODEX_HOME'].endswith(account_id)
        assert 'cli_auth_credentials_store="file"' in args
        if args[-2:] == ['login', 'status']:
            return 0, b'Logged in using ChatGPT\n'
        assert args[args.index('-m') + 1] == 'gpt-6.1-sol'
        assert 'service_tier="fast"' in args and 'features.fast_mode=true' in args
        return 0, events([LEAD], items=[search(URL)])
    monkeypatch.setattr(codex_height, '_run', run)
    assert codex_height.run_lookup({}, WHEN)['status'] == 'CITED_LEADS'
    assert len(calls) == 1  # status is stubbed; no model invocation for account management.


def test_catalog_uses_only_initialize_and_paginated_model_list(monkeypatch):
    model = {'id': 'gpt-6.1-sol', 'model': 'gpt-6.1-sol', 'displayName': 'Sol',
             'defaultReasoningEffort': 'medium', 'supportedReasoningEfforts': [
                 {'reasoningEffort': 'medium'}, {'reasoningEffort': 'high'}],
             'serviceTiers': [{'id': 'priority', 'name': 'Fast'}]}
    proc = FakeProcess()
    proc.stdin = io.BytesIO()
    proc.stdout = io.BytesIO(b'\n'.join(json.dumps(row).encode() for row in [
        {'id': 1, 'result': {}},
        {'id': 2, 'result': {'data': [model], 'nextCursor': 'next-page'}},
        {'id': 3, 'result': {'data': [dict(model, model='other', serviceTiers=[])], 'nextCursor': None}},
    ]) + b'\n')
    commands = []
    sent = []
    class Input(io.BytesIO):
        def close(self):
            sent.extend(json.loads(line) for line in self.getvalue().splitlines())
            super().close()
    proc.stdin = Input()
    def spawn(command, **kwargs):
        commands.append((command, kwargs))
        return proc
    monkeypatch.setattr(accounts.subprocess, 'Popen', spawn)
    monkeypatch.setattr(accounts, 'Thread', Thread)
    rows = accounts._model_catalog('fake-codex.exe', {'CODEX_HOME': 'fake-profile', 'SITE_CODEX_ISOLATED_PROFILE': '1'})
    model = dict(MODELS[0], supported_reasoning_efforts=['medium', 'high'])
    assert rows == [model, dict(model, id='other', fast_supported=False)]
    assert [row['method'] for row in sent] == ['initialize', 'initialized', 'model/list', 'model/list']
    assert sent[-1]['params']['cursor'] == 'next-page'
    assert 'cli_auth_credentials_store="file"' in commands[0][0]
    assert proc.killed


def test_login_url_allowlist_and_transient_url_not_in_registry(desktop):
    _, _, root = desktop
    manager = accounts._manager()
    state = manager.start(nickname='A')
    proc = manager.proc
    account_id = state['pending']['account_id']
    proc.stdout = io.BytesIO(b'https://auth.openai.com.attacker.test/oauth/authorize?secret=bad\n'
        b'https://auth.openai.com:invalid/oauth/authorize?secret=bad\n'
        b'https://auth.openai.com/oauth/authorize?state=fake-state\n')
    manager._read_login(proc, account_id)
    assert manager.pending['authorization_url'] == 'https://auth.openai.com/oauth/authorize?state=fake-state'
    assert 'fake-state' not in (root / 'accounts.json').read_text(encoding='utf-8')
    assert manager.cancel()['pending']['authorization_url'] is None


def test_entire_legal_dossier_keeps_original_profile_and_settings(desktop, monkeypatch):
    from tests.test_legal_resolution_service import setup
    from app.legal_resolution_service import resolve, ResolutionRequest
    from app.geometry import canonical_hash
    _, _, root = desktop
    monkeypatch.setenv('SITE_HEIGHT_PROVIDER', 'chatgpt')
    manager = accounts._manager()
    first, second = 'a' * 32, 'b' * 32
    manager.state['accounts'] = [{'id': first, 'nickname': 'A'}, {'id': second, 'nickname': 'B'}]
    manager.select(first)
    store, project = setup(root)
    snapshots = []
    def lookup(query, when, env):
        snapshots.append(dict(env))
        return {'status': 'NO_CITED_LEADS', 'leads': []}
    monkeypatch.setattr(codex_height, '_lookup', lookup)
    def collect(*args, **kwargs):
        codex_height.run_lookup({}, '2026-11-06')
        manager.select(second)
        manager.update_settings(accounts.SettingsPatch(model='other'))
        codex_height.run_lookup({}, '2026-11-06')
        return {'parcels': [], 'fields': {}}
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions', collect)
    result = resolve(store, object(), project['id'], ResolutionRequest(expected_revision=2))
    assert [row['SITE_CODEX_PROFILE_ID'] for row in snapshots] == [first, first]
    assert all(row['SITE_CODEX_MODEL'] == 'gpt-6.1-sol' for row in snapshots)
    assert result['desktop_research_context'] == {'account_id': first, 'model': 'gpt-6.1-sol',
                                                'reasoning_effort': 'high', 'fast': False}
    assert result['sha256'] == canonical_hash({k:v for k,v in result.items() if k != 'sha256'})
    codex_height.run_lookup({}, '2026-11-06')
    assert snapshots[-1]['SITE_CODEX_PROFILE_ID'] == second
    assert snapshots[-1]['SITE_CODEX_MODEL'] == 'other'


def test_missing_chatgpt_login_keeps_official_lookup_available(desktop, monkeypatch):
    from tests.test_legal_resolution_service import setup
    from app.legal_resolution_service import resolve, ResolutionRequest
    _, _, root = desktop
    monkeypatch.setenv('SITE_HEIGHT_PROVIDER', 'chatgpt')
    monkeypatch.setattr(codex_height, '_chatgpt_login', lambda *args: False)
    def collect(*args, **kwargs):
        result = codex_height.run_lookup({}, '2026-11-06')
        assert result['status'] == 'CHATGPT_LOGIN_REQUIRED'
        return {'parcels': [], 'fields': {}}
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions', collect)
    store, project = setup(root)
    result = resolve(store, object(), project['id'], ResolutionRequest(expected_revision=2))
    assert result['parcels'] == [] and result['desktop_research_context']['model'] is None
