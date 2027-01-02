"""Build the offline, allowlisted Reva Windows x64 distribution (Python 3.12+).

Run with --list to print the roster, --verify to compare the current ZIP to disk,
or --replace-sha256 HASH to refresh an archive previously created by this tool.
"""

import argparse
import hashlib
from io import BytesIO
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile


ROOT = Path(__file__).absolute().parents[1]
OUTPUT = "dist/Reva-Windows-x64.zip"
MARKER = b"Reva-Windows-x64 / tools/package_windows.py / 1"

# Extracted from Microsoft's offline-verified 1.0.3912.50 SDK ZIP. These are the
# two net462 assemblies, the win-x64 native loader, and the matching notices.
SDK = {
    "desktop/runtime/Microsoft.Web.WebView2.Core.dll": "bb397d03342c76bd308ade82f5b7e8ced00df59459799ffc93a38c3a882b3398",
    "desktop/runtime/Microsoft.Web.WebView2.WinForms.dll": "daae92cdda7e8ba51f86b27ed6efee9d0c7256fc04d0e91c17b2708d75b7a2b1",
    "desktop/runtime/WebView2Loader.dll": "1ac87267e52ccdf5621678697f948030307a650ca56f38f69e74c7cfaf9605c6",
    "desktop/WEBVIEW2-LICENSE.txt": "0af8f1b807512aae39c2ac1aa4d0cae65cabecb6fd554b8439a5162a0d6eca55",
    "desktop/WEBVIEW2-NOTICE.txt": "106423785c5b7eba0a8e61d1837f2132e9c828e20ad530f565d981c1df60dd90",
}

RUNTIME = frozenset("""
Reva.exe
Reva.exe.config
reva_update.py
requirements.txt
update.ps1
update-launcher.vbs
assets/Reva.ico
assets/frontend/accounts.js
assets/frontend/comments.css
assets/frontend/comments.js
assets/frontend/library-author.js
assets/frontend/library-classify.js
assets/frontend/library-organize.js
assets/frontend/library-search.js
assets/frontend/library.css
assets/frontend/library.html
assets/frontend/library.js
assets/frontend/operations-tools.js
assets/frontend/playback-tools.js
assets/frontend/player-frame.js
assets/frontend/player-keys.js
assets/frontend/player-marks.js
assets/frontend/player-seek.js
bridge_security.py
cover_optimize.py
douyin_fav_http.py
douyin_lib.py
douyin_like.py
douyin_like_http.py
douyin_session.py
net_gate.py
play_log.py
play_resolve.py
sync_history.py
reva/__init__.py
reva/account_server.py
reva/account_worker.py
reva/accounts.py
reva/author_profile.py
reva/classification.py
reva/comments.py
reva/discover.py
reva/discover_likes.py
reva/discover_session.py
reva/douyin_search.py
reva/downloads.py
reva/sync_cache.py
reva/recycle_check.py
reva/exclusions.py
reva/frontend.py
reva/ledger.py
reva/library.py
reva/library_api.py
reva/local_http.py
reva/login_help.py
reva/maintenance.py
reva/page_refresh.py
reva/paths.py
reva/personal.py
reva/playback.py
reva/playback_state.py
reva/private.py
reva/progress.py
reva/security.py
douyin_signer/builder/__init__.py
douyin_signer/builder/header.py
douyin_signer/builder/params.py
douyin_signer/utils/__init__.py
douyin_signer/utils/ab_pure.py
douyin_signer/utils/acrawler.py
douyin_signer/utils/acrawler_runtime/ac_vm.js
douyin_signer/utils/acrawler_runtime/run_ac_node.js
douyin_signer/utils/bd_ticket.py
douyin_signer/utils/dtrait.py
douyin_signer/utils/dtrait_features.py
douyin_signer/utils/dy_util.py
douyin_signer/utils/fingerprint.py
douyin_signer/utils/http_client.py
douyin_signer/utils/secsdk_web_sign.py
douyin_signer/utils/sm3.py
douyin_signer/utils/strdata_pure.py
douyin_signer/utils/xbogus_pure.py
""".split())
# Setup, launch helpers and documentation are shipped alongside the runtime.
# User categories, accounts, generated HTML and optional capture fixtures are
# deliberately absent. A new library has no classification rules.
INSTALLER_FILES = RUNTIME | {"install.cmd", "install.ps1", "更新收藏.cmd"}
UPDATE_FILES = RUNTIME | {name for name in SDK if name.endswith('.dll')}
RELEASE = 'reva-release.json'
FILES = tuple(sorted(INSTALLER_FILES | SDK.keys() | {
    "docs/windows-deployment.md", "douyin_signer/README.md",
} | ({RELEASE} if (ROOT / RELEASE).is_file() else set())))

