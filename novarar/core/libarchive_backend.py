"""Default backend built on the system libarchive."""

from __future__ import annotations

import ctypes
import dataclasses
import os
import re
import stat
import tempfile
import zipfile
from collections.abc import Callable, Iterator, Sequence

from . import libarchive_ffi as ffi
from .backend import ArchiveBackend, ConflictResolver
from .formats import CREATE_FORMATS, family_label, family_name, writable_key
from .jobs import Job
from .models import (
    ArchiveEntry,
    ArchiveError,
    ArchiveInfo,
    ConflictPolicy,
    CorruptArchive,
    CreateOptions,
    EntryKind,
    ExtractResult,
    OperationCancelled,
    PasswordRequired,
    TestResult,
    UnsupportedEncryption,
    UnsupportedFormat,
    UnsupportedOperation,
    WrongPassword,
)
from .safety import (
    UnsafePath,
    is_within,
    join_inside,
    normalize_member_path,
    symlink_target_is_safe,
    unique_path,
)
from .staging import verify_symlinks
from .volumes import volume_set

CHUNK = 256 * 1024
_NOT_SUPPORTED = re.compile(r"not (?:currently |yet )?supported")
# libarchive lists these formats' encrypted entries but cannot decrypt them
# (RAR data would even be "decoded" into bogus corruption errors).
_NO_DECRYPT = {
    "rar": "Encrypted RAR archives need the “unrar” tool, which is not installed.",
    "rar5": "Encrypted RAR archives need the “unrar” tool, which is not installed.",
    "7zip": "Encrypted 7-Zip archives need the “7z” tool, which is not installed.",
}
_RAW_SUFFIXES = (".gz", ".bz2", ".xz", ".zst", ".lz4", ".lzma", ".lz", ".Z", ".uu")


def map_error(exc: ffi.LibArchiveError, password: str | None) -> ArchiveError:
    msg = str(exc)
    low = msg.lower()
    if "encrypt" in low and ("unsupported" in low or _NOT_SUPPORTED.search(low)):
        return UnsupportedEncryption(
            "This archive uses encryption that NovaRAR cannot decrypt without an "
            "optional helper tool (unrar or 7z).")
    if "passphrase" in low or "password" in low or "decryption" in low:
        return WrongPassword() if password else PasswordRequired()
    if "unrecognized archive format" in low:
        return UnsupportedFormat("The file is not a recognised archive format.")
    if "failed to open" in low or "no such file" in low:
        return ArchiveError(msg)
    return CorruptArchive(f"The archive is damaged or could not be read: {msg}")


def archive_size(path: str) -> int:
    """Size of an archive including all of its volumes."""
    return sum(os.path.getsize(p) for p in volume_set(path))


def _raw_member_name(archive_path: str) -> str:
    base = os.path.basename(archive_path)
    for suffix in _RAW_SUFFIXES:
        if base.endswith(suffix) and len(base) > len(suffix):
            return base[: -len(suffix)]
    return base + ".out"


def _kind_of(entry: ffi.Entry) -> EntryKind:
    ft = entry.filetype
    if ft == ffi.AE_IFDIR:
        return EntryKind.DIRECTORY
    if ft == ffi.AE_IFLNK:
        return EntryKind.SYMLINK
    if entry.hardlink:
        return EntryKind.HARDLINK
    if ft == ffi.AE_IFREG:
        return EntryKind.FILE
    return EntryKind.OTHER


def _umask() -> int:
    try:
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("Umask:"):
                    return int(line.split()[1], 8)
    except (OSError, ValueError):
        pass
    return 0o022


