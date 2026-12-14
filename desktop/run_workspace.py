"""Local developer launcher. Import the live workspace with the installed runtime."""
import asyncio
import os
from pathlib import Path
import sys


def main():
    workspace = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(workspace))
    from app import desktop_server
    if Path(desktop_server.__file__).resolve().parents[1] != workspace:
        raise RuntimeError('The workspace backend was not loaded')
    binary = Path(sys.executable).resolve().parents[1] / 'tools/bin/codex.exe'
    if not binary.is_file():
        raise RuntimeError('The installed Codex runtime was not found')
    if sys.stdout is None: sys.stdout = open(os.devnull, 'w')
    if sys.stderr is None: sys.stderr = open(os.devnull, 'w')
    desktop_server.configure()
    os.environ['SITE_DESKTOP_CODEX'] = str(binary)
    asyncio.run(desktop_server.serve())


if __name__ == '__main__':
    main()
