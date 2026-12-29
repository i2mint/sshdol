> built 2026-12-29 20:14 UTC from c108944 (master) · sshdol 0.0.17. Details: build_info.json

# index.html.md

# sshdol

A Python dict-like interface to SSH files, built on [dol](https://github.com/i2mint/dol) (Data Object Layer).

## What is sshdol?

`sshdol` provides a familiar mapping (dict-like) interface to interact with files on remote servers via SSH. Instead of dealing with low-level SSH operations, you can interact with remote files just like you would with Python dictionaries:

```python
s["file.txt"] = b"content"  # Write to a file
content = s["file.txt"]  # Read from a file
"file.txt" in s  # Check if file exists
list(s)  # List all files and directories
```

## Why use sshdol?

`dol` helps create key-value facades to data sources and systems that have Python builtin interfaces. This offers a consistent, easy, and familiar interface to various systems, making it healthier for your code and your developer sanity.

## Installation

```bash
pip install sshdol
```

## Quick Start

To use `sshdol`, you need access to an SSH server and appropriate credentials.

```python
from sshdol.base import SshFiles, SshTextFiles

# Connect to a server (several authentication methods supported)
s = SshFiles(host="myserver", rootdir="/path/to/safe/directory")

# Write binary data to a file
s["example.bin"] = b"binary content"

# Read the file
content = s["example.bin"]  # Returns b'binary content'

# List files and directories
files = list(s)  # Returns [..., 'example.bin', ...]

# Check if a file exists
if "example.bin" in s:
    print("File exists!")
```

## Features

### Fast sync (to local folder)

There are two ways to copy/sync a remote SSH directory into a local folder.

- Mapping-based (simple but slow on many files):

```python
import dol
from sshdol.base import SshFiles

src = SshFiles(host="myserver", rootdir="/remote/path")
target = dol.Files("/local/target/folder")

# This works and preserves dol’s familiar Mapping API, but can be very slow
target.update(src)
```

You can also use higher-level helpers such as `xdol.update_with_policy` to control sync behavior (e.g., mirror vs copy), but the round-trips remain expensive for large trees.
(Note: Both of these are applicable to any `Mapping` instance `src` and `MutableMapping` instance `target`.)

- High-performance (recommended for many files):

Use `sshdol.sync_to(src, target)`, which leverages `rsync` under the hood for orders-of-magnitude faster syncs. It only supports local folder targets (a path).

```python
from sshdol import SshFiles, sync_to

src = SshFiles(host="myserver", rootdir="/remote/path")

# Sync to a local path (fast; uses rsync)
sync_to(src, "/local/target/folder")

# A pathlib.Path works too. An object with a .rootdir (even a dol.Files) is refused:
# its view may be narrower than its rootdir, and --delete would prune the rest.
```

Notes:

- Requires `rsync` installed locally.
- `sync_to` is scoped by the store’s `rootdir`, not by any key view (this is why it is a free function: `SshFiles.sync_to` was removed, because a method of a `dol`-wrapped store runs on the leaf, i2mint/sshdol#6). It therefore refuses a store wrapped in a `dol` key codec or filter (`WrappedStoreError`), since it would copy files the view hides and `--delete` against the wrong tree. State a sub-scope explicitly: `sync_to(src, "/local/dir", subdir="projects")`. The `target` must be a path (for a `dol.Files` target, pass its directory).
- Target must be a local filesystem path.
- You can control deletion timing and safety:

```python
# Remove local files not present on remote (mirror behavior)
sync_to(
    src,
    "/local/target/folder",
    delete_local_files_not_in_remote=True,
    delete_mode="during",  # 'before' | 'after' | 'delay' | 'during'
)

# “Recycle” deletions instead of permanently deleting them
sync_to(
    src,
    "/local/target/folder",
    delete_mode="recycle",  # uses rsync --backup/--backup-dir
    recycle_bin="~/.Trash",  # optional, a local folder (defaults OS-specifically)
)
```

Compared to `target.update(src)`, `sync_to` performs a single rsync negotiation and transfers only changed file blocks, making it dramatically faster on large trees.

### Binary and Text Mode

`sshdol` provides both binary and text interfaces:

```python
# Binary mode (default)
s = SshFiles(host="myserver", rootdir="/path/to/directory")
s["file.txt"] = b"binary content"

# Text mode
t = SshTextFiles(host="myserver", rootdir="/path/to/directory")
t["file.txt"] = "text content"  # Automatically handles encoding/decoding
```

### Recursive Directory Support

Navigate through directories and access nested files with slash-separated paths:

```python
# Create a store with unlimited depth and directory creation
s = SshFiles(
    host="myserver",
    rootdir="/path/to/directory",
    max_levels=None,  # Unlimited recursion for listing
    create_dirs=True,  # Create directories as needed
)

# Write to a deeply nested path (creates directories if they don't exist)
s["dir1/dir2/dir3/file.txt"] = b"nested content"

# Read from the nested path
content = s["dir1/dir2/dir3/file.txt"]  # Returns b'nested content'

# List will show all files and directories recursively
all_files = list(
    s
)  # [..., 'dir1/', 'dir1/dir2/', 'dir1/dir2/dir3/', 'dir1/dir2/dir3/file.txt', ...]
```

### Directory Navigation

Navigate through directories by accessing folders like dictionary keys:

```python
# Get a store instance for a subdirectory
subdir = s["dir1/"]

# List only files in the subdirectory
subdir_files = list(subdir)  # [..., 'dir2/', ...]

# Navigate further
subsubdir = subdir["dir2/"]
```

### Recursion Control

Control the depth of directory recursion:

```python
# Only show top-level files and directories
s0 = SshFiles(host="myserver", max_levels=0)
files_level0 = list(s0)  # [..., 'dir1/', 'file.txt', ...]

# Show files up to one level deep
s1 = SshFiles(host="myserver", max_levels=1)
files_level1 = list(s1)  # [..., 'dir1/', 'dir1/file.txt', 'dir1/dir2/', ...]
```

### Directory Creation

Automatically create directories when writing to nested paths:

```python
# Create directories as needed when writing
# (max_levels=None: at any depth; the default, 0, is the root folder only)
s = SshFiles(host="myserver", create_dirs=True, max_levels=None)

# This will create all necessary directories
s["new/path/to/file.txt"] = b"content with auto-created directories"
```

## Authentication Options

`sshdol` supports multiple SSH authentication methods:

```python
# Using SSH config alias (simplest if you have ~/.ssh/config set up)
s = SshFiles(host="myserver")

# Using username/password
s = SshFiles(user="username", password="password", url="example.com")

# Using SSH key
s = SshFiles(user="username", url="example.com", key_filename="~/.ssh/id_rsa")
```

## Advanced Examples

### Working with text files

```python
# Create a text file store
t = SshTextFiles(host="myserver")

# Write a text file
t["notes.txt"] = "Hello, this is a text note"

# Read it back
text = t["notes.txt"]  # Returns 'Hello, this is a text note'
```

### Creating a new directory

Now, know that you can make a directory with `sshdol.mkdir(store, path)`,
after which it can be written in. (It is a function rather than a method so that it
maps the key through any `dol` key codec you have wrapped the store in; the old
`SshFiles.mkdir` method was removed, i2mint/sshdol#6.)

```py
from sshdol import mkdir

# Create a new directory
mkdir(s, "projects")
projects_dir = s["projects"]

# Write files in the new directory
projects_dir["README.md"] = b"# Projects Directory"
```

But if you specify `create_dirs=True`, you are allowing the store to make these
directories automatically, at the moment you want to write in them
(sort of like what github and some blob storage systems do):

```python
# Create a store with directory creation enabled
s = SshFiles(host="myserver", create_dirs=True, max_levels=None)

s["some_folder/that/did/not/exist/README.md"] = b"Write me!"
```

### Handling large directory structures

```python
# Create a store with limited recursion for better performance
s = SshFiles(host="myserver", max_levels=2)

# List files up to 2 levels deep
files = list(s)  # [..., 'dir1/', 'dir1/dir2/', 'dir1/dir2/file.txt', ...]

# Deeper files are out of its reach: reading or writing one is a KeyError.
# Get to them through their folder, or with a store without the limit
deep_content = s["dir1/dir2/"]["dir3/dir4/file.txt"]
deep_content = SshFiles(host="myserver", max_levels=None)["dir1/dir2/dir3/dir4/file.txt"]
```

## License

MIT


# api.html.md

# API reference

| [`sshdol`](_autosummary/sshdol.html.md#module-sshdol)   | SSH-based file access with Mapping interface.   |
|-------------------------------------------------------------------------|-------------------------------------------------|


# _autosummary/sshdol.html.md

# sshdol

SSH-based file access with Mapping interface.

Provides read-only (SshFilesReader) and read-write (SshFiles) implementations
for accessing remote files over SSH.

| read-only          | read-write         |
<br/>
:—– | :—————– | :—————– |
<br/>
bytes  | SshFilesReader     | SshFiles           |
<br/>
text   | SshTextFilesReader | SshTextFiles       |
<br/>

### Modules

| [`base`](_autosummary/sshdol.base.html.md#module-sshdol.base)   | Base functionality for sshdol.                                                                      |
|----------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------|
| [`ops`](_autosummary/sshdol.ops.html.md#module-sshdol.ops)     | Key-taking and scope-wide operations, as free functions over the caller's (possibly wrapped) store. |


# _autosummary/sshdol.base.html.md

# sshdol.base

Base functionality for sshdol.

| read-only          | read-write         |
<br/>
:—– | :—————– | :—————– |
<br/>
bytes  | SshFilesReader     | SshFiles           |
<br/>
text   | SshTextFilesReader | SshTextFiles       |
<br/>

Design notes:

* A hybrid bytes & text store? See [https://github.com/i2mint/dol/discussions/53#discussioncomment-12460364](https://github.com/i2mint/dol/discussions/53#discussioncomment-12460364)

### Functions

| [`escapes_root`](_autosummary/sshdol.base.html.md#sshdol.base.escapes_root)(path)              | Whether a (normalized, `/`-separated) key path points outside the root.   |
|----------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`get_ssh_config_for_host`](_autosummary/sshdol.base.html.md#sshdol.base.get_ssh_config_for_host)(host)   | Get SSH configuration for a specific host from the SSH config file.       |
| [`is_within`](_autosummary/sshdol.base.html.md#sshdol.base.is_within)(real_path, real_root) | Whether an absolute, symlink-free `real_path` is `real_root` or below it. |
| [`known_hosts_files`](_autosummary/sshdol.base.html.md#sshdol.base.known_hosts_files)([ssh_config]) | The known_hosts files that apply, as OpenSSH chooses them.                |
| [`local_rsync_version`](_autosummary/sshdol.base.html.md#sshdol.base.local_rsync_version)()           | Version of the local `rsync` as a tuple, `()` if it cannot be determined. |
| [`normalize_path`](_autosummary/sshdol.base.html.md#sshdol.base.normalize_path)(path)            | Normalize a path to use forward slashes and handle trailing slashes.      |
| [`read_known_hosts`](_autosummary/sshdol.base.html.md#sshdol.base.read_known_hosts)(files)         | Parse known_hosts `files` leniently into a `paramiko.HostKeys`.           |
| [`resolve_host_key_policy`](_autosummary/sshdol.base.html.md#sshdol.base.resolve_host_key_policy)([...])  | The paramiko policy for hosts whose key is not in `known_hosts`.          |
| [`split_path`](_autosummary/sshdol.base.html.md#sshdol.base.split_path)(path)                | Split a path into directory and file parts.                               |

### Classes

| [`RejectUnknownHostKey`](_autosummary/sshdol.base.html.md#sshdol.base.RejectUnknownHostKey)()                           | Refuse hosts whose key is not in known_hosts, with a message saying what to do.   |
|---------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`SshFiles`](_autosummary/sshdol.base.html.md#sshdol.base.SshFiles)([host, user, password, url, port, ...]) | Read-write interface to files on a remote SSH server.                             |
| [`SshFilesReader`](_autosummary/sshdol.base.html.md#sshdol.base.SshFilesReader)([host, user, password, url, ...]) | Read-only interface to files on a remote SSH server.                              |
| [`SshTextFiles`](_autosummary/sshdol.base.html.md#sshdol.base.SshTextFiles)([host, user, password, url, ...])   | Read-write interface to text files on a remote SSH server.                        |
| [`SshTextFilesReader`](_autosummary/sshdol.base.html.md#sshdol.base.SshTextFilesReader)([host, user, password, ...])  | Read-only interface to text files on a remote SSH server.                         |

### Exceptions

| [`WrappedStoreError`](_autosummary/sshdol.base.html.md#sshdol.base.WrappedStoreError)   | A scope-wide operation was given a `dol`-wrapped store or target (i2mint/sshdol#6).   |
|----------------------------------------------------------------------|---------------------------------------------------------------------------------------|

### *class* sshdol.base.RejectUnknownHostKey

Bases: `RejectPolicy`

Refuse hosts whose key is not in known_hosts, with a message saying what to do.

#### missing_host_key(client, hostname, key)

Called when an `.SSHClient` receives a server key for a server that
isn’t in either the system or local `.HostKeys` object.  To accept
the key, simply return.  To reject, raised an exception (which will
be passed to the calling application).

### *class* sshdol.base.SshFiles(host=None, `*`, user=None, password=None, url=None, port=22, key_filename=None, rootdir='.', include_hidden=False, include_directories=True, dir_access=True, encoding=None, max_levels=0, create_dirs=False, strict_contains=False, allow_escape=False, missing_host_key_policy=None, \_pinned_host_key=None)

Bases: [`SshFilesReader`](_autosummary/sshdol.base.html.md#sshdol.base.SshFilesReader), [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)

Read-write interface to files on a remote SSH server.

### Example

```pycon
>>> s = SshFiles(host="myserver")
>>> s['file.txt'] = b'Hello, world!'
>>> s = SshFiles(host="myserver", encoding="utf-8")
>>> s['file.txt'] = 'Hello, world!'
```

Write to nested paths, as deep as `max_levels` allows, with directory creation

```pycon
>>> s = SshFiles(host="myserver", create_dirs=True, max_levels=None)
>>> s['dir1/dir2/file.txt'] = b'Nested content'
```

#### mkdir(\*args, \*\*kwargs)

Removed: use `sshdol.ops.mkdir(store, path)`.

A method runs bound to the leaf, so under a `dol` key transform it received the
caller’s unmapped key and created the directory in the wrong place (i2mint/sshdol#6).

#### sync_to(\*args, \*\*kwargs)

Removed: use `sshdol.ops.sync_to(store, target, subdir=...)`.

rsync is scoped by `rootdir`, not by any key view, so called through a `dol`
wrapper this method copied files the view hides and `--delete` pruned the wrong
tree (i2mint/sshdol#6).

### *class* sshdol.base.SshFilesReader(host=None, `*`, user=None, password=None, url=None, port=22, key_filename=None, rootdir='.', include_hidden=False, include_directories=True, dir_access=True, encoding=None, max_levels=0, create_dirs=False, strict_contains=False, allow_escape=False, missing_host_key_policy=None, \_pinned_host_key=None)

Bases: [`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)

Read-only interface to files on a remote SSH server.

### Examples

Connect using an SSH config alias

```pycon
>>> s = SshFilesReader(host="myserver")
```

Connect with explicit parameters

```pycon
>>> s = SshFilesReader(user="username", url="example.com")
```

Access nested files with path-based keys

```pycon
>>> s = SshFilesReader(host="myserver", max_levels=None)
>>> content = s["path/to/nested/file.txt"]
```

### *class* sshdol.base.SshTextFiles(host=None, `*`, user=None, password=None, url=None, port=22, key_filename=None, rootdir='.', include_hidden=False, include_directories=True, dir_access=True, encoding=None, max_levels=0, create_dirs=False, strict_contains=False, allow_escape=False, missing_host_key_policy=None, \_pinned_host_key=None)

Bases: [`SshFiles`](_autosummary/sshdol.base.html.md#sshdol.base.SshFiles)

Read-write interface to text files on a remote SSH server.

### *class* sshdol.base.SshTextFilesReader(host=None, `*`, user=None, password=None, url=None, port=22, key_filename=None, rootdir='.', include_hidden=False, include_directories=True, dir_access=True, encoding=None, max_levels=0, create_dirs=False, strict_contains=False, allow_escape=False, missing_host_key_policy=None, \_pinned_host_key=None)

Bases: [`SshFilesReader`](_autosummary/sshdol.base.html.md#sshdol.base.SshFilesReader)

Read-only interface to text files on a remote SSH server.

### *exception* sshdol.base.WrappedStoreError

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A scope-wide operation was given a `dol`-wrapped store or target (i2mint/sshdol#6).

### sshdol.base.escapes_root(path)

Whether a (normalized, `/`-separated) key path points outside the root.

```pycon
>>> escapes_root('a/b.txt'), escapes_root('a/../b'), escapes_root('')
(False, False, False)
>>> escapes_root('..'), escapes_root('a/../../b'), escapes_root('/etc/x')
(True, True, True)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### sshdol.base.get_ssh_config_for_host(host)

Get SSH configuration for a specific host from the SSH config file.

* **Parameters:**
  **host** – The host alias to look up
* **Returns:**
  Dictionary with SSH configuration parameters
* **Return type:**
  [*dict*](https://docs.python.org/3/builtins/stdtypes.html#dict)

### sshdol.base.is_within(real_path, real_root)

Whether an absolute, symlink-free `real_path` is `real_root` or below it.

```pycon
>>> is_within('/srv/data/a/b', '/srv/data'), is_within('/srv/data', '/srv/data')
(True, True)
>>> is_within('/srv/data2/a', '/srv/data'), is_within('/etc', '/srv/data')
(False, False)
>>> is_within('/anything', '/')
True
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### sshdol.base.known_hosts_files(ssh_config=None)

The known_hosts files that apply, as OpenSSH chooses them.

`GlobalKnownHostsFile` / `UserKnownHostsFile` from the host’s ssh config
replace the defaults (`/dev/null` or `none` means “no file”).
Only existing files are returned.

### sshdol.base.local_rsync_version()

Version of the local `rsync` as a tuple, `()` if it cannot be determined.

```pycon
>>> local_rsync_version() == () or len(local_rsync_version()) >= 2
True
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### sshdol.base.normalize_path(path)

Normalize a path to use forward slashes and handle trailing slashes.

* **Parameters:**
  **path** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – Path to normalize
* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
* **Returns:**
  Normalized path

### sshdol.base.read_known_hosts(files)

Parse known_hosts `files` leniently into a `paramiko.HostKeys`.

Lines paramiko can’t use (`@cert-authority` / `@revoked` markers, key types
it doesn’t support, malformed or undecodable lines) are skipped instead of
aborting the whole file. Note that `@revoked` entries are therefore not
honoured.

* **Return type:**
  `HostKeys`

### sshdol.base.resolve_host_key_policy(missing_host_key_policy=None, ssh_config=None)

The paramiko policy for hosts whose key is not in `known_hosts`.

An explicit `missing_host_key_policy` (a paramiko policy class or instance)
wins. Otherwise the host’s ssh config decides: `StrictHostKeyChecking` set
to `no`/`off`/`accept-new` accepts (and remembers for the session) an
unknown key; anything else rejects it, as a non-interactive `ssh` would.
A key that *changed* is always refused by paramiko.

```pycon
>>> type(resolve_host_key_policy()).__name__
'RejectUnknownHostKey'
>>> type(resolve_host_key_policy(ssh_config={'stricthostkeychecking': 'accept-new'})).__name__
'AutoAddPolicy'
>>> type(resolve_host_key_policy(paramiko.AutoAddPolicy)).__name__
'AutoAddPolicy'
```

### sshdol.base.split_path(path)

Split a path into directory and file parts.

* **Parameters:**
  **path** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – Path to split
* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
* **Returns:**
  Tuple of (directory_part, file_part)


# _autosummary/sshdol.ops.html.md

# sshdol.ops

Key-taking and scope-wide operations, as free functions over the caller’s (possibly wrapped) store.

`dol` wraps stores by delegation, so a *method* of a wrapped `SshFiles` runs bound to the
inner leaf and receives the caller’s **outer**, unmapped key (i2mint/sshdol#6, i2mint/dol#83).
Under a key codec `mkdir` created the directory in the wrong place, and `sync_to` (which
is scoped by `rootdir`, not by any key view) copied files the view hides and, with
`--delete`, pruned the wrong local tree. A free function is handed the outer store itself,
so it can resolve the key through every wrapping layer before touching the server.

- [`mkdir()`](_autosummary/sshdol.ops.html.md#sshdol.ops.mkdir) `(store, path)` maps `path` through every layer (`inner_most_key`).
- [`sync_to()`](_autosummary/sshdol.ops.html.md#sshdol.ops.sync_to) `(store, target, subdir=...)` takes the *bare* store only: rsync cannot
  honour a key view, so a wrapped store (or a wrapped `target`) is refused with
  [`WrappedStoreError`](_autosummary/sshdol.base.html.md#sshdol.base.WrappedStoreError). State the scope explicitly with `subdir=`.

The same design as cosmodol.ops and s3dol’s ADR-0011. The `SshFiles.mkdir` /
`SshFiles.sync_to` methods were removed (they raise an `AttributeError` naming the
replacement): a method cannot reliably tell it is wrapped, a free function is handed the
caller’s own store.

```pycon
>>> from sshdol.ops import mkdir, sync_to
>>> view = KeyCodecs.prefixed("sub/")(SshFiles(host="myserver"))
>>> mkdir(view, "newdir")  # creates rootdir/sub/newdir
```

A `filt_iter` scope is honoured by [`mkdir()`](_autosummary/sshdol.ops.html.md#sshdol.ops.mkdir) (`dol.key_in_scope`, i2mint/sshdol#12): a
directory outside the view is not created.

### Functions

| [`mkdir`](_autosummary/sshdol.ops.html.md#sshdol.ops.mkdir)(store, path, \*[, exist_ok])   | Create directory `path` (a key of `store`) on the server.              |
|---------------------------------------------------------------------------------------|------------------------------------------------------------------------|
| [`sync_to`](_autosummary/sshdol.ops.html.md#sshdol.ops.sync_to)(store, target, \*[, subdir]) | Rsync `store`'s remote tree (or its `subdir`) into the local `target`. |

### sshdol.ops.mkdir(store, path, `*`, exist_ok=False)

Create directory `path` (a key of `store`) on the server.

`path` is resolved through every layer of `store` first, so it lands where
`store[path] = ...` would write. Returns nothing: index `store[path]` yourself for
the sub-store (a value codec may not be able to decode a directory).

`path` must also be inside the scope of every `filt_iter` layer of `store`, probed
with `dol.key_in_scope` as the key it is (`'sub/new'` or `'sub/new/'`, as the
caller wrote it): otherwise `KeyError` and nothing is created. The scope is judged on
the key *as spelled*: on a wrapped store a `..` segment is refused (it could resolve
to a place the spelling does not show), and symbolic links on the server are not
resolved for it (`rootdir` confinement is). A predicate that cannot handle the key
raises its own error, as `key_in_scope` does (see its limits).

* **Parameters:**
  * **store** – an `SshFiles`, wrapped or not
  * **path** – a key of `store`
  * **exist_ok** ([`bool`](https://docs.python.org/3/builtins/functions.html#bool)) – if True, an existing directory is not an error
* **Raises:**
  [**KeyError**](https://docs.python.org/3/builtins/exceptions.html#KeyError) – if `path` is outside the store’s scope (or leaves `rootdir`)
* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### sshdol.ops.sync_to(store, target, `*`, subdir=None, \*\*kwargs)

Rsync `store`’s remote tree (or its `subdir`) into the local `target`.

`store` must be bare: an rsync is scoped by `rootdir`, which no key view can narrow,
so a wrapped `store` (or wrapped `target`) raises `WrappedStoreError`. To sync one
subdirectory, say so with `subdir` (a path relative to `rootdir`). Other keyword
arguments are those of `SshFiles.sync_to`’s implementation: `delete_local_files_not_in_remote`,
`delete_mode`, `recycle_bin`, `compress`, `extra_args`.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)


# ai-agents.html.md

# For AI agents

`sshdol` ships artifacts for coding agents alongside its code. This page lists
them, says where each lives in the repository, and points at the
machine-readable copies of this documentation.

## Instruction files

Files agents read before working in this repository.

- [`.github/copilot-instructions.md`](https://github.com/i2mint/sshdol/tree/HEAD/.github/copilot-instructions.md): read by GitHub Copilot

## Machine-readable documentation

This site publishes the same documentation in forms that fit an agent’s context window:

- [`llms.txt`](https://i2mint.github.io/sshdol/llms.txt): an index of every page with a one-line description ([llms.txt](https://llmstxt.org) format)
- [`sshdol.md`](https://i2mint.github.io/sshdol/sshdol.md): the whole documentation as one Markdown file
- `<page>.html.md`: a rendered Markdown twin of every page, advertised from each page’s `<head>` with `<link rel="alternate" type="text/markdown">`
- [`objects.inv`](https://i2mint.github.io/sshdol/objects.inv): the Sphinx inventory: a symbol-to-URL index (`sphobjinv convert plain objects.inv -`)


# about-this-build.html.md

# About this build

This documentation was built on **2026-12-29 20:14 UTC** from commit c108944 on branch master, for **sshdol 0.0.17** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | c1089440719f64655b5293fb9fcd9457d8d93612 |
| Branch              | master                                   |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/i2mint/sshdol         |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | i2mint/sshdol                                                                 |
| Run          | 52604471507                                                                   |
| Ref          | refs/heads/master                                                             |
| Event commit | c1089440719f64655b5293fb9fcd9457d8d93612 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.36  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                           |
|---------------|---------------------------|
| theme         | auto (Sphinx theme furo)  |
| accent        | #824800                   |
| api_generator | autosummary               |
| ignore        | tests/, scrap/, examples/ |
| agent_outputs | true                      |
| aggregates    | md                        |
| ai_artifacts  | true                      |

## Package on PyPI

Latest release: 0.0.17, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/i2mint/sshdol && cd sshdol
git checkout c1089440719f64655b5293fb9fcd9457d8d93612
pip install "epythet==0.2.36"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).


