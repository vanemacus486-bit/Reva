"""Offline smoke test for the installed, private CPython runtime (no account I/O)."""
from pathlib import Path
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    scripts = root / 'venv' / 'Scripts'
    if (Path(sys.executable).resolve().parent != scripts or not sys.flags.isolated
            or any(not Path(p).resolve().is_relative_to(root) for p in sys.path)):
        raise RuntimeError('Unexpected Python search path')
    import sqlite3
    import ssl
    import curl_cffi.requests
    import ecdsa
    import playwright.sync_api
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from reva import paths
    if paths.ROOT != root or not sqlite3.sqlite_version or not ssl.OPENSSL_VERSION:
        raise RuntimeError('Application libraries unavailable')
    driver = Path(playwright.__file__).parent / 'driver'
    for f in (driver / 'node.exe', driver / 'package/cli.js', scripts / 'pythonw.exe',
              root / 'Reva.exe', root / 'reva/account_server.py', root / 'play_resolve.py',
              root / 'desktop/runtime/WebView2Loader.dll'):
        if not f.is_file() or not f.stat().st_size:
            raise RuntimeError(f'Missing application file: {f.name}')


if __name__ == '__main__':
    main()
