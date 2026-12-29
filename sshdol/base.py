"""
Base functionality for sshdol.

|        | read-only          | read-write         |
| :----- | :----------------- | :----------------- |
| bytes  | SshFilesReader     | SshFiles           |
| text   | SshTextFilesReader | SshTextFiles       |

Design notes:

* A hybrid bytes & text store? See https://github.com/i2mint/dol/discussions/53#discussioncomment-12460364

"""

from pathlib import Path
from typing import (
    Any,
    Optional,
    List,
    Tuple,
    Union,
    Literal,
)
from collections.abc import Mapping, MutableMapping, Iterator
import errno
import os
import itertools
import re
import stat
import subprocess
import tempfile
import shutil
import sys
import warnings
import paramiko
from functools import lru_cache
import posixpath
import shlex

# Make a DFLT_RECYCLE_BIN
if sys.platform == "darwin":
    DFLT_RECYCLE_BIN = os.path.expanduser("~/.Trash")
elif sys.platform.startswith("linux"):
    DFLT_RECYCLE_BIN = os.path.expanduser("~/.local/share/Trash/files")
else:
    DFLT_RECYCLE_BIN = os.path.expanduser("~/.Trash")


places_to_look_for_default_key = ["~/.ssh/id_rsa", "~/.ssh/id_ed25519"]


def get_ssh_config_for_host(host):
    """
    Get SSH configuration for a specific host from the SSH config file.

    Args:
        host: The host alias to look up

    Returns:
        dict: Dictionary with SSH configuration parameters
    """
    ssh_config_path = os.path.expanduser("~/.ssh/config")

    if not os.path.exists(ssh_config_path):
        return {}

    config = paramiko.SSHConfig()
    with open(ssh_config_path) as f:
        config.parse(f)

    return config.lookup(host)


def normalize_path(path: str) -> str:
    """
    Normalize a path to use forward slashes and handle trailing slashes.

    Args:
        path: Path to normalize

    Returns:
        Normalized path
    """
    # Handle empty paths and root directory
    if not path or path == ".":
        return ""

    # Remove trailing slash if present
    path = path[:-1] if path.endswith("/") else path

    # Normalize path separators to forward slashes
    return path.replace("\\", "/")


def escapes_root(path: str) -> bool:
    """Whether a (normalized, ``/``-separated) key path points outside the root.

    >>> escapes_root('a/b.txt'), escapes_root('a/../b'), escapes_root('')
    (False, False, False)
    >>> escapes_root('..'), escapes_root('a/../../b'), escapes_root('/etc/x')
    (True, True, True)
    """
    if not path:
        return False
    if path.startswith("/"):
        return True
    normalized = posixpath.normpath(path)
    return normalized == ".." or normalized.startswith("../")


_LINK_FOLLOWING_RSYNC_ARGS = (
    "-L",
    "--copy-links",
    "--copy-unsafe-links",
    "-k",
    "--copy-dirlinks",
)
MAX_NAME_BYTES = 255  # of one name in a path, on the usual file systems
MAX_PATH_BYTES = 4096  # of a whole path, its end mark included (Linux; less elsewhere)
MAX_SYMLINK_HOPS = 40  # same order as the kernel's ELOOP limit


def is_within(real_path: str, real_root: str) -> bool:
    """Whether an absolute, symlink-free ``real_path`` is ``real_root`` or below it.

    >>> is_within('/srv/data/a/b', '/srv/data'), is_within('/srv/data', '/srv/data')
    (True, True)
    >>> is_within('/srv/data2/a', '/srv/data'), is_within('/etc', '/srv/data')
    (False, False)
    >>> is_within('/anything', '/')
    True
    """
    root = real_root.rstrip("/")
    return real_path == real_root or real_path.startswith(root + "/")


class RejectUnknownHostKey(paramiko.RejectPolicy):
    """Refuse hosts whose key is not in known_hosts, with a message saying what to do."""

    def missing_host_key(self, client, hostname, key):
        raise paramiko.SSHException(
            f"The host key of {hostname!r} is not in known_hosts, so the connection "
            "was refused. Verify and record it by connecting once with `ssh`, set "
            "`StrictHostKeyChecking accept-new` in your ssh config for this host, or "
            "pass missing_host_key_policy=paramiko.AutoAddPolicy to accept unknown keys."
        )


_SSH_CONFIG_AUTO_ADD_VALUES = {"no", "off", "accept-new"}
_NULL_KNOWN_HOSTS_FILES = {"/dev/null", "none"}


def resolve_host_key_policy(missing_host_key_policy=None, ssh_config=None):
    """The paramiko policy for hosts whose key is not in ``known_hosts``.

    An explicit ``missing_host_key_policy`` (a paramiko policy class or instance)
    wins. Otherwise the host's ssh config decides: ``StrictHostKeyChecking`` set
    to ``no``/``off``/``accept-new`` accepts (and remembers for the session) an
    unknown key; anything else rejects it, as a non-interactive ``ssh`` would.
    A key that *changed* is always refused by paramiko.

    >>> type(resolve_host_key_policy()).__name__
    'RejectUnknownHostKey'
    >>> type(resolve_host_key_policy(ssh_config={'stricthostkeychecking': 'accept-new'})).__name__
    'AutoAddPolicy'
    >>> type(resolve_host_key_policy(paramiko.AutoAddPolicy)).__name__
    'AutoAddPolicy'
    """
    if missing_host_key_policy is not None:
        if isinstance(missing_host_key_policy, type):
            missing_host_key_policy = missing_host_key_policy()
        return missing_host_key_policy
    strict = str((ssh_config or {}).get("stricthostkeychecking", "")).lower()
    if strict in _SSH_CONFIG_AUTO_ADD_VALUES:
        return paramiko.AutoAddPolicy()
    return RejectUnknownHostKey()


_DFLT_GLOBAL_KNOWN_HOSTS = "/etc/ssh/ssh_known_hosts /etc/ssh/ssh_known_hosts2"
_DFLT_USER_KNOWN_HOSTS = "~/.ssh/known_hosts ~/.ssh/known_hosts2"


def _config_file_list(value, default):
    if value is None:
        value = default
    if isinstance(value, (list, tuple)):
        value = " ".join(value)
    return value.split()


