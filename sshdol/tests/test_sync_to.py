"""``sync_to`` with the real rsync, and an ``ssh`` that runs the remote command here.

No SSH server needed: a small program named ``ssh``, first on the ``PATH``, stands in."""

import os
import shutil
import sys

import pytest

from sshdol.base import SshFiles
from sshdol.ops import sync_to

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("rsync") is None,
    reason="needs rsync and a POSIX shell",
)

FAKE_SSH = """#!/bin/sh
echo "$@" >> "$FAKE_SSH_LOG"
while :; do
  case "$1" in
    -*) shift 2 ;;
    *) break ;;
  esac
done
shift
exec sh -c "$*"
"""


@pytest.fixture
def places(tmp_path, monkeypatch):
    for name in ("programs", "remote", "home", "current", "target"):
        (tmp_path / name).mkdir()
    ssh = tmp_path / "programs" / "ssh"
    ssh.write_text(FAKE_SSH)
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", str(ssh.parent), prepend=os.pathsep)
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SSHDOL_SYNC_TO_EXTRA_SSH_OPTIONS", raising=False)
    monkeypatch.chdir(tmp_path / "current")
    (tmp_path / "remote" / "kept.txt").write_text("kept")
    (tmp_path / "target" / "gone.txt").write_text("gone")
    return tmp_path


def _store(places, *, user=None):
    s = SshFiles.__new__(SshFiles)
    s.__dict__.update(
        _allow_escape=False,
        _conn_user=user,
        _conn_host="example.invalid",
        _conn_port=22,
        _conn_key_filename=None,
        rootdir=str(places / "remote"),
    )
    return s


def _files(folder):
    return sorted(
        str(p.relative_to(folder)) for p in folder.rglob("*") if not p.is_dir()
    )


@pytest.mark.parametrize(
    "recycle_bin, where",
    [
        ("~/bin", "home/bin"),
        ("bin", "current/bin"),
        ("./some/../bin", "current/bin"),
        ("{places}/bin", "bin"),
    ],
)
def test_what_is_removed_goes_to_the_recycle_bin(places, recycle_bin, where):
    for _ in range(2):  # the second mirror finds nothing more to remove
        sync_to(
            _store(places),
            str(places / "target"),
            delete_mode="recycle",
            recycle_bin=recycle_bin.format(places=places),
        )
        assert _files(places / where) == ["gone.txt"]
        assert _files(places / "target") == ["kept.txt"]
    assert not (places / "current" / "~").exists()


@pytest.mark.parametrize(
    "name", ["bin", "a/b in", "b*n", "b[i]n", "b?n", "b\\n", "b\\*"]
)
def test_a_recycle_bin_inside_the_target_is_kept(places, name):
    for _ in range(3):
        sync_to(
            _store(places),
            str(places / "target"),
            delete_mode="recycle",
            recycle_bin=str(places / "target" / name),
        )
        assert _files(places / "target") == sorted([f"{name}/gone.txt", "kept.txt"])


@pytest.mark.parametrize("user", [None, "me"])
def test_the_address_names_a_user_only_if_there_is_one(places, user):
    sync_to(_store(places, user=user), str(places / "target"))
    assert _files(places / "target") == ["gone.txt", "kept.txt"]
    asked = (places / "ssh.log").read_text()
    assert "None" not in asked
    assert ("-l me example.invalid" in asked) == (user == "me")
