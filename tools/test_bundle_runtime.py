"""Isolated subprocess probe used by bundle_runtime.py build and --check."""

import asyncio
import ctypes
from ctypes import wintypes
import importlib
import importlib.metadata as metadata
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import ssl
import subprocess
import sys
import traceback
import zipfile


def check(runtime):
    install = runtime.parent
    scripts = runtime / "Scripts"
    site = runtime / "Lib" / "site-packages"
    expected_path = [scripts / "python314.zip", scripts, site, install]
    assert [Path(entry).resolve() for entry in sys.path] == expected_path, sys.path
    assert sys.version_info[:3] == (3, 14, 9) and sys.maxsize == 2**63 - 1
    assert Path(sys.executable).parent == scripts and Path(sys.base_prefix) == scripts
    assert sys.flags.isolated and sys.flags.ignore_environment and sys.dont_write_bytecode
    assert not shutil.which("python.exe") and not shutil.which("node.exe")
    assert not (runtime / "pyvenv.cfg").exists() and not (runtime / "pyvenv.cfg").is_symlink()
    assert importlib.util.find_spec("pip") is None
    assert importlib.util.find_spec("ensurepip") is None
    assert list(scripts.glob("*.exe")) and {p.name for p in scripts.glob("*.exe")} == {"python.exe", "pythonw.exe"}
    with zipfile.ZipFile(scripts / "python314.zip") as archive:
        assert archive.testzip() is None
        assert all("__pycache__" not in name and not name.endswith((".pyc", ".pyo", ".pth"))
                   for name in archive.namelist())
    forbidden = {"__pycache__", "direct_url.json", "installer", "requested", "categories.json",
                 ".bridge-accounts.json", ".browser-profile", "douyin_data", "accounts", "pyvenv.cfg"}
    for path in runtime.rglob("*"):
        assert path.name.casefold() not in forbidden and path.suffix.lower() not in {".pyc", ".pyo", ".pth"}, path

    modules = {
        "certifi": "certifi", "cffi": "cffi", "cryptography": "cryptography.hazmat.primitives.ciphers.aead",
        "curl_cffi": "curl_cffi", "ecdsa": "ecdsa", "greenlet": "greenlet", "playwright": "playwright.sync_api",
        "pycparser": "pycparser", "pyee": "pyee", "six": "six", "typing_extensions": "typing_extensions",
    }
    installed = {dist.metadata["Name"].lower().replace("-", "_") for dist in metadata.distributions(path=[str(site)])}
    assert installed == modules.keys(), installed
    node = site / "playwright" / "driver" / "node.exe"
    cli = node.parent / "package" / "cli.js"

    driver_active = False

    def guard(event, args):
        # Windows asyncio uses a loopback socket pair for its internal wake-up pipe.
        if event == "socket.connect" and driver_active and args[1][0] == "127.0.0.1":
            return
        if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"}:
            raise RuntimeError(f"Network forbidden in runtime probe: {event}")
        if event == "subprocess.Popen" and args[0] != str(node):
            raise RuntimeError(f"Unexpected child process: {args[0]}")

    sys.addaudithook(guard)
    for name in (*modules.values(), "_cffi_backend", "cryptography.hazmat.bindings._rust", "greenlet._greenlet"):
        origin = Path(importlib.import_module(name).__file__).resolve()
        assert origin.is_relative_to(site), (name, origin)

    from certifi import where
    from curl_cffi import Curl
    from playwright.sync_api import sync_playwright

    assert Path(where()).is_relative_to(site) and Path(where()).stat().st_size > 0
    curl = Curl()
    try:
        assert b"libcurl" in curl.version()
    finally:
        curl.close()
    with sqlite3.connect(":memory:") as db:
        assert db.execute("select 42").fetchone() == (42,)
    assert ssl.OPENSSL_VERSION.startswith("OpenSSL ")

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetModuleFileNameW.restype = wintypes.DWORD
    for name in ("python314.dll", "vcruntime140.dll", "sqlite3.dll", "libssl-3.dll", "libcrypto-3.dll"):
        handle = kernel.GetModuleHandleW(name)
        path = ctypes.create_unicode_buffer(32768)
        assert handle and kernel.GetModuleFileNameW(handle, path, len(path)), name
        assert Path(path.value).resolve() == scripts / name, path.value

    project_modules = (
        "bridge_security", "cover_optimize", "douyin_fav_http", "douyin_lib", "douyin_like_http",
        "douyin_session", "play_resolve", "sync_history", "reva.account_server", "reva.account_worker",
        "reva.accounts", "reva.library_api", "reva.paths", "douyin_signer.utils.bd_ticket",
        "douyin_signer.utils.dtrait", "douyin_signer.utils.fingerprint",
    )
    for name in project_modules:
        origin = Path(importlib.import_module(name).__file__).resolve()
        assert origin.is_relative_to(install) and not origin.is_relative_to(runtime), (name, origin)
    from douyin_lib import load_categories
    from reva.accounts import Registry
    from reva.paths import HOME

    assert HOME == install and load_categories() == []
    state = Registry().load()
    assert state["active"] is None and state["accounts"] == []

    def version(*args):
        return subprocess.run([str(node), *map(str, args)], executable=str(node), check=True, timeout=10,
                              text=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip()

    node_version = version("--version")
    assert node_version.startswith("v"), node_version
    cli_version = version(cli, "--version")
    driver_version = json.loads(cli.with_name("package.json").read_text(encoding="utf-8"))["version"]
    assert cli_version == f"Version {driver_version}", cli_version
    real_spawn = asyncio.create_subprocess_exec

    async def silent_driver(*args, **kwargs):
        assert tuple(map(str, args)) == (str(node), str(cli), "run-driver"), args
        return await real_spawn(*args, executable=str(node), creationflags=subprocess.CREATE_NO_WINDOW, **kwargs)

    asyncio.create_subprocess_exec = silent_driver
    driver_active = True
    try:
        with sync_playwright() as playwright:
            assert playwright.chromium.name == "chromium" and playwright.webkit.name == "webkit"
    finally:
        asyncio.create_subprocess_exec = real_spawn
    return f"PASS 11 distributions, {len(project_modules)} local modules, bundled DLLs, {node_version}, {cli_version}, offline driver handshake, empty account/category state"


if __name__ == "__main__":
    runtime_dir, report = map(Path, sys.argv[1:])
    try:
        report.write_text(check(runtime_dir), encoding="utf-8")
    except Exception:
        report.write_text(traceback.format_exc(), encoding="utf-8")
        raise
