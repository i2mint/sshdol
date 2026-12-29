"""What the listing, its length and ``in`` say, and that a failure is not "nothing there".

No SSH server needed: the "server" is a local folder. The SFTP calls and the remote commands
are the real ones, run here."""

import errno
import functools
import os
import shutil
import socket
import subprocess
import sys

import paramiko
import pytest

from sshdol.base import SshFiles
from sshdol.ops import mkdir

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("find") is None,
    reason="the stand-in server needs a POSIX shell and find",
)


class _Channel:
    closed = False

    def __init__(self, status=0):
        self._status = status

    def recv_exit_status(self):
        return self._status


class _Out:
    def __init__(self, data, status):
        self._data, self.channel = data, _Channel(status)

    def read(self):
        return self._data


class _In:
    closed = False

    def close(self):
        self.closed = True


def _as_the_server_says(error):
    """The errors that paramiko makes of an OpenSSH server's answers"""
    if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
        return OSError(errno.ENOENT, "No such file")
    if error.errno in (errno.EACCES, errno.EPERM):
        return OSError(errno.EACCES, "Permission denied")
    return OSError("Bad message" if error.errno == errno.ENAMETOOLONG else "Failure")


def _request(method):
    """One SFTP request"""

    @functools.wraps(method)
    def request(self, path, *args):
        self.requests += 1
        if self.requests == self.lost_at:
            self.lose()
            if self.lost_as == "in the middle":
                raise paramiko.SSHException("Server connection dropped")
        if not self.up:
            raise OSError("Socket is closed")
        path = os.path.join(self.root, path)
        if any(
            os.path.normpath(path) == d or path.startswith(d + "/") for d in self.denied
        ):
            raise OSError(errno.EACCES, "Permission denied")
        try:
            return method(self, path, *args)
        except OSError as error:
            raise _as_the_server_says(error)

    return request


class _Server:
    """Both the SSH client and its SFTP client, over a local folder."""

    def __init__(self, root):
        self.root = str(root)
        self.up = True
        self.requests, self.lost_at, self.lost_as = 0, None, "before"
        self.stdin = None
        self.commands = []
        self.answer = None  # what a remote command gives, instead of running it
        self.denied = set()  # paths that the server refuses to read

    def lose(self):
        self.up = False

    # -- the SSH client
    def get_transport(self):
        return self

    def is_active(self):
        return self.up or self.lost_as == "only the channel"

    def get_channel(self):
        channel = _Channel()
        channel.closed = not self.up and self.lost_as == "only the channel"
        return channel

    def exec_command(self, cmd):
        if not self.up:
            raise paramiko.SSHException("SSH session not active")
        self.commands.append(cmd)
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is None:
            done = subprocess.run(["sh", "-c", cmd], capture_output=True)
            data, status = done.stdout, done.returncode
        else:
            data, status = self.answer
        self.stdin = _In()
        return self.stdin, _Out(data, status), None

    def close(self):
        pass

    # -- the SFTP client
    @_request
    def stat(self, path):
        return paramiko.SFTPAttributes.from_stat(os.stat(path))

    @_request
    def lstat(self, path):
        return paramiko.SFTPAttributes.from_stat(os.lstat(path))

    @_request
    def normalize(self, path):
        return os.path.realpath(path, strict=True)

    @_request
    def readlink(self, path):
        return os.readlink(path)

    def getcwd(self):
        return self.root

    def listdir(self, path):
        return [a.filename for a in self.listdir_attr(path)]

    @_request
    def listdir_attr(self, path):
        names = sorted(os.listdir(os.fsencode(path)))
        return [
            paramiko.SFTPAttributes.from_stat(
                os.lstat(os.path.join(os.fsencode(path), n)), n.decode()
            )
            for n in names
        ]

    @_request
    def file(self, path, mode):
        return open(path, mode)

    @_request
    def mkdir(self, path):
        os.mkdir(path)

    @_request
    def remove(self, path):
        os.remove(path)

    @_request
    def rmdir(self, path):
        os.rmdir(path)