class _Session:
    """An open reader that transparently falls back to raw mode for .gz/.xz files."""

    def __init__(self, path: str, password: str | None):
        self.path = path
        self.volumes = volume_set(path)
        self.password = password
        self.raw = False
        phrases = [password] if password else []
        try:
            self.reader = ffi.Reader(self.volumes, phrases)
            try:
                self._first = self.reader.next_entry()
            except ffi.LibArchiveError:
                self.reader.close()
                raise
        except ffi.LibArchiveError as exc:
            if "unrecognized archive format" not in str(exc).lower():
                raise map_error(exc, password) from None
            self._open_raw(phrases)

    def _open_raw(self, phrases: list[str]) -> None:
        try:
            self.reader = ffi.Reader(self.path, phrases, raw=True)
            self._first = self.reader.next_entry()
        except ffi.LibArchiveError as exc:
            self.reader.close()
            raise map_error(exc, self.password) from None
        if not self.reader.filter_names:
            self.reader.close()
            raise UnsupportedFormat("The file is not a recognised archive format.")
        self.raw = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.reader.close()

    def entries(self) -> Iterator[ffi.Entry]:
        entry, self._first = self._first, None
        while entry is not None:
            if entry.encrypted and not self.raw:
                message = _NO_DECRYPT.get(family_name(self.reader.format_code))
                if message:
                    raise UnsupportedEncryption(message)
            yield entry
            try:
                entry = self.reader.next_entry()
            except ffi.LibArchiveError as exc:
                raise map_error(exc, self.password) from None

    def to_model(self, entry: ffi.Entry) -> ArchiveEntry:
        if self.raw:
            name = _raw_member_name(self.path)
            return ArchiveEntry(path=name, kind=EntryKind.FILE, size=None,
                                mtime=os.path.getmtime(self.path), raw_path=name)
        raw_path = entry.pathname
        kind = _kind_of(entry)
        try:
            path, unsafe = normalize_member_path(raw_path), False
        except UnsafePath:
            path, unsafe = raw_path, True
        link = entry.symlink if kind is EntryKind.SYMLINK else entry.hardlink
        return ArchiveEntry(
            path=path, kind=kind,
            size=0 if kind is EntryKind.DIRECTORY else entry.size,
            mtime=entry.mtime, encrypted=entry.encrypted, link_target=link,
            mode=entry.perm, raw_path=raw_path, unsafe=unsafe)

    @property
    def format_name(self) -> str:
        if self.raw:
            return "Compressed file"
        return family_label(self.reader.format_code, self.reader.format_name)

    @property
    def writable_key(self) -> str | None:
        return writable_key(self.reader.format_code, self.reader.filter_names)

    def read_data(self, job: Job, base_done: int = 0,
                  sink: Callable[[int, int, int], None] | None = None) -> None:
        """Read the current entry's data, passing blocks to ``sink``."""
        try:
            for ptr, size, offset in self.reader.blocks():
                job.check()
                if sink is not None:
                    sink(ptr, size, offset)
                job.update(base_done + self.reader.bytes_read)
        except ffi.LibArchiveError as exc:
            raise map_error(exc, self.password) from None


@dataclasses.dataclass
class _DiskItem:
    path: str
    arcname: str
    st: os.stat_result


