import os
import shutil
from pathlib import Path

import pytest

from novarar.core import backend as backends
from novarar.core.models import (
    ConflictPolicy,
    EntryKind,
    PasswordRequired,
    UnsupportedEncryption,
    WrongPassword,
)
from novarar.core.unrar_backend import UnrarBackend, parse_technical_listing
from novarar.core.volumes import first_volume, volume_set

from .conftest import tree_files

DATA = Path(__file__).parent / "data" / "rar"
needs_unrar = pytest.mark.skipif(not shutil.which("unrar"), reason="unrar not installed")


def copy(name, tmp_path):
    target = tmp_path / name
    shutil.copy(DATA / name, target)
    return target


# --------------------------------------------------------- libarchive reads
def test_rar4_basic(backend, tmp_path):
    info = backend.list(str(DATA / "rar.rar"))
    assert info.format_name == "RAR" and info.format_key is None
    kinds = {e.path: e.kind for e in info.entries}
    assert kinds["testlink"] is EntryKind.SYMLINK
    out = tmp_path / "out"
    backend.extract(str(DATA / "rar.rar"), str(out))
    assert (out / "testdir/test.txt").read_text().startswith("test text document")
    assert os.readlink(out / "testlink") == "test.txt"
    assert backend.test(str(DATA / "rar.rar")).ok


@pytest.mark.parametrize("name", ["rar5_compressed.rar", "rar5_solid.rar", "rar5_multiple_files.rar"])
def test_rar5_variants(backend, name):
    info = backend.list(str(DATA / name))
    assert info.format_name == "RAR 5" and info.file_count >= 1
    result = backend.test(str(DATA / name))
    assert result.ok and result.tested == info.file_count


def test_rar5_symlinks_and_dirs(backend, tmp_path):
    out = tmp_path / "out"
    result = backend.extract(str(DATA / "rar5_symlink.rar"), str(out))
    assert not result.skipped
    assert os.readlink(out / "symlink.txt") == "file.txt"
    assert (out / "dir").is_dir()


def test_rar_multivolume_from_any_part(backend, tmp_path):
    for i in range(1, 5):
        copy(f"rar5_multiarchive_solid.part0{i}.rar", tmp_path)
    part3 = tmp_path / "rar5_multiarchive_solid.part03.rar"
    assert first_volume(str(part3)).endswith("part01.rar")
    info = backend.list(str(part3))
    assert len(info.volumes) == 4
    assert info.archive_size == sum(os.path.getsize(v) for v in info.volumes)
    out = tmp_path / "out"
    backend.extract(str(part3), str(out))
    assert (out / "elf-Linux-ARMv7-ls").stat().st_size == 90808
    assert backend.test(str(part3)).ok


@pytest.mark.parametrize("name", ["rar4_encrypted.rar", "rar5_encrypted.rar",
                                  "rar5_encrypted_filenames.rar"])
def test_libarchive_refuses_encrypted_rar(backend, name):
    with pytest.raises(UnsupportedEncryption):
        backend.list(str(DATA / name))


# ------------------------------------------------------------- volumes
def test_volume_set_old_style(tmp_path):
    for name in ("set.rar", "set.r00", "set.r01", "other.rar"):
        (tmp_path / name).write_bytes(b"x")
    assert [os.path.basename(v) for v in volume_set(str(tmp_path / "set.r01"))] == \
        ["set.rar", "set.r00", "set.r01"]
    assert volume_set(str(tmp_path / "other.rar")) == [str(tmp_path / "other.rar")]


def test_volume_set_stops_at_gap(tmp_path):
    for n in (1, 2, 4):
        (tmp_path / f"a.part{n}.rar").write_bytes(b"x")
    assert len(volume_set(str(tmp_path / "a.part2.rar"))) == 2


