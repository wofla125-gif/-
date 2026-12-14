from test_desktop_accounts import desktop, accounts, MODELS, HEADERS


def test_refresh_discovers_new_models_and_disables_removed_selection(desktop, monkeypatch):
    client, _, _ = desktop
    selected = client.get('/api/desktop/accounts',headers=HEADERS).json()['settings']['model']
    new = [dict(MODELS[0], id=m) for m in ('gpt-6.2-sol','gpt-6.2-astra')]
    monkeypatch.setattr(accounts,'_model_catalog',lambda *args:new)
    fresh = client.get('/api/desktop/accounts?refresh=true',headers=HEADERS).json()['settings']
    assert fresh['unavailable_model']==selected and fresh['selection_required']
    assert [m['id'] for m in fresh['models']]==[m['id'] for m in new]
    assert client.patch('/api/desktop/settings',headers=HEADERS,json={'model':'gpt-6.2-astra'}).json()['settings']['model']=='gpt-6.2-astra'


def test_reasoning_effort_is_validated_persisted_and_sent_to_research(desktop, monkeypatch):
    client, _, root = desktop
    sol = dict(MODELS[0], supported_reasoning_efforts=['medium', 'high', 'xhigh'])
    monkeypatch.setattr(accounts, '_model_catalog', lambda *args: [sol, MODELS[1]])
    settings = client.get('/api/desktop/accounts?refresh=true', headers=HEADERS).json()['settings']
    assert settings['supported_reasoning_efforts'] == ['medium', 'high', 'xhigh']
    changed = client.patch('/api/desktop/settings', headers=HEADERS, json={'reasoning_effort':'xhigh'})
    assert changed.json()['settings']['reasoning_effort'] == 'xhigh'
    reloaded = accounts.AccountManager(root)
    with reloaded.snapshot({}) as env:
        assert env['SITE_CODEX_EFFORT'] == 'xhigh'
    assert client.patch('/api/desktop/settings', headers=HEADERS,
                        json={'model':'other', 'reasoning_effort':'xhigh'}).status_code == 409
    changed = client.patch('/api/desktop/settings', headers=HEADERS, json={'model':'other'})
    assert changed.json()['settings']['reasoning_effort'] == 'medium'
