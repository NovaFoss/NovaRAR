import os
import shutil
import subprocess

import pytest

from novarar.core import backend as backends
from novarar.core.models import (
    ConflictPolicy,
    EntryKind,
    PasswordRequired,
    UnsupportedEncryption,
    WrongPassword,
)
from novarar.core.sevenzip_backend import SevenZipBackend, parse_slt_listing

from .conftest import tree_files

SEVEN = shutil.which("7zz") or shutil.which("7z")
needs_7z = pytest.mark.skipif(not SEVEN, reason="7-Zip not installed")


def make_7z(tree, archive, *flags):
    subprocess.run([SEVEN, "a", "-bd", "-y", *flags, str(archive), "src"],
                   cwd=tree.parent, check=True, capture_output=True)
    return archive


@needs_7z
@pytest.mark.parametrize("flags", [["-psecret"], ["-psecret", "-mhe=on"]])
def test_libarchive_defers_encrypted_7z(backend, tree, tmp_path, flags):
    archive = make_7z(tree, tmp_path / "e.7z", *flags)
    with pytest.raises(UnsupportedEncryption):
        backend.list(str(archive), password="secret")


@needs_7z
def test_encrypted_headers(tree, tmp_path):
    archive = str(make_7z(tree, tmp_path / "he.7z", "-psecret", "-mhe=on"))
    with pytest.raises(PasswordRequired):
        backends.open_archive(archive)
    with pytest.raises(WrongPassword):
        backends.open_archive(archive, "nope")
    backend, info = backends.open_archive(archive, "secret")
    assert backend.name == "7-Zip" and info.encrypted
    assert {e.path for e in info.entries} >= {"src/top.txt", "src/docs/sub/data.bin"}
    assert backend.test(archive, password="secret").ok
    out = tmp_path / "out"
    backend.extract(archive, str(out), password="secret")
    assert tree_files(out / "src") == tree_files(tree)
    assert (out / "src/docs/sub/data.bin").read_bytes() == (tree / "docs/sub/data.bin").read_bytes()


@needs_7z
def test_encrypted_data_only(tree, tmp_path):
    archive = str(make_7z(tree, tmp_path / "d.7z", "-psecret"))
    backend, info = backends.open_archive(archive)
    assert backend.name == "7-Zip"
    assert all(e.encrypted for e in info.entries if e.kind is EntryKind.FILE)
    with pytest.raises(PasswordRequired):
        backend.extract(archive, str(tmp_path / "a"))
    with pytest.raises(WrongPassword):
        backend.extract(archive, str(tmp_path / "b"), password="nope")
    with pytest.raises(WrongPassword):
        backend.test(archive, password="nope")
    out = tmp_path / "c"
    out.mkdir()
    (out / "readme.txt").write_text("mine")
    result = backend.extract(archive, str(out), members=["src/docs"], base="src/docs",
                             password="secret", policy=ConflictPolicy.SKIP)
    assert (out / "readme.txt").read_text() == "mine" and result.skipped
    assert (out / "sub/data.bin").exists()
    assert not any(p.name.startswith(".novarar-") for p in out.iterdir())


@needs_7z
def test_links_from_7z_are_validated(tree, tmp_path):
    os.symlink("top.txt", tree / "good_link")
    os.symlink("/etc/passwd", tree / "bad_link")
    archive = str(make_7z(tree, tmp_path / "l.7z", "-psecret", "-snl"))
    backend, _info = backends.open_archive(archive, "secret")
    out = tmp_path / "out"
    result = backend.extract(archive, str(out), password="secret")
    assert os.readlink(out / "src/good_link") == "top.txt"
    assert not os.path.lexists(out / "src/bad_link")
    assert any(name.endswith("bad_link") for name, _ in result.skipped)


SLT = """
7-Zip 26.00
Listing archive: x.7z
--
Path = x.7z
Type = 7z
----------
Path = src
Size = 0
Packed Size = 0
Modified = 2026-10-29 21:13:07.6274546
Attributes = D drwxrwxr-x
Encrypted = -

Path = src/a.txt
Size = 3
Packed Size = 16
Modified = 2026-10-29 21:13:07.6197443
Attributes = A -rw-rw-r--
Encrypted = +

Path = src/l
Size = 5
Packed Size =
Attributes = A lrwxrwxrwx
Encrypted = +

Path = ../up.txt
Size = 1
Attributes = A -rw-r--r--
"""


def test_parse_slt_listing():
    by = {e.raw_path: e for e in parse_slt_listing(SLT)}
    assert by["src"].kind is EntryKind.DIRECTORY
    assert by["src/a.txt"].size == 3 and by["src/a.txt"].compressed_size == 16
    assert by["src/a.txt"].encrypted
    assert by["src/l"].kind is EntryKind.SYMLINK and by["src/l"].compressed_size is None
    assert by["../up.txt"].unsafe


def test_backend_unavailable_without_tool(tmp_path):
    backend = SevenZipBackend(executable=None)
    backend.executable = None
    assert not backend.can_read(str(tmp_path / "x.7z"))
