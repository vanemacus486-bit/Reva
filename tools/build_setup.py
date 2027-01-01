"""Build a per-user NSIS installer from a clean Reva release and a private runtime."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import bundle_runtime
import tempfile

import package_windows as release

ROOT = release.ROOT
TOOLS = ROOT / 'tools'
OUTPUT = 'Reva-Setup-x64.exe'


def collect(runtime):
    files = release.snapshot(ROOT)
    release.check_installer(files['install.ps1'])
    # Source and ZIP setup scripts assume a separate pip-managed environment.
    for name in ('install.ps1', 'install.cmd'):
        del files[name]
    files['desktop/check_runtime.py'] = (TOOLS / 'check_runtime.py').read_bytes()
    manifest = bundle_runtime.checked_inventory(runtime)
    for line in manifest.decode('utf-8').splitlines()[1:]:
        if line.startswith('dir '):
            continue
        digest, name = line.split('  ', 1)
        data = (runtime / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'Changed runtime file: {name}')
        files['venv/' + name] = data
    return files


def nsis_lists(tmp, files):
    install, remove = [], []
    # Check every existing parent before following it, including on uninstall.
    dirs = {parent for name in files for parent in Path(name).parents}
    guard = []
    for folder in sorted(dirs, key=lambda d: (len(d.parts), str(d))):
        suffix = '\\' + str(folder) if folder.parts else ''
        guard.extend([f'System::Call \'kernel32::GetFileAttributesW(w "$INSTDIR{suffix}") i .r0\'',
                      '${If} $0 != -1', '  IntOp $0 $0 & 0x400', '  ${If} $0 != 0',
                      '    !insertmacro fail "安装目录包含链接。为保护原文件，已停止操作。" 13',
                      '  ${EndIf}', '${EndIf}'])
    for folder in sorted({Path(n).parent for n in files}):
        suffix = '\\' + str(folder) if folder.parts else ''
        install.append(f'SetOutPath "$INSTDIR{suffix}"')
        for src in sorted((tmp / 'payload' / folder).iterdir()):
            if src.is_file():
                install.append(f'File "${{BUILD}}\\payload{suffix}\\{src.name}"')
                remove.append(f'Delete "$INSTDIR{suffix}\\{src.name}"')
    for folder in sorted(dirs, key=lambda d: (-len(d.parts), str(d))):
        if folder.parts:
            remove.append(f'RMDir "$INSTDIR\\{folder}"')
    for name, lines in [('install', install), ('remove', remove), ('guard', guard)]:
        (tmp / (name + '.nsh')).write_text('\n'.join(lines) + '\n', encoding='utf-8-sig')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, default=ROOT/'dist/runtime')
    parser.add_argument('--output', type=Path, default=ROOT/'dist'/OUTPUT)
    parser.add_argument('--makensis', default=shutil.which('makensis') or str(Path(os.environ['LOCALAPPDATA'])/'tauri/NSIS/Bin/makensis.exe'))
    args = parser.parse_args()
    output = args.output.absolute()
    if output.exists():
        raise FileExistsError('Choose a new output file to avoid overwriting a prior build')
    output.parent.mkdir(exist_ok=True, parents=True)
    files = collect(args.runtime.absolute())
    total = sum(len(data) for data in files.values())
    with tempfile.TemporaryDirectory(prefix='setup-', dir=output.parent) as scratch:
        tmp = Path(scratch)
        for name, data in files.items():
            dest = tmp / 'payload' / name
            if '$' in name or '"' in name or not dest.resolve().is_relative_to(tmp / 'payload'):
                raise ValueError(f'Unexpected installer path: {name}')
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        nsis_lists(tmp, files)
        installer = tmp / OUTPUT
        cmd = [args.makensis, '/V2', '/INPUTCHARSET', 'UTF8', f'/DSOURCE={ROOT}', f'/DBUILD={tmp}',
               f'/DOUTPUT={installer}', f'/DSIZE_MB={(total+1048575)//1048576}', f'/DSIZE_KB={(total+1023)//1024}',
               str(TOOLS / 'RevaSetup.nsi')]
        subprocess.run(cmd, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        installer.rename(output)
    print(f'{output.name}: {len(files)} files, {total:,} bytes installed, {output.stat().st_size:,} bytes packed')
    print('SHA256', hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()
