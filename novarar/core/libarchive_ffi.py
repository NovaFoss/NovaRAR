"""Minimal ctypes binding to the system libarchive.

Only the functions NovaRAR needs are bound. Higher-level policy (path safety,
progress, error mapping) lives in :mod:`novarar.core.libarchive_backend`.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
from ctypes import (
    POINTER,
    c_char_p,
    c_int,
    c_int64,
    c_long,
    c_size_t,
    c_ssize_t,
    c_uint,
    c_void_p,
)

ARCHIVE_EOF = 1
ARCHIVE_OK = 0
ARCHIVE_RETRY = -10
ARCHIVE_WARN = -20
ARCHIVE_FAILED = -25
ARCHIVE_FATAL = -30

AE_IFMT = 0o170000
AE_IFREG = 0o100000
AE_IFLNK = 0o120000
AE_IFSOCK = 0o140000
AE_IFCHR = 0o020000
AE_IFBLK = 0o060000
AE_IFDIR = 0o040000
AE_IFIFO = 0o010000

EXTRACT_TIME = 0x0004
EXTRACT_NO_OVERWRITE = 0x0008
EXTRACT_UNLINK = 0x0010
EXTRACT_SECURE_SYMLINKS = 0x0100
EXTRACT_SECURE_NODOTDOT = 0x0200
EXTRACT_SECURE_NOABSOLUTEPATHS = 0x10000

# Formats whose archive_format() code lives in this high-byte family.
FORMAT_BASE_MASK = 0xFF0000
FORMAT_RAW = 0x90000


class LibArchiveError(Exception):
    """A libarchive call failed. ``code`` is the libarchive status."""

    def __init__(self, message: str, code: int = ARCHIVE_FATAL, errno: int = 0):
        super().__init__(message)
        self.code = code
        self.errno = errno


def _load() -> ctypes.CDLL:
    candidates = [os.environ.get("NOVARAR_LIBARCHIVE"), "libarchive.so.13",
                  ctypes.util.find_library("archive")]
    last_error: OSError | None = None
    for name in candidates:
        if not name:
            continue
        try:
            return ctypes.CDLL(name, use_errno=True)
        except OSError as exc:
            last_error = exc
    raise OSError(f"libarchive could not be loaded: {last_error}")


lib = _load()

_P = c_void_p
_SIGNATURES: dict[str, tuple[object, list[object]]] = {
    "archive_version_string": (c_char_p, []),
    "archive_error_string": (c_char_p, [_P]),
    "archive_errno": (c_int, [_P]),
    "archive_format": (c_int, [_P]),
    "archive_format_name": (c_char_p, [_P]),
    "archive_filter_count": (c_int, [_P]),
    "archive_filter_code": (c_int, [_P, c_int]),
    "archive_filter_name": (c_char_p, [_P, c_int]),
    "archive_filter_bytes": (c_int64, [_P, c_int]),
    # reading
    "archive_read_new": (_P, []),
    "archive_read_support_filter_all": (c_int, [_P]),
    "archive_read_support_format_all": (c_int, [_P]),
    "archive_read_support_format_raw": (c_int, [_P]),
    "archive_read_set_options": (c_int, [_P, c_char_p]),
    "archive_read_add_passphrase": (c_int, [_P, c_char_p]),
    "archive_read_open_filename": (c_int, [_P, c_char_p, c_size_t]),
    "archive_read_open_filenames": (c_int, [_P, POINTER(c_char_p), c_size_t]),
    "archive_read_next_header": (c_int, [_P, POINTER(_P)]),
    "archive_read_data_block": (c_int, [_P, POINTER(_P), POINTER(c_size_t), POINTER(c_int64)]),
    "archive_read_data_skip": (c_int, [_P]),
    "archive_read_has_encrypted_entries": (c_int, [_P]),
    "archive_read_free": (c_int, [_P]),
    # writing
    "archive_write_new": (_P, []),
    "archive_write_set_format_by_name": (c_int, [_P, c_char_p]),
    "archive_write_add_filter_by_name": (c_int, [_P, c_char_p]),
    "archive_write_set_options": (c_int, [_P, c_char_p]),
    "archive_write_set_passphrase": (c_int, [_P, c_char_p]),
    "archive_write_open_filename": (c_int, [_P, c_char_p]),
    "archive_write_header": (c_int, [_P, _P]),
    "archive_write_data": (c_ssize_t, [_P, _P, c_size_t]),
    "archive_write_data_block": (c_ssize_t, [_P, _P, c_size_t, c_int64]),
    "archive_write_finish_entry": (c_int, [_P]),
    "archive_write_close": (c_int, [_P]),
    "archive_write_free": (c_int, [_P]),
    "archive_write_disk_new": (_P, []),
    "archive_write_disk_set_options": (c_int, [_P, c_int]),
    # entries
    "archive_entry_new": (_P, []),
    "archive_entry_free": (None, [_P]),
    "archive_entry_clone": (_P, [_P]),
    "archive_entry_pathname": (c_char_p, [_P]),
    "archive_entry_pathname_utf8": (c_char_p, [_P]),
    "archive_entry_symlink": (c_char_p, [_P]),
    "archive_entry_symlink_utf8": (c_char_p, [_P]),
    "archive_entry_hardlink": (c_char_p, [_P]),
    "archive_entry_hardlink_utf8": (c_char_p, [_P]),
    "archive_entry_size": (c_int64, [_P]),
    "archive_entry_size_is_set": (c_int, [_P]),
    "archive_entry_mtime": (c_long, [_P]),
    "archive_entry_mtime_is_set": (c_int, [_P]),
    "archive_entry_filetype": (c_uint, [_P]),
    "archive_entry_perm": (c_uint, [_P]),
    "archive_entry_is_encrypted": (c_int, [_P]),
    "archive_entry_is_data_encrypted": (c_int, [_P]),
    "archive_entry_set_pathname_utf8": (None, [_P, c_char_p]),
    "archive_entry_set_symlink_utf8": (None, [_P, c_char_p]),
    "archive_entry_set_hardlink_utf8": (None, [_P, c_char_p]),
    "archive_entry_set_hardlink": (None, [_P, c_char_p]),
    "archive_entry_set_size": (None, [_P, c_int64]),
    "archive_entry_unset_size": (None, [_P]),
    "archive_entry_set_filetype": (None, [_P, c_uint]),
    "archive_entry_set_perm": (None, [_P, c_uint]),
    "archive_entry_set_mtime": (None, [_P, c_long, c_long]),
}

for _name, (_restype, _argtypes) in _SIGNATURES.items():
    _fn = getattr(lib, _name)
    _fn.restype = _restype
    _fn.argtypes = _argtypes


def version() -> str:
    return lib.archive_version_string().decode()


def _decode(raw: bytes | None) -> str | None:
    if raw is None:
        return None
    return raw.decode("utf-8", "surrogateescape")


def error_of(handle: int) -> LibArchiveError:
    msg = _decode(lib.archive_error_string(handle)) or "Unknown archive error"
    return LibArchiveError(msg, ARCHIVE_FATAL, lib.archive_errno(handle))


def check(handle: int, rc: int, *, allow_warn: bool = True) -> int:
    if rc == ARCHIVE_OK or rc == ARCHIVE_EOF or (allow_warn and rc == ARCHIVE_WARN):
        return rc
    err = error_of(handle)
    err.code = rc
    raise err


class Entry:
    """Borrowed view of an ``archive_entry*``; valid until the next header."""

    __slots__ = ("ptr",)

    def __init__(self, ptr: int):
        self.ptr = ptr

    @property
    def pathname(self) -> str:
        raw = lib.archive_entry_pathname_utf8(self.ptr) or lib.archive_entry_pathname(self.ptr)
        return _decode(raw) or ""

    @property
    def symlink(self) -> str | None:
        return _decode(lib.archive_entry_symlink_utf8(self.ptr) or lib.archive_entry_symlink(self.ptr))

    @property
    def hardlink(self) -> str | None:
        return _decode(lib.archive_entry_hardlink_utf8(self.ptr) or lib.archive_entry_hardlink(self.ptr))

    @property
    def size(self) -> int | None:
        return lib.archive_entry_size(self.ptr) if lib.archive_entry_size_is_set(self.ptr) else None

    @property
    def mtime(self) -> int | None:
        return lib.archive_entry_mtime(self.ptr) if lib.archive_entry_mtime_is_set(self.ptr) else None

    @property
    def filetype(self) -> int:
        return lib.archive_entry_filetype(self.ptr)

    @property
    def perm(self) -> int:
        return lib.archive_entry_perm(self.ptr)

    @property
    def encrypted(self) -> bool:
        return lib.archive_entry_is_encrypted(self.ptr) > 0

    def set_pathname(self, path: str) -> None:
        lib.archive_entry_set_pathname_utf8(self.ptr, path.encode("utf-8", "surrogateescape"))

    def set_hardlink(self, path: str | None) -> None:
        lib.archive_entry_set_hardlink_utf8(
            self.ptr, None if path is None else path.encode("utf-8", "surrogateescape"))

    def set_symlink(self, target: str) -> None:
        lib.archive_entry_set_symlink_utf8(self.ptr, target.encode("utf-8", "surrogateescape"))

    def set_perm(self, perm: int) -> None:
        lib.archive_entry_set_perm(self.ptr, perm)

    def set_filetype(self, filetype: int) -> None:
        lib.archive_entry_set_filetype(self.ptr, filetype)

    def set_size(self, size: int) -> None:
        lib.archive_entry_set_size(self.ptr, size)

    def set_mtime(self, seconds: int) -> None:
        lib.archive_entry_set_mtime(self.ptr, int(seconds), 0)


class OwnedEntry(Entry):
    """An ``archive_entry`` owned by Python (freed on close)."""

    def __init__(self, ptr: int | None = None):
        super().__init__(ptr or lib.archive_entry_new())

    def close(self) -> None:
        if self.ptr:
            lib.archive_entry_free(self.ptr)
            self.ptr = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Reader:
    """Sequential reader over an archive file, or over all volumes of a multi-volume set."""

    def __init__(self, path: str | list[str], passphrases: list[str] | tuple[str, ...] = (),
                 raw: bool = False):
        self.handle = lib.archive_read_new()
        if not self.handle:
            raise MemoryError("archive_read_new failed")
        try:
            check(self.handle, lib.archive_read_support_filter_all(self.handle))
            if raw:
                check(self.handle, lib.archive_read_support_format_raw(self.handle))
            else:
                check(self.handle, lib.archive_read_support_format_all(self.handle))
            for phrase in passphrases:
                check(self.handle, lib.archive_read_add_passphrase(self.handle, phrase.encode()))
            if isinstance(path, str) or len(path) == 1:
                single = path if isinstance(path, str) else path[0]
                check(self.handle, lib.archive_read_open_filename(
                    self.handle, os.fsencode(single), 64 * 1024))
            else:
                names = (c_char_p * (len(path) + 1))(*[os.fsencode(p) for p in path], None)
                self._names = names  # libarchive keeps the pointers until close
                check(self.handle, lib.archive_read_open_filenames(self.handle, names, 64 * 1024))
        except BaseException:
            self.close()
            raise
        self._entry = c_void_p()
        self._buf = c_void_p()
        self._size = c_size_t()
        self._offset = c_int64()

    def close(self) -> None:
        if self.handle:
            lib.archive_read_free(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def next_entry(self) -> Entry | None:
        rc = lib.archive_read_next_header(self.handle, ctypes.byref(self._entry))
        if rc == ARCHIVE_EOF:
            return None
        check(self.handle, rc)
        return Entry(self._entry.value)

    def blocks(self):
        """Yield ``(memoryview-able bytes pointer, size, offset)`` for the current entry.

        The yielded pointer is only valid until the next iteration.
        """
        while True:
            rc = lib.archive_read_data_block(
                self.handle, ctypes.byref(self._buf), ctypes.byref(self._size),
                ctypes.byref(self._offset))
            if rc == ARCHIVE_EOF:
                return
            check(self.handle, rc)
            yield self._buf.value, self._size.value, self._offset.value

    def skip(self) -> None:
        check(self.handle, lib.archive_read_data_skip(self.handle))

    @property
    def bytes_read(self) -> int:
        """Raw (compressed) bytes consumed from the file so far."""
        return max(0, lib.archive_filter_bytes(self.handle, -1))

    @property
    def format_code(self) -> int:
        return lib.archive_format(self.handle)

    @property
    def format_name(self) -> str:
        return _decode(lib.archive_format_name(self.handle)) or ""

    @property
    def filter_names(self) -> list[str]:
        count = lib.archive_filter_count(self.handle)
        names = [_decode(lib.archive_filter_name(self.handle, i)) or "" for i in range(count)]
        return [n for n in names if n and n != "none"]

    @property
    def has_encrypted_entries(self) -> bool:
        return lib.archive_read_has_encrypted_entries(self.handle) > 0


class Writer:
    """Writer producing an archive file."""

    def __init__(self, path: str, fmt: str, filters: tuple[str, ...] = (),
                 options: str | None = None, passphrase: str | None = None):
        self.handle = lib.archive_write_new()
        if not self.handle:
            raise MemoryError("archive_write_new failed")
        try:
            check(self.handle, lib.archive_write_set_format_by_name(self.handle, fmt.encode()),
                  allow_warn=False)
            for name in filters:
                check(self.handle, lib.archive_write_add_filter_by_name(self.handle, name.encode()))
            if passphrase:
                check(self.handle, lib.archive_write_set_passphrase(self.handle, passphrase.encode()))
            if options:
                check(self.handle, lib.archive_write_set_options(self.handle, options.encode()),
                      allow_warn=False)
            check(self.handle, lib.archive_write_open_filename(self.handle, os.fsencode(path)))
        except BaseException:
            self.abort()
            raise

    def write_header(self, entry: Entry) -> None:
        check(self.handle, lib.archive_write_header(self.handle, entry.ptr))

    def write_data(self, ptr: int, size: int) -> None:
        """Write ``size`` bytes starting at address ``ptr`` to the current entry."""
        written = lib.archive_write_data(self.handle, ptr, size)
        if written < 0:
            raise error_of(self.handle)

    def finish_entry(self) -> None:
        check(self.handle, lib.archive_write_finish_entry(self.handle))

    def close(self) -> None:
        if self.handle:
            try:
                check(self.handle, lib.archive_write_close(self.handle))
            finally:
                lib.archive_write_free(self.handle)
                self.handle = None

    def abort(self) -> None:
        if self.handle:
            lib.archive_write_free(self.handle)
            self.handle = None


class DiskWriter:
    """``archive_write_disk`` handle used for extraction."""

    def __init__(self, flags: int):
        self.handle = lib.archive_write_disk_new()
        if not self.handle:
            raise MemoryError("archive_write_disk_new failed")
        check(self.handle, lib.archive_write_disk_set_options(self.handle, flags))

    def write_header(self, entry: Entry) -> None:
        check(self.handle, lib.archive_write_header(self.handle, entry.ptr))

    def write_block(self, ptr: int, size: int, offset: int) -> None:
        rc = lib.archive_write_data_block(self.handle, ptr, size, offset)
        if rc < ARCHIVE_WARN:
            raise error_of(self.handle)

    def finish_entry(self) -> None:
        check(self.handle, lib.archive_write_finish_entry(self.handle))

    def close(self) -> None:
        if self.handle:
            lib.archive_write_close(self.handle)
            lib.archive_write_free(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
