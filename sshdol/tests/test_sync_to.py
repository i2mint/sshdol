"""``sync_to`` with the real rsync, and an ``ssh`` that runs the remote command here.

No SSH server needed: a small program named ``ssh``, first on the ``PATH``, stands in."""

import multiprocessing
import os
import shutil
import sys
from unittest import mock

import pytest

from sshdol import base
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


NAMES = [
    "bin",
    "a/b in",
    "b*n",
    "b[i]n",
    "b?n",
    "b\\n",
    "b\\*",
    "b]\\n",
    "-b",
    "b\nn",
    "..b",
]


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
    (places / "bin").mkdir()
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


def test_an_empty_recycle_bin_is_refused_wherever_the_call_is_made(places):
    with pytest.raises(ValueError, match="recycle_bin is empty"):
        _recycle(places, "")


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


def test_a_number_given_to_a_file_is_not_the_name_of_a_folder(places):
    target, recycle_bin = places / "target", places / "bin"
    recycle_bin.mkdir()
    (recycle_bin / "x").write_text("first")
    (target / "x").write_text("second")
    (target / "x.2").mkdir()
    (target / "x.2" / "in").write_text("in a folder")
    _recycle(places, recycle_bin)
    found = {name: (recycle_bin / name).read_text() for name in _files(recycle_bin)}
    assert sorted(found.values()) == ["first", "gone", "in a folder", "second"]
    assert [p.name for p in recycle_bin.iterdir() if p.name.startswith(".")] == []


def _file_away_many(folder, number, start):
    start.wait(20)
    for i in range(20):
        incoming = folder / f"incoming-{number}-{i}"
        (incoming / "d").mkdir(parents=True)
        for name in ("a.txt", "b", "d/c"):
            (incoming / name).write_text(f"{number} {i} {name}")
        _file_away(str(incoming), str(folder / "bin"))


def test_two_syncs_at_a_time_do_not_overwrite_each_other(places):
    (places / "bin").mkdir()
    context = multiprocessing.get_context("fork")
    start = context.Barrier(4)
    processes = [
        context.Process(target=_file_away_many, args=(places, n, start))
        for n in range(4)
    ]
    for p in processes:
        p.start()
    for p in processes:
        p.join(60)
    assert [p.exitcode for p in processes] == [0] * 4
    found = [(places / "bin" / name).read_text() for name in _files(places / "bin")]
    assert len(found) == len(set(found)) == 4 * 20 * 3


def test_folders_keep_their_mode_in_the_bin(places):
    (places / "bin" / "old").mkdir(parents=True)
    (places / "bin" / "old").chmod(0o755)
    for name, mode in (("private", 0o700), ("open", 0o755), ("old", 0o700)):
        (places / "target" / name).mkdir()
        (places / "target" / name / "x").write_text("x")
        (places / "target" / name).chmod(mode)
    _recycle(places, places / "bin")
    modes = {p.name: p.stat().st_mode & 0o777 for p in (places / "bin").iterdir()}
    assert modes == {"private": 0o700, "open": 0o755, "old": 0o755, "gone.txt": 0o644}


def _another_group():
    """A group, not the usual one, that a file may be given to here, if there is one"""
    if os.geteuid() == 0:
        return 12345
    return next((g for g in os.getgroups() if g != os.getegid()), None)


def test_folders_keep_their_group_in_the_bin(places):
    if (group := _another_group()) is None:
        pytest.skip("needs a second group")
    folder = places / "target" / "d"
    folder.mkdir()
    (folder / "x").write_text("x")
    os.chown(folder, -1, group)
    folder.chmod(0o750)
    _recycle(places, places / "bin")
    found = (places / "bin" / "d").stat()
    assert (found.st_gid, found.st_mode & 0o777) == (group, 0o750)


