"""Backend interface and registry.

The UI only talks to :class:`ArchiveBackend`; additional backends (for example
an external-tool backend for formats libarchive cannot handle) register here.
"""

from __future__ import annotations

import abc
from collections.abc import Callable, Sequence

from .jobs import Job
from .models import (
    ArchiveError,
    ArchiveInfo,
    ConflictPolicy,
    CreateOptions,
    ExtractResult,
    TestResult,
    UnsupportedEncryption,
    UnsupportedFormat,
)

ConflictResolver = Callable[[str], ConflictPolicy]


class ArchiveBackend(abc.ABC):
    name: str = "abstract"

    @abc.abstractmethod
    def can_read(self, path: str) -> bool:
        """Cheap check whether this backend can open ``path``."""

    @abc.abstractmethod
    def list(self, path: str, password: str | None = None, job: Job | None = None) -> ArchiveInfo:
        ...

    @abc.abstractmethod
    def extract(self, path: str, destination: str, members: Sequence[str] | None = None,
                base: str = "", password: str | None = None,
                policy: ConflictPolicy = ConflictPolicy.OVERWRITE,
                resolver: ConflictResolver | None = None,
                job: Job | None = None) -> ExtractResult:
        """Extract ``members`` (all if None) below ``destination``.

        ``base`` is an archive folder that is stripped from member paths, so
        files selected while browsing a subfolder land directly in the
        destination. ``resolver`` is consulted per conflicting file when given.
        """

    @abc.abstractmethod
    def test(self, path: str, password: str | None = None, job: Job | None = None) -> TestResult:
        ...

    def create(self, output: str, sources: Sequence[str], options: CreateOptions,
               job: Job | None = None) -> None:
        raise UnsupportedFormat(f"{self.name} cannot create archives")

    def add(self, path: str, sources: Sequence[str], folder: str = "",
            password: str | None = None, job: Job | None = None) -> None:
        raise UnsupportedFormat(f"{self.name} cannot modify archives")

    def delete(self, path: str, members: Sequence[str], password: str | None = None,
               job: Job | None = None) -> None:
        raise UnsupportedFormat(f"{self.name} cannot modify archives")


_registry: list[ArchiveBackend] = []


def register(backend: ArchiveBackend) -> None:
    _registry.append(backend)


def backends() -> list[ArchiveBackend]:
    if not _registry:
        from .libarchive_backend import LibArchiveBackend
        from .sevenzip_backend import available_backend as sevenzip
        from .unrar_backend import available_backend as unrar

        register(LibArchiveBackend())
        for optional in (unrar(), sevenzip()):
            if optional is not None:
                register(optional)
    return list(_registry)


def open_archive(path: str, password: str | None = None,
                 job: Job | None = None) -> tuple[ArchiveBackend, ArchiveInfo]:
    """List ``path`` with the first backend able to handle it.

    A backend that recognises the file but cannot decrypt it raises
    :class:`UnsupportedEncryption`; the next capable backend is then tried.
    """
    last_error: ArchiveError | None = None
    for backend in backends():
        if not backend.can_read(path):
            continue
        try:
            return backend, backend.list(path, password, job)
        except UnsupportedEncryption as exc:
            last_error = exc
    raise last_error or UnsupportedFormat("The file is not a recognised archive.")


def backend_for(path: str) -> ArchiveBackend:
    for backend in backends():
        if backend.can_read(path):
            return backend
    raise UnsupportedFormat("The file is not a recognised archive.")


def backend_for_or_none(path: str) -> ArchiveBackend | None:
    try:
        return backend_for(path)
    except UnsupportedFormat:
        return None


def default_writer() -> ArchiveBackend:
    return backends()[0]