def _store(root, **options):
    server = _Server(root)
    s = SshFiles.__new__(SshFiles)
    s.__dict__.update(
        _allow_escape=False,
        _create_dirs=False,
        _strict_contains=False,
        _include_hidden=False,
        _include_directories=True,
        _dir_access=True,
        _encoding=None,
        _max_levels=None,
        _conn_host="example.invalid",
        rootdir=str(root),
        _ssh=server,
        _sftp=server,
    )
    s.__dict__.update({f"_{name}": value for name, value in options.items()})
    return s, server


NO_GNU_FIND = (b"", 1)


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "root"
    (root / "d" / "e").mkdir(parents=True)
    (root / "a.txt").write_bytes(b"a")
    (root / "d" / "b.txt").write_bytes(b"b")
    (root / "d" / "e" / "c.txt").write_bytes(b"c")
    (root / ".hidden").mkdir()
    (root / ".hidden" / "x").write_bytes(b"x")
    return root


@pytest.fixture
def root_with_links(root):
    (root / "to_file").symlink_to("a.txt")
    (root / "to_dir").symlink_to("d")
    (root / "d" / "to_dir").symlink_to("e")
    (root / "to_nothing").symlink_to("gone")
    return root


EXPECTED = {
    0: {"a.txt", "d/"},
    1: {"a.txt", "d/", "d/b.txt", "d/e/"},
    None: {"a.txt", "d/", "d/b.txt", "d/e/", "d/e/c.txt"},
}


@pytest.mark.parametrize("max_levels", [0, 1, None])
@pytest.mark.parametrize(
    "answer", [None, NO_GNU_FIND, paramiko.SSHException("refused")]
)
def test_same_listing_with_and_without_gnu_find(root, max_levels, answer):
    s, server = _store(root, max_levels=max_levels)
    server.answer = answer
    assert sorted(s) == sorted(EXPECTED[max_levels])
    assert len(s) == len(EXPECTED[max_levels])


@pytest.mark.parametrize("answer", [None, NO_GNU_FIND])
@pytest.mark.parametrize("include_hidden", [False, True])
@pytest.mark.parametrize("include_directories", [False, True])
@pytest.mark.parametrize("max_levels", [0, 1, None])
def test_length_counts_what_is_listed(
    root_with_links, max_levels, include_directories, include_hidden, answer
):
    s, server = _store(
        root_with_links,
        max_levels=max_levels,
        include_directories=include_directories,
        include_hidden=include_hidden,
    )
    server.answer = answer
    keys = list(s)
    assert len(s) == len(keys) == len(set(keys))
    assert all(k in s for k in keys if k != "to_nothing")


@pytest.mark.parametrize("answer", [None, NO_GNU_FIND])
@pytest.mark.parametrize("max_levels", [0, None])
def test_a_link_to_a_folder_is_a_folder_at_every_depth(
    root_with_links, max_levels, answer
):
    s, server = _store(root_with_links, max_levels=max_levels)
    server.answer = answer
    keys = set(s)
    assert {"to_file", "to_dir/", "to_nothing"} <= keys
    assert "to_dir" not in keys and "to_dir/b.txt" not in keys  # listed, not entered
    assert ("d/to_dir/" in keys) == (max_levels is None)


@pytest.mark.parametrize("max_levels", [0, None])
@pytest.mark.parametrize(
    "ask", [list, len, lambda s: "a.txt" in s, lambda s: s.get("a.txt")]
)
@pytest.mark.parametrize("allow_escape", [False, True])
def test_a_lost_connection_is_an_error(root, max_levels, ask, allow_escape):
    s, server = _store(root, max_levels=max_levels, allow_escape=allow_escape)
    server.up = False
    with pytest.raises((OSError, paramiko.SSHException)):
        ask(s)


def test_a_delete_over_a_lost_connection_does_not_say_that_the_key_is_missing(root):
    s, server = _store(root)
    server.up = False
    with pytest.raises(ConnectionError):
        s.pop("a.txt", None)


@pytest.mark.parametrize("max_levels", [0, None])
@pytest.mark.parametrize("ask", [list, len])
def test_a_root_that_cannot_be_read_is_an_error(root, max_levels, ask):
    s, server = _store(root, max_levels=max_levels)
    server.answer, server.denied = NO_GNU_FIND, {str(root)}
    with pytest.raises(PermissionError):
        ask(s)


