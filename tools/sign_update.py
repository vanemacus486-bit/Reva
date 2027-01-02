"""Provision a clean release and sign its verified Windows ZIP. Never uploads."""
import argparse
import base64
import getpass
import json
from pathlib import Path
import sys
import tempfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import package_windows as package
import reva_update as update


def metadata(files, repo, version, key):
    if 'REVA_UPDATE_CHILD'.encode('utf-16le') not in files['Reva.exe']:
        raise ValueError('Build the update-aware Reva.exe first')
    return update.validate(dict(repo=repo, version=version,
                                public_key=key.public_key().public_bytes_raw().hex(),
                                files={name: update.digest(files[name]) for name in package.UPDATE_FILES}))


def sign(config, archive, key):
    payload = dict(repo=config['repo'], version=config['version'],
                   bytes=len(archive), sha256=update.digest(archive))
    signature = key.sign(update.CONTEXT + update.canonical(payload))
    envelope = dict(release=payload, signature=base64.b64encode(signature).decode('ascii'))
    update.verify_manifest(config, envelope)
    update.unpack(config, payload, archive)
    return update.canonical(envelope)


def build(root, key):
    files = package.snapshot(root)
    package.check_installer(files['install.ps1'])
    config = update.validate(json.loads(files[update.CONFIG]))
    archive = package.read_local(root, package.OUTPUT)
    with tempfile.TemporaryDirectory(dir=root / 'dist') as temp:
        package.verify_zip(archive, root, files, Path(temp) / 'unpacked')
    target = root / 'dist' / update.MANIFEST
    update.atomic(target, sign(config, archive, key))
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for mode in ('keygen', 'prepare', 'sign'):
        sub = commands.add_parser(mode)
        sub.add_argument('--key', type=Path, required=True)
        if mode == 'prepare':
            sub.add_argument('--repo', required=True, help='GitHub owner/repository')
            sub.add_argument('--version', required=True, help='Stable X.Y.Z without the v prefix')
    args = parser.parse_args()
    root = package.ROOT
    if args.key.resolve().is_relative_to(root.resolve()):
        parser.error('Keep the encrypted signing key outside the release tree')
    if not sys.stdin.isatty():
        parser.error('Run in an interactive terminal for secure password input')
    password = getpass.getpass('Signing key password: ').encode()
    if args.command == 'keygen':
        if len(password) < 16 or password != getpass.getpass('Repeat password: ').encode():
            parser.error('Use a matching password of at least 16 bytes')
        data = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(password))
        with args.key.open('xb') as stream:
            stream.write(data)
        return
    key = serialization.load_pem_private_key(args.key.read_bytes(), password)
    if not isinstance(key, Ed25519PrivateKey):
        parser.error('An Ed25519 release key is required')
    if args.command == 'prepare':
        files = {name: package.read_local(root, name) for name in package.UPDATE_FILES}
        for name, data in files.items():
            package.check_file(name, data)
        config = metadata(files, args.repo, args.version, key)
        target = root / update.CONFIG
        if target.exists():
            previous = update.load(target)
            if any(previous[k] != config[k] for k in ('repo', 'public_key')):
                parser.error('Existing release belongs to a different publisher')
        update.atomic(target, update.canonical(config))
        print('Provisioned', args.version, '- now build the ZIP and installer')
    else:
        print('Verified and signed:', build(root, key).name)


if __name__ == '__main__':
    main()
