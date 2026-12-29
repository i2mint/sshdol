"""``sync_to`` with the real rsync, and an ``ssh`` that runs the remote command here.

No SSH server needed: a small program named ``ssh``, first on the ``PATH``, stands in."""

import os
import shutil
import sys

import pytest

from sshdol.base import SshFiles, _file_away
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


NAMES = ["bin", "a/b in", "b*n", "b[i]n", "b?n", "b\\n", "b\\*", "b]\\n", "-b", "b\nn"]


@pytest.mark.parametrize("also_remote", [False, True])
@pytest.mark.parametrize("name", NAMES)
def test_a_recycle_bin_inside_the_target_is_kept(places, name, also_remote):
    expected = [f"{name}/gone.txt", "kept.txt"]
    if also_remote:
        (places / "remote" / name).mkdir(parents=True)
        (places / "remote" / name / "r.txt").write_text("r")
        expected.append(f"{name}/r.txt")
    for _ in range(3):
        _recycle(places, places / "target" / name)
        assert _files(places / "target") == sorted(expected)


def _recycle(places, recycle_bin, **options):
    sync_to(
        _store(places),
        str(places / "target"),
        delete_mode="recycle",
        recycle_bin=str(recycle_bin),
        **options,
    )


@pytest.mark.parametrize("where", ["bin", "target/bin"])
def test_everything_removed_from_one_place_is_kept(places, where):
    target, recycle_bin = places / "target", places / where
    for text in ("gone", "second", "third"):
        (target / "gone.txt").write_text(text)
        (target / "d").mkdir()
        (target / "d" / "x").write_text(text)
        _recycle(places, recycle_bin)
    assert {name: (recycle_bin / name).read_text() for name in _files(recycle_bin)} == {
        "gone.txt": "gone",
        "gone.2.txt": "second",
        "gone.3.txt": "third",
        "d/x": "gone",
        "d/x.2": "second",
        "d/x.3": "third",
    }
    assert [p.name for p in recycle_bin.iterdir() if p.name.startswith(".")] == []


def test_a_file_and_a_folder_of_the_same_name_are_both_kept(places):
    target, recycle_bin = places / "target", places / "bin"
    (target / "n").write_text("a file")
    _recycle(places, recycle_bin)
    (target / "n").mkdir()
    (target / "n" / "x").write_text("in a folder")
    (target / "n" / "link").symlink_to("x")
    _recycle(places, recycle_bin)
    (target / "n").write_text("a file again")
    _recycle(places, recycle_bin)
    assert _files(recycle_bin) == ["gone.txt", "n", "n.2/link", "n.2/x", "n.3"]
    assert (recycle_bin / "n.2" / "link").is_symlink()


def test_a_file_that_the_remote_replaces_is_kept_too(places):
    (places / "target" / "kept.txt").write_text("local, and longer")
    _recycle(places, places / "bin")
    assert (places / "target" / "kept.txt").read_text() == "kept"
    assert (places / "bin" / "kept.txt").read_text() == "local, and longer"


def test_what_was_moved_before_a_failure_is_filed_too(places):
    ssh = places / "programs" / "ssh"
    ssh.write_text(FAKE_SSH.replace("exec sh", "sh") + "\nexit 7\n")
    with pytest.raises(RuntimeError, match="rsync failed"):
        _recycle(places, places / "bin")
    assert _files(places / "bin") == ["gone.txt"]


def test_a_folder_that_may_not_be_written_to_is_filed(places):
    incoming = places / "incoming"
    (incoming / "d" / "e").mkdir(parents=True)
    (incoming / "d" / "e" / "x").write_text("x")
    (incoming / "d" / "e").chmod(0o500)
    (incoming / "d").chmod(0o500)
    _file_away(str(incoming), str(places / "bin"))
    assert _files(places / "bin") == ["d/e/x"] and not incoming.exists()


@pytest.mark.parametrize("recycle_bin", ["", "{target}", "{target}/", ".", "../link"])
def test_what_cannot_be_a_recycle_bin_is_refused(places, monkeypatch, recycle_bin):
    target = places / "target"
    monkeypatch.chdir(target)
    (places / "link").symlink_to(target)
    with pytest.raises(ValueError, match="recycle_bin"):
        _recycle(places, recycle_bin.format(target=target))
    assert _files(target) == ["gone.txt"]


def test_a_refused_call_leaves_nothing_in_the_recycle_bin(places):
    with pytest.raises(ValueError, match="control characters"):
        _recycle(places, places / "bin", subdir="a\nb")
    assert not (places / "bin").exists()


@pytest.mark.parametrize("user", [None, "me"])
def test_the_address_names_a_user_only_if_there_is_one(places, user):
    sync_to(_store(places, user=user), str(places / "target"))
    assert _files(places / "target") == ["gone.txt", "kept.txt"]
    asked = (places / "ssh.log").read_text()
    assert "None" not in asked
    assert ("-l me example.invalid" in asked) == (user == "me")
