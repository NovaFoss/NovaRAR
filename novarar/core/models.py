"""Data types and errors shared by backends and the UI."""

from __future__ import annotations

import enum
import posixpath
from dataclasses import dataclass, field


class ArchiveError(Exception):
    """Base class for user-presentable archive failures."""


class PasswordRequired(ArchiveError):
    def __init__(self, message: str = "This archive is encrypted. A password is required."):
        super().__init__(message)


class WrongPassword(ArchiveError):
    def __init__(self, message: str = "The password is incorrect."):
        super().__init__(message)


class UnsupportedEncryption(ArchiveError):
    pass


class CorruptArchive(ArchiveError):
    pass


class UnsupportedFormat(ArchiveError):
    pass


class UnsupportedOperation(ArchiveError):
    pass


class OperationCancelled(ArchiveError):
    def __init__(self, message: str = "The operation was cancelled."):
        super().__init__(message)


class EntryKind(enum.Enum):
    FILE = "file"
    DIRECTORY = "directory"
    SYMLINK = "symlink"
    HARDLINK = "hardlink"
    OTHER = "other"


class ConflictPolicy(enum.Enum):
    OVERWRITE = "overwrite"
    SKIP = "skip"
    RENAME = "rename"


@dataclass(frozen=True)
class ArchiveEntry:
    """One member of an archive.

    ``path`` is the normalised, ``/``-separated relative path (no trailing
    slash). ``unsafe`` marks entries that will never be extracted because their
    stored name escapes the destination; ``raw_path`` keeps the stored name.
    """

    path: str
    kind: EntryKind
    size: int | None = None
    compressed_size: int | None = None
    mtime: float | None = None
    encrypted: bool = False
    link_target: str | None = None
    mode: int = 0
    raw_path: str = ""
    unsafe: bool = False
    synthetic: bool = False

    @property
    def name(self) -> str:
        return posixpath.basename(self.path)

    @property
    def parent(self) -> str:
        return posixpath.dirname(self.path)

    @property
    def is_dir(self) -> bool:
        return self.kind is EntryKind.DIRECTORY

    @property
    def ratio(self) -> float | None:
        """Compressed size as a fraction of the original size (0.25 = 75 % saved)."""
        if self.size is None or self.compressed_size is None or self.size == 0:
            return None
        return self.compressed_size / self.size


@dataclass
class ArchiveInfo:
    path: str
    format_name: str
    filters: list[str]
    entries: list[ArchiveEntry]
    archive_size: int
    format_key: str | None = None  # key into formats.CREATE_FORMATS when writable
    encrypted: bool = False
    backend_name: str = ""
    volumes: list[str] = field(default_factory=list)

    @property
    def total_size(self) -> int:
        return sum(e.size or 0 for e in self.entries if e.kind is EntryKind.FILE)

    @property
    def file_count(self) -> int:
        return sum(1 for e in self.entries if e.kind is EntryKind.FILE)

    @property
    def ratio(self) -> float | None:
        total = self.total_size
        return self.archive_size / total if total else None

    @property
    def description(self) -> str:
        if self.filters:
            return f"{self.format_name} + {', '.join(self.filters)}"
        return self.format_name


@dataclass
class CreateOptions:
    format_key: str = "zip"
    level: int = 6               # 0 (store) .. 9 (best)
    password: str | None = None
    encrypt_method: str = "aes256"


@dataclass
class ExtractResult:
    extracted: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class TestResult:
    tested: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class ArchiveIndex:
    """Directory view over a flat entry list, synthesising missing folders."""

    def __init__(self, entries: list[ArchiveEntry]):
        self.entries: dict[str, ArchiveEntry] = {}
        self._children: dict[str, dict[str, ArchiveEntry]] = {"": {}}
        for entry in entries:
            if entry.unsafe or not entry.path:
                continue
            self._ensure_dirs(entry.parent)
            existing = self.entries.get(entry.path)
            if existing is not None and existing.is_dir and entry.is_dir and not existing.synthetic:
                continue
            self.entries[entry.path] = entry
            self._children.setdefault(entry.parent, {})[entry.name] = entry
            if entry.is_dir:
                self._children.setdefault(entry.path, {})

    def _ensure_dirs(self, path: str) -> None:
        if not path or path in self.entries:
            return
        self._ensure_dirs(posixpath.dirname(path))
        entry = ArchiveEntry(path=path, kind=EntryKind.DIRECTORY, synthetic=True, raw_path=path)
        self.entries[path] = entry
        self._children.setdefault(entry.parent, {})[entry.name] = entry
        self._children.setdefault(path, {})

    def is_dir(self, path: str) -> bool:
        return path == "" or path in self._children

    def children(self, path: str = "") -> list[ArchiveEntry]:
        return list(self._children.get(path, {}).values())

    def descendants(self, path: str) -> list[ArchiveEntry]:
        out: list[ArchiveEntry] = []
        stack = [path]
        while stack:
            for child in self.children(stack.pop()):
                out.append(child)
                if child.is_dir:
                    stack.append(child.path)
        return out

    def _compute_totals(self) -> dict[str, list]:
        totals: dict[str, list] = {}
        for entry in self.entries.values():
            if entry.is_dir:
                totals.setdefault(entry.path, [0, 0, True])
                continue
            path = entry.parent
            while True:
                t = totals.setdefault(path, [0, 0, True])
                t[0] += entry.size or 0
                if entry.compressed_size is None:
                    t[2] = False
                else:
                    t[1] += entry.compressed_size
                if not path:
                    break
                path = posixpath.dirname(path)
        return totals

    def _totals_for(self, path: str) -> list:
        if not hasattr(self, "_totals"):
            self._totals = self._compute_totals()
        return self._totals.get(path, [0, 0, True])

    def size_of(self, path: str) -> int:
        """Uncompressed size of a file, or of everything below a folder."""
        entry = self.entries.get(path)
        if entry is not None and not entry.is_dir:
            return entry.size or 0
        return self._totals_for(path)[0]

    def packed_of(self, path: str) -> int | None:
        """Compressed size of a file or folder, when the format records it."""
        entry = self.entries.get(path)
        if entry is not None and not entry.is_dir:
            return entry.compressed_size
        size, packed, known = self._totals_for(path)
        return packed if known and size else None
