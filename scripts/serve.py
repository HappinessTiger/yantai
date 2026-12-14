"""Run the local API and the built writing UI in one process."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
from urllib.request import urlopen
import webbrowser


def is_writing_workbench(address: str) -> bool:
    """Recognize the existing app without reading manuscripts or model settings."""
    try:
        with urlopen(address + '/api/health', timeout=2) as response:
            if json.loads(response.read(4096)).get('status') != 'ok':
                return False
        with urlopen(address + '/openapi.json', timeout=2) as response:
            schema = json.loads(response.read(1_000_000))
        return schema.get('info', {}).get('title') == '\u781a\u53f0 \u00b7 \u672c\u5730\u5199\u4f5c API'
    except (OSError, ValueError, AttributeError):
        return False


def check_existing_server(port: int, no_browser: bool) -> bool:
    """Check the port before importing the app or running database initialization."""
    address = f'http://127.0.0.1:{port}'
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(('127.0.0.1', port))
    except OSError as error:
        if is_writing_workbench(address):
            print(f'The writing workbench is already running: {address}', flush=True)
            print('This launch will use the existing server; no new server was started.', flush=True)
            print('To load updated code, press Ctrl+C in the ORIGINAL server window, then run start.bat again.', flush=True)
            if not no_browser:
                webbrowser.open(address)
            return True
        raise SystemExit(
            f'Cannot start on port {port}: {error}\n'
            'Stop the application using that port, or choose another port with start.bat -Port 8767.'
        ) from None
    return False


def open_when_ready(address: str) -> None:
    for _ in range(60):
        try:
            with urlopen(address + '/api/health', timeout=1) as response:
                if response.status == 200:
                    webbrowser.open(address)
                    return
        except OSError:
            time.sleep(0.25)


def main() -> None:
    parser = argparse.ArgumentParser(description='Yantai local writing workbench')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('Port must be between 1024 and 65535.')
    if check_existing_server(args.port, args.no_browser):
        return
    project = Path(__file__).resolve().parent.parent
    frontend = project / 'frontend' / 'dist'
    if not (frontend / 'index.html').is_file():
        raise SystemExit('Frontend is not built. Run scripts/setup.ps1 first.')
    os.environ.setdefault('FICTION_DATA_DIR', str(project / 'data'))
    os.environ.setdefault('FICTION_FRONTEND_DIR', str(frontend))
    sys.path.insert(0, str(project / 'backend'))
    import uvicorn

    address = f'http://127.0.0.1:{args.port}'
    print(f'Writing workbench: {address}', flush=True)
    print('Press Ctrl+C to stop. Manuscripts remain in your local data directory.', flush=True)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(address,), daemon=True).start()
    uvicorn.run('app.main:app', host='127.0.0.1', port=args.port, log_level='info')


if __name__ == '__main__':
    main()

