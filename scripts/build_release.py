"""Build a standalone zero-dependency portable bundle with PyInstaller and smoke-test it."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.request import Request, urlopen
import zipfile


QUICKSTART_TEXT = """砚台（Yantai）· 绿色免安装版使用说明
====================================

1. 启动方式
   - Windows：直接双击 yantai.exe
   - macOS / Linux：终端进入本目录执行 ./yantai
   启动后会自动打开浏览器访问 http://127.0.0.1:8765。
   写作期间请保持命令行窗口开启，按 Ctrl+C 停止服务。

2. 自定义端口（如 8765 被占用）
   yantai --port 8767

3. 本地数据位置
   你的所有作品草稿、规划、记忆、伏笔、节奏与模型配置均保存在本目录的 data/ 文件夹中。
   升级到新版本时，只需把旧版的 data/ 文件夹复制到新版本同级目录即可保留全部内容。

4. 无需模型体验
   未配置模型 API Key 时，也可在界面中点击“示例作品”与“示例规划”完整体验。

项目主页：https://github.com/HappinessTiger/yantai
"""


def default_platform_tag() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    os_name = {'windows': 'windows', 'darwin': 'macos', 'linux': 'linux'}.get(system, system)
    arch_map = {
        'amd64': 'x64',
        'x86_64': 'x64',
        'arm64': 'arm64',
        'aarch64': 'arm64',
    }
    arch = arch_map.get(machine, machine)
    return f'{os_name}-{arch}'


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def smoke_test_binary(binary: Path) -> None:
    """Start the frozen executable with an isolated temp data dir and verify HTTP endpoints."""
    port = find_free_port()
    base = f'http://127.0.0.1:{port}'
    with tempfile.TemporaryDirectory(prefix='yantai-smoke-') as tmp:
        env = os.environ.copy()
        env['FICTION_DATA_DIR'] = str(Path(tmp) / 'data')
        proc = subprocess.Popen(
            [str(binary), '--port', str(port), '--no-browser'],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
        try:
            ready = False
            for _ in range(80):
                if proc.poll() is not None:
                    out = proc.stdout.read() if proc.stdout else ''
                    raise RuntimeError(f'Frozen binary exited prematurely ({proc.returncode}):\n{out}')
                try:
                    with urlopen(base + '/api/health', timeout=1) as resp:
                        if resp.status == 200 and json.loads(resp.read()).get('status') == 'ok':
                            ready = True
                            break
                except OSError:
                    time.sleep(0.25)
            if not ready:
                raise RuntimeError('Timed out waiting for frozen server /api/health')

            with urlopen(base + '/', timeout=3) as resp:
                html = resp.read().decode('utf-8', errors='replace')
                if resp.status != 200 or '<div id="app">' not in html:
                    raise RuntimeError('Frozen server did not serve built frontend index.html')

            req = Request(base + '/api/works/demo', method='POST', data=b'')
            with urlopen(req, timeout=5) as resp:
                demo = json.loads(resp.read())
                if resp.status != 200 or demo.get('source') != 'demo':
                    raise RuntimeError(f'Unexpected /api/works/demo response: {demo}')

            db_file = Path(tmp) / 'data' / 'fiction.sqlite3'
            if not db_file.is_file():
                raise RuntimeError('Expected SQLite database to be initialized in FICTION_DATA_DIR')
            print(f'Smoke test passed: {binary.name} served UI + API + SQLite cleanly on port {port}')
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


def package_bundle(bundle_dir: Path, output_dir: Path, archive_stem: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        archive = output_dir / f'{archive_stem}.zip'
        with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(bundle_dir.rglob('*')):
                if item.is_file():
                    arcname = Path(archive_stem) / item.relative_to(bundle_dir)
                    zf.write(item, arcname)
        return archive
    archive = output_dir / f'{archive_stem}.tar.gz'
    with tarfile.open(archive, 'w:gz') as tf:
        tf.add(bundle_dir, arcname=archive_stem)
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description='Build portable Yantai release package')
    parser.add_argument('--tag', default=default_platform_tag(), help='Platform tag for archive name')
    parser.add_argument('--skip-smoke-test', action='store_true')
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    frontend_dist = root / 'frontend' / 'dist'
    if not (frontend_dist / 'index.html').is_file():
        raise SystemExit('frontend/dist/index.html is missing. Run `npm run build` in frontend/ first.')

    build_work = root / 'build' / 'pyinstaller'
    dist_root = root / 'build' / 'dist'
    release_dir = root / 'release'
    if dist_root.exists():
        shutil.rmtree(dist_root)

    sep = ';' if os.name == 'nt' else ':'
    cmd = [
        sys.executable,
        '-m',
        'PyInstaller',
        '--noconfirm',
        '--clean',
        '--onedir',
        '--name',
        'yantai',
        '--distpath',
        str(dist_root),
        '--workpath',
        str(build_work),
        '--specpath',
        str(build_work),
        '--paths',
        str(root / 'backend'),
        '--add-data',
        f'{frontend_dist}{sep}frontend/dist',
        '--collect-submodules',
        'app',
        '--collect-data',
        'certifi',
        '--hidden-import',
        'anyio._backends._asyncio',
        '--hidden-import',
        'uvicorn.logging',
        '--hidden-import',
        'uvicorn.loops.auto',
        '--hidden-import',
        'uvicorn.protocols.http.auto',
        '--hidden-import',
        'uvicorn.protocols.http.h11_impl',
        '--hidden-import',
        'uvicorn.protocols.websockets.auto',
        '--hidden-import',
        'uvicorn.lifespan.on',
        str(root / 'scripts' / 'serve.py'),
    ]
    print('Running PyInstaller:', ' '.join(cmd), flush=True)
    subprocess.run(cmd, cwd=root, check=True)

    bundle_dir = dist_root / 'yantai'
    binary = bundle_dir / ('yantai.exe' if os.name == 'nt' else 'yantai')
    if not binary.is_file():
        raise RuntimeError(f'Expected built executable not found: {binary}')

    (bundle_dir / '使用说明.txt').write_text(QUICKSTART_TEXT, encoding='utf-8')
    license_file = root / 'LICENSE'
    if license_file.is_file():
        shutil.copy2(license_file, bundle_dir / 'LICENSE')

    if not args.skip_smoke_test:
        smoke_test_binary(binary)

    archive_stem = f'yantai-{args.tag}'
    archive = package_bundle(bundle_dir, release_dir, archive_stem)
    size_mb = archive.stat().st_size / (1024 * 1024)
    print(f'Created release archive: {archive} ({size_mb:.1f} MiB)', flush=True)


if __name__ == '__main__':
    main()