def known_hosts_files(ssh_config=None):
    """The known_hosts files that apply, as OpenSSH chooses them.

    ``GlobalKnownHostsFile`` / ``UserKnownHostsFile`` from the host's ssh config
    replace the defaults (``/dev/null`` or ``none`` means "no file").
    Only existing files are returned.
    """
    ssh_config = ssh_config or {}
    files = _config_file_list(
        ssh_config.get("globalknownhostsfile"), _DFLT_GLOBAL_KNOWN_HOSTS
    ) + _config_file_list(ssh_config.get("userknownhostsfile"), _DFLT_USER_KNOWN_HOSTS)
    files = [
        os.path.expanduser(f) for f in files if f.lower() not in _NULL_KNOWN_HOSTS_FILES
    ]
    return [f for f in files if os.path.isfile(f)]


def read_known_hosts(files) -> paramiko.HostKeys:
    """Parse known_hosts ``files`` leniently into a ``paramiko.HostKeys``.

    Lines paramiko can't use (``@cert-authority`` / ``@revoked`` markers, key types
    it doesn't support, malformed or undecodable lines) are skipped instead of
    aborting the whole file. Note that ``@revoked`` entries are therefore not
    honoured.
    """
    host_keys = paramiko.HostKeys()
    for path in files:
        try:
            with open(path, "rb") as f:
                raw_lines = f.read().splitlines()
        except OSError:
            continue
        for lineno, raw in enumerate(raw_lines, 1):
            try:
                line = raw.decode("utf-8").strip()
                if not line or line.startswith(("#", "@")):
                    continue
                entry = paramiko.hostkeys.HostKeyEntry.from_line(line, lineno)
            except Exception:
                continue
            if entry is not None:
                # Append directly (as HostKeys.load does): HostKeys.add rescans all
                # entries on every call, which is quadratic for large files.
                host_keys._entries.append(entry)
    return host_keys


def _host_key_lookup_name(hostname, port=22):
    return hostname if int(port) == 22 else f"[{hostname}]:{port}"


def _seed_host_keys(client, known, *, hostname, port=22, alias=None):
    """Add the known keys for this server to ``client``, under the name paramiko checks.

    Only the entries that apply to this server are copied: those recorded under the
    name paramiko looks up, its lower-cased form, or ``HostKeyAlias`` (if set).
    """
    if not hostname:
        return
    client_keys = client.get_host_keys()
    lookup_name = _host_key_lookup_name(hostname, port)
    candidates = [lookup_name, lookup_name.lower()]
    if alias:
        candidates = [alias, _host_key_lookup_name(alias, port)]
    for candidate in candidates:
        for key_type, key in (known.lookup(candidate) or {}).items():
            client_keys.add(lookup_name, key_type, key)


def split_path(path: str) -> tuple[str, str]:
    """
    Split a path into directory and file parts.

    Args:
        path: Path to split

    Returns:
        Tuple of (directory_part, file_part)
    """
    path = normalize_path(path)

    if "/" not in path:
        return "", path

    parts = path.split("/")
    return "/".join(parts[:-1]), parts[-1]


_MOVED = (
    "SshFiles.{old}() was removed: a method of a dol-wrapped store runs bound to the leaf and "
    "sees the caller's unmapped key / the leaf's whole rootdir (i2mint/sshdol#6). "
    "Use {new}."
)


class WrappedStoreError(ValueError):
    """A scope-wide operation was given a ``dol``-wrapped store or target (i2mint/sshdol#6)."""


def _is_wrapped(obj) -> bool:
    """True if ``obj`` is a ``dol`` wrapper layer (it holds its inner store as ``.store``)."""
    return not isinstance(obj, (str, os.PathLike)) and hasattr(obj, "store")


def _resolve_sync_target(target) -> str:
    """The local directory a ``sync_to`` target denotes: a path (``str`` / ``PathLike``).

    An object with a ``.rootdir`` (even a plain ``dol.Files``) is refused: its ``.rootdir``
    is the leaf's, and the view it shows may be narrower (key codec, filter, ``subpath``,
    ``max_levels``, hidden files...), so ``rsync --delete`` would prune files the view never
    showed (i2mint/sshdol#6). Pass the local directory path.
    """
    if isinstance(target, (str, os.PathLike)):
        return os.fspath(target)
    raise WrappedStoreError(
        f"sync_to target must be a local directory path, got {type(target).__name__}: an "
        f"object's .rootdir may be wider than the view it shows, and rsync --delete would "
        f"act on all of it (i2mint/sshdol#6). Pass the directory path instead."
    )


_SAFE_SUBDIR = re.compile(
    r"^[\w./@%+=:,-]+$"
)  # no spaces/shell metacharacters (old rsyncs split the remote path in a shell)
_UNPRINTABLE = re.compile(r"[\x00-\x1f\x7f]")
_RSYNC_GLOB = re.compile(
    r"[*?\[\]]"
)  # the remote rsync expands these itself, even with -s
PROTECT_ARGS_MIN_RSYNC = (
    3,
    2,
    4,
)  # from here on the remote path is not shell-split with -s


_rsync_version_cache: tuple[int, ...] | None = None