class LibArchiveBackend(ArchiveBackend):
    name = "libarchive"

    # ----------------------------------------------------------------- reading
    def can_read(self, path: str) -> bool:
        try:
            with _Session(path, None):
                return True
        except PasswordRequired:
            return True
        except ArchiveError:
            return False

    def list(self, path: str, password: str | None = None, job: Job | None = None) -> ArchiveInfo:
        job = job or Job()
        total = archive_size(path)
        job.update(0, total)
        entries: list[ArchiveEntry] = []
        with _Session(path, password) as session:
            for entry in session.entries():
                job.check()
                entries.append(session.to_model(entry))
                job.update(session.reader.bytes_read)
            info = ArchiveInfo(
                path=path, format_name=session.format_name,
                filters=session.reader.filter_names, entries=entries,
                archive_size=total, format_key=session.writable_key,
                volumes=list(session.volumes),
                backend_name=self.name)
            info.encrypted = any(e.encrypted for e in entries) or session.reader.has_encrypted_entries
            family = family_name(session.reader.format_code)
        if family == "zip":
            info.entries = self._zip_compressed_sizes(path, entries)
        return info

    @staticmethod
    def _zip_compressed_sizes(path: str, entries: list[ArchiveEntry]) -> list[ArchiveEntry]:
        """libarchive does not expose per-entry packed sizes; ZIP stores them centrally."""
        try:
            with zipfile.ZipFile(path) as zf:
                sizes: dict[str, int] = {}
                for info in zf.infolist():
                    try:
                        sizes[normalize_member_path(info.filename)] = info.compress_size
                    except UnsafePath:
                        continue
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
            return entries
        return [dataclasses.replace(e, compressed_size=sizes.get(e.path))
                if not e.is_dir else e for e in entries]

    def test(self, path: str, password: str | None = None, job: Job | None = None) -> TestResult:
        job = job or Job()
        job.update(0, archive_size(path))
        result = TestResult()
        with _Session(path, password) as session:
            iterator = session.entries()
            while True:
                try:
                    entry = next(iterator)
                except StopIteration:
                    break
                except CorruptArchive as exc:
                    result.errors.append(("", str(exc)))
                    break
                model = session.to_model(entry)
                job.update(current=model.path)
                if model.kind is not EntryKind.FILE:
                    continue
                try:
                    session.read_data(job)
                    result.tested += 1
                except (PasswordRequired, WrongPassword, UnsupportedEncryption):
                    raise
                except CorruptArchive as exc:
                    result.errors.append((model.path, str(exc)))
        job.update(job.total, force=True)
        return result

    # -------------------------------------------------------------- extraction
    def extract(self, path: str, destination: str, members: Sequence[str] | None = None,
                base: str = "", password: str | None = None,
                policy: ConflictPolicy = ConflictPolicy.OVERWRITE,
                resolver: ConflictResolver | None = None,
                job: Job | None = None) -> ExtractResult:
        job = job or Job()
        job.update(0, archive_size(path))
        os.makedirs(destination, exist_ok=True)
        dest = os.path.realpath(destination)
        wanted = None if members is None else [m.strip("/") for m in members]
        base = base.strip("/")
        result = ExtractResult()
        symlinks: list[tuple[str, str, str]] = []
        flags = (ffi.EXTRACT_TIME | ffi.EXTRACT_SECURE_SYMLINKS | ffi.EXTRACT_SECURE_NODOTDOT
                 | ffi.EXTRACT_UNLINK)

        def choose(rel: str) -> ConflictPolicy:
            return resolver(rel) if resolver else policy

        with _Session(path, password) as session, ffi.DiskWriter(flags) as disk:
            for entry in session.entries():
                job.check()
                model = session.to_model(entry)
                if model.unsafe:
                    result.skipped.append((model.raw_path, "unsafe path outside the destination"))
                    continue
                rel = model.path
                if wanted is not None and not session.raw and not any(
                        rel == m or rel.startswith(m + "/") for m in wanted):
                    continue
                if base and not session.raw:
                    if not rel.startswith(base + "/"):
                        continue
                    rel = rel[len(base) + 1:]
                if model.kind is EntryKind.OTHER:
                    result.skipped.append((rel, "device, FIFO or socket entries are not extracted"))
                    continue
                try:
                    target = join_inside(dest, rel)
                except UnsafePath as exc:
                    result.skipped.append((rel, str(exc)))
                    continue

                if model.kind is EntryKind.SYMLINK:
                    if not symlink_target_is_safe(dest, target, model.link_target or ""):
                        result.skipped.append((rel, "symbolic link points outside the destination"))
                    else:
                        symlinks.append((target, model.link_target or "", rel))
                    continue

                if os.path.lexists(target) and not (
                        model.is_dir and os.path.isdir(target) and not os.path.islink(target)):
                    if os.path.isdir(target) and not os.path.islink(target):
                        result.skipped.append((rel, "a folder with this name already exists"))
                        continue
                    choice = choose(rel)
                    if choice is ConflictPolicy.SKIP:
                        result.skipped.append((rel, "already exists"))
                        continue
                    if choice is ConflictPolicy.RENAME:
                        target = unique_path(target)

                if model.kind is EntryKind.HARDLINK:
                    link_rel = self._rebase(model.link_target or "", base)
                    link_abs = join_inside(dest, link_rel) if link_rel else None
                    if (link_abs is None or not os.path.lexists(link_abs)
                            or not is_within(dest, os.path.realpath(link_abs))):
                        result.skipped.append((rel, "hard link target was not extracted"))
                        continue
                    entry.set_hardlink(link_abs)

                entry.set_pathname(target)
                if model.is_dir:
                    entry.set_perm((model.mode & 0o777) | 0o700)
                else:
                    entry.set_perm((model.mode & 0o777) | 0o600 if model.mode else 0o644)
                if session.raw:
                    entry.set_perm(0o644)
                if not self._write_entry(session, disk, entry, target, rel, job, result):
                    continue
                result.extracted += 1

            for target, link_target, rel in sorted(symlinks, key=lambda s: s[0].count(os.sep)):
                job.check()
                if self._make_symlink(dest, target, link_target, rel, choose, result):
                    result.extracted += 1
            verify_symlinks(dest, [(t, rel) for t, _link, rel in symlinks], result)
        job.update(job.total, force=True)
        return result

    @staticmethod
    def _rebase(link: str, base: str) -> str | None:
        try:
            rel = normalize_member_path(link)
        except UnsafePath:
            return None
        if not base:
            return rel
        return rel[len(base) + 1:] if rel.startswith(base + "/") else None

    @staticmethod
    def _write_entry(session: _Session, disk: ffi.DiskWriter, entry: ffi.Entry, target: str,
                     rel: str, job: Job, result: ExtractResult) -> bool:
        try:
            disk.write_header(entry)
        except ffi.LibArchiveError as exc:
            if exc.code <= ffi.ARCHIVE_FATAL:
                raise ArchiveError(f"Cannot write {rel}: {exc}") from None
            result.skipped.append((rel, str(exc)))
            return False
        try:
            if entry.filetype == ffi.AE_IFREG:
                session.read_data(job, sink=disk.write_block)
            disk.finish_entry()
        except (OperationCancelled, PasswordRequired, WrongPassword, UnsupportedEncryption):
            _remove_partial(target)
            raise
        except (CorruptArchive, ffi.LibArchiveError) as exc:
            _remove_partial(target)
            result.skipped.append((rel, str(exc)))
            return False
        return True

    @staticmethod
    def _make_symlink(dest: str, target: str, link_target: str, rel: str,
                      choose: Callable[[str], ConflictPolicy], result: ExtractResult) -> bool:
        parent = os.path.dirname(target)
        # Refuse to create links beneath another symlink (that could redirect them).
        existing = parent
        while not os.path.lexists(existing):
            existing = os.path.dirname(existing)
        if os.path.realpath(existing) != os.path.normpath(existing) or not is_within(dest, existing):
            result.skipped.append((rel, "parent folder is a symbolic link"))
            return False
        os.makedirs(parent, exist_ok=True)
        if os.path.lexists(target):
            if os.path.isdir(target) and not os.path.islink(target):
                result.skipped.append((rel, "a folder with this name already exists"))
                return False
            choice = choose(rel)
            if choice is ConflictPolicy.SKIP:
                result.skipped.append((rel, "already exists"))
                return False
            if choice is ConflictPolicy.RENAME:
                target = unique_path(target)
            else:
                os.unlink(target)
        try:
            os.symlink(link_target, target)
        except OSError as exc:
            result.skipped.append((rel, exc.strerror or str(exc)))
            return False
        return True

    # ---------------------------------------------------------------- writing
    def create(self, output: str, sources: Sequence[str], options: CreateOptions,
               job: Job | None = None) -> None:
        fmt = CREATE_FORMATS.get(options.format_key)
        if fmt is None:
            raise UnsupportedFormat(f"Unknown archive format {options.format_key!r}")
        if options.password and not fmt.supports_encryption:
            raise UnsupportedOperation(f"{fmt.label} archives cannot be password-protected.")
        job = job or Job()
        output = os.path.abspath(output)
        items = self._collect(sources, "", exclude={os.path.realpath(output)})
        if fmt.single_file and (len(items) != 1 or not stat.S_ISREG(items[0].st.st_mode)):
            raise UnsupportedOperation(f"{fmt.label} can only compress a single file.")
        job.update(0, sum(i.st.st_size for i in items if stat.S_ISREG(i.st.st_mode)))
        encrypt = options.encrypt_method if options.password else None
        with _AtomicOutput(output) as tmp:
            writer = ffi.Writer(tmp, fmt.libarchive_format, fmt.filters,
                                fmt.options(options.level, encrypt), options.password)
            try:
                progress = _Counter()
                for item in items:
                    self._write_disk_item(writer, item, job, progress)
                writer.close()
            finally:
                writer.abort()
        job.update(job.total, force=True)

    def add(self, path: str, sources: Sequence[str], folder: str = "",
            password: str | None = None, job: Job | None = None) -> None:
        folder = folder.strip("/")
        items = self._collect(sources, folder, exclude={os.path.realpath(path)})
        replaced = {i.arcname for i in items}
        self._rewrite(path, password, lambda rel: rel in replaced, items, job or Job())

    def delete(self, path: str, members: Sequence[str], password: str | None = None,
               job: Job | None = None) -> None:
        targets = [m.strip("/") for m in members if m.strip("/")]
        if not targets:
            return
        self._rewrite(path, password,
                      lambda rel: any(rel == t or rel.startswith(t + "/") for t in targets),
                      [], job or Job())

    def _rewrite(self, path: str, password: str | None, drop: Callable[[str], bool],
                 items: list[_DiskItem], job: Job) -> None:
        size = archive_size(path)
        job.update(0, size + sum(i.st.st_size for i in items if stat.S_ISREG(i.st.st_mode)))
        with _Session(path, password) as session:
            key = session.writable_key
            fmt = CREATE_FORMATS.get(key) if key else None
            if fmt is None or fmt.single_file or session.raw:
                raise UnsupportedOperation(
                    f"NovaRAR cannot modify {session.format_name} archives. "
                    "Extract the files and create a new archive instead.")
            encrypt = "aes256" if password and fmt.supports_encryption else None
            with _AtomicOutput(path, keep_mode_of=path) as tmp:
                writer = ffi.Writer(tmp, fmt.libarchive_format, fmt.filters,
                                    fmt.options(6, encrypt), password if encrypt else None)
                try:
                    zeros = ctypes.create_string_buffer(CHUNK)
                    for entry in session.entries():
                        job.check()
                        model = session.to_model(entry)
                        if not model.unsafe and drop(model.path):
                            continue
                        job.update(current=model.path)
                        writer.write_header(entry)
                        pos = 0

                        def sink(ptr: int, size: int, offset: int) -> None:
                            nonlocal pos
                            while pos < offset:  # sparse hole
                                n = min(CHUNK, offset - pos)
                                writer.write_data(ctypes.addressof(zeros), n)
                                pos += n
                            writer.write_data(ptr, size)
                            pos = offset + size

                        if model.kind is EntryKind.FILE or model.kind is EntryKind.HARDLINK:
                            session.read_data(job, sink=sink)
                        writer.finish_entry()
                    progress = _Counter(size)
                    for item in items:
                        self._write_disk_item(writer, item, job, progress)
                    writer.close()
                except ffi.LibArchiveError as exc:
                    raise map_error(exc, password) from None
                finally:
                    writer.abort()
        job.update(job.total, force=True)

    @staticmethod
    def _collect(sources: Sequence[str], folder: str, exclude: set[str]) -> list[_DiskItem]:
        items: list[_DiskItem] = []
        seen: set[str] = set()

        def add(path: str, arcname: str) -> None:
            if os.path.realpath(path) in exclude:
                return
            if arcname in seen:
                raise ArchiveError(f"More than one selected item would be stored as {arcname!r}.")
            seen.add(arcname)
            items.append(_DiskItem(path, arcname, os.lstat(path)))

        for source in sources:
            source = os.path.abspath(source)
            name = os.path.basename(os.path.normpath(source))
            arc_root = f"{folder}/{name}" if folder else name
            try:
                st = os.lstat(source)
            except OSError as exc:
                raise ArchiveError(f"Cannot read {source}: {exc.strerror}") from None
            add(source, arc_root)
            if not stat.S_ISDIR(st.st_mode):
                continue
            for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
                dirnames.sort()
                rel_dir = os.path.relpath(dirpath, source)
                prefix = arc_root if rel_dir == "." else f"{arc_root}/{rel_dir.replace(os.sep, '/')}"
                for name in dirnames + sorted(filenames):
                    add(os.path.join(dirpath, name), f"{prefix}/{name}")
        return items

    @staticmethod
    def _write_disk_item(writer: ffi.Writer, item: _DiskItem, job: Job, progress: "_Counter") -> None:
        st = item.st
        job.check()
        job.update(current=item.arcname)
        with ffi.OwnedEntry() as entry:
            entry.set_pathname(item.arcname)
            entry.set_mtime(int(st.st_mtime))
            entry.set_perm(st.st_mode & 0o777)
            if stat.S_ISDIR(st.st_mode):
                entry.set_filetype(ffi.AE_IFDIR)
                entry.set_size(0)
                writer.write_header(entry)
            elif stat.S_ISLNK(st.st_mode):
                entry.set_filetype(ffi.AE_IFLNK)
                entry.set_symlink(os.readlink(item.path))
                entry.set_size(0)
                writer.write_header(entry)
            elif stat.S_ISREG(st.st_mode):
                entry.set_filetype(ffi.AE_IFREG)
                entry.set_size(st.st_size)
                writer.write_header(entry)
                buf = ctypes.create_string_buffer(CHUNK)
                view = memoryview(buf).cast("B")
                remaining = st.st_size
                try:
                    with open(item.path, "rb") as fh:
                        while remaining > 0:
                            job.check()
                            n = fh.readinto(view[: min(CHUNK, remaining)])
                            if not n:
                                break
                            writer.write_data(ctypes.addressof(buf), n)
                            remaining -= n
                            progress.value += n
                            job.update(progress.value)
                except OSError as exc:
                    raise ArchiveError(f"Cannot read {item.path}: {exc.strerror}") from None
            else:
                return  # sockets, devices and FIFOs are not archived
            writer.finish_entry()


class _Counter:
    def __init__(self, value: int = 0):
        self.value = value


class _AtomicOutput:
    """Write to a temporary file beside ``path`` and move it into place on success."""

    def __init__(self, path: str, keep_mode_of: str | None = None):
        self.path = path
        self.keep_mode_of = keep_mode_of
        fd, self.tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.",
                                        suffix=".novarar-part", dir=os.path.dirname(path) or ".")
        os.close(fd)

    def __enter__(self) -> str:
        return self.tmp

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            _remove_partial(self.tmp)
            return False
        if self.keep_mode_of and os.path.exists(self.keep_mode_of):
            os.chmod(self.tmp, stat.S_IMODE(os.stat(self.keep_mode_of).st_mode))
        else:
            os.chmod(self.tmp, 0o666 & ~_umask())
        os.replace(self.tmp, self.path)
        return False


def _remove_partial(path: str) -> None:
    try:
        if os.path.islink(path) or os.path.isfile(path):
            os.unlink(path)
    except OSError:
        pass


__all__ = ["LibArchiveBackend", "archive_size", "map_error"]
