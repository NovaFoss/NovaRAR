"""Archive formats NovaRAR can create, and how to recognise readable ones."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CreateFormat:
    key: str
    label: str
    extension: str
    libarchive_format: str
    filters: tuple[str, ...] = ()
    supports_encryption: bool = False
    single_file: bool = False  # raw compressed stream of exactly one file
    level_option: str | None = None
    level_range: tuple[int, int] = (1, 9)
    extra_options: str = ""

    def options(self, level: int, encrypt_method: str | None = None) -> str:
        opts: list[str] = []
        if self.extra_options:
            opts.append(self.extra_options)
        if self.key == "zip":
            if level <= 0:
                opts.append("zip:compression=store")
            else:
                opts.append("zip:compression=deflate")
                opts.append(f"zip:compression-level={min(level, 9)}")
            if encrypt_method:
                opts.append(f"zip:encryption={encrypt_method}")
        elif self.level_option:
            lo, hi = self.level_range
            scaled = lo + round((hi - lo) * max(0, min(level, 9)) / 9)
            opts.append(f"{self.level_option}={scaled}")
        return ",".join(opts)


CREATE_FORMATS: dict[str, CreateFormat] = {f.key: f for f in [
    CreateFormat("zip", "ZIP", ".zip", "zip", supports_encryption=True,
                 extra_options="zip:hdrcharset=UTF-8"),
    CreateFormat("7z", "7-Zip", ".7z", "7zip", level_option="7zip:compression-level",
                 level_range=(0, 9), extra_options="7zip:compression=lzma2"),
    CreateFormat("tar", "TAR", ".tar", "paxr"),
    CreateFormat("tar.gz", "TAR + Gzip", ".tar.gz", "paxr", ("gzip",),
                 level_option="gzip:compression-level"),
    CreateFormat("tar.bz2", "TAR + Bzip2", ".tar.bz2", "paxr", ("bzip2",),
                 level_option="bzip2:compression-level"),
    CreateFormat("tar.xz", "TAR + XZ", ".tar.xz", "paxr", ("xz",),
                 level_option="xz:compression-level", level_range=(0, 9)),
    CreateFormat("tar.zst", "TAR + Zstandard", ".tar.zst", "paxr", ("zstd",),
                 level_option="zstd:compression-level", level_range=(1, 19)),
    CreateFormat("gz", "Gzip (single file)", ".gz", "raw", ("gzip",), single_file=True,
                 level_option="gzip:compression-level"),
    CreateFormat("xz", "XZ (single file)", ".xz", "raw", ("xz",), single_file=True,
                 level_option="xz:compression-level", level_range=(0, 9)),
    CreateFormat("zst", "Zstandard (single file)", ".zst", "raw", ("zstd",), single_file=True,
                 level_option="zstd:compression-level", level_range=(1, 19)),
]}

# libarchive archive_format() family codes (masked with 0xFF0000).
_FAMILY_NAMES = {
    0x10000: "cpio", 0x20000: "shar", 0x30000: "tar", 0x40000: "iso9660",
    0x50000: "zip", 0x60000: "empty", 0x70000: "ar", 0x80000: "mtree",
    0x90000: "raw", 0xA0000: "xar", 0xB0000: "lha", 0xC0000: "cab",
    0xD0000: "rar", 0xE0000: "7zip", 0xF0000: "warc", 0x100000: "rar5",
}

_RAW_BY_FILTER = {"gzip": "gz", "xz": "xz", "zstd": "zst"}
_TAR_BY_FILTER = {"": "tar", "gzip": "tar.gz", "bzip2": "tar.bz2", "xz": "tar.xz", "zstd": "tar.zst"}


_FAMILY_LABELS = {
    "cpio": "CPIO", "shar": "Shell archive", "tar": "TAR", "iso9660": "ISO 9660 image",
    "zip": "ZIP", "ar": "AR", "mtree": "mtree", "raw": "Compressed file", "xar": "XAR",
    "lha": "LHA", "cab": "Cabinet", "rar": "RAR", "rar5": "RAR 5", "7zip": "7-Zip",
    "warc": "WARC",
}


def family_name(format_code: int) -> str:
    return _FAMILY_NAMES.get(format_code & 0xFF0000, "unknown")


def family_label(format_code: int, fallback: str = "") -> str:
    return _FAMILY_LABELS.get(family_name(format_code), fallback or "Archive")


def writable_key(format_code: int, filters: list[str]) -> str | None:
    """Map a read archive's format/filters to a CREATE_FORMATS key, if NovaRAR can rewrite it."""
    family = family_name(format_code)
    if len(filters) > 1:
        return None
    flt = filters[0] if filters else ""
    if family == "zip" and not flt:
        return "zip"
    if family == "7zip" and not flt:
        return "7z"
    if family == "tar":
        return _TAR_BY_FILTER.get(flt)
    if family == "raw":
        return _RAW_BY_FILTER.get(flt)
    return None


def output_name(base: str, key: str) -> str:
    return base + CREATE_FORMATS[key].extension


# Recognised archive extensions, for file choosers and the .desktop file.
READ_EXTENSIONS = (
    ".zip", ".jar", ".rar", ".7z", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2",
    ".tar.xz", ".txz", ".tar.zst", ".tzst", ".tar.lz4", ".tar.lzma", ".gz", ".bz2",
    ".xz", ".zst", ".lz4", ".lzma", ".iso", ".cpio", ".ar", ".deb", ".cab", ".lha",
    ".lzh", ".xar", ".warc",
)

ARCHIVE_MIME_TYPES = (
    "application/zip", "application/vnd.rar", "application/x-rar",
    "application/x-rar-compressed", "application/x-7z-compressed", "application/x-tar",
    "application/x-compressed-tar", "application/x-bzip-compressed-tar",
    "application/x-xz-compressed-tar", "application/x-zstd-compressed-tar",
    "application/x-bzip2-compressed-tar", "application/x-lz4-compressed-tar",
    "application/x-lzma-compressed-tar", "application/x-zip-compressed",
    "application/gzip", "application/x-bzip", "application/x-bzip2", "application/x-xz",
    "application/zstd",
    "application/x-lz4", "application/x-lzma", "application/x-cd-image", "application/x-cpio",
    "application/x-archive", "application/vnd.debian.binary-package",
    "application/vnd.ms-cab-compressed", "application/x-lha", "application/x-xar",
    "application/java-archive",
)