def local_rsync_version() -> tuple[int, ...]:
    """Version of the local ``rsync`` as a tuple, ``()`` if it cannot be determined.

    >>> local_rsync_version() == () or len(local_rsync_version()) >= 2
    True
    """
    global _rsync_version_cache
    if _rsync_version_cache is None:
        try:
            out = subprocess.run(
                ["rsync", "--version"], capture_output=True, text=True, timeout=10
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return ()  # not cached: a temporary failure is not remembered
        m = re.search(r"version v?(\d+)\.(\d+)(?:\.(\d+))?", out)
        if not m:
            return ()
        _rsync_version_cache = tuple(int(x) for x in m.groups() if x is not None)
    return _rsync_version_cache


def _resolve_recycle_bin(recycle_bin: str, target: str) -> str:
    """The real path of ``recycle_bin``: rsync does not expand ``~``, reads a relative path
    from the target, not from the current directory, and may remove a link on the way."""
    if not os.fspath(recycle_bin):
        raise ValueError("recycle_bin is empty")
    path = os.path.realpath(os.path.expanduser(recycle_bin))
    if path == os.path.realpath(target):
        raise ValueError(f"recycle_bin is the target itself: {recycle_bin!r}")
    return path


def _protect_if_inside(recycle_bin: str, target: str) -> list[str]:
    """The rsync arguments that keep ``recycle_bin`` out of the deletions in ``target``"""
    inside = os.path.relpath(recycle_bin, os.path.realpath(target))
    if inside.split(os.sep)[0] == os.pardir:
        return []
    inside = re.sub(r"([\\*?\[])", r"\\\1", inside)
    return [f"--filter=protect /{inside}/***"]


def _reserve(folder: str, name: str, *, is_dir: bool = False) -> str:
    """Make ``folder/name``, numbered (``name.2.txt``) if something else is there, so that
    no other sync takes it. A folder that is there already is shared."""
    stem, extension = os.path.splitext(name)
    if is_dir or len(os.fsencode(extension)) > MAX_NAME_BYTES // 2:  # not one, then
        stem, extension = name, ""
    path = os.path.join(folder, name)
    for number in itertools.count(2):
        try:
            if is_dir:
                os.mkdir(path, 0o700)
            else:
                os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            return path
        except FileExistsError:
            if is_dir and os.path.isdir(path) and not os.path.islink(path):
                return path
        end = f".{number}{extension}"
        while len(os.fsencode(stem + end)) > MAX_NAME_BYTES:
            stem = stem[:-1]
        path = os.path.join(folder, stem + end)


def _file_away(incoming: str, recycle_bin: str) -> None:
    """Move what is in the folder ``incoming`` to the same place in ``recycle_bin``, next to
    what is there already, and remove ``incoming``. After an error, the rest is still in it.
    """
    places = {incoming: recycle_bin}
    made = {}  # the folders made here, and what they were like
    for folder, dirs, files in os.walk(incoming):
        place = places[folder]
        was_there = {*os.listdir(place)}
        for name in dirs:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                files.append(name)
                continue
            was = os.lstat(path)  # rsync gives it the owner and mode of the original
            os.chmod(path, 0o700)
            places[path] = _reserve(place, name, is_dir=True)
            if os.path.basename(places[path]) not in was_there:
                made[places[path]] = was
        for name in files:
            os.replace(os.path.join(folder, name), _reserve(place, name))
    for folder in reversed(places):
        os.rmdir(folder)
    for path, was in made.items():
        mode = stat.S_IMODE(was.st_mode) | 0o700
        try:
            os.chown(path, was.st_uid, was.st_gid)
        except OSError:  # its mode is not for another group to use
            mode = 0o700
        os.chmod(path, mode)


class SshFilesReader(Mapping):
    """
    Read-only interface to files on a remote SSH server.

    Examples:

    Connect using an SSH config alias

    >>> s = SshFilesReader(host="myserver")  # doctest: +SKIP

    Connect with explicit parameters

    >>> s = SshFilesReader(user="username", url="example.com")  # doctest: +SKIP

    Access nested files with path-based keys

    >>> s = SshFilesReader(host="myserver", max_levels=None)  # doctest: +SKIP
    >>> content = s["path/to/nested/file.txt"]  # doctest: +SKIP

    """

    _default_encoding = None

    def __init__(
        self,
        host=None,
        *,
        user=None,
        password=None,
        url=None,
        port=22,
        key_filename=None,
        rootdir=".",
        include_hidden=False,
        include_directories=True,  # Whether to include directories in iterations
        dir_access=True,  # Whether to allow accessing directories via __getitem__
        encoding=None,
        max_levels=0,
        create_dirs=False,  # Only relevant for writable stores
        strict_contains=False,  # Whether to raise KeyError or return False for deep paths in __contains__
        allow_escape=False,  # Whether keys may point outside rootdir (absolute or ``..``)
        missing_host_key_policy=None,  # paramiko policy for unknown host keys (see below)
        _pinned_host_key=None,  # internal: (name, key) a parent instance connected with
    ):
        """
        Initialize an SSH connection with read-only file access.

        Args:
            host: SSH alias from config file (if provided, can auto-detect other params)
            user: SSH username
            password: SSH password (if not using key-based auth)
            url: Server hostname or IP address
            port: SSH port
            key_filename: Path to SSH private key file
            rootdir: Base directory to use on the server
            include_hidden: Whether to include hidden files in iterations
            include_directories: Whether to include directories in iterations
            dir_access: Whether to allow accessing directories via __getitem__
            encoding: Text encoding to use (None means use bytes)
            max_levels: Maximum directory depth for recursive operations:
                       0 = current directory only (default)
                       n = n levels of subdirectories
                       None = unlimited depth
                       (Design notes: https://github.com/i2mint/sshdol/issues/1#issue-2910364290)
            create_dirs: Whether to create missing directories on write
                       (only relevant for writable stores), including a missing
                       ``rootdir``. A missing ``rootdir`` is otherwise a
                       ``FileNotFoundError`` (it used to silently fall back to the
                       login directory).
            strict_contains: If True, __contains__ will raise KeyError for paths beyond max_levels
                            If False (default), it will return False for such paths
                            Design notes: https://github.com/i2mint/sshdol/issues/1#issuecomment-2714508482
            allow_escape: If False (default), keys are confined to ``rootdir``:
                       absolute keys, keys whose ``..`` segments leave it and keys
                       that resolve outside it through a symbolic link on the server
                       raise ``KeyError`` (and ``in`` returns False). ``sync_to``
                       skips links pointing outside the synced tree.
            missing_host_key_policy: What to do when the server's host key is not
                       in ``known_hosts`` (system, user, or the config's
                       ``UserKnownHostsFile``). Default: follow the host's ssh
                       config ``StrictHostKeyChecking`` (``no``/``accept-new`` accept
                       the key), else refuse to connect. Pass e.g.
                       ``paramiko.AutoAddPolicy`` to accept unknown keys.
        """
        # Store initialization parameters
        self._init_params = {
            "host": host,
            "user": user,
            "password": password,
            "url": url,
            "port": port,
            "key_filename": key_filename,
            "include_hidden": include_hidden,
            "include_directories": include_directories,  # Save the new parameter
            "dir_access": dir_access,  # Save the new parameter
            "encoding": encoding,
            "max_levels": max_levels,
            "create_dirs": create_dirs,
            "strict_contains": strict_contains,
            "allow_escape": allow_escape,
            "missing_host_key_policy": missing_host_key_policy,
        }

        # Store configuration options
        self._encoding = encoding or self._default_encoding
        self._max_levels = max_levels
        self._create_dirs = create_dirs
        self._strict_contains = strict_contains
        self._include_hidden = include_hidden
        self._include_directories = include_directories  # Store the new parameter
        self._dir_access = dir_access  # Store the new parameter
        self._allow_escape = allow_escape

        assert self._encoding is None or isinstance(self._encoding, str), (
            "Encoding must be a string"
        )

        # Initialize the SSH connection
        if host and not all([user, url]):
            ssh_config = get_ssh_config_for_host(host)
        else:
            try:  # only needed for host-key options here; don't fail on a bad config
                ssh_config = get_ssh_config_for_host(host) if host else {}
            except Exception:
                ssh_config = {}
        self._ssh = paramiko.SSHClient()
        self._ssh.set_missing_host_key_policy(
            resolve_host_key_policy(missing_host_key_policy, ssh_config)
        )

        # If a host alias is provided, try to get config from SSH config file
        if host and not all([user, url]):
            # Use values from config if not explicitly provided
            user = user or ssh_config.get("user")
            url = url or ssh_config.get("hostname")
            port = port if port != 22 else int(ssh_config.get("port", 22))

            # Try to use identity file from config if no key specified
            if not key_filename and "identityfile" in ssh_config:
                key_filename = ssh_config["identityfile"][0]

        # Expand key filename if provided
        if key_filename:
            key_filename = os.path.expanduser(key_filename)

        # Default identity files if nothing specified
        if not password and not key_filename:
            for default_key in places_to_look_for_default_key:
                expanded_path = os.path.expanduser(default_key)
                if os.path.exists(expanded_path):
                    key_filename = expanded_path
                    break

        # Known host keys (and, for a subdirectory instance, the key its parent saw)
        _seed_host_keys(
            self._ssh,
            read_known_hosts(known_hosts_files(ssh_config)),
            hostname=url,
            port=port,
            alias=ssh_config.get("hostkeyalias"),
        )
        if _pinned_host_key is not None:
            pinned_name, pinned_key = _pinned_host_key
            self._ssh.get_host_keys().add(
                pinned_name, pinned_key.get_name(), pinned_key
            )

        # Connect using appropriate authentication method
        if key_filename:
            self._ssh.connect(url, port=port, username=user, key_filename=key_filename)
        else:
            self._ssh.connect(url, port=port, username=user, password=password)

        # Remember the server key, so subdirectory instances (new connections) must
        # see the same one rather than trusting a new key on first use again.
        self._pinned_host_key = (
            _host_key_lookup_name(url, port),
            self._ssh.get_transport().get_remote_server_key(),
        )

        self._sftp = self._ssh.open_sftp()
        self.rootdir = rootdir
        # Save connection details for auxiliary operations like rsync
        self._conn_user = user or self._ssh.get_transport().get_username()
        self._conn_host = url
        self._conn_port = port
        self._conn_key_filename = key_filename

        # Change to root directory if it's not the default
        if rootdir != ".":
            try:
                self._sftp.chdir(rootdir)
            except OSError as e:
                if e.errno != errno.ENOENT:
                    raise
                # Do not carry on in the login directory, which every operation would
                # then address instead of rootdir (i2mint/sshdol#14).
                self._on_missing_rootdir(rootdir)

    def _key_to_path(self, k):
        """Normalize key ``k`` to a path, refusing (``KeyError``) one that leaves rootdir."""
        path = normalize_path(k)
        if "\x00" in path:
            raise KeyError(f"Key contains a NUL character: {k!r}")
        if not getattr(self, "_allow_escape", False) and escapes_root(path):
            raise KeyError(
                f"Key points outside rootdir (pass allow_escape=True to allow): {k}"
            )
        return path

    def _on_missing_rootdir(self, rootdir):
        """Called when ``rootdir`` does not exist on the server: a reader refuses."""
        raise FileNotFoundError(
            errno.ENOENT, f"rootdir does not exist on the server: {rootdir!r}"
        )

    def _real_root(self):
        """Absolute, symlink-free path of ``rootdir`` on the server (cached)."""
        root = getattr(self, "_real_root_cache", None)
        if root is None:
            root = self._real_root_cache = self._sftp.normalize(".")
        return root

    def _real_path(self, path, *, _hops=0):
        """Absolute path on the server that ``path`` (relative to rootdir) addresses, with
        every symbolic link resolved, including a dangling one and ones among components
        that do not exist yet. Raises ``KeyError`` for a link loop, or for a ``..`` after a
        component that does not exist.
        """
        if _hops > MAX_SYMLINK_HOPS:
            raise KeyError(f"Too many levels of symbolic links: {path}")
        try:
            return self._sftp.normalize(path)
        except OSError as e:
            self._raise_if_disconnected(e)
            # not (fully) existing: resolve the parent, then look at the last name
        parent, _, name = path.rstrip("/").rpartition("/")
        if name in ("", ".", ".."):
            raise KeyError(f"Cannot resolve path through a missing directory: {path}")
        real_parent = self._real_path(
            parent or ("/" if path.startswith("/") else "."), _hops=_hops
        )
        candidate = posixpath.join(real_parent, name)
        try:
            is_link = stat.S_ISLNK(self._sftp.lstat(candidate).st_mode)
        except OSError as e:
            self._raise_if_disconnected(e)
            return candidate  # really absent
        if is_link:  # dangling (else normalize would have succeeded): follow its target
            target = posixpath.join(real_parent, self._sftp.readlink(candidate))
            return self._real_path(target, _hops=_hops + 1)
        return candidate

    def _confined_path(self, k, *, follow_final=True):
        """Like ``_key_to_path``, and also refuse (``KeyError``) a key that, through a
        symbolic link on the server, resolves outside rootdir (i2mint/sshdol#11).

        With ``follow_final=False`` a link in the *last* position is not followed: for
        operations such as delete that act on the link itself. The check and the operation
        are separate round trips, so a link swapped in between is not caught.
        """
        path = self._key_to_path(k)
        if getattr(self, "_allow_escape", False) or not path:
            return path
        head, _, name = path.rpartition("/")
        if follow_final or name in ("", ".", ".."):
            real = self._real_path(path)
        else:
            real = posixpath.join(self._real_path(head or "."), name)
        if not is_within(real, self._real_root()):
            raise KeyError(
                f"Key resolves outside rootdir through a symbolic link "
                f"(pass allow_escape=True to allow): {k}"
            )
        return path

    def _raise_if_disconnected(self, error):
        """Raise ``ConnectionError`` if ``error`` comes from a lost connection.

        paramiko raises an ``OSError`` both when the server answers "no" and when the
        connection is gone; only the first one says anything about the files.
        """
        ssh = getattr(self, "_ssh", None)
        if ssh is None:  # not made by ``__init__``: nothing to ask
            return
        transport = ssh.get_transport()
        if (
            transport is None
            or not transport.is_active()
            or self._sftp.get_channel().closed
        ):
            raise ConnectionError(
                f"The SSH connection to {self._conn_host} is lost: {error}"
            ) from error

    def _is_dir(self, path):
        """Check if a path is a directory (a link to one counts)"""
        try:
            attr = self._sftp.stat(path)
            return stat.S_ISDIR(attr.st_mode)
        except OSError as e:
            self._raise_if_disconnected(e)
            return False

    def _path_exists(self, path):
        """Check if a path exists. ``False`` is the server's "no such file"; any other
        failure (a lost connection, a folder that may not be searched) is raised."""
        path = normalize_path(path)
        if not path:
            return False
        try:
            self._sftp.stat(path)
            return True
        except (FileNotFoundError, UnicodeEncodeError):  # paths are sent as UTF-8
            return False
        except OSError:
            # no file can have a path too long; the server only says "bad message"
            if self._is_too_long(path) or self._is_too_long(self._target(path)):
                return False
            raise

    def _is_too_long(self, path):
        path = os.fsencode(path)
        whole_path = os.fsencode(self._sftp.getcwd() or "") + b"/" + path
        return len(whole_path) >= MAX_PATH_BYTES or any(
            len(name) > MAX_NAME_BYTES for name in path.split(b"/")
        )

    def _target(self, path):
        """The target of the link ``path`` (bytes if it is not UTF-8), ``""`` if there is
        none to be had"""
        try:
            return self._sftp.readlink(path) or ""
        except (OSError, UnicodeDecodeError, paramiko.SFTPError, paramiko.SSHException):
            return ""

    def _list_directory(self, path="."):
        """``(name, attributes)`` of each entry of a directory; a failure is raised."""
        try:
            entries = self._sftp.listdir_attr(path)
        except UnicodeDecodeError as e:  # paramiko gives none of them then
            raise OSError(f"A name in {path!r} is not UTF-8: {e}") from e
        return [
            (entry.filename, entry)
            for entry in entries
            if self._include_hidden or not entry.filename.startswith(".")
        ]

    def _walk(self):
        """Yield ``(path, is_dir)`` of the entries up to ``max_levels`` deep.

        A link counts as what it points to, and is not entered. Below the first level one
        remote ``find`` does the work where it can, else SFTP.

        Raises when the listing could not be made, or stopped part-way. A *sub*-folder that
        the server does not let us read is yielded without its contents, with a warning.
        """
        if self._max_levels != 0:
            entries = self._find()
            if entries:
                for kind, _, path in entries:
                    yield path, kind == "d"
                return
        yield from self._walk_sftp()

    def _find(self):
        """The entries, as ``(kind, tab, path)``, of one remote GNU ``find -printf``.

        They end with a NUL, which no path can have, and so does what the login prints first.

        None at all may be an empty folder, but also a server without GNU ``find`` or
        without a shell, or a folder that cannot be read: the caller asks SFTP, which knows.
        """
        maxdepth_clause = (
            f"-maxdepth {self._max_levels + 1} " if self._max_levels is not None else ""
        )
        prune_hidden = (
            "\\( -path './.*' -o -path '*/.*' \\) -prune -o "
            if not self._include_hidden
            else ""
        )
        cmd = (
            f"cd -P -- {shlex.quote(self.rootdir)} 2>/dev/null || exit 1; "
            f"printf '\\0'; find . -mindepth 1 {maxdepth_clause}{prune_hidden}-printf '%Y\\t%P\\0' "
            "2>/dev/null"
        )
        try:
            stdin, stdout, _ = self._ssh.exec_command(cmd)
            stdin.close()  # an account that may only use SFTP waits for its end
            output = stdout.read()
            status = stdout.channel.recv_exit_status()
        except paramiko.SSHException:  # e.g. an account that may only use SFTP
            return []
        except AttributeError as e:  # paramiko's, when the client was closed here
            self._raise_if_disconnected(e)
            raise
        entries, all_read = [], True
        for record in output.split(b"\0")[1:]:
            try:
                entry = record.decode().partition("\t")
            except UnicodeDecodeError:  # paramiko could not ask for it either
                all_read = False
                continue
            if entry[1]:
                entries.append(entry)
        if entries and status not in (0, 1):
            raise OSError(
                f"The listing of {self.rootdir!r} stopped part-way (exit status {status})"
            )
        # with status 1, find went on after an entry that it could not read
        if entries and (status == 1 or not all_read):
            self._warn_unread(self.rootdir)
        return entries

    def _walk_sftp(self, path="", level=0):
        """``_walk`` with one SFTP request per folder."""
        # with "/.", a folder that may be read but not searched is refused, not empty
        for name, attr in self._list_directory(f"{path}/." if path else "."):
            entry_path = f"{path}/{name}" if path else name
            mode = attr.st_mode or 0  # None if the server does not send it
            if not stat.S_IFMT(mode):  # it may leave the kind out of a listing
                mode = self._mode_of(self._sftp.lstat, entry_path)
            is_real_dir = stat.S_ISDIR(mode)
            if stat.S_ISLNK(mode):
                mode = self._mode_of_target(entry_path)
            yield entry_path, stat.S_ISDIR(mode)
            if is_real_dir and (self._max_levels is None or level < self._max_levels):
                try:
                    yield from self._walk_sftp(entry_path, level + 1)
                except PermissionError:
                    self._warn_unread(entry_path)
                except FileNotFoundError:
                    pass  # removed since its parent was listed

    @staticmethod
    def _mode_of(ask, path):
        """The mode that ``ask`` (``stat`` or ``lstat``) gives, 0 where there is nothing to
        see: removed since, a link to nothing, or refused. Any other failure is raised."""
        try:
            return ask(path).st_mode or 0
        except (FileNotFoundError, PermissionError):
            return 0

    def _mode_of_target(self, path):
        """The mode of what the link ``path`` leads to, 0 if it can't be followed. Only the
        link is at fault then (a loop, a target too long), so the listing goes on."""
        try:
            return self._mode_of(self._sftp.stat, path)
        except TimeoutError:
            raise
        except OSError as e:
            self._raise_if_disconnected(e)
            warnings.warn(
                f"The link {path!r} could not be followed on the server ({e}): it is "
                "listed as a file",
                stacklevel=3,
            )
            return 0

    @staticmethod
    def _warn_unread(path):
        warnings.warn(
            f"Not all of {path!r} could be read on the server: the listing leaves that out",
            stacklevel=3,
        )

    def _check_path_depth(self, path):
        """
        Check if path exceeds maximum allowed depth.

        Args:
            path: Path to check

        Returns:
            bool: True if path is within allowed depth, False otherwise

        Raises:
            KeyError: If path exceeds max_levels
        """
        if self._max_levels is None:
            # No depth restriction
            return True

        # Count the number of directory separators to determine depth
        normalized_path = normalize_path(path)

        # Skip empty paths
        if not normalized_path:
            return True

        depth = normalized_path.count("/")

        if depth > self._max_levels:
            raise KeyError(
                f"Path depth ({depth}) exceeds maximum allowed depth ({self._max_levels}): {path}"
            )
        return True

    def _subdir_store(self, path):
        """A new instance (own connection) rooted at directory ``path`` of this one.

        Its rootdir is the *resolved* path, not ``rootdir/path`` as text: the remote shell
        (listing, ``in``) and SFTP must agree on where ``..`` after a symbolic link leads
        (i2mint/sshdol#11).
        """
        if self._allow_escape:
            new_rootdir = (
                path if self.rootdir == "." else f"{self.rootdir.rstrip('/')}/{path}"
            )
        else:
            new_rootdir = self._real_path(path)
        return type(self)(
            **self._init_params,
            rootdir=new_rootdir,
            _pinned_host_key=getattr(self, "_pinned_host_key", None),
        )

    def __getitem__(self, k):
        """
        Get contents of a file or return a new instance for directories.
        Supports path-based keys with slashes for nested files.
        Respects max_levels constraint for reading.
        """
        path = self._confined_path(k)

        # Check if path exceeds allowed depth
        self._check_path_depth(path)

        # First, check if it's a directory
        is_dir = self._is_dir(path)

        # If this is a directory and dir_access is False, block access immediately
        if is_dir and not self._dir_access:
            raise KeyError(f"Directory access is disabled: {path}")

        if is_dir:
            return self._subdir_store(path)

        # If it's a file, return its contents
        try:
            with self._sftp.file(path, "rb") as f:
                content = f.read()
                # If encoding is specified, decode the bytes to string
                if self._encoding is not None:
                    content = content.decode(self._encoding)
                return content
        except Exception as e:
            self._raise_if_disconnected(e)
            raise KeyError(f"Error reading file {k}: {str(e)}")

    def __iter__(self):
        """
        Iterate over files and subdirectories recursively based on max_levels.
        Respects include_directories setting to control whether directories are yielded.
        Raises (``OSError``) if the server cannot be asked or the folder cannot be read.
        """
        for path, is_dir in self._walk():
            if not is_dir:
                yield path
            elif self._include_directories:
                yield f"{path}/"

    def __len__(self):
        """
        Return the number of entries that iteration yields.
        """
        return sum(
            1 for _, is_dir in self._walk() if not is_dir or self._include_directories
        )

    def __contains__(self, k):
        """
        Check if a file or directory exists.
        Supports path-based keys with slashes for nested files.
        Respects max_levels constraint based on strict_contains setting.
        Raises (``OSError``) when the server does not say whether the key exists.

        See https://github.com/i2mint/sshdol/issues/1#issuecomment-2714508482
        """
        try:
            path = self._confined_path(k)
        except (KeyError, UnicodeEncodeError):  # paths are sent as UTF-8
            return False

        # Check if path exceeds allowed depth
        if self._max_levels is not None and path.count("/") > self._max_levels:
            if self._strict_contains:
                # In strict mode, raise error for paths beyond max_levels
                self._check_path_depth(path)  # This will raise the appropriate KeyError

            # In non-strict mode, just return False for paths beyond max_levels
            return False

        return self._path_exists(path)

    def __del__(self):
        """Close the SSH connection when the object is deleted"""
        try:
            if hasattr(self, "_sftp"):
                self._sftp.close()
            if hasattr(self, "_ssh"):
                self._ssh.close()
        except:
            pass

    def __repr__(self):
        """String representation of the object"""
        return f"{self.__class__.__name__}(rootdir='{self.rootdir}')"


class SshFiles(SshFilesReader, MutableMapping):
    """
    Read-write interface to files on a remote SSH server.

    Example:

        >>> s = SshFiles(host="myserver")  # doctest: +SKIP
        >>> s['file.txt'] = b'Hello, world!'  # doctest: +SKIP
        >>> s = SshFiles(host="myserver", encoding="utf-8")  # doctest: +SKIP
        >>> s['file.txt'] = 'Hello, world!'  # doctest: +SKIP

        Write to nested paths, as deep as ``max_levels`` allows, with directory creation

        >>> s = SshFiles(host="myserver", create_dirs=True, max_levels=None)  # doctest: +SKIP
        >>> s['dir1/dir2/file.txt'] = b'Nested content'  # doctest: +SKIP
    """

    def _on_missing_rootdir(self, rootdir):
        """Create a missing ``rootdir`` (with its parents, like ``mkdir -p``; a failure part-way
        leaves the parents made so far) if ``create_dirs``, else refuse.

        A ``~`` is not expanded by SFTP, so it is refused rather than created as a directory
        literally named ``~``.
        """
        if rootdir.startswith("~"):
            raise FileNotFoundError(
                errno.ENOENT,
                f"rootdir {rootdir!r}: SFTP does not expand '~'; give the path (or a "
                "path relative to the login directory)",
            )
        if not self._create_dirs:
            raise FileNotFoundError(
                errno.ENOENT,
                f"rootdir does not exist on the server: {rootdir!r} "
                "(pass create_dirs=True to create it)",
            )
        prefix = "/" if rootdir.startswith("/") else ""
        for part in (p for p in rootdir.split("/") if p):
            prefix = f"{prefix}{part}"
            try:
                self._sftp.stat(prefix)
            except OSError:
                try:
                    self._sftp.mkdir(prefix)
                except OSError:
                    if not self._is_dir(prefix):  # lost a race to another creator: fine
                        raise
            prefix += "/"
        self._sftp.chdir(rootdir)

    def _ensure_directory_exists(self, dir_path):
        """
        Ensure a directory exists, creating it if necessary.

        Args:
            dir_path: Directory path to ensure

        Returns:
            bool: True if successful

        Raises:
            KeyError: If directory cannot be created
        """
        if not dir_path or dir_path == ".":
            return True

        # Check if directory already exists
        try:
            self._sftp.stat(dir_path)
            if self._is_dir(dir_path):
                return True
            else:
                raise KeyError(f"Path exists but is not a directory: {dir_path}")
        except OSError as e:
            self._raise_if_disconnected(e)
            # Directory doesn't exist, create it if allowed
            if not self._create_dirs:
                raise KeyError(
                    f"Directory does not exist and create_dirs=False: {dir_path}"
                )

            # Create parent directories recursively
            parent_dir, _ = split_path(dir_path)
            if parent_dir:
                self._ensure_directory_exists(parent_dir)

            # Create the directory
            try:
                self._sftp.mkdir(dir_path)
                return True
            except Exception as e:
                self._raise_if_disconnected(e)
                raise KeyError(f"Failed to create directory {dir_path}: {str(e)}")

    def __setitem__(self, k, v):
        """
        Write data to a file on the SSH server.
        Supports path-based keys with slashes for nested files.
        Respects max_levels constraint for writing.
        """
        # Check if path exceeds allowed depth
        path = self._confined_path(k)
        self._check_path_depth(path)

        # Handle encoding based on the _encoding attribute
        if self._encoding is not None:
            # When encoding is set, user should provide strings that we then encode
            if isinstance(v, str):
                v = v.encode(self._encoding)
            else:
                raise TypeError(
                    f"When encoding is set to '{self._encoding}', value must be a string"
                )
        else:
            # When no encoding is set, user should provide bytes directly
            if not isinstance(v, bytes):
                raise TypeError("When encoding is None, value must be bytes")

        # If the key contains slashes, ensure parent directories exist
        if "/" in path:
            dir_part, _ = split_path(path)
            if dir_part:
                self._ensure_directory_exists(dir_part)

        # Write the file
        try:
            with self._sftp.file(path, "wb") as f:
                f.write(v)
        except Exception as e:
            self._raise_if_disconnected(e)
            raise KeyError(f"Error writing to file {k}: {str(e)}")

    def __delitem__(self, k):
        """
        Delete a file on the SSH server.
        """
        path = self._confined_path(k, follow_final=False)

        try:
            is_link = stat.S_ISLNK(self._sftp.lstat(path).st_mode)
        except OSError as e:
            self._raise_if_disconnected(e)
            raise KeyError(k)

        try:
            if is_link:
                self._sftp.remove(path)  # the link itself, never its target
            # Check if it's a directory
            elif self._is_dir(path):
                # Check if it's empty
                try:
                    entries = self._list_directory(path)
                except PermissionError:
                    entries = []  # rmdir itself refuses a folder that is not empty
                if entries:
                    raise KeyError(f"Cannot delete non-empty directory: {path}")
                self._sftp.rmdir(path)
            else:
                self._sftp.remove(path)
        except Exception as e:
            if isinstance(e, KeyError):
                raise
            self._raise_if_disconnected(e)
            raise KeyError(f"Error deleting {k}: {str(e)}")

    def _mkdir_path(self, path, *, exist_ok=False):
        """Create directory ``path`` (leaf coordinates, already mapped) under rootdir.

        Returns the normalized path. This is the primitive shared by the ``mkdir`` method
        and :func:`sshdol.ops.mkdir`.
        """
        path = self._confined_path(path)

        # Check if directory already exists
        try:
            exists = self._path_exists(path)
        except PermissionError as e:
            raise KeyError(f"Failed to create directory {path}: {str(e)}")
        if exists:
            if self._is_dir(path):
                if not exist_ok:
                    raise KeyError(f"Directory already exists: {path}")
            else:
                raise KeyError(f"Path exists but is not a directory: {path}")
        else:
            # Create parent directories recursively
            dir_part, _ = split_path(path)
            if dir_part:
                self._ensure_directory_exists(dir_part)

            # Create the directory
            try:
                self._sftp.mkdir(path)
            except Exception as e:
                self._raise_if_disconnected(e)
                raise KeyError(f"Failed to create directory {path}: {str(e)}")
        return path

    def mkdir(self, *args, **kwargs):
        """Removed: use ``sshdol.ops.mkdir(store, path)``.

        A method runs bound to the leaf, so under a ``dol`` key transform it received the
        caller's unmapped key and created the directory in the wrong place (i2mint/sshdol#6).
        """
        raise AttributeError(
            _MOVED.format(old="mkdir", new="sshdol.ops.mkdir(store, path)")
        )

    # -----------------------
    # High-performance syncs
    # -----------------------
    def sync_to(self, *args, **kwargs):
        """Removed: use ``sshdol.ops.sync_to(store, target, subdir=...)``.

        rsync is scoped by ``rootdir``, not by any key view, so called through a ``dol``
        wrapper this method copied files the view hides and ``--delete`` pruned the wrong
        tree (i2mint/sshdol#6).
        """
        raise AttributeError(
            _MOVED.format(
                old="sync_to", new="sshdol.ops.sync_to(store, target, subdir=...)"
            )
        )

    def _sync_to(
        self,
        target: str,
        *,
        subdir: str | None = None,
        delete_local_files_not_in_remote: bool = False,
        delete_mode: None
        | (Literal["after", "before", "delay", "during", "recycle"]) = None,
        recycle_bin: str = DFLT_RECYCLE_BIN,
        compress: bool = True,
        extra_args: list[str] | None = None,
    ) -> None:
        """Synchronize remote rootdir to a local directory using rsync over SSH.

        This uses one local rsync invocation, which negotiates efficiently with the
        remote over SSH, minimizing round-trips and transferring only deltas.

        Args:
            target: Local directory (a path string, already resolved) to sync into
                (created if missing).
            subdir: Directory, relative to rootdir, to sync instead of all of rootdir.
                Must stay inside rootdir.
            delete_local_files_not_in_remote: If True, remove local files that are not on remote (rsync --delete).
            delete_mode: Choose when/how deletion occurs. One of:
                - 'before'  -> --delete-before
                - 'after'   -> --delete-after
                - 'delay'   -> --delete-delay
                - 'during'  -> --delete-during
                - 'recycle' -> move would-be deletions into recycle_bin using --backup/--backup-dir
                If None, rsync uses its default timing when --delete is set.
            recycle_bin: When delete_mode='recycle', local directory to store deleted items.
                ``~`` is expanded, and a relative path is one from the current directory.
                Files keep their relative path, numbered if the bin has one there already.
                rsync does not back up the links that ``--safe-links`` skips. A bin inside
                ``target`` is kept by this mode only, not by another one that deletes.
                If the call is interrupted, look in the bin's hidden ``.sshdol-*`` folder.
                Defaults to the OS recycle location (macOS: ~/.Trash, Linux: ~/.local/share/Trash/files).
            compress: If True, use -z compression.
            extra_args: Additional rsync args (list of strings) to append. The mode
                'recycle' sets ``--backup-dir`` and ``--suffix`` after them. Unless the
                store has ``allow_escape=True``, link-following ones (``-L``, ``-k``,
                ``--copy-links``, ``--copy-unsafe-links``, ``--copy-dirlinks``) are refused
                and ``--safe-links`` is passed, which skips absolute symbolic links and
                relative ones that leave the synced tree (judged by their text).

        Raises:
            RuntimeError: If rsync is unavailable or the sync fails.
        """
        # Ensure local destination exists
        os.makedirs(target, exist_ok=True)

        # Verify rsync is available locally
        if shutil.which("rsync") is None:
            raise RuntimeError("rsync is not available on the local system")

        # Build ssh command used by rsync (-e)
        ssh_parts = ["ssh", "-p", str(self._conn_port)]
        if self._conn_key_filename:
            ssh_parts += ["-i", self._conn_key_filename]

        # Add extra SSH options from environment variable if set
        # This allows CI environments or users to specify additional SSH options
        extra_ssh_options = os.environ.get("SSHDOL_SYNC_TO_EXTRA_SSH_OPTIONS")
        if extra_ssh_options:
            # Split the string into individual options, handling quoted arguments properly
            ssh_parts += shlex.split(extra_ssh_options)
        ssh_cmd_str = shlex.join(ssh_parts)

        # Build rsync args
        rsync_cmd: list[str] = ["rsync", "-a"]
        if compress:
            rsync_cmd.append("-z")
        rsync_cmd += ["-e", ssh_cmd_str]

        # Map delete timing flags
        delete_flag_map = {
            "before": "--delete-before",
            "after": "--delete-after",
            "delay": "--delete-delay",
            "during": "--delete-during",
        }

        # Determine deletion behavior
        if delete_mode == "recycle":
            # Recycle implies deletion plus backup to recycle bin dir
            rsync_cmd.append("--delete")
            recycle_bin = _resolve_recycle_bin(recycle_bin, target)
            rsync_cmd.append("--backup")
            rsync_cmd += _protect_if_inside(recycle_bin, target)
        elif delete_local_files_not_in_remote:
            rsync_cmd.append("--delete")
            if delete_mode:
                if delete_mode not in delete_flag_map:
                    raise ValueError(
                        f"Invalid delete_mode: {delete_mode}. Valid: {list(delete_flag_map.keys()) + ['recycle']}"
                    )
                rsync_cmd.append(delete_flag_map[delete_mode])

        if not self._allow_escape:  # links in the tree must not point out of it
            followed = [a for a in extra_args or () if a in _LINK_FOLLOWING_RSYNC_ARGS]
            if followed:
                raise ValueError(
                    f"extra_args {followed} make rsync follow links out of rootdir; "
                    "pass allow_escape=True to the store to allow that"
                )
            rsync_cmd.append("--safe-links")

        # Allow caller-supplied extra args before operands
        if extra_args:
            rsync_cmd.extend(extra_args)

        # Source and destination (operands at the end)
        # Ensure trailing slash to copy contents of rootdir into target directory
        remote_root = self.rootdir.rstrip("/")
        if subdir:
            if not _SAFE_SUBDIR.match(subdir):
                if _UNPRINTABLE.search(subdir):
                    raise ValueError(f"subdir has control characters: {subdir!r}")
                if _RSYNC_GLOB.search(subdir):
                    raise ValueError(
                        f"subdir has rsync wildcard characters (* ? [ ]): {subdir!r}; the "
                        "remote rsync would expand them past the symlink-confinement check"
                    )
                if local_rsync_version() < PROTECT_ARGS_MIN_RSYNC:
                    raise ValueError(
                        f"subdir has characters outside [\\w./@%+=:,-]: {subdir!r}, which "
                        "rsync older than 3.2.4 may split in the remote shell"
                    )
                rsync_cmd.append(
                    "-s"
                )  # --protect-args: no remote-shell splitting (not for globs: above)
            remote_root += "/" + self._confined_path(subdir).rstrip("/")
        user = f"{self._conn_user}@" if self._conn_user else ""
        remote_src = f"{user}{self._conn_host}:{remote_root}/"
        local_dst = os.path.join(target, "")
        incoming = None
        if delete_mode == "recycle":
            # not to the bin directly: rsync would overwrite what is there
            os.makedirs(recycle_bin, exist_ok=True)
            incoming = tempfile.mkdtemp(prefix=".sshdol-", dir=recycle_bin)
            rsync_cmd += [f"--backup-dir={incoming}", "--suffix="]
        rsync_cmd += [remote_src, local_dst]

        # Execute
        try:
            proc = subprocess.run(
                rsync_cmd,
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as e:
            raise RuntimeError(
                f"rsync failed with code {e.returncode}:\nSTDOUT:\n{e.stdout}\nSTDERR:\n{e.stderr}"
            )
        finally:
            if incoming:
                _file_away(incoming, recycle_bin)


# Default encoding for text files (which can be edited in place to change SshTextFiles default encoding)
DFLT_ENCODING_FOR_TEXT_FILES = "utf-8"


# Convenience classes for text files, to avoid having to specify the encoding in
# SshFiles to get a text file interface
class SshTextFilesReader(SshFilesReader):
    """
    Read-only interface to text files on a remote SSH server.
    """

    _default_encoding = DFLT_ENCODING_FOR_TEXT_FILES


class SshTextFiles(SshFiles):
    """
    Read-write interface to text files on a remote SSH server.
    """

    _default_encoding = DFLT_ENCODING_FOR_TEXT_FILES
