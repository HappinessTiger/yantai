"""Run the local API and the built writing UI in one process (source or frozen bundle)."""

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


def is_frozen() -> bool:
    return bool(getattr(sys, 'frozen', False))


def resolve_paths() -> tuple[Path, Path]:
    """Return (frontend_dist_dir, default_data_dir) for both source and frozen bundles."""
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        bundle_root = Path(getattr(sys, '_MEIPASS', exe_dir)).resolve()
        return bundle_root / 'frontend' / 'dist', exe_dir / 'data'
    project = Path(__file__).resolve().parent.parent
    return project / 'frontend' / 'dist', project / 'data'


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
            if not is_frozen():
                print('To load updated code, press Ctrl+C in the ORIGINAL server window, then restart.', flush=True)
            if not no_browser:
                webbrowser.open(address)
            return True
        raise SystemExit(
            f'Cannot start on port {port}: {error}\n'
            'Stop the application using that port, or start with --port 8767.'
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


def run() -> None:
    parser = argparse.ArgumentParser(description='Yantai local writing workbench')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('Port must be between 1024 and 65535.')
    if check_existing_server(args.port, args.no_browser):
        return

    frontend, default_data = resolve_paths()
    if not (frontend / 'index.html').is_file():
        raise SystemExit('Frontend is not built. Run start.bat / ./start.sh or scripts/setup first.')

    os.environ.setdefault('FICTION_DATA_DIR', str(default_data))
    os.environ.setdefault('FICTION_FRONTEND_DIR', str(frontend))
    if not is_frozen():
        project = Path(__file__).resolve().parent.parent
        backend_dir = str(project / 'backend')
        if backend_dir not in sys.path:
            sys.path.insert(0, backend_dir)

    import uvicorn
    from app.main import app as fastapi_app

    address = f'http://127.0.0.1:{args.port}'
    data_dir = os.environ['FICTION_DATA_DIR']
    print(f'Yantai writing workbench: {address}', flush=True)
    print(f'Local data directory: {data_dir}', flush=True)
    print('Keep this window open while writing. Press Ctrl+C to stop.', flush=True)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(address,), daemon=True).start()
    uvicorn.run(fastapi_app, host='127.0.0.1', port=args.port, log_level='info')


def main() -> None:
    try:
        run()
    except SystemExit as exc:
        if exc.code not in (None, 0):
            if isinstance(exc.code, str):
                print(exc.code, file=sys.stderr, flush=True)
            if is_frozen() and os.name == 'nt' and sys.stdin and sys.stdin.isatty():
                try:
                    input('Press Enter to exit...')
                except EOFError:
                    pass
        raise
    except Exception as exc:
        print(f'Startup failed: {exc}', file=sys.stderr, flush=True)
        if is_frozen() and os.name == 'nt' and sys.stdin and sys.stdin.isatty():
            try:
                input('Press Enter to exit...')
            except EOFError:
                pass
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