LOCAL_PATH = re.compile(
    r"\b[a-z]:[\\/]+(?:users|documents and settings|10_dev|20_safe)[\\/]+"
    r"|/(?:mnt/[a-z]/)?(?:[a-z]/)?(?:home|users)/"
    r"|(?:^|[\s'\"=])\\\\[a-z0-9._-]+\\[a-z0-9._-]+"
    r"|file:///(?:[a-z]:|home/|users/)", re.I,
)
SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9_]{24,}|AKIA[A-Z0-9]{16})\b"
    r"|https?://[^\s/'\":]+:[^\s/@'\"]+@"
    r"|\bauthorization\b\s*[:=]\s*['\"]?Bearer\s+[A-Za-z0-9_.-]{20,}"
    r"|\b(?:sessionid(?:_ss)?|sid_guard|passport_csrf_token)=[A-Za-z0-9_%.-]{20,}", re.I,
)
REQUIREMENT = re.compile(r"[A-Za-z0-9_.-]+(?:[<>=!~]+[0-9][A-Za-z0-9.*+-]*)(?:\s*,\s*[<>=!~]+[0-9][A-Za-z0-9.*+-]*)*")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require_type(path, predicate):
    info = path.lstat()
    if not predicate(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"expected an ordinary local path: {path.name}")
    return info


def read_local(root, name):
    parts = name.split("/")
    if any(not re.fullmatch(r"[\w.-]+", part) or part.startswith(".") or part.endswith(".")
           for part in parts):
        raise ValueError("invalid relative release path")
    require_type(root, stat.S_ISDIR)
    path = root
    for part in parts[:-1]:
        path = path / part
        require_type(path, stat.S_ISDIR)
    path = path / parts[-1]
    info = require_type(path, stat.S_ISREG)
    if info.st_nlink != 1:
        raise ValueError(f"hard-linked file: {name}")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError(f"changed while opening: {name}")
        return stream.read()


def check_config(text):
    ns = "{urn:schemas-microsoft-com:asm.v1}"
    config = ET.fromstring(text)
    expected = (
        ("configuration", {}), ("startup", {}),
        ("supportedRuntime", {"version": "v4.0", "sku": ".NETFramework,Version=v4.7.2"}),
        ("runtime", {}), (ns + "assemblyBinding", {}),
        (ns + "probing", {"privatePath": "desktop/runtime"}), ("appSettings", {}),
        ("add", {"key": "EnableWindowsFormsHighDpiAutoResizing", "value": "true"}),
    )
    if tuple((node.tag, node.attrib) for node in config.iter()) != expected:
        raise ValueError("Reva.exe.config differs from the approved clean configuration")


def check_file(name, data):
    if not data:
        raise ValueError(f"empty required file: {name}")
    if name in SDK and sha(data) != SDK[name]:
        raise ValueError(f"does not match WebView2 SDK 1.0.3912.50: {name}")
    if name == "Reva.exe":
        pe = struct.unpack_from("<I", data, 60)[0] if len(data) >= 64 else 0
        if data[:2] != b"MZ" or data[pe:pe + 6] != b"PE\x00\x00\x64\x86":
            raise ValueError("Reva.exe must be an x64 Windows executable")
    if PurePosixPath(name).suffix in {".dll", ".exe", ".ico"}:
        texts = (data.decode("latin1"), data.decode("utf-16-le", errors="ignore"),
                 data[1:].decode("utf-16-le", errors="ignore"))
    else:
        texts = (data.decode("utf-8-sig"),)
    for text in texts:
        for pattern, label in ((LOCAL_PATH, "local path"), (SECRET, "credential")):
            if match := pattern.search(text):
                line = text.count("\n", 0, match.start()) + 1
                raise ValueError(f"possible {label}: {name}:{line}")
    if name == "Reva.exe.config":
        check_config(texts[0])
    if name == "requirements.txt":
        specs = [line.partition("#")[0].strip() for line in texts[0].splitlines()]
        specs = [spec for spec in specs if spec]
        if not specs or any(not REQUIREMENT.fullmatch(spec) for spec in specs):
            raise ValueError("requirements.txt must contain only versioned package names")


