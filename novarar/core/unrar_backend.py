"""Optional backend that drives a user-installed ``unrar`` for encrypted RAR archives.

NovaRAR does not ship ``unrar``. The tool is told not to create symbolic
links (``-ol-``); NovaRAR recreates them from the listing after validation.
"""

from __future__ import annotations

import datetime
import re

from .external_backend import ExternalToolBackend
from .models import ArchiveEntry, EntryKind, UnsupportedFormat
from .safety import UnsafePath, normalize_member_path

RAR_MAGIC = (b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00")
_FIELD = re.compile(r"^\s*([A-Za-z0-9 ]+?):\s?(.*)$")


def _parse_mtime(text: str) -> float | None:
    try:
        return datetime.datetime.strptime(text.split(",")[0].strip(), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


def _kind(type_text: str) -> EntryKind:
    low = type_text.lower()
    if "symbolic link" in low or "junction" in low:
        return EntryKind.SYMLINK
    if low.startswith("directory"):
        return EntryKind.DIRECTORY
    if "hard link" in low:
        return EntryKind.HARDLINK
    if low.startswith("file"):
        return EntryKind.FILE
    return EntryKind.OTHER


def parse_technical_listing(text: str) -> tuple[str, bool, list[ArchiveEntry]]:
    """Parse ``unrar lt`` output into (format label, header-encrypted, entries)."""
    format_label = "RAR"
    headers_encrypted = False
    records: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        match = _FIELD.match(line)
        if not match:
            continue
        key, value = match.group(1).strip(), match.group(2)
        if key == "Details":
            format_label = "RAR 5" if "RAR 5" in value else "RAR"
            headers_encrypted = headers_encrypted or "encrypted headers" in value
        elif key == "Name":
            current = {"Name": value}
            records.append(current)
        elif current is not None:
            current[key] = value.strip()

    merged: dict[str, ArchiveEntry] = {}
    for rec in records:
        raw = rec["Name"]
        kind = _kind(rec.get("Type", "File"))
        try:
            path, unsafe = normalize_member_path(raw), False
        except UnsafePath:
            path, unsafe = raw, True
        size = int(rec["Size"]) if rec.get("Size", "").isdigit() else None
        packed = int(rec["Packed size"]) if rec.get("Packed size", "").isdigit() else None
        flags = rec.get("Flags", "")
        entry = ArchiveEntry(
            path=path, kind=kind,
            size=0 if kind is EntryKind.DIRECTORY else size,
            compressed_size=None if kind is EntryKind.DIRECTORY else packed,
            mtime=_parse_mtime(rec.get("mtime", "")),
            encrypted="encrypted" in flags or headers_encrypted,
            link_target=rec.get("Target"), raw_path=raw, unsafe=unsafe)
        previous = merged.get(raw)
        if previous is not None and previous.compressed_size is not None and packed is not None:
            # a file split across volumes appears once per volume
            entry = ArchiveEntry(**{**previous.__dict__,
                                    "compressed_size": previous.compressed_size + packed})
        merged[raw] = entry
    return format_label, headers_encrypted, list(merged.values())


class UnrarBackend(ExternalToolBackend):
    name = "unrar"
    executables = ("unrar",)
    magics = RAR_MAGIC
    progress_pattern = re.compile(r"^(?:Extracting|Testing) (?!from )\s*(.+?)(?:\s+OK)?$")
    password_markers = ("enter password", "incorrect password", "wrong password",
                        "read error in the file stdin")

    def list_args(self, path):
        return ["lt", "-idc", "--", path]

    def parse_listing(self, text):
        label, _headers_encrypted, entries = parse_technical_listing(text)
        return label, entries

    def test_args(self, path):
        return ["t", "-idc", "--", path]

    def extract_args(self, path, staging, list_file):
        args = ["x", "-o+", "-y", "-ol-", "-idc"]
        if list_file:
            args.append(f"-n@{list_file}")
        return args + ["--", path, staging + "/"]

    def parse_test_errors(self, output):
        errors = []
        for line in output.splitlines():
            low = line.lower()
            if "checksum error" in low or "crc failed" in low or "corrupt" in low:
                errors.append((line.split(" - ")[0].strip(), line.strip()))
        return errors

    def error(self, rc, output, password):
        low = output.lower()
        if not self.password_problem(output) and ("is not rar archive" in low
                                                   or "unknown archive format" in low):
            return UnsupportedFormat("The file is not a recognised RAR archive.")
        return super().error(rc, output, password)


def available_backend() -> UnrarBackend | None:
    backend = UnrarBackend()
    return backend if backend.available else None
