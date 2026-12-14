"""Keep Windows-compatible local temp storage without sharing destructive basetemp."""
from pathlib import Path
import pytest
from uuid import uuid4
from datetime import datetime,timedelta,timezone


def pytest_configure(config):
    if config.option.basetemp is None:
        root=Path(__file__).resolve().parent/'백업'/datetime.now(timezone(timedelta(hours=9))).strftime('%Y-%m-%d')/'시험실행'
        root.mkdir(parents=True,exist_ok=True)
        config.option.basetemp=str(root/('run-'+uuid4().hex))


@pytest.fixture(autouse=True)
def isolate_launcher_key_store(request, monkeypatch, tmp_path_factory):
    if request.path.name in {'test_api_settings.py', 'test_remember_keys.py', 'test_launcher_input.py',
                              'test_ai_launcher.py', 'test_law_launcher.py'}:
        monkeypatch.setenv('LOCALAPPDATA', str(tmp_path_factory.mktemp('launcher-user')))
