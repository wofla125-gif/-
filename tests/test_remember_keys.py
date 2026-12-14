import os
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

import pytest
from test_api_settings import drive
from test_launcher_input import encoded

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows DPAPI and Forms')


def test_manage_restart_edit_cancel_delete(tmp_path):
    root = Path(os.environ.get('REMEMBER_TEST_ROOT', ROOT))
    env = {**os.environ, 'LOCALAPPDATA': str(tmp_path), 'SITE_APP_DB': str(tmp_path/'owned.db'),
           'VWORLD_API_KEY': '', 'KOREAN_LAW_MCP_API_KEY': ''}
    path = tmp_path/'SitePlanningWorkspacePublic/api-keys.dpapi'
    def manage(action):
        result = subprocess.run(encoded(drive(action) + "\n& ./launch.ps1 -ManageKeys"),
                                cwd=root, env=env, capture_output=True, timeout=15)
        assert result.returncode == 0
        assert b'DUMMY_' not in result.stdout + result.stderr
    manage('start')
    first = path.read_bytes()
    assert b'DUMMY_' not in first and 'DUMMY_'.encode('utf-16le') not in first
    manage('cancel')
    assert first == path.read_bytes()
    manage('clear-map')
    assert first != path.read_bytes()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(encoded(f'& ./launch.ps1 -Port {port} -NoBrowser'), cwd=root,
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            try:
                with urlopen(f'http://127.0.0.1:{port}/api/status',timeout=.5) as response:
                    status=json.load(response)
                break
            except OSError:
                time.sleep(.15)
        else:
            pytest.fail('Second launcher did not start without a dialog')
        assert not status['provider_configured'] and status['law_mcp_user_key_configured']
    finally:
        if proc.poll() is None:
            subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True)
        stdout,stderr=proc.communicate(timeout=10)
        assert b'DUMMY_' not in stdout+stderr
    manage('skip')
    assert not path.exists()
