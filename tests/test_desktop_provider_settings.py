import json
from threading import Thread

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app import desktop_provider_settings as settings


TOKEN = 'synthetic-native-token'
HEADERS = {'X-Site-Desktop': TOKEN}


def encrypt(value):
    return b'SYNTHETIC-CIPHER:' + bytes(value)[::-1]


def decrypt(value):
    if not value.startswith(b'SYNTHETIC-CIPHER:'):
        raise ValueError('synthetic corrupt file')
    return value[len(b'SYNTHETIC-CIPHER:'):][::-1]


@pytest.fixture
def fixture(tmp_path):
    runtime = {'map_key': '', 'law_key': '', 'domain': settings.DEFAULT_DOMAIN}
    target = tmp_path / 'shared' / 'api-keys.dpapi'
    app = FastAPI()
    app.include_router(settings.create_provider_settings_router(settings_path=target, token=TOKEN,
        get_settings=lambda: dict(runtime), apply_settings=lambda values: runtime.update(values),
        protect_data=encrypt, unprotect_data=decrypt))
    with TestClient(app) as client:
        yield client, target, runtime


def test_auth_required_without_file_access(fixture, tmp_path):
    client, target, runtime = fixture
    assert client.get('/api/desktop/provider-settings').status_code == 403
    assert client.patch('/api/desktop/provider-settings', json={'map_key': 'DUMMY'}).status_code == 403
    assert not target.parent.exists()
    app = FastAPI()
    app.include_router(settings.create_provider_settings_router(settings_path=target, token='',
        get_settings=lambda: runtime, apply_settings=lambda values: None, protect_data=encrypt, unprotect_data=decrypt))
    with TestClient(app) as disabled:
        assert disabled.get('/api/desktop/provider-settings', headers=HEADERS).status_code == 404


def test_encrypted_shared_format_immediate_apply_no_key_echo(fixture):
    client, target, runtime = fixture
    assert client.get('/api/desktop/provider-settings', headers=HEADERS).json() == {
        'map_configured': False, 'law_configured': False, 'domain': settings.DEFAULT_DOMAIN}
    response = client.patch('/api/desktop/provider-settings', headers=HEADERS,
        json={'map_key': 'DUMMY_MAP_SECRET', 'law_key': 'DUMMY_MCP_SECRET', 'domain': 'https://registered.example/'})
    assert response.status_code == 200
    assert response.json() == {'map_configured': True, 'law_configured': True, 'domain': 'https://registered.example'}
    assert 'DUMMY' not in response.text
    assert b'DUMMY_MAP_SECRET' not in target.read_bytes()
    assert json.loads(decrypt(target.read_bytes())) == {'Version': 1, 'MapKey': 'DUMMY_MAP_SECRET',
        'LawOC': 'DUMMY_MCP_SECRET', 'MapDomain': 'https://registered.example'}
    assert runtime == {'map_key': 'DUMMY_MAP_SECRET', 'law_key': 'DUMMY_MCP_SECRET', 'domain': 'https://registered.example'}
    assert set(client.get('/api/desktop/provider-settings', headers=HEADERS).json()) == {'map_configured', 'law_configured', 'domain'}
    assert list(target.parent.iterdir()) == [target]


def test_keep_and_explicit_delete_are_independent(fixture):
    client, target, runtime = fixture
    client.patch('/api/desktop/provider-settings', headers=HEADERS, json={'map_key': 'MAP', 'law_key': 'MCP'})
    response = client.patch('/api/desktop/provider-settings', headers=HEADERS, json={'map_key': None, 'law_key': '', 'domain': None})
    assert response.json()['map_configured'] and response.json()['law_configured']
    response = client.patch('/api/desktop/provider-settings', headers=HEADERS, json={'delete_map_key': True})
    assert response.json() == {'map_configured': False, 'law_configured': True, 'domain': settings.DEFAULT_DOMAIN}
    assert runtime['law_key'] == 'MCP' and runtime['map_key'] == ''
    response = client.patch('/api/desktop/provider-settings', headers=HEADERS, json={'delete_law_key': True})
    assert not response.json()['law_configured']
    assert json.loads(decrypt(target.read_bytes()))['LawOC'] == ''


