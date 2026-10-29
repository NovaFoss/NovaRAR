import ctypes
import os
import shutil
import subprocess
import tarfile
import zipfile

import pytest

from novarar.core.formats import CREATE_FORMATS
from novarar.core.jobs import Job
from novarar.core.models import (
    ArchiveIndex,
    ConflictPolicy,
    CorruptArchive,
    CreateOptions,
    EntryKind,
    OperationCancelled,
    PasswordRequired,
    UnsupportedFormat,
    UnsupportedOperation,
    WrongPassword,
)

from .conftest import make_tar, tree_files


# ------------------------------------------------------------------ listing
def test_list_zip(backend, sample_zip):
    info = backend.list(str(sample_zip))
    by_path = {e.path: e for e in info.entries}
    assert info.format_key == "zip"
    assert by_path["src/docs/readme.txt"].size == len("hello novarar\n") * 50
    assert by_path["src/docs/readme.txt"].compressed_size < by_path["src/docs/readme.txt"].size
    assert by_path["src/docs"].kind is EntryKind.DIRECTORY
    assert not info.encrypted
    assert info.file_count == 3


def test_index_synthesises_missing_dirs(backend, tmp_path):
    path = make_tar(tmp_path / "t.tar", [({"name": "a/b/c.txt"}, b"x")])
    index = ArchiveIndex(backend.list(str(path)).entries)
    assert [e.name for e in index.children("")] == ["a"]
    assert index.entries["a/b"].synthetic
    assert index.size_of("a") == 1


def test_not_an_archive(backend, tmp_path):
    p = tmp_path / "plain.txt"
    p.write_text("just text, not an archive\n")
    with pytest.raises(UnsupportedFormat):
        backend.list(str(p))
    assert not backend.can_read(str(p))


