"""Keep local application documents out of commits and pushes. Uses only the standard library."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile


MANIFEST = 'private-document-guard.json'
PRIVATE_ROOTS = {'data', 'playwright_profile', 'nodriver_profile'}


def git(*args, input=None):
    return subprocess.check_output(['git', *args], input=input)


def private_path(path):
    parts = PurePosixPath(path).parts
    return bool(parts and (parts[0].casefold() in PRIVATE_ROOTS
                           or any(part.casefold() == 'private-documents' for part in parts)))


def save_manifest(path, manifest):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.chmod(temporary, 0o600)
            json.dump(manifest, stream)
            stream.flush()
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def refresh(root, path, manifest):
    blobs = set(manifest['blobs'])
    for name in manifest['directories']:
        directory = root / name
        if directory.is_dir():
            for source in directory.rglob('*'):
                if source.is_file():
                    blobs.add(git('hash-object', '--', str(source)).decode().strip())
    updated = {**manifest, 'blobs': sorted(blobs)}
    if updated != manifest or not path.exists():
        save_manifest(path, updated)
    return blobs


def staged_entries():
    for item in git('ls-files', '--stage', '-z').split(b'\0'):
        if item:
            metadata, path = item.split(b'\t', 1)
            yield metadata.split()[1].decode(), os.fsdecode(path)


def pushed_entries(lines):
    tips = set()
    for line in lines:
        local_ref, local_oid, remote_ref, remote_oid = line.split()
        if local_oid.strip('0'):
            tips.add(local_oid)
    if not tips:
        return
    # Inspect all reachable history, including a document deleted from the tip. Historical copies must never be sent either.
    for item in git('rev-list', '--objects', *sorted(tips)).splitlines():
        oid, _, path = item.partition(b' ')
        yield oid.decode(), os.fsdecode(path)


def main():
    try:
        mode = sys.argv[1]
        root = Path(os.fsdecode(git('rev-parse', '--show-toplevel')).strip())
        os.chdir(root)
        common = Path(os.fsdecode(git('rev-parse', '--git-common-dir')).strip()).resolve()
        manifest_path = common / MANIFEST
        if mode == 'install':
            configured = subprocess.run(['git', 'config', '--local', '--get', 'core.hooksPath'], capture_output=True, text=True)
            if configured.stdout.strip() not in {'', '.githooks'}:
                raise ValueError('Existing hooksPath needs integrating; no existing hook configuration was replaced.')
            manifest = (json.loads(manifest_path.read_text()) if manifest_path.exists()
                        else {'directories': ['data/private-documents'], 'blobs': []})
            blobs = refresh(root, manifest_path, manifest)
            git('config', '--local', 'core.hooksPath', '.githooks')
            print(f'Private-document guards enabled locally; {len(blobs)} document fingerprints remain in Git metadata only.')
            return 0
        if mode not in {'check-index', 'check-push'}:
            raise ValueError('Use install, check-index or check-push.')
        if not manifest_path.exists():
            raise ValueError('Run python3 tools/private_document_guard.py install before committing or pushing.')
        protected = refresh(root, manifest_path, json.loads(manifest_path.read_text()))
        entries = staged_entries() if mode == 'check-index' else pushed_entries(sys.stdin)
        blocked = [(oid, path) for oid, path in entries if oid in protected or private_path(path)]
        if blocked:
            # Never print document contents, fingerprints, or private paths into shared commit/push logs.
            print('Blocked: private application documents or local state are present in the commit/push history. '
                  'Remove them from Git before retrying.', file=sys.stderr)
            return 1
        return 0
    except (OSError, ValueError, KeyError, IndexError, subprocess.CalledProcessError) as error:
        print(f'Private-document guard could not complete ({type(error).__name__}); commit/push blocked.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
