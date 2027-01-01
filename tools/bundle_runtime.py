r"""Build and relocate-test Reva's offline Windows x64 runtime from local inputs.

Run from the project root with venv\Scripts\python.exe -I -S -B (see --help).
No downloads. The source venv supplies wheel files and build-time packaging
helpers. The base CPython installation supplies the standard runtime.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import importlib.metadata as metadata
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile


SOURCE = Path(__file__).resolve().parents[1]
SITE = Path("Lib/site-packages")
MANIFEST = "runtime.sha256"
VERSION = (3, 14, 9)
CORE = (
    "python.exe", "pythonw.exe", "python314.dll", "python3.dll",
    "vcruntime140.dll", "vcruntime140_1.dll",
)
PTH = "python314.zip\n.\n../Lib/site-packages\n../../\n"
STDLIB_EXCLUDE = {
    "site-packages", "ensurepip", "idlelib", "tkinter", "turtledemo", "turtle.py", "test",
}
NATIVE_EXCLUDE = {"_tkinter.pyd", "tcl90.dll", "tcl9tk90.dll", "libtommath.dll"}
PAYLOAD = {
    "certifi": {"certifi"},
    "cffi": {"cffi", "_cffi_backend.cp314-win_amd64.pyd"},
    "cryptography": {"cryptography"},
    "curl-cffi": {"curl_cffi", "curl_cffi.libs"},
    "ecdsa": {"ecdsa"},
    "greenlet": {"greenlet"},
    "playwright": {"playwright"},
    "pycparser": {"pycparser"},
    "pyee": {"pyee"},
    "six": {"six.py"},
    "typing-extensions": {"typing_extensions.py"},
}
DRIVER = Path("playwright/driver")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def local(path, kind):
    info = path.lstat()
    require(kind(info.st_mode) and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            f"Expected an ordinary local file or directory: {path.name}")
    return path


def local_file(root, relative):
    path = root
    for part in relative.parts[:-1]:
        path = local(path / part, stat.S_ISDIR)
    return local(path / relative.name, stat.S_ISREG)


def require_x64(path):
    with path.open("rb") as stream:
        header = stream.read(64)
        require(len(header) == 64 and header[:2] == b"MZ", f"Missing PE header: {path.name}")
        stream.seek(struct.unpack_from("<I", header, 60)[0])
        require(stream.read(6) == b"PE\0\0\x64\x86", f"Expected x64 PE: {path.name}")


def copy_cpython(base, target):
    scripts = target / "Scripts"
    scripts.mkdir(parents=True)
    for name in CORE:
        source = local_file(base, Path(name))
        require_x64(source)
        shutil.copyfile(source, scripts / name)
    shutil.copyfile(local_file(base, Path("LICENSE.txt")), target / "LICENSE.python.txt")
    for source in sorted(local(base / "DLLs", stat.S_ISDIR).iterdir()):
        if source.suffix.lower() in {".pyd", ".dll"} and source.name not in NATIVE_EXCLUDE:
            local(source, stat.S_ISREG)
            require_x64(source)
            shutil.copyfile(source, scripts / source.name)
    (scripts / "python314._pth").write_text(PTH, encoding="ascii", newline="\n")

    # Bundle source, not developer bytecode. Fixed ZIP metadata keeps identical inputs reproducible.
    lib = local(base / "Lib", stat.S_ISDIR)
    with zipfile.ZipFile(scripts / "python314.zip", "w") as archive:
        for folder, dirs, files in lib.walk(on_error=raise_walk_error):
            excluded = STDLIB_EXCLUDE if folder == lib else {"test", "tests"}
            dirs[:] = sorted(set(dirs) - excluded - {"__pycache__"})
            for name in dirs:
                local(folder / name, stat.S_ISDIR)
            for name in sorted(set(files) - excluded):
                if name.endswith((".pyc", ".pyo", ".pth")):
                    continue
                source = local(folder / name, stat.S_ISREG)
                info = zipfile.ZipInfo(source.relative_to(lib).as_posix())
                archive.writestr(info, source.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)


def raise_walk_error(error):
    raise error


def wheel_closure(site):
    # Use pip's PEP 440/508 parser from the trusted build venv only.
    sys.path.append(str(site))
    try:
        from pip._vendor.packaging.requirements import Requirement
        from pip._vendor.packaging.specifiers import SpecifierSet
        from pip._vendor.packaging.tags import parse_tag, sys_tags
        from pip._vendor.packaging.utils import canonicalize_name
    finally:
        sys.path.pop()

    available = {}
    for dist in metadata.distributions(path=[str(site)]):
        name = canonicalize_name(dist.metadata.get("Name", ""))
        if name in PAYLOAD:
            require(name not in available, f"Duplicate distribution: {name}")
            available[name] = dist
    requirements = [line.partition("#")[0].strip() for line in
                    (SOURCE / "requirements.txt").read_text(encoding="utf-8-sig").splitlines()]
    pending = [Requirement(line) for line in requirements if line]
    selected = {}
    compatible = set(sys_tags())
    while pending:
        requirement = pending.pop()
        if requirement.marker and not requirement.marker.evaluate({"extra": ""}):
            continue
        name = canonicalize_name(requirement.name)
        require(not requirement.extras and not requirement.url and name in PAYLOAD,
                f"Requirement outside runtime allowlist: {requirement}")
        require(name in available, f"Missing distribution: {name}")
        dist = available[name]
        require(dist.version in requirement.specifier, f"{name} {dist.version} violates {requirement}")
        if name not in selected:
            python = dist.metadata.get("Requires-Python", "")
            require(".".join(map(str, VERSION)) in SpecifierSet(python), f"Incompatible Python: {name}")
            tags = [tag for line in (dist.read_text("WHEEL") or "").splitlines()
                    if line.startswith("Tag: ") for tag in parse_tag(line[5:])]
            require(not compatible.isdisjoint(tags), f"No compatible wheel tag: {name}")
            selected[name] = dist
            pending.extend(Requirement(item) for item in dist.requires or ())
    require(selected.keys() == PAYLOAD.keys(), "Dependency closure differs from runtime allowlist")
    return selected


def copy_wheel(site, target, name, dist, copied):
    info_name = f"{name.replace('-', '_')}-{dist.version}.dist-info"
    require(re.fullmatch(r"[A-Za-z0-9_.!+\-]+\.dist-info", info_name), f"Invalid metadata path: {name}")
    record = Path(info_name, "RECORD")
    allowed = PAYLOAD[name] | {info_name}
    kept = []
    seen = set()
    with local_file(site, record).open(encoding="utf-8", newline="") as stream:
        for value, digest, size in csv.reader(stream, strict=True):
            require("\\" not in value and value not in seen, f"Invalid RECORD path: {value!r}")
            seen.add(value)
            # pip-generated scripts and installed development headers point outside purelib.
            if re.fullmatch(r"\.\./\.\./(?:Scripts/[^/]+\.exe|include/site/python3\.14/greenlet/greenlet\.h)", value):
                continue
            parts = value.split("/")
            require(all(part not in {"", ".", ".."} and not os.path.isreserved(part)
                        for part in parts), f"Unsafe RECORD path: {value!r}")
            relative = PurePosixPath(value)
            if "__pycache__" in parts or relative.suffix in {".pyc", ".pyo"}:
                continue
            require(parts[0] in allowed and relative.suffix.lower() != ".pth",
                    f"Unexpected RECORD path for {name}: {value!r}")
            if len(parts) == 2 and parts[0] == info_name and parts[1] in {
                "RECORD", "INSTALLER", "REQUESTED", "direct_url.json",
            }:
                continue
            require(value.casefold() not in copied, f"Wheel payload collision: {value}")
            require(re.fullmatch(r"sha256=[A-Za-z0-9_-]{43}", digest) and re.fullmatch(r"[0-9]+", size),
                    f"Missing SHA-256 or size in RECORD: {value}")
            dest = target / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local_file(site, relative), dest)
            with dest.open("rb") as payload:
                actual = base64.urlsafe_b64encode(hashlib.file_digest(payload, "sha256").digest())
            require(dest.stat().st_size == int(size) and actual.rstrip(b"=").decode("ascii") == digest[7:],
                    f"RECORD integrity check failed: {value}")
            kept.append((value, digest, size))
            copied.add(value.casefold())

    for item in ("METADATA", "WHEEL"):
        require(f"{info_name}/{item}".casefold() in copied, f"Missing wheel metadata: {name}/{item}")
    licenses = dist.metadata.get_all("License-File", ())
    require(licenses, f"Distribution lacks License-File metadata: {name}")
    for license_file in licenses:
        require(any(f"{info_name}/{prefix}{license_file}".casefold() in copied
                    for prefix in ("", "licenses/")), f"Missing wheel license: {name}/{license_file}")
    with (target / record).open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerows([*sorted(kept), (record.as_posix(), "", "")])


def build(target, input_site, distributions):
    copy_cpython(local(Path(sys.base_prefix), stat.S_ISDIR), target)
    site = target / SITE
    seen = set()
    for name, dist in sorted(distributions.items()):
        copy_wheel(input_site, site, name, dist, seen)
    for item in ("node.exe", "LICENSE", "package/cli.js", "package/package.json", "package/LICENSE"):
        require((site / DRIVER / item).stat().st_size > 0, f"Missing Playwright driver asset: {item}")
    require_x64(site / DRIVER / "node.exe")


def source_fixture(install):
    # Use the production install manifest. Include only local modules and their UI/JS assets.
    script = (SOURCE / "install.ps1").read_text(encoding="utf-8-sig")
    block = re.search(r"(?ms)^    \$files = @\(\s*(.*?)^    \)", script)
    require(block, "Cannot locate the installer file manifest")
    for value in re.findall(r"'([^']+)'", block[1]):
        relative = Path(value)
        if relative.suffix == ".py" or relative.parts[0] == "assets" or (
                relative.parts[0] == "douyin_signer" and relative.suffix == ".js"):
            dest = install / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local_file(SOURCE, relative), dest)


def verify(target, scratch, *, relocated):
    install = scratch / "中文 安装目录"
    runtime = install / "venv"
    if relocated:
        shutil.copytree(target, runtime)
    else:
        require(target == runtime, "Expected candidate in the relocated fixture")
    source_fixture(install)
    profile = scratch / "隔离 用户目录"
    profile.mkdir()
    for name in ("Local", "Roaming", "Temp"):
        (profile / name).mkdir()
    system = Path(os.environ["SYSTEMROOT"])
    env = {
        "SYSTEMROOT": str(system), "WINDIR": str(system), "PATH": str(system / "System32"),
        "USERPROFILE": str(profile), "HOME": str(profile), "TEMP": str(profile / "Temp"),
        "TMP": str(profile / "Temp"), "APPDATA": str(profile / "Roaming"),
        "LOCALAPPDATA": str(profile / "Local"), "BRIDGE_HOME": str(install),
        "PYTHONHOME": str(profile / "bogus-home"), "PYTHONPATH": str(profile / "bogus-path"),
        "PYTHONUSERBASE": str(profile / "bogus-user"), "PLAYWRIGHT_BROWSERS_PATH": str(profile / "browsers"),
        "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
    }
    probe = Path(__file__).with_name("test_bundle_runtime.py").read_bytes()
    for name in ("python.exe", "pythonw.exe"):
        result_file = scratch / f"{name}.txt"
        exe = runtime / "Scripts" / name
        command = [str(exe), "-B", "-c", probe.decode("utf-8"), str(runtime), str(result_file)]
        result = subprocess.run(command, cwd=profile, env=env, capture_output=True, timeout=40,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        report = result_file.read_text(encoding="utf-8") if result_file.is_file() else ""
        require(result.returncode == 0 and report.startswith("PASS "),
                f"{name} relocated probe failed (exit {result.returncode}):\n"
                + (report or result.stderr.decode("utf-8", errors="replace")))
        print(f"{name}: {report.strip()}")


def inventory(root):
    entries = ["Reva Windows x64 runtime v1"]
    for folder, dirs, files in root.walk(on_error=raise_walk_error):
        dirs.sort()
        for name in dirs:
            path = local(folder / name, stat.S_ISDIR)
            entries.append(f"dir {path.relative_to(root).as_posix()}")
        for name in sorted(files):
            path = local(folder / name, stat.S_ISREG)
            if path == root / MANIFEST:
                continue
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            entries.append(f"{digest}  {path.relative_to(root).as_posix()}")
    return ("\n".join(entries) + "\n").encode("utf-8")


def checked_inventory(output):
    local(output, stat.S_ISDIR)
    marker = output / MANIFEST
    require(marker.is_file(), f"Existing output has no Reva runtime manifest: {output}")
    expected = local(marker, stat.S_ISREG).read_bytes()
    require(inventory(output) == expected, f"Existing runtime differs from its manifest: {output}")
    return expected


def publish(candidate, output, expected):
    lock = output.with_name(output.name + ".bundle-lock")
    lock.mkdir()
    try:
        if not os.path.lexists(output):
            candidate.rename(output)
            return
        if checked_inventory(output) == expected:
            return
        backup = Path(tempfile.mkdtemp(prefix=".runtime-backup-", dir=output.parent))
        previous = backup / "previous"
        try:
            output.rename(previous)
        except OSError:
            backup.rmdir()
            raise
        try:
            candidate.rename(output)
        except OSError:
            # Leave the verified previous tree recoverable if another process occupies output.
            try:
                previous.rename(output)
            except OSError as error:
                raise ValueError(f"Could not restore previous runtime at {previous}: {error}") from error
            backup.rmdir()
            raise
        shutil.rmtree(backup)
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venv", type=Path, default=SOURCE / "venv", help="dependency source (default: source root/venv)")
    parser.add_argument("--output", type=Path, default=SOURCE / "dist" / "runtime",
                        help="runtime destination (default: source root/dist/runtime)")
    parser.add_argument("--check", action="store_true", help="relocate-test the existing output without rebuilding")
    args = parser.parse_args()
    require(sys.platform == "win32" and sys.version_info[:3] == VERSION and struct.calcsize("P") == 8,
            "Run with standard Windows x64 CPython 3.14.9")
    require(sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode,
            "Run the builder with -I -S -B")
    output = Path(os.path.abspath(args.output))
    venv = Path(os.path.abspath(args.venv))
    base = Path(sys.base_prefix)
    require(output.parent.resolve() == output.parent and venv.resolve() == venv,
            "Use ordinary local paths for output and venv")
    require(not SOURCE.is_relative_to(output) and not base.is_relative_to(output)
            and not output.is_relative_to(base) and not output.is_relative_to(venv)
            and not venv.is_relative_to(output), "Output overlaps its source inputs")
    if args.check or os.path.lexists(output):
        checked_inventory(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    local(output.parent, stat.S_ISDIR)

    with tempfile.TemporaryDirectory(prefix="Reva 运行时 ", dir=output.parent) as directory:
        scratch = Path(directory)
        if args.check:
            verify(output, scratch, relocated=True)
        else:
            input_site = venv / SITE
            for path in (venv, input_site.parent, input_site):
                local(path, stat.S_ISDIR)
            distributions = wheel_closure(input_site)
            candidate = scratch / "中文 安装目录" / "venv"
            build(candidate, input_site, distributions)
            verify(candidate, scratch, relocated=False)
            manifest = inventory(candidate)
            (candidate / MANIFEST).write_bytes(manifest)
            publish(candidate, output, manifest)
            print("Distributions:", ", ".join(f"{name}=={dist.version}" for name, dist in sorted(distributions.items())))
    files = [path for path in output.rglob("*") if path.is_file()]
    size = sum(path.stat().st_size for path in files)
    print(f"{output}: {len(files)} files, {size:,} bytes ({size / (1024 ** 2):.2f} MiB)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Runtime bundle failed: {error}")
