"""Base class for backends that drive a separately installed command-line tool.

Used for encrypted archives libarchive cannot decrypt. Shared rules:

* the tool is never bundled; it is used only if found on ``PATH``;
* it runs with an argument list (no shell) in its own session;
* the password goes to its stdin (one line, so a wrong password makes the
  tool's re-prompt hit EOF instead of hanging), never onto its command line;
* it extracts into a private staging folder inside the destination, and
  :func:`staging.merge_into` applies NovaRAR's own safety and conflict rules.
"""

from __future__ import annotations

import os
import re
import selectors
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence

from .backend import ArchiveBackend, ConflictResolver
from .jobs import Job
from .models import (
    ArchiveEntry,
    ArchiveError,
    ArchiveInfo,
    ConflictPolicy,
    CorruptArchive,
    EntryKind,
    ExtractResult,
    OperationCancelled,
    PasswordRequired,
    TestResult,
    WrongPassword,
)
from .staging import merge_into, remove_staging
from .volumes import first_volume, volume_set

_SPLIT = re.compile(r"[\r\n\x08]+")


class ExternalToolBackend(ArchiveBackend):
    name = "external"
    executables: tuple[str, ...] = ()
    magics: tuple[bytes, ...] = ()
    # Lines naming the file being processed, e.g. "Extracting  docs/a.txt  OK".
    progress_pattern: re.Pattern = re.compile(r"$^")
    # Output fragments (lower case) that mean the password was missing or wrong.
    password_markers: tuple[str, ...] = ()
    tool_creates_links = False

    def __init__(self, executable: str | None = None):
        self.executable = executable or next(
            (found for exe in self.executables if (found := shutil.which(exe))), None)

    @property
    def available(self) -> bool:
        return bool(self.executable)

    def can_read(self, path: str) -> bool:
        if not self.available:
            return False
        try:
            with open(first_volume(path), "rb") as fh:
                head = fh.read(16)
        except OSError:
            return False
        return any(head.startswith(magic) for magic in self.magics)

    # ------------------------------------------------------ subclass hooks
    def list_args(self, path: str) -> list[str]:
        raise NotImplementedError

    def parse_listing(self, text: str) -> tuple[str, list[ArchiveEntry]]:
        raise NotImplementedError

    def test_args(self, path: str) -> list[str]:
        raise NotImplementedError

    def extract_args(self, path: str, staging: str, list_file: str | None) -> list[str]:
        raise NotImplementedError

    def parse_test_errors(self, output: str) -> list[tuple[str, str]]:
        return []

    def success(self, rc: int) -> bool:
        return rc == 0

    # ------------------------------------------------------------ process
    def run(self, args: list[str], password: str | None, job: Job,
            on_text: Callable[[str], None] | None = None) -> tuple[int, str]:
        env = dict(os.environ, LC_ALL="C.UTF-8", LANG="C.UTF-8")
        proc = subprocess.Popen(
            [self.executable, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env=env, start_new_session=True)
        try:
            if password:
                proc.stdin.write(password.encode() + b"\n")
            proc.stdin.close()
        except BrokenPipeError:
            pass
        chunks: list[str] = []
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ)
        pending = ""
        try:
            while True:
                if job.cancelled:
                    proc.kill()
                    proc.wait()
                    raise OperationCancelled()
                if not sel.select(timeout=0.1):
                    continue
                data = os.read(proc.stdout.fileno(), 65536)
                if not data:
                    break
                text = data.decode("utf-8", "replace")
                chunks.append(text)
                if on_text:
                    pending += text
                    parts = _SPLIT.split(pending)
                    pending = parts.pop()
                    for part in parts:
                        on_text(part)
            if on_text and pending:
                on_text(pending)
            return proc.wait(), "".join(chunks)
        finally:
            sel.close()
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def password_problem(self, output: str) -> bool:
        low = output.lower()
        return any(marker in low for marker in self.password_markers)

    def error(self, rc: int, output: str, password: str | None) -> ArchiveError:
        if self.password_problem(output):
            return WrongPassword() if password else PasswordRequired()
        lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
        detail = lines[-1] if lines else f"{self.name} exited with status {rc}"
        return CorruptArchive(f"The archive is damaged or could not be read: {detail}")

    # ------------------------------------------------------------ listing
    def list(self, path: str, password: str | None = None, job: Job | None = None) -> ArchiveInfo:
        job = job or Job()
        path = first_volume(path)
        volumes = volume_set(path)
        size = sum(os.path.getsize(v) for v in volumes)
        job.update(0, size)
        rc, out = self.run(self.list_args(path), password, job)
        if not self.success(rc):
            raise self.error(rc, out, password)
        label, entries = self.parse_listing(out)
        job.update(size, force=True)
        return ArchiveInfo(path=path, format_name=label, filters=[], entries=entries,
                           archive_size=size, format_key=None,
                           encrypted=any(e.encrypted for e in entries),
                           backend_name=self.name, volumes=volumes)

    def test(self, path: str, password: str | None = None, job: Job | None = None) -> TestResult:
        job = job or Job()
        info = self.list(path, password, job)
        files = [e for e in info.entries if e.kind is EntryKind.FILE]
        sizes = {e.raw_path: e.size or 0 for e in files}
        job.update(0, sum(sizes.values()))
        rc, out = self.run(self.test_args(info.path), password, job,
                           _Progress(job, sizes, self.progress_pattern).feed)
        result = TestResult(tested=len(files))
        if self.success(rc):
            return result
        if self.password_problem(out):
            raise WrongPassword() if password else PasswordRequired()
        result.errors = self.parse_test_errors(out) or [("", str(self.error(rc, out, password)))]
        return result

    # --------------------------------------------------------- extraction
    def extract(self, path: str, destination: str, members: Sequence[str] | None = None,
                base: str = "", password: str | None = None,
                policy: ConflictPolicy = ConflictPolicy.OVERWRITE,
                resolver: ConflictResolver | None = None,
                job: Job | None = None) -> ExtractResult:
        job = job or Job()
        info = self.list(path, password, job)
        base = base.strip("/")
        wanted = None if members is None else [m.strip("/") for m in members]

        def selected(entry: ArchiveEntry) -> bool:
            if entry.unsafe:
                return False
            if wanted is not None and not any(
                    entry.path == m or entry.path.startswith(m + "/") for m in wanted):
                return False
            return not base or entry.path.startswith(base + "/")

        chosen = [e for e in info.entries if selected(e)]
        result = ExtractResult()
        result.skipped.extend((e.raw_path, "unsafe path outside the destination")
                              for e in info.entries if e.unsafe)
        if not chosen:
            return result
        links = [(e.path[len(base) + 1:] if base else e.path, e.link_target)
                 for e in chosen if e.kind is EntryKind.SYMLINK and e.link_target]
        sizes = {e.raw_path: e.size or 0 for e in chosen if e.kind is EntryKind.FILE}
        job.update(0, sum(sizes.values()))

        os.makedirs(destination, exist_ok=True)
        dest = os.path.realpath(destination)
        staging = tempfile.mkdtemp(prefix=".novarar-", dir=dest)
        list_file = None
        try:
            if wanted is not None or base:
                fd, list_file = tempfile.mkstemp(prefix="novarar-names-", suffix=".lst")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    for entry in chosen:
                        fh.write(entry.raw_path + "\n")
            progress = _Progress(job, sizes, self.progress_pattern, strip=staging + os.sep)
            rc, out = self.run(self.extract_args(info.path, staging, list_file), password, job,
                               progress.feed)
            if not self.success(rc):
                raise self.error(rc, out, password)
            source = os.path.join(staging, base) if base else staging
            if os.path.isdir(source):
                merge_into(source, dest, resolver or (lambda _rel: policy), result, job, links,
                           adopt_links=self.tool_creates_links)
        finally:
            remove_staging(staging)
            if list_file:
                os.unlink(list_file)
        job.update(job.total, force=True)
        return result


class _Progress:
    """Turns per-file lines of tool output into byte progress."""

    def __init__(self, job: Job, sizes: dict[str, int], pattern: re.Pattern, strip: str = ""):
        self.job = job
        self.sizes = sizes
        self.pattern = pattern
        self.strip = strip
        self.done = 0
        self.current: str | None = None

    def feed(self, text: str) -> None:
        match = self.pattern.match(text.strip())
        if not match:
            return
        name = match.group(1).strip()
        if self.strip and name.startswith(self.strip):
            name = name[len(self.strip):]
        if self.current is not None:
            self.done += self.sizes.get(self.current, 0)
        self.current = name
        self.job.update(self.done, current=name)
