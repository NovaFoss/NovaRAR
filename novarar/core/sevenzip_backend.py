"""Optional backend that drives a user-installed 7-Zip (``7zz``/``7z``) for encrypted 7z archives.

libarchive reads 7z but cannot decrypt 7zAES. Symbolic links that 7-Zip
creates in the staging folder are adopted only after NovaRAR's validation.
"""

from __future__ import annotations

import datetime
import re

from .external_backend import ExternalToolBackend
from .models import ArchiveEntry, EntryKind
from .safety import UnsafePath, normalize_member_path

SEVENZIP_MAGIC = (b"7z\xbc\xaf\x27\x1c",)
_PAIR = re.compile(r"^([A-Za-z ]+?) = ?(.*)$")


def _parse_mtime(text: str) -> float | None:
    try:
        return datetime.datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


def parse_slt_listing(text: str) -> list[ArchiveEntry]:
    """Parse ``7z l -slt`` output (entries follow the first ``----------`` line)."""
    _head, sep, body = text.partition("\n----------\n")
    if not sep:
        return []
    entries = []
    for block in body.split("\n\n"):
        fields = {}
        for line in block.splitlines():
            match = _PAIR.match(line)
            if match:
                fields[match.group(1)] = match.group(2).strip()
        raw = fields.get("Path")
        if not raw:
            continue
        attrs = fields.get("Attributes", "")
        unix_mode = attrs.split()[1] if len(attrs.split()) > 1 else ""
        if attrs.startswith("D") or fields.get("Folder") == "+":
            kind = EntryKind.DIRECTORY
        elif unix_mode.startswith("l"):
            kind = EntryKind.SYMLINK
        else:
            kind = EntryKind.FILE
        try:
            path, unsafe = normalize_member_path(raw), False
        except UnsafePath:
            path, unsafe = raw, True
        size = fields.get("Size", "")
        packed = fields.get("Packed Size", "")
        entries.append(ArchiveEntry(
            path=path, kind=kind,
            size=0 if kind is EntryKind.DIRECTORY else (int(size) if size.isdigit() else None),
            compressed_size=int(packed) if packed.isdigit() and kind is not EntryKind.DIRECTORY
            else None,
            mtime=_parse_mtime(fields.get("Modified", "")),
            encrypted=fields.get("Encrypted") == "+", raw_path=raw, unsafe=unsafe))
    return entries


class SevenZipBackend(ExternalToolBackend):
    name = "7-Zip"
    executables = ("7zz", "7z", "7za")
    magics = SEVENZIP_MAGIC
    progress_pattern = re.compile(r"^[-T] (.+)$")
    password_markers = ("wrong password", "enter password", "break signaled",
                        "can not open encrypted archive")
    tool_creates_links = True

    def list_args(self, path):
        return ["l", "-slt", "-sccUTF-8", "--", path]

    def parse_listing(self, text):
        return "7-Zip", parse_slt_listing(text)

    def test_args(self, path):
        return ["t", "-bd", "-bb1", "-sccUTF-8", "--", path]

    def extract_args(self, path, staging, list_file):
        args = ["x", "-y", "-bd", "-bb1", "-sccUTF-8", "-spd", f"-o{staging}"]
        if list_file:
            args += ["-scsUTF-8", f"-i@{list_file}"]
        return args + ["--", path]

    def parse_test_errors(self, output):
        errors = []
        for line in output.splitlines():
            if line.startswith("ERROR:") and " : " in line:
                message, _sep, name = line[len("ERROR:"):].rpartition(" : ")
                errors.append((name.strip(), message.strip()))
        return errors


def available_backend() -> SevenZipBackend | None:
    backend = SevenZipBackend()
    return backend if backend.available else None