def test_truncated_archive_is_reported(backend, sample_zip, tmp_path):
    data = sample_zip.read_bytes()
    bad = tmp_path / "bad.zip"
    bad.write_bytes(data[: len(data) // 2])
    with pytest.raises((CorruptArchive, UnsupportedFormat)):
        backend.extract(str(bad), str(tmp_path / "out"))


def test_raw_gzip(backend, tmp_path):
    src = tmp_path / "notes.txt"
    src.write_text("compressed alone\n")
    subprocess.run(["gzip", "-k", str(src)], check=True)
    info = backend.list(str(tmp_path / "notes.txt.gz"))
    assert [e.path for e in info.entries] == ["notes.txt"]
    out = tmp_path / "out"
    backend.extract(str(tmp_path / "notes.txt.gz"), str(out))
    assert (out / "notes.txt").read_text() == "compressed alone\n"


# --------------------------------------------------------------- extraction
def test_extract_all(backend, sample_zip, tree, tmp_path):
    out = tmp_path / "out"
    result = backend.extract(str(sample_zip), str(out))
    assert not result.skipped
    assert (out / "src/docs/sub/data.bin").read_bytes() == (tree / "docs/sub/data.bin").read_bytes()
    assert tree_files(out / "src") == tree_files(tree)


def test_extract_selected_with_base(backend, sample_zip, tmp_path):
    out = tmp_path / "out"
    backend.extract(str(sample_zip), str(out), members=["src/docs/sub"], base="src/docs")
    assert tree_files(out) == ["sub", "sub/data.bin"]


def test_extract_conflict_policies(backend, sample_zip, tmp_path):
    out = tmp_path / "out"
    (out / "src").mkdir(parents=True)
    (out / "src/top.txt").write_text("mine")
    r = backend.extract(str(sample_zip), str(out), members=["src/top.txt"], policy=ConflictPolicy.SKIP)
    assert (out / "src/top.txt").read_text() == "mine" and r.skipped
    backend.extract(str(sample_zip), str(out), members=["src/top.txt"], policy=ConflictPolicy.RENAME)
    assert (out / "src/top (2).txt").read_text() == "top level\n"
    backend.extract(str(sample_zip), str(out), members=["src/top.txt"],
                    resolver=lambda rel: ConflictPolicy.OVERWRITE)
    assert (out / "src/top.txt").read_text() == "top level\n"


def test_extract_strips_setuid(backend, tmp_path):
    path = make_tar(tmp_path / "t.tar", [({"name": "suid", "mode": 0o4755}, b"#!/bin/sh\n")])
    out = tmp_path / "out"
    backend.extract(str(path), str(out))
    assert not os.stat(out / "suid").st_mode & 0o7000


# ----------------------------------------------------------------- security
def _outside(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir() if p.name not in ("out", "evil.tar", "evil.zip"))


def test_tar_traversal_is_blocked(backend, tmp_path):
    path = make_tar(tmp_path / "evil.tar", [
        ({"name": "../escaped.txt"}, b"bad"),
        ({"name": "ok/../../escaped2.txt"}, b"bad"),
        ({"name": "/abs.txt"}, b"absolute-stripped"),
        ({"name": "good.txt"}, b"good"),
    ])
    out = tmp_path / "out"
    result = backend.extract(str(path), str(out))
    assert _outside(tmp_path) == []
    assert tree_files(out) == ["abs.txt", "good.txt"]
    assert len(result.skipped) == 2


def test_zip_traversal_is_blocked(backend, tmp_path):
    path = tmp_path / "evil.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("../../zip-escape.txt", "bad")
        zf.writestr("..\\win-escape.txt", "bad")
        zf.writestr("fine.txt", "fine")
    out = tmp_path / "out"
    info = backend.list(str(path))
    assert sum(e.unsafe for e in info.entries) == 2
    backend.extract(str(path), str(out))
    assert _outside(tmp_path) == [] and not (tmp_path.parent / "zip-escape.txt").exists()
    assert tree_files(out) == ["fine.txt"]


def test_symlink_escapes_are_blocked(backend, tmp_path):
    sym = tarfile.SYMTYPE
    path = make_tar(tmp_path / "evil.tar", [
        ({"name": "abs_link", "type": sym, "linkname": "/etc"}, None),
        ({"name": "up_link", "type": sym, "linkname": "../.."}, None),
        # chain: each link is lexically inside, the combination escapes
        ({"name": "a/b/s", "type": sym, "linkname": "../../x"}, None),
        ({"name": "a/b/t", "type": sym, "linkname": "s/../../.."}, None),
        ({"name": "inner", "type": sym, "linkname": "a"}, None),
        # write-through: file "via" a symlink dir that points outside
        ({"name": "out_dir", "type": sym, "linkname": str(tmp_path)}, None),
        ({"name": "out_dir/through.txt"}, b"bad"),
        ({"name": "x/real.txt"}, b"ok"),
    ])
    out = tmp_path / "out"
    backend.extract(str(path), str(out))
    assert _outside(tmp_path) == []
    for link in out.rglob("*"):
        if link.is_symlink():
            assert os.path.realpath(link).startswith(str(out.resolve()))
    assert os.readlink(out / "inner") == "a"
    assert not (out / "a/b/t").is_symlink()


def test_hardlink_escape_is_blocked(backend, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    path = make_tar(tmp_path / "evil.tar", [
        ({"name": "hl", "type": tarfile.LNKTYPE, "linkname": "../secret.txt"}, None),
        ({"name": "hl2", "type": tarfile.LNKTYPE, "linkname": str(secret)}, None),
    ])
    out = tmp_path / "out"
    result = backend.extract(str(path), str(out))
    assert not (out / "hl").exists() and not (out / "hl2").exists()
    assert result.extracted == 0
    assert secret.stat().st_nlink == 1


def test_devices_are_not_created(backend, tmp_path):
    path = make_tar(tmp_path / "evil.tar", [
        ({"name": "fifo", "type": tarfile.FIFOTYPE}, None),
        ({"name": "dev", "type": tarfile.CHRTYPE, "devmajor": 1, "devminor": 3}, None),
    ])
    out = tmp_path / "out"
    result = backend.extract(str(path), str(out))
    assert tree_files(out) == [] and len(result.skipped) == 2


# ----------------------------------------------------------------- creation
@pytest.mark.parametrize("key", [k for k, f in CREATE_FORMATS.items() if not f.single_file])
def test_create_roundtrip(backend, tree, tmp_path, key):
    archive = tmp_path / f"out{CREATE_FORMATS[key].extension}"
    backend.create(str(archive), [str(tree)], CreateOptions(format_key=key, level=5))
    info = backend.list(str(archive))
    assert info.format_key == key
    out = tmp_path / "x"
    backend.extract(str(archive), str(out))
    assert tree_files(out / "src") == tree_files(tree)
    assert (out / "src/docs/sub/data.bin").read_bytes() == (tree / "docs/sub/data.bin").read_bytes()
    assert backend.test(str(archive)).ok


@pytest.mark.parametrize("key", ["gz", "xz", "zst"])
def test_create_single_file(backend, tree, tmp_path, key):
    archive = tmp_path / f"top.txt{CREATE_FORMATS[key].extension}"
    backend.create(str(archive), [str(tree / "top.txt")], CreateOptions(format_key=key))
    out = tmp_path / "x"
    backend.extract(str(archive), str(out))
    assert (out / "top.txt").read_text() == "top level\n"
    with pytest.raises(UnsupportedOperation):
        backend.create(str(tmp_path / "bad.gz"), [str(tree)], CreateOptions(format_key=key))


def test_create_zip_is_readable_by_other_tools(backend, tree, tmp_path):
    archive = tmp_path / "a.zip"
    backend.create(str(archive), [str(tree)], CreateOptions(format_key="zip", level=0))
    with zipfile.ZipFile(archive) as zf:
        assert zf.testzip() is None
        assert zf.read("src/top.txt") == b"top level\n"


def test_create_preserves_symlinks(backend, tree, tmp_path):
    os.symlink("top.txt", tree / "link")
    archive = tmp_path / "a.tar"
    backend.create(str(archive), [str(tree)], CreateOptions(format_key="tar"))
    out = tmp_path / "x"
    backend.extract(str(archive), str(out))
    assert os.readlink(out / "src/link") == "top.txt"


def test_create_excludes_itself(backend, tree):
    archive = tree / "self.zip"
    backend.create(str(archive), [str(tree)], CreateOptions(format_key="zip"))
    names = [e.path for e in backend.list(str(archive)).entries]
    assert "src/self.zip" not in names


def test_create_cancel_leaves_no_file(backend, tree, tmp_path):
    archive = tmp_path / "c.zip"
    job = Job()
    job.cancel()
    with pytest.raises(OperationCancelled):
        backend.create(str(archive), [str(tree)], CreateOptions(), job=job)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["src"]


def test_progress_is_reported(backend, tree, tmp_path):
    seen = []
    job = Job(on_progress=lambda d, t, c: seen.append((d, t)), min_interval=0)
    backend.create(str(tmp_path / "p.zip"), [str(tree)], CreateOptions(), job=job)
    assert seen and seen[-1][0] == seen[-1][1] > 0


# ---------------------------------------------------------------- passwords
def test_password_zip_aes(backend, tree, tmp_path):
    archive = tmp_path / "enc.zip"
    backend.create(str(archive), [str(tree)], CreateOptions(password="s3cret"))
    info = backend.list(str(archive))
    assert info.encrypted
    with pytest.raises(PasswordRequired):
        backend.extract(str(archive), str(tmp_path / "a"))
    with pytest.raises(WrongPassword):
        backend.extract(str(archive), str(tmp_path / "b"), password="nope")
    assert not (tmp_path / "b/src/top.txt").exists()
    backend.extract(str(archive), str(tmp_path / "c"), password="s3cret")
    assert (tmp_path / "c/src/top.txt").read_text() == "top level\n"
    with pytest.raises(PasswordRequired):
        backend.test(str(archive))
    assert backend.test(str(archive), password="s3cret").ok


@pytest.mark.skipif(not shutil.which("zip"), reason="zip not installed")
def test_password_zip_traditional(backend, tree, tmp_path):
    archive = tmp_path / "legacy.zip"
    subprocess.run(["zip", "-qr", "-P", "pw", str(archive), "src"], cwd=tree.parent, check=True)
    with pytest.raises(WrongPassword):
        backend.extract(str(archive), str(tmp_path / "a"), password="bad")
    backend.extract(str(archive), str(tmp_path / "b"), password="pw")
    assert (tmp_path / "b/src/top.txt").read_text() == "top level\n"


def test_password_rejected_for_tar(backend, tree, tmp_path):
    with pytest.raises(UnsupportedOperation):
        backend.create(str(tmp_path / "x.tar"), [str(tree)],
                       CreateOptions(format_key="tar", password="x"))


# ---------------------------------------------------------- integrity test
def test_detects_corrupt_data(backend, tmp_path):
    archive = tmp_path / "s.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("payload.txt", "A" * 5000)
    data = bytearray(archive.read_bytes())
    idx = data.index(b"AAAA")
    data[idx + 100] ^= 0xFF
    archive.write_bytes(bytes(data))
    result = backend.test(str(archive))
    assert not result.ok and result.errors[0][0] == "payload.txt"


# ---------------------------------------------------------- add / delete
@pytest.mark.parametrize("key", ["zip", "tar.gz", "7z"])
def test_add_and_delete(backend, tree, tmp_path, key):
    archive = tmp_path / f"a{CREATE_FORMATS[key].extension}"
    backend.create(str(archive), [str(tree / "docs")], CreateOptions(format_key=key))
    extra = tmp_path / "extra.txt"
    extra.write_text("added later")
    backend.add(str(archive), [str(extra)], folder="docs/sub")
    paths = {e.path for e in backend.list(str(archive)).entries}
    assert "docs/sub/extra.txt" in paths and "docs/readme.txt" in paths

    extra.write_text("replaced")
    backend.add(str(archive), [str(extra)], folder="docs/sub")
    entries = [e for e in backend.list(str(archive)).entries if e.path == "docs/sub/extra.txt"]
    assert len(entries) == 1 and entries[0].size == len("replaced")

    backend.delete(str(archive), ["docs/sub"])
    paths = {e.path for e in backend.list(str(archive)).entries}
    assert paths == {"docs", "docs/readme.txt"}
    out = tmp_path / "x"
    backend.extract(str(archive), str(out))
    assert (out / "docs/readme.txt").read_text().startswith("hello")


def test_add_to_encrypted_zip_keeps_encryption(backend, tree, tmp_path):
    archive = tmp_path / "e.zip"
    backend.create(str(archive), [str(tree / "top.txt")], CreateOptions(password="pw"))
    with pytest.raises(PasswordRequired):
        backend.add(str(archive), [str(tree / "docs")])
    backend.add(str(archive), [str(tree / "docs")], password="pw")
    info = backend.list(str(archive))
    assert all(e.encrypted for e in info.entries if e.kind is EntryKind.FILE)
    assert backend.test(str(archive), password="pw").ok


def test_modify_unsupported_format(backend, tmp_path, tree):
    archive = tmp_path / "a.cpio"
    subprocess.run(f"find src | cpio -o --quiet > {archive}", shell=True, cwd=tree.parent, check=True)
    assert backend.list(str(archive)).format_key is None
    with pytest.raises(UnsupportedOperation):
        backend.delete(str(archive), ["src/top.txt"])


# ------------------------------------------------------- other read formats
@pytest.mark.parametrize("tool, ext", [("lz4", "lz4"), ("lzma", "lzma")])
def test_read_tar_lz4_lzma(backend, tree, tmp_path, tool, ext):
    if not shutil.which(tool):
        pytest.skip(f"{tool} not installed")
    archive = tmp_path / f"a.tar.{ext}"
    subprocess.run(f"tar -cf - src | {tool} -c > {archive}", shell=True, cwd=tree.parent, check=True)
    info = backend.list(str(archive))
    assert info.file_count == 3 and info.format_key is None
    backend.extract(str(archive), str(tmp_path / "out"))
    assert (tmp_path / "out/src/top.txt").read_text() == "top level\n"


def test_read_iso_and_ar(backend, tree, tmp_path):
    from novarar.core import libarchive_ffi as ffi

    iso = tmp_path / "disc.iso"
    writer = ffi.Writer(str(iso), "iso9660")
    data = b"iso content\n"
    with ffi.OwnedEntry() as entry:
        entry.set_pathname("readme.txt")
        entry.set_filetype(ffi.AE_IFREG)
        entry.set_perm(0o644)
        entry.set_size(len(data))
        writer.write_header(entry)
        buf = ctypes.create_string_buffer(data)
        writer.write_data(ctypes.addressof(buf), len(data))
        writer.finish_entry()
    writer.close()
    info = backend.list(str(iso))
    assert info.format_name == "ISO 9660 image"
    backend.extract(str(iso), str(tmp_path / "iso-out"))
    assert (tmp_path / "iso-out/README.TXT").exists() or (tmp_path / "iso-out/readme.txt").exists()

    ar = tmp_path / "lib.a"
    subprocess.run(["ar", "rc", str(ar), str(tree / "top.txt")], check=True)
    assert [e.path for e in backend.list(str(ar)).entries] == ["top.txt"]
