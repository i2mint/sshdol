"""The text classes give and take text (no SSH server needed)."""

import io
from unittest import mock

import pytest

import sshdol.base as base


class _Sftp:
    """The files of a remote folder, in memory."""

    def __init__(self):
        self.files = {}

    def file(self, path, mode):
        if mode == "rb":
            return io.BytesIO(self.files[path])
        written = io.BytesIO()
        written.close = lambda: self.files.__setitem__(path, written.getvalue())
        return written


def _connected(cls, monkeypatch, **kwargs):
    """A ``cls`` made by its own ``__init__``, its connection being a mock."""
    monkeypatch.setattr(base.paramiko, "SSHClient", mock.MagicMock())
    monkeypatch.setattr(cls, "_path_exists", lambda self, path: True)
    monkeypatch.setattr(cls, "_is_dir", lambda self, path: False)
    monkeypatch.setattr(cls, "_confined_path", lambda self, k: k)
    s = cls(user="u", url="example.invalid", **kwargs)
    s._sftp = _Sftp()
    return s


def test_text_files_write_and_read_text(monkeypatch):
    s = _connected(base.SshTextFiles, monkeypatch)
    s["a.txt"] = "caf\u00e9"
    assert s._sftp.files["a.txt"] == "caf\u00e9".encode("utf-8")
    assert s["a.txt"] == "caf\u00e9"


def test_text_files_reader_reads_text(monkeypatch):
    s = _connected(base.SshTextFilesReader, monkeypatch)
    s._sftp.files["a.txt"] = b"abc"
    assert s["a.txt"] == "abc"


def test_an_explicit_encoding_wins(monkeypatch):
    s = _connected(base.SshTextFiles, monkeypatch, encoding="latin-1")
    s["a.txt"] = "caf\u00e9"
    assert s._sftp.files["a.txt"] == b"caf\xe9"


def test_the_other_classes_keep_to_bytes(monkeypatch):
    s = _connected(base.SshFiles, monkeypatch)
    s["a.txt"] = b"abc"
    assert s["a.txt"] == b"abc"