@pytest.mark.parametrize("max_levels", [0, None])
def test_a_root_removed_since_is_an_error(root, max_levels):
    s, _ = _store(root, max_levels=max_levels)
    shutil.rmtree(root)
    with pytest.raises(FileNotFoundError):
        list(s)
    assert "a.txt" not in s


def test_an_empty_folder_is_empty(tmp_path):
    s, _ = _store(tmp_path)
    assert list(s) == [] and len(s) == 0


def test_a_listing_that_stops_part_way_is_an_error(root):
    s, server = _store(root)
    for status in (137, -1):  # killed; no status, as when the connection drops
        server.answer = (b"\0f\ta.txt\0", status)
        with pytest.raises(OSError, match="part-way"):
            list(s)
        with pytest.raises(OSError, match="part-way"):
            len(s)


def test_a_sub_folder_that_cannot_be_read_is_listed_with_a_warning(root):
    s, server = _store(root)
    server.answer = (b"\0f\ta.txt\0d\td\0", 1)  # GNU find goes on, and exits with 1
    with pytest.warns(UserWarning, match="could be read"):
        assert list(s) == ["a.txt", "d/"]
    server.answer, server.denied = NO_GNU_FIND, {str(root / "d")}
    with pytest.warns(UserWarning, match="'d'"):
        assert list(s) == ["a.txt", "d/"]


def test_contains_does_not_answer_for_a_folder_it_may_not_search(root):
    s, server = _store(root)
    server.denied = {str(root / "d")}
    with pytest.raises(PermissionError):
        "d/b.txt" in s
    assert "nothing.txt" not in s and "a.txt" in s


def test_a_folder_that_cannot_be_listed_is_not_deleted(root, monkeypatch):
    s, server = _store(root)

    def timed_out(path):
        raise socket.timeout("timed out")

    monkeypatch.setattr(server, "listdir_attr", timed_out)
    with pytest.raises(KeyError, match="timed out"):
        del s["d"]
    assert (root / "d").is_dir()


def _set(key):
    def set_(s):
        s[key] = b"new"

    return set_


OPERATIONS = {
    "list": list,
    "len": len,
    "in": lambda s: "d/b.txt" in s,
    "in, absent": lambda s: "d/no.txt" in s,
    "in, absent folder": lambda s: "no/no.txt" in s,
    "in, dangling link": lambda s: "to_nothing" in s,
    "get": lambda s: s.get("d/b.txt"),
    "get, absent": lambda s: s.get("d/no.txt"),
    "set": _set("a.txt"),
    "set, new folders": _set("d/n/m/new.txt"),
    "pop": lambda s: s.pop("a.txt", None),
    "del, folder": lambda s: s.__delitem__("d"),
    "mkdir": lambda s: mkdir(s, "d/n/m"),
}


@pytest.mark.parametrize("lost_as", ["before", "in the middle", "only the channel"])
@pytest.mark.parametrize("allow_escape", [False, True])
@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_connection_lost_at_any_request_is_said(
    tmp_path, operation, allow_escape, lost_as
):
    """Each operation is run once for each of its requests, which finds the connection gone"""
    for lost_at in range(1, 50):
        root = tmp_path / str(lost_at)
        (root / "d").mkdir(parents=True)
        (root / "a.txt").write_bytes(b"a")
        (root / "d" / "b.txt").write_bytes(b"b")
        (root / "to_nothing").symlink_to("gone")
        s, server = _store(root, allow_escape=allow_escape, create_dirs=True)
        server.answer = NO_GNU_FIND
        server.lost_at, server.lost_as = lost_at, lost_as
        try:
            OPERATIONS[operation](s)
        except (ConnectionError, paramiko.SSHException):
            assert not server.up
        except OSError as error:  # paramiko's own, not translated into an answer
            assert not server.up and "closed" in str(error)
        except KeyError:
            assert server.up  # e.g. the folder is not empty
        else:
            assert server.up, f"an answer, though request {lost_at} found no connection"
        if server.up:
            break
    assert lost_at > 1


def test_odd_names_are_listed_whole(tmp_path):
    names = {"a", "a\nb", "a\tb", "a\rb", "a\x0cb", "a\x85b", "a\u2028b", " a "}
    for name in names:
        (tmp_path / name).write_bytes(b"")
    s, server = _store(tmp_path)
    for answer in (None, NO_GNU_FIND):
        server.answer = answer
        assert sorted(s) == sorted(names) and len(s) == len(names)


