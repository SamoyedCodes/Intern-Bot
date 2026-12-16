"""Exercise the real Git hooks against disposable local repositories and fictional documents."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def command(repo, *args, check=True):
    result = subprocess.run(['git', *args], cwd=repo, capture_output=True, text=True,
                            env={**os.environ, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull})
    if check:
        assert result.returncode == 0, result.stderr
    return result


@pytest.fixture
def guarded_repo(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    command(repo, 'init', '-b', 'main')
    command(repo, 'config', 'user.name', 'Example Tester')
    command(repo, 'config', 'user.email', 'example@example.test')
    for relative in ('tools/private_document_guard.py', '.githooks/pre-commit', '.githooks/pre-push'):
        destination = repo / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    (repo / '.gitignore').write_text('data/\n**/private-documents/\n')
    private = repo / 'data/private-documents/fixture.pdf'
    private.parent.mkdir(parents=True)
    private.write_bytes(b'%PDF fictional private document, original version')
    result = subprocess.run([sys.executable, 'tools/private_document_guard.py', 'install'], cwd=repo,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    command(repo, 'add', '.gitignore', '.githooks', 'tools')
    command(repo, 'commit', '-m', 'Public source only')
    return repo, private


@pytest.mark.parametrize('target, same_document', [
    ('data/private-documents/fixture.pdf', True),
    ('renamed-copy.txt', True),
    ('data/browser/cookies.json', False),
    ('nested/private-documents/another.txt', False),
])
def test_force_adding_private_files_or_renamed_copies_cannot_commit(guarded_repo, target, same_document):
    repo, private = guarded_repo
    destination = repo / target
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(private.read_bytes() if same_document else b'fictional local state')
    command(repo, 'add', '-f', '--', target)
    before = command(repo, 'rev-parse', 'HEAD').stdout
    result = command(repo, 'commit', '-m', 'Must be blocked', check=False)
    assert result.returncode != 0 and 'Blocked: private application documents' in result.stderr
    assert command(repo, 'rev-parse', 'HEAD').stdout == before
    assert private.read_bytes() not in result.stderr.encode()


def test_public_documents_with_different_contents_can_commit(guarded_repo):
    repo, private = guarded_repo
    public = repo / 'docs/resume.pdf'
    public.parent.mkdir()
    public.write_bytes(b'%PDF fictional public sample')
    command(repo, 'add', 'docs/resume.pdf')
    command(repo, 'commit', '-m', 'Public sample')
    assert not command(repo, 'ls-files', 'data', '.git/private-document-guard.json').stdout


def test_new_private_versions_are_registered_without_forgetting_older_versions(guarded_repo):
    repo, private = guarded_repo
    original = private.read_bytes()
    private.write_bytes(b'%PDF fictional revised private document')
    copy = repo / 'copy.txt'
    for content in (private.read_bytes(), original):
        copy.write_bytes(content)
        command(repo, 'add', 'copy.txt')
        result = command(repo, 'commit', '-m', 'Must be blocked', check=False)
        assert result.returncode != 0 and 'Blocked: private application documents' in result.stderr


def test_push_rejects_a_private_document_in_an_earlier_commit_after_it_was_deleted(guarded_repo, tmp_path):
    repo, private = guarded_repo
    copy = repo / 'innocent-name.txt'
    copy.write_bytes(private.read_bytes())
    command(repo, 'add', 'innocent-name.txt')
    # Simulate an older unguarded commit. All data and the receiving remote are disposable fixtures.
    command(repo, '-c', 'core.hooksPath=/dev/null', 'commit', '-m', 'Earlier private copy')
    command(repo, 'rm', 'innocent-name.txt')
    command(repo, 'commit', '-m', 'Removed from tip')
    remote = tmp_path / 'remote.git'
    command(repo, 'init', '--bare', str(remote))
    result = command(repo, 'push', str(remote), 'main', check=False)
    assert result.returncode != 0 and 'Blocked: private application documents' in result.stderr
    assert not command(repo, '--git-dir='+str(remote), 'show-ref', check=False).stdout


def test_missing_local_fingerprints_block_commits_instead_of_silently_disabling_protection(guarded_repo):
    repo, private = guarded_repo
    (repo / '.git/private-document-guard.json').unlink()
    (repo / 'public.txt').write_text('public source')
    command(repo, 'add', 'public.txt')
    result = command(repo, 'commit', '-m', 'Must be blocked', check=False)
    assert result.returncode != 0 and 'guard could not complete' in result.stderr
