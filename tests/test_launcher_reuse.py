import json,subprocess,threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('script,flags,identity,expected',[
    ('launch.ps1',['-NoBrowser'],True,0),
    ('launch.ps1',['-CheckOnly'],True,0),
    ('start.ps1',['-CheckOnly'],True,0),
    ('launch.ps1',['-NoBrowser'],False,2),
    ('start.ps1',['-CheckOnly'],False,2),
    ('launch.ps1',['-NoBrowser','-Offline'],True,2),
    ('launch.ps1',['-NoBrowser','-ConfigureAI'],True,2),
    ('launch.ps1',['-NoBrowser','-ChatGPTSubscription'],True,2),
])
def test_existing_app_reuse_without_key_dialog_or_killing_owner(script,flags,identity,expected):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload={'stage':'P10','baseline_id':'B1.15','retention':'TRANSIENT_ONLY' if identity else 'OTHER','parcel_viewport_version':'viewport-1'}
            body=json.dumps(payload).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        result=subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(ROOT/script),'-Port',str(server.server_port),*flags],capture_output=True,timeout=12)
        assert result.returncode==expected,(result.stdout,result.stderr)
        assert thread.is_alive()
    finally:server.shutdown();server.server_close();thread.join()