def test_what_a_login_prints_is_not_listed(root):
    s, server = _store(root)
    noise = b"Welcome\tback\nd\tnoise\n"
    server.answer = (noise + b"\0f\ta.txt\0", 0)
    assert list(s) == ["a.txt"] and len(s) == 1
    server.answer = (noise, 1)  # and no GNU find
    assert sorted(s) == sorted(EXPECTED[None])


def test_the_input_of_the_remote_command_is_closed(root):
    s, server = _store(root)
    list(s)
    assert server.stdin.closed


def test_a_name_too_long_to_exist_is_not_there(root):
    s, _ = _store(root, create_dirs=True)
    assert "x" * 300 not in s and "d/" + "\u00e9" * 200 not in s
    with pytest.raises(KeyError):
        mkdir(s, "x" * 300)


def test_a_path_too_long_to_exist_is_not_there(root):
    s, _ = _store(root)
    assert "/".join(["x" * 200] * 25) not in s
    assert "/".join(["x" * 200] * 5) not in s


@pytest.mark.parametrize(
    "target",
    [b"\xff" * 10, b"\xff" * 300, paramiko.SFTPError("a"), paramiko.SSHException("b")],
    ids=["not UTF-8", "and too long", "SFTPError", "SSHException"],
)
def test_a_link_whose_target_cannot_be_read_as_text(root, monkeypatch, target):
    s, server = _store(root, allow_escape=True)

    def fail(path):
        raise OSError("Bad message")

    def readlink(path):
        if isinstance(target, Exception):
            raise target
        return target

    monkeypatch.setattr(server, "stat", fail)
    monkeypatch.setattr(server, "readlink", readlink)
    if target == b"\xff" * 300:
        assert "link" not in s
    else:
        with pytest.raises(OSError, match="Bad message"):
            "link" in s


@pytest.mark.parametrize("kind_sent", [None, 0o755])
def test_a_server_that_leaves_the_kind_out_of_its_listings(
    root_with_links, monkeypatch, kind_sent
):
    s, server = _store(root_with_links)
    server.answer = NO_GNU_FIND
    expected = sorted(s)
    listdir_attr = server.listdir_attr

    def without_kind(path):
        entries = listdir_attr(path)
        for entry in entries:
            entry.st_mode = kind_sent
        return entries

    monkeypatch.setattr(server, "listdir_attr", without_kind)
    assert sorted(s) == expected and len(s) == len(expected)
    s._max_levels = 0
    assert "d/" in list(s) and "to_dir/" in list(s)


@pytest.mark.parametrize("max_levels", [0, None])
def test_a_link_that_cannot_be_followed_does_not_stop_the_listing(root, max_levels):
    (root / "note").symlink_to("y" * 300)
    s, server = _store(root, max_levels=max_levels)
    expected = sorted([*EXPECTED[max_levels], "note"])
    server.answer = NO_GNU_FIND
    with pytest.warns(UserWarning, match="'note' could not be followed"):
        assert sorted(s) == expected
    with pytest.warns(UserWarning, match="'note' could not be followed"):
        assert len(s) == len(expected)
    server.answer = None
    if max_levels is None:
        assert sorted(s) == expected
    assert "note" not in s  # as for any link that leads to nothing


def test_a_link_to_a_place_that_the_server_refuses_is_listed(root_with_links):
    s, server = _store(root_with_links, max_levels=0)
    expected = {name.rstrip("/") for name in s}
    server.stat = lambda path: _raise(PermissionError(errno.EACCES, "denied"))
    assert {name.rstrip("/") for name in s} == expected


def _raise(error):
    raise error


def test_no_answer_about_a_link_is_an_error(root_with_links):
    s, server = _store(root_with_links, max_levels=0)
    server.stat = lambda path: _raise(TimeoutError("timed out"))
    with pytest.raises(TimeoutError):
        list(s)


@pytest.mark.parametrize("allow_escape", [False, True])
def test_a_name_that_cannot_be_sent_is_not_there(root, allow_escape):
    s, server = _store(root, allow_escape=allow_escape)

    def send(path):
        raise FileNotFoundError(path.encode())

    server.stat = server.lstat = server.normalize = send
    assert "q\udcff" not in s