@pytest.mark.parametrize('payload', [
    {'map_key': 'DUMMY_PRIVATE', 'delete_map_key': True}, {'law_key': 7}, {'delete_map_key': 'yes'},
    {'domain': 'https://DUMMY_PRIVATE@example.test'}, {'domain': 'javascript:DUMMY_PRIVATE'},
    {'domain': 'https://example.test?key=DUMMY_PRIVATE'}, {'domain': 'https://example.test:99999'},
    {'map_key': 'DUMMY_PRIVATE\n'}, {'unrecognized': 'DUMMY_PRIVATE'}, {'map_key': 'DUMMY_PRIVATE' * 2000},
])
def test_invalid_input_never_echoes_credentials_or_writes(fixture, payload):
    client, target, runtime = fixture
    response = client.patch('/api/desktop/provider-settings', headers=HEADERS, json=payload)
    assert response.status_code == 422
    assert 'DUMMY_PRIVATE' not in response.text
    assert not target.exists()
    assert not runtime['map_key'] and not runtime['law_key']


def test_legacy_record_and_unreadable_record_preserved(fixture):
    client, target, runtime = fixture
    target.parent.mkdir()
    target.write_bytes(encrypt(json.dumps({'Version': 1, 'MapKey': 'MAP', 'LawOC': 'MCP'}).encode()))
    runtime.update(map_key='MAP', law_key='MCP')
    assert client.patch('/api/desktop/provider-settings', headers=HEADERS, json={'domain': 'https://registered.example'}).status_code == 200
    assert json.loads(decrypt(target.read_bytes()))['LawOC'] == 'MCP'
    target.write_bytes(b'DUMMY_UNREADABLE_CIPHER')
    response = client.patch('/api/desktop/provider-settings', headers=HEADERS, json={'map_key': 'DUMMY_NEW'})
    assert response.status_code == 409
    assert target.read_bytes() == b'DUMMY_UNREADABLE_CIPHER' and runtime['map_key'] == 'MAP'
    assert 'DUMMY' not in response.text


def test_encrypt_write_and_apply_failures_preserve_previous(tmp_path, monkeypatch):
    target = tmp_path / 'api-keys.dpapi'
    runtime = {'map_key': 'OLD', 'law_key': 'MCP', 'domain': settings.DEFAULT_DOMAIN}
    target.write_bytes(encrypt(json.dumps({'Version': 1, 'MapKey': 'OLD', 'LawOC': 'MCP'}).encode()))
    before = target.read_bytes()
    def apply(values):
        if values['map_key'] == 'FAIL':
            raise ValueError('DUMMY_SECRET_MUST_NOT_ESCAPE')
        runtime.update(values)
    store = settings.ProviderSettingsStore(target, lambda: dict(runtime), apply, encrypt, decrypt)
    with pytest.raises(settings.HTTPException) as failure:
        store.update(settings._patch({'map_key': 'FAIL'}))
    assert failure.value.status_code == 503 and 'DUMMY' not in str(failure.value.detail)
    assert target.read_bytes() == before and runtime['map_key'] == 'OLD'
    monkeypatch.setattr(store, 'protect_data', lambda value: (_ for _ in ()).throw(ValueError('DUMMY_SECRET')))
    with pytest.raises(settings.HTTPException):
        store.update(settings._patch({'map_key': 'NEW'}))
    assert target.read_bytes() == before and list(tmp_path.iterdir()) == [target]
    monkeypatch.setattr(store, 'protect_data', encrypt)
    monkeypatch.setattr(settings.os, 'replace', lambda *args: (_ for _ in ()).throw(OSError('DUMMY_SECRET')))
    with pytest.raises(settings.HTTPException):
        store.update(settings._patch({'map_key': 'NEW'}))
    assert target.read_bytes() == before and list(tmp_path.iterdir()) == [target]


def test_parallel_independent_changes_do_not_drop_other_key(tmp_path):
    runtime = {'map_key': '', 'law_key': '', 'domain': settings.DEFAULT_DOMAIN}
    target = tmp_path / 'api-keys.dpapi'
    store = settings.ProviderSettingsStore(target, lambda: dict(runtime), runtime.update, encrypt, decrypt)
    threads = [Thread(target=store.update, args=(settings._patch({name: value}),))
               for name, value in [('map_key', 'MAP'), ('law_key', 'MCP')]]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    record = json.loads(decrypt(target.read_bytes()))
    assert record['MapKey'] == 'MAP' and record['LawOC'] == 'MCP'
