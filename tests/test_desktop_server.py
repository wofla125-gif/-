"""Private backend checks using fake saved keys and temporary user state only."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

from fastapi.testclient import TestClient
import pytest

from app import desktop_accounts, desktop_server
from app.main import create_app


ROOT = Path(__file__).resolve().parents[1]
TOKEN = 'test-private-desktop-' + '0' * 40


@pytest.fixture
def user_env(tmp_path, monkeypatch):
    local = tmp_path / 'windows-user'
    local.mkdir()
    monkeypatch.setenv('LOCALAPPDATA', str(local))
    monkeypatch.setenv('SITE_DESKTOP_TOKEN', TOKEN)
    for key in ('SITE_DESKTOP_DATA', 'SITE_APP_DB', 'VWORLD_API_KEY', 'LAW_API_OC',
                'KOREAN_LAW_MCP_API_KEY', 'OPENAI_API_KEY', 'VWORLD_DOMAIN', 'SITE_DESKTOP_SKIP_SAVED_KEYS',
                'SITE_HEIGHT_PROVIDER','SITE_AI_HEIGHT_RESEARCH_ENABLED','SITE_AI_ENABLED','SITE_DESKTOP_CODEX'):
        # Track even absent variables: configure() assigns them directly.
        monkeypatch.setenv(key, '')
        monkeypatch.delenv(key, raising=False)
    desktop_accounts._MANAGERS.clear()
    yield local
    desktop_accounts._MANAGERS.clear()


def test_saved_dpapi_values_reach_correct_providers_without_plaintext_files(user_env, monkeypatch, capsys):
    folder = user_env / 'SitePlanningWorkspacePublic'
    folder.mkdir()
    (folder / 'api-keys.dpapi').write_bytes(b'fake-encrypted-record')
    monkeypatch.setattr(desktop_server, 'unprotect', lambda cipher: json.dumps({
        'Version': 1, 'MapKey': 'DUMMY_PRIVATE_MAP', 'LawOC': 'DUMMY_PRIVATE_LAW_MCP'}).encode())
    data = desktop_server.configure()
    assert os.environ.get('VWORLD_API_KEY') == 'DUMMY_PRIVATE_MAP'
    assert os.environ.get('KOREAN_LAW_MCP_API_KEY') == 'DUMMY_PRIVATE_LAW_MCP'
    assert os.environ.get('LAW_API_OC', '') == ''
    assert data == user_env / 'SitePlanningWorkspacePublic/desktop'
    assert not any(b'DUMMY_' in path.read_bytes() for path in user_env.rglob('*') if path.is_file())
    captured = capsys.readouterr()
    assert 'DUMMY_' not in captured.out + captured.err


@pytest.mark.parametrize('decoded', [b'not-json', b'[]', b'null', b'"bad"', b'{"Version":2}',
                                  b'{"Version":1,"MapKey":123,"LawOC":[]}' ])
def test_unusable_saved_record_fails_closed_without_emitting_values(user_env, monkeypatch, capsys, decoded):
    folder = user_env / 'SitePlanningWorkspacePublic'
    folder.mkdir()
    (folder / 'api-keys.dpapi').write_bytes(b'fake-encrypted-record')
    monkeypatch.setattr(desktop_server, 'unprotect', lambda _: decoded)
    desktop_server.configure()
    assert not os.environ.get('VWORLD_API_KEY') and not os.environ.get('KOREAN_LAW_MCP_API_KEY')
    assert not capsys.readouterr().out


def test_skip_saved_keys_does_not_decrypt(user_env, monkeypatch):
    folder = user_env / 'SitePlanningWorkspacePublic'
    folder.mkdir()
    (folder / 'api-keys.dpapi').write_bytes(b'fake-encrypted-record')
    monkeypatch.setenv('SITE_DESKTOP_SKIP_SAVED_KEYS', '1')
    monkeypatch.setattr(desktop_server, 'unprotect', lambda _: pytest.fail('skip must not decrypt saved values'))
    desktop_server.configure()
    assert not os.environ.get('VWORLD_API_KEY') and not os.environ.get('KOREAN_LAW_MCP_API_KEY')


def test_data_is_per_user_persistent_and_does_not_reuse_inherited_db(user_env, monkeypatch):
    original = user_env / 'original-user-server.sqlite3'
    original.write_bytes(b'original-server-marker')
    monkeypatch.setenv('SITE_APP_DB', str(original))
    first = desktop_server.configure()
    db = Path(os.environ['SITE_APP_DB'])
    assert db == first / 'projects.sqlite3' and db != original
    db.write_bytes(b'private-desktop-marker')
    assert desktop_server.configure() == first
    assert db.read_bytes() == b'private-desktop-marker' and original.read_bytes() == b'original-server-marker'
    other = user_env.parent / 'other-windows-user'
    other.mkdir()
    monkeypatch.setenv('LOCALAPPDATA', str(other))
    monkeypatch.delenv('SITE_DESKTOP_DATA')
    second = desktop_server.configure()
    assert second != first and Path(os.environ['SITE_APP_DB']) == second / 'projects.sqlite3'
    assert not Path(os.environ['SITE_APP_DB']).exists()


@pytest.mark.parametrize('token,folder', [('short', None), (TOKEN, 'relative-user-state')])
def test_untrusted_launch_config_is_rejected(user_env, monkeypatch, token, folder):
    monkeypatch.setenv('SITE_DESKTOP_TOKEN', token)
    if folder:
        monkeypatch.setenv('SITE_DESKTOP_DATA', folder)
    with pytest.raises(ValueError):
        desktop_server.configure()


def test_explicit_database_path_survives_restart(user_env):
    data = desktop_server.configure()
    explicit = user_env / 'user-chosen.sqlite3'
    (data / 'desktop.json').write_text(json.dumps({'database_path': str(explicit)}), encoding='utf-8')
    desktop_server.configure()
    assert Path(os.environ['SITE_APP_DB']) == explicit
    desktop_server.configure()
    assert Path(os.environ['SITE_APP_DB']) == explicit


def test_all_routes_are_private_and_authorized_status_never_contains_secrets(user_env):
    data = desktop_server.configure()
    app = create_app(data / 'test.sqlite3')
    with TestClient(app) as client:
        routes = []
        for route in app.routes:
            if hasattr(route, 'original_router'):
                routes.extend(route.original_router.routes)
            else:
                routes.append(route)
        for route in routes:
            method = sorted(getattr(route, 'methods', {'GET'}) - {'HEAD', 'OPTIONS'})[0]
            assert client.request(method, route.path).status_code == 403
        assert client.get('/api/status', headers={'X-Site-Desktop': 'incorrect'}).status_code == 403
        # HTTP headers can contain arbitrary latin-1 bytes; comparisons must stay byte-safe.
        assert client.get('/api/status', headers=[(b'X-Site-Desktop', b'\xff')]).status_code == 403
        reply = client.get('/api/status', headers={'X-Site-Desktop': TOKEN})
        assert reply.status_code == 200 and reply.json()['desktop_accounts']
        assert TOKEN not in reply.text and 'DUMMY_' not in reply.text
        assert reply.headers['Cache-Control'] == 'no-store'


def _wait_ready(proc, ready):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if ready.exists():
            return json.loads(ready.read_text(encoding='utf-8'))
        if proc.poll() is not None:
            raise AssertionError('Private test backend exited before readiness')
        time.sleep(.05)
    raise AssertionError('Private test backend did not become ready')


def test_provider_settings_apply_to_real_app_adapters_and_survive_restart(user_env):
    from app.vworld import VWorld
    from app.law_sources import OfficialSources
    from app.korean_law_mcp import KoreanLawMCP
    data = desktop_server.configure()
    source = VWorld('', 'http://127.0.0.1:8765')
    laws = OfficialSources('', mcp=KoreanLawMCP(api_key=''))
    with TestClient(create_app(data/'settings.sqlite3', provider=source, legal_provider=laws)) as client:
        response = client.patch('/api/desktop/provider-settings', headers={'X-Site-Desktop':TOKEN},
            json={'map_key':'DUMMY_MAP','law_key':'DUMMY_MCP','domain':'https://registered.example'})
        assert response.status_code == 200
        assert 'DUMMY' not in response.text
        assert source.key == 'DUMMY_MAP' and source.domain == 'https://registered.example'
        assert laws.mcp.api_key == 'DUMMY_MCP' and laws._oc == ''
    desktop_server.configure()
    assert os.environ['VWORLD_API_KEY'] == 'DUMMY_MAP'
    assert os.environ['KOREAN_LAW_MCP_API_KEY'] == 'DUMMY_MCP'
    assert os.environ['VWORLD_DOMAIN'] == 'https://registered.example'
    assert not os.environ.get('LAW_API_OC')


def test_private_server_owns_dynamic_port_and_preserves_separate_listener(user_env, tmp_path):
    ready = tmp_path / 'ready.json'
    env = os.environ.copy()
    env.update(SITE_DESKTOP_READY=str(ready), SITE_DESKTOP_SKIP_SAVED_KEYS='1',
               SITE_DESKTOP_DATA=str(tmp_path / 'isolated-desktop'))
    # This listener is ours. Never bind to, query or terminate the user's actual 8765 server.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as original:
        original.bind(('127.0.0.1', 0))
        original.listen(1)
        original_port = original.getsockname()[1]
        proc = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-m', 'app.desktop_server'],
            cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            state = _wait_ready(proc, ready)
            url = state['url']
            from urllib.parse import urlsplit
            origin = urlsplit(url)
            assert origin.hostname == '127.0.0.1' and origin.port not in (8765, original_port)
            assert state['token'] == TOKEN and TOKEN not in url
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(url + 'api/status', timeout=3)
            assert error.value.code == 403
            request = urllib.request.Request(url + 'api/status', headers={'X-Site-Desktop': TOKEN})
            with urllib.request.urlopen(request, timeout=3) as reply:
                status = reply.read()
                assert json.loads(status)['desktop_accounts'] and TOKEN.encode() not in status
            assert (tmp_path / 'isolated-desktop/projects.sqlite3').is_file()
            assert original.getsockname()[1] == original_port
            with socket.create_connection(('127.0.0.1', original_port), timeout=2):
                pass
        finally:
            proc.terminate()
            stdout, stderr = proc.communicate(timeout=10)
            assert TOKEN.encode() not in stdout + stderr and b'DUMMY_' not in stdout + stderr
        assert original.fileno() >= 0