def test_a_failure_under_a_long_folder_name_is_not_an_answer(root):
    s, server = _store(root)
    server.getcwd = lambda: "/" + "r" * 300
    server.stat = lambda path: _raise(OSError("Failure"))
    with pytest.raises(OSError, match="Failure"):
        "a.txt" in s


def test_a_client_closed_here_is_an_error(root):
    s, server = _store(root)
    server.get_transport = lambda: None
    server.exec_command = lambda cmd: None.open_session()  # as paramiko does
    with pytest.raises(ConnectionError):
        list(s)
    with pytest.raises(ConnectionError):
        len(s)


@pytest.fixture
def root_with_an_undecodable_name(root):
    try:
        with open(os.path.join(os.fsencode(root), b"a.txt\xff"), "wb"):
            pass
    except OSError:
        pytest.skip("this file system has only UTF-8 names")
    return root


def test_a_name_that_is_not_utf8_is_left_out_with_a_warning(
    root_with_an_undecodable_name,
):
    s, _ = _store(root_with_an_undecodable_name)
    with pytest.warns(UserWarning, match="could be read"):
        assert sorted(s) == sorted(EXPECTED[None])
    with pytest.warns(UserWarning, match="could be read"):
        assert len(s) == len(EXPECTED[None])


def test_a_name_that_is_not_utf8_is_an_error_where_only_sftp_can_list(
    root_with_an_undecodable_name,
):
    s, server = _store(root_with_an_undecodable_name, max_levels=0)
    with pytest.raises(OSError, match="not UTF-8"):
        len(s)


@pytest.mark.parametrize("empty", [True, False])
def test_deleting_a_folder_that_may_not_be_listed(root, monkeypatch, empty):
    """The server decides: it removes an empty folder only"""
    s, server = _store(root)
    (root / "new").mkdir()
    if not empty:
        (root / "new" / "f").write_bytes(b"f")

    def refuse(path):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(server, "listdir_attr", refuse)
    if empty:
        del s["new/"]
        assert not (root / "new").exists()
    else:
        with pytest.raises(KeyError):
            del s["new/"]
        assert (root / "new" / "f").exists()


def test_another_failure_is_not_an_answer(root, monkeypatch):
    s, server = _store(root)

    def fail(path):
        raise OSError("Failure")

    monkeypatch.setattr(server, "stat", fail)
    with pytest.raises(OSError, match="Failure"):
        "a.txt" in s


def test_mkdir_where_the_server_refuses_to_look(root):
    s, server = _store(root)
    server.denied = {str(root / "d")}
    with pytest.raises(KeyError, match="Permission denied"):
        mkdir(s, "d/new/newer")


def test_only_a_refused_or_removed_sub_folder_is_left_out(root, monkeypatch):
    s, server = _store(root)
    server.answer = NO_GNU_FIND
    listdir_attr = server.listdir_attr

    def answer_for_d(error):
        def answer(path):
            if path.startswith("d"):
                raise error
            return listdir_attr(path)

        monkeypatch.setattr(server, "listdir_attr", answer)

    answer_for_d(FileNotFoundError(errno.ENOENT, "No such file"))
    assert list(s) == ["a.txt", "d/"]
    answer_for_d(OSError("Failure"))
    with pytest.raises(OSError, match="Failure"):
        list(s)


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root may read everything"
)
def test_a_folder_that_may_be_read_but_not_searched(root):
    s, server = _store(root)
    (root / "d").chmod(0o400)
    try:
        for answer in (None, NO_GNU_FIND):
            server.answer = answer
            with pytest.warns(UserWarning, match="could be read"):
                assert "d/" in set(s)
    finally:
        (root / "d").chmod(0o700)


def test_a_sub_folder_is_listed_through_its_dot(root):
    """``d/.`` is refused where ``d`` may not be searched, and ``d`` alone looks empty"""
    s, server = _store(root)
    server.answer = NO_GNU_FIND
    asked = []
    listdir_attr = server.listdir_attr
    server.listdir_attr = lambda path: asked.append(path) or listdir_attr(path)
    assert len(s) == 5
    assert asked == [".", "d/.", "d/e/."]