def check_installer(data):
    block = re.search(r"(?m)^function\s+Test-ReleaseFiles\s*\{(?:\s*#[^\n]*\n)*\s*"
                      r"\$files\s*=\s*@\(([^)]*)\)", data.decode("utf-8-sig"))
    literal = r"'([\w./\\-]+)'"
    if not block or not re.fullmatch(rf"\s*{literal}(?:\s*,\s*{literal})*\s*,?\s*", block[1]):
        raise ValueError("Test-ReleaseFiles must contain a literal $files roster")
    names = [name.replace("\\", "/") for name in re.findall(literal, block[1])]
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("duplicate path in Test-ReleaseFiles")
    if outside := sorted(set(names) - set(FILES)):
        raise ValueError("installer requires files outside the release roster: " + ", ".join(outside))
    if unchecked := sorted(INSTALLER_FILES - set(names)):
        raise ValueError("runtime files missing from Test-ReleaseFiles: " + ", ".join(unchecked))
    return len(names)


def snapshot(root):
    if len({name.casefold() for name in FILES}) != len(FILES):
        raise ValueError("duplicate Windows path in the release roster")
    files = {}
    for name in FILES:
        try:
            data = read_local(root, name)
        except FileNotFoundError as error:
            raise ValueError(f"missing required file: {name}") from error
        check_file(name, data)
        files[name] = data
    if RELEASE in files:
        import json
        metadata = json.loads(files[RELEASE])
        if metadata.get('files') != {name: sha(files[name]) for name in UPDATE_FILES}:
            raise ValueError('Stale release metadata. Run tools/sign_update.py prepare again.')
    return files


def write_zip(path, files):
    with zipfile.ZipFile(path, "x") as archive:
        archive.comment = MARKER
        for name, data in files.items():
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def verify_zip(data, root, files, extracted):
    with zipfile.ZipFile(BytesIO(data)) as archive:
        if archive.comment != MARKER or tuple(archive.namelist()) != FILES:
            raise ValueError("ZIP file list differs from the release roster")
        for entry in archive.infolist():
            if (entry.orig_filename != entry.filename or entry.flag_bits & 1 or
                    entry.compress_type != zipfile.ZIP_DEFLATED or
                    not stat.S_ISREG(entry.external_attr >> 16) or entry.external_attr & 0x410 or
                    entry.file_size != len(files[entry.filename])):
                raise ValueError(f"unexpected ZIP entry metadata: {entry.filename}")
        if damaged := archive.testzip():
            raise ValueError(f"ZIP CRC check failed: {damaged}")
        archive.extractall(extracted)
    actual = {p.relative_to(extracted).as_posix() for p in extracted.rglob("*") if not p.is_dir()}
    if actual != set(files):
        raise ValueError("extracted file list differs from the release roster")
    for name, expected in files.items():
        if read_local(extracted, name) != expected or read_local(root, name) != expected:
            raise ValueError(f"extracted file or source differs from packaged bytes: {name}")


def check_previous(root, expected_hash):
    try:
        data = read_local(root, OUTPUT)
    except FileNotFoundError:
        if expected_hash:
            raise ValueError("the previous ZIP is missing") from None
        return
    if not expected_hash or sha(data) != expected_hash:
        raise ValueError(f"refusing to overwrite {OUTPUT}; refresh using its previous SHA-256")
    with zipfile.ZipFile(BytesIO(data)) as archive:
        if archive.comment != MARKER:
            raise ValueError("refusing to replace a ZIP from another tool")


def package(root, files, args):
    target = root / OUTPUT
    if not args.verify:
        target.parent.mkdir(exist_ok=True)
        check_previous(root, args.replace_sha256)
    require_type(target.parent, stat.S_ISDIR)
    with tempfile.TemporaryDirectory(prefix=".reva-package-", dir=target.parent) as temporary:
        stage = Path(temporary)
        candidate = stage / target.name
        if args.verify:
            data = read_local(root, OUTPUT)
        else:
            write_zip(candidate, files)
            data = candidate.read_bytes()
        verify_zip(data, root, files, stage / "extracted")
        if not args.verify:
            check_previous(root, args.replace_sha256)
            if args.replace_sha256:
                os.replace(candidate, target)
            elif os.name == "nt":
                os.rename(candidate, target)  # Windows refuses to replace a target here.
            else:
                os.link(candidate, target)  # Atomic creation without replacing a target.
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--replace-sha256", metavar="HASH", type=str.lower)
    args = parser.parse_args()
    if args.list:
        print("\n".join(FILES))
        return 0
    if args.replace_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", args.replace_sha256):
        parser.error("--replace-sha256 requires the previous ZIP's 64-character SHA-256")
    try:
        files = snapshot(ROOT)
        installer_count = check_installer(files["install.ps1"])
        data = package(ROOT, files, args)
        print(f"{OUTPUT}: {len(files)} files, {len(data):,} bytes, SHA-256 {sha(data)}")
        print(f"Test-ReleaseFiles: {installer_count} entries checked against the release roster")
    except (OSError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile) as error:
        print(f"Packaging failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