# ---------------------------------------------------------- unrar parser
LISTING = """
Archive: x.rar
Details: RAR 5, encrypted headers

        Name: docs/a.txt
        Type: File
        Size: 18
 Packed size: 48
       mtime: 2024-03-22 23:29:09,178918000
       Flags: encrypted

        Name: docs
        Type: Directory
       mtime: 2024-03-22 23:29:00,000000000

        Name: link
        Type: Unix symbolic link
      Target: docs/a.txt
        Size: 10
 Packed size: 0

        Name: ../evil
        Type: File
        Size: 1
 Packed size: 1
"""


def test_parse_technical_listing():
    label, hdr, entries = parse_technical_listing(LISTING)
    by = {e.raw_path: e for e in entries}
    assert label == "RAR 5" and hdr
    assert by["docs/a.txt"].compressed_size == 48 and by["docs/a.txt"].encrypted
    assert by["docs"].kind is EntryKind.DIRECTORY
    assert by["link"].kind is EntryKind.SYMLINK and by["link"].link_target == "docs/a.txt"
    assert by["../evil"].unsafe


# ---------------------------------------------------- unrar fallback
@needs_unrar
def test_router_uses_unrar_for_encrypted_data(tmp_path):
    path = str(DATA / "rar5_encrypted.rar")
    backend, info = backends.open_archive(path)
    assert backend.name == "unrar" and info.encrypted
    out = tmp_path / "out"
    result = backend.extract(path, str(out), members=["a.txt", "b.txt", "c.txt"], password="password")
    assert result.extracted == 3
    assert (out / "b.txt").read_text() == "This is from b.txt"
    with pytest.raises(PasswordRequired):
        backend.extract(path, str(tmp_path / "x"), members=["b.txt"])
    with pytest.raises(WrongPassword):
        backend.extract(path, str(tmp_path / "y"), members=["d.txt"], password="password")
    backend.extract(path, str(tmp_path / "z"), members=["d.txt"], password="password2")
    assert (tmp_path / "z/d.txt").read_text() == "This is from d.txt"


@needs_unrar
@pytest.mark.parametrize("name", ["rar4_encrypted.rar", "rar5_encrypted.rar"])
def test_unrar_test_with_password(name):
    backend = UnrarBackend()
    with pytest.raises(WrongPassword):
        backend.test(str(DATA / name), password="wrong")


@needs_unrar
def test_unrar_encrypted_headers(tmp_path):
    path = str(DATA / "rar5_encrypted_filenames.rar")
    with pytest.raises(PasswordRequired):
        backends.open_archive(path)
    with pytest.raises(WrongPassword):
        backends.open_archive(path, "nope")
    backend, info = backends.open_archive(path, "password")
    assert sorted(e.path for e in info.entries) == ["a.txt", "b.txt", "c.txt", "d.txt"]
    assert backend.test(path, password="password").ok
    out = tmp_path / "out"
    backend.extract(path, str(out), password="password")
    assert tree_files(out) == ["a.txt", "b.txt", "c.txt", "d.txt"]


@needs_unrar
def test_unrar_extract_conflicts_and_base(tmp_path):
    backend = UnrarBackend()
    path = str(DATA / "rar.rar")
    out = tmp_path / "out"
    out.mkdir()
    (out / "test.txt").write_text("mine")
    result = backend.extract(path, str(out), members=["testdir"], base="testdir",
                             policy=ConflictPolicy.SKIP)
    assert (out / "test.txt").read_text() == "mine"
    assert ("test.txt", "already exists") in result.skipped
    backend.extract(path, str(out), members=["testdir"], base="testdir",
                    policy=ConflictPolicy.RENAME)
    assert (out / "test (2).txt").read_text().startswith("test text document")
    assert not any(p.name.startswith(".novarar-") for p in out.iterdir())


@needs_unrar
def test_unrar_backend_recreates_links_after_validation(tmp_path):
    out = tmp_path / "out"
    UnrarBackend().extract(str(DATA / "rar5_symlink.rar"), str(out))
    assert os.readlink(out / "symlink.txt") == "file.txt"
    assert os.readlink(out / "dirlink") == "dir"