def test_a_folder_whose_group_can_not_be_kept_is_for_its_owner_only(places):
    (places / "target" / "d").mkdir()
    (places / "target" / "d" / "x").write_text("x")
    (places / "target" / "d").chmod(0o750)
    with mock.patch.object(base.os, "chown", side_effect=PermissionError):
        _recycle(places, places / "bin")
    assert (places / "bin" / "d").stat().st_mode & 0o777 == 0o700
    assert (places / "bin" / "d" / "x").read_text() == "x"


def test_a_link_to_a_folder_is_filed_as_a_link(places):
    incoming, recycle_bin, other = (places / n for n in ("incoming", "bin", "other"))
    for folder in (incoming, recycle_bin, other):
        folder.mkdir()
    (other / "theirs").write_text("theirs")
    (incoming / "link").symlink_to(other)
    (incoming / "d").mkdir()
    (incoming / "d" / "x").write_text("x")
    (recycle_bin / "d").symlink_to(other)
    _file_away(str(incoming), str(recycle_bin))
    assert (recycle_bin / "link").is_symlink() and _files(other) == ["theirs"]
    assert (recycle_bin / "d.2" / "x").read_text() == "x"


def test_only_the_bin_is_kept_not_others_of_its_name(places):
    (places / "target" / "a" / "bin").mkdir(parents=True)
    (places / "target" / "a" / "bin" / "x").write_text("x")
    _recycle(places, places / "target" / "bin")
    assert _files(places / "target") == ["bin/a/bin/x", "bin/gone.txt", "kept.txt"]


def test_a_target_that_is_a_link_to_a_folder_keeps_the_bin_inside(places):
    (places / "link").symlink_to(places / "target")
    for _ in range(2):
        sync_to(
            _store(places),
            str(places / "link"),
            delete_mode="recycle",
            recycle_bin=str(places / "target" / "bin"),
        )
        assert _files(places / "target") == ["bin/gone.txt", "kept.txt"]


@pytest.mark.parametrize("behind", [False, True])
def test_a_bin_reached_through_a_link_in_the_target(places, behind):
    real = places / "real"
    (real / "sub").mkdir(parents=True)
    (places / "target" / "link").symlink_to(real)
    _recycle(places, places / "target" / "link" / ("sub" if behind else ""))
    assert (real / ("sub/gone.txt" if behind else "gone.txt")).read_text() == "gone"
    assert _files(places / "target") == ["kept.txt"]


def test_a_long_name_is_shortened_to_be_numbered(places):
    names = ["n" * 251 + ".txt", "\u00e9" * 127, "a." + "e" * 253]
    for text in ("first", "second", "third"):
        for name in names:
            (places / "target" / name).write_text(text)
        _recycle(places, places / "bin")
    found = [(places / "bin" / name).read_text() for name in _files(places / "bin")]
    assert sorted(found) == sorted(["gone", *["first", "second", "third"] * 3])


def test_a_suffix_among_the_extra_arguments_mixes_no_names(places):
    (places / "target" / "x").write_text("a file")
    (places / "target" / "x.bak").mkdir()
    (places / "target" / "x.bak" / "f").write_text("in a folder")
    _recycle(places, places / "bin", extra_args=["--suffix=.bak"])
    found = [(places / "bin" / name).read_text() for name in _files(places / "bin")]
    assert sorted(found) == ["a file", "gone", "in a folder"]


def test_a_dangling_link_in_the_bin_is_not_overwritten(places):
    (places / "bin").mkdir()
    (places / "bin" / "gone.txt").symlink_to("nowhere")
    _recycle(places, places / "bin")
    assert (places / "bin" / "gone.txt").is_symlink()
    assert (places / "bin" / "gone.2.txt").read_text() == "gone"
    assert not (places / "bin" / "nowhere").exists()


@pytest.mark.parametrize("given, expected", [(None, "login"), ("me", "me")])
def test_the_user_is_the_one_that_the_connection_was_made_with(
    monkeypatch, given, expected
):
    client = mock.MagicMock()
    client.get_transport().get_username.return_value = "login"
    monkeypatch.setattr(base.paramiko, "SSHClient", lambda: client)
    store = SshFiles(url="example.invalid", user=given, password="x")
    assert store._conn_user == expected
