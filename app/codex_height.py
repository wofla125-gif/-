"""Search with the local Codex CLI's ChatGPT login. No API credentials or project files are passed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import BoundedSemaphore, Thread

from .height_research import Findings, PROMPT, cited_leads, official_url


_SLOT = BoundedSemaphore(1)
_OUTPUT_LIMIT = 4 * 1024 * 1024


def _binary():
    if os.name == 'nt' and os.environ.get('LOCALAPPDATA'):
        folder = Path(os.environ['LOCALAPPDATA']) / 'OpenAI/Codex/bin'
        installed = [p for p in folder.glob('*/codex.exe') if p.is_file()]
        if installed:
            return str(max(installed, key=lambda p:p.stat().st_mtime))
    configured = os.environ.get('SITE_DESKTOP_CODEX', '')
    desktop_root = os.environ.get('SITE_DESKTOP_DATA', '')
    if (os.environ.get('SITE_DESKTOP_TOKEN') and desktop_root and Path(desktop_root).is_absolute()
            and configured):
        path = Path(configured)
        if path.is_absolute() and path.is_file() and (os.name != 'nt' or path.suffix.lower() == '.exe'):
            return str(path)
    name = 'codex.exe' if os.name == 'nt' else 'codex'
    # The desktop app may expose its native CLI only to its own shell.
    path = shutil.which(name)
    return path if path and Path(path).resolve().parent != Path.cwd() else None


def _environment():
    allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT',
               'USERPROFILE', 'HOME', 'HOMEDRIVE', 'HOMEPATH', 'APPDATA', 'LOCALAPPDATA',
               'TEMP', 'TMP', 'TMPDIR', 'LANG', 'LC_ALL', 'CODEX_HOME', 'XDG_CONFIG_HOME',
               'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS', 'USERNAME', 'USER'}
    return {k:v for k,v in os.environ.items() if k.upper() in allowed}


def _run(binary, args, *, cwd, env, prompt, timeout):
    # Bound the CLI's event stream in memory; event snippets never go to a file or the UI.
    with subprocess.Popen([binary, *args], cwd=cwd, env=env, shell=False,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                          stdin=subprocess.PIPE if prompt else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        output = bytearray()
        def read():
            while chunk := proc.stdout.read(65536):
                if len(output) + len(chunk) > _OUTPUT_LIMIT:
                    proc.kill()
                    return
                output.extend(chunk)
        reader = Thread(target=read, daemon=True)
        reader.start()
        try:
            if prompt:
                try:
                    proc.stdin.write(prompt.encode('utf-8'))
                except BrokenPipeError:
                    pass
                finally:
                    proc.stdin.close()
            proc.wait(timeout=timeout)
            reader.join(timeout=3)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if reader.is_alive():
            raise ValueError('incomplete CLI event stream')
        return proc.returncode, bytes(output)


def _chatgpt_login(binary, env):
    args = ['-c', 'cli_auth_credentials_store="file"'] if env.get('SITE_CODEX_ISOLATED_PROFILE') else []
    code, out = _run(binary, [*args, 'login','status'], env=env, cwd=tempfile.gettempdir(), prompt=None, timeout=10)
    return code == 0 and any(line.strip().lower() == b'logged in using chatgpt' for line in out.splitlines())


def _events(output, returncode, as_of):
    urls = set()
    messages = []
    errors = []
    completed = searched = False
    for line in output.splitlines():
        if not line.startswith(b'{'):
            continue
        event = json.loads(line)
        kind = event.get('type')
        if kind in ('error', 'turn.failed'):
            errors.append(str(event.get('message') or event.get('error') or '')[:1000].lower())
        elif kind == 'turn.completed':
            completed = True
        elif kind == 'item.completed':
            item = event.get('item') or {}
            if item.get('type') == 'agent_message':
                messages.append(item.get('text'))
            elif item.get('type') == 'web_search':
                searched = True
                # A requested open_page URL is a model input and can lead to
                # an error. Only the tool's returned result URLs count.
                for entry in item.get('results') or []:
                    url = official_url(entry.get('url'))
                    if url and entry.get('type') == 'text_result' and entry.get('title') != 'Internal Error':
                        urls.add(url)
    if returncode or not completed:
        issue = ' '.join(errors)
        if any(word in issue for word in ('usage limit','rate limit','quota','usage_limit','429')):
            return 'QUOTA_OR_RATE_LIMIT', []
        if any(word in issue for word in ('unauthorized','not logged in','refresh token','401')):
            return 'CHATGPT_LOGIN_REQUIRED', []
        return 'SEARCH_FAILED', []
    if not searched or not messages:
        return 'SEARCH_FAILED', []
    leads = cited_leads(messages[-1], urls, as_of)
    return ('CITED_LEADS' if leads else 'NO_CITED_LEADS'), leads


def run_lookup(query, as_of):
    from .desktop_accounts import selected_environment, DesktopSettingsError
    try:
        with selected_environment(_environment()) as env:
            if env.get('SITE_CODEX_ERROR'):
                raise DesktopSettingsError(env['SITE_CODEX_ERROR'])
            return _lookup(query, as_of, env)
    except DesktopSettingsError as error:
        return {'provider': 'CHATGPT_CODEX', 'status': str(error), 'leads': [],
                'calculation_enabled': False, 'retention': 'TRANSIENT_ONLY'}


def _lookup(query, as_of, env):
    result = {'provider':'CHATGPT_CODEX', 'status':'SEARCH_FAILED', 'leads':[],
              'calculation_enabled':False, 'retention':'TRANSIENT_ONLY'}
    # Brief overlap can occur when a previous tab's legal review is closing.
    if not _SLOT.acquire(timeout=8):
        return dict(result, status='SEARCH_BUSY')
    try:
        binary = _binary()
        if not binary:
            return dict(result, status='CLI_MISSING')
        if not _chatgpt_login(binary, env):
            return dict(result, status='CHATGPT_LOGIN_REQUIRED')
        with tempfile.TemporaryDirectory(prefix='site-height-') as folder:
            schema = Path(folder) / 'output-schema.json'
            schema.write_text(json.dumps(Findings.model_json_schema(), ensure_ascii=False), encoding='utf-8')
            args = ['--search','-a','never','exec','--ignore-user-config','--ephemeral',
                    '--skip-git-repo-check','--sandbox','read-only','-c','forced_login_method="chatgpt"',
                    '-c','project_doc_max_bytes=0','--output-schema',str(schema),'--json']
            if env.get('SITE_CODEX_ISOLATED_PROFILE'):
                args.extend(['-c', 'cli_auth_credentials_store="file"'])
            if env.get('SITE_CODEX_MODEL'):
                args.extend(['-m', env['SITE_CODEX_MODEL'], '-c', 'model_reasoning_effort='+json.dumps(env['SITE_CODEX_EFFORT'])])
            if env.get('SITE_CODEX_FAST') == '1':
                args.extend(['-c', 'service_tier="fast"', '-c', 'features.fast_mode=true'])
            # Current models route hosted search through the official V8 tool
            # orchestrator. Keep that host; disable local tools exposed to it.
            args.extend(['--enable','code_mode_host'])
            for feature in ('shell_tool','unified_exec','apps','hooks','plugins','multi_agent','multi_agent_v2',
                            'in_app_browser','browser_use','browser_use_external','browser_use_full_cdp_access',
                            'computer_use','in_app_voice',
                            'view_image','image_generation'):
                args.extend(['--disable',feature])
            prompt = (PROMPT + '\n웹 검색만 사용하고 불필요한 반복 검색을 피한다. 검색어에 공식 기관 도메인 '
                      '(go.kr, lh.or.kr, gh.or.kr, i-sh.co.kr)을 포함하고, 웹 검색 결과에 실제로 반환된 '
                      '공식 URL만 사용한다. 원문 접근에 실패하면 확인된 서지만 source_only로 반환한다.\n'
                      +json.dumps(query, ensure_ascii=False))
            code, output = _run(binary, [*args,'-'], cwd=folder, env=env, prompt=prompt, timeout=150)
            result['status'], result['leads'] = _events(output, code, as_of)
    except subprocess.TimeoutExpired:
        result['status'] = 'SEARCH_TIMEOUT'
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        pass
    finally:
        _SLOT.release()
    return result
