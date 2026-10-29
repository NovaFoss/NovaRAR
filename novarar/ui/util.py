"""Formatting helpers for the UI."""

from __future__ import annotations

import datetime
import os

from gi.repository import Gio, GLib

from ..core.formats import CREATE_FORMATS

_MULTI_EXT = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.lz4", ".tar.lzma")


def format_size(size: int | None) -> str:
    return "—" if size is None else GLib.format_size(size)


def format_ratio(ratio: float | None) -> str:
    return "—" if ratio is None else f"{ratio * 100:.0f} %"


def format_date(timestamp: float | None) -> str:
    if timestamp is None:
        return "—"
    try:
        return datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return "—"


def archive_stem(path: str) -> str:
    """``/x/photos.tar.gz`` -> ``photos``."""
    name = os.path.basename(path)
    lower = name.lower()
    for ext in _MULTI_EXT + tuple(f.extension for f in CREATE_FORMATS.values()):
        if lower.endswith(ext) and len(name) > len(ext):
            return name[: -len(ext)]
    stem, _ext = os.path.splitext(name)
    return stem or name


def content_type_for(name: str, is_dir: bool) -> str:
    if is_dir:
        return "inode/directory"
    ctype, _uncertain = Gio.content_type_guess(name, None)
    return ctype


def icon_for(name: str, is_dir: bool) -> Gio.Icon:
    if is_dir:
        return Gio.ThemedIcon.new("folder-symbolic")
    return Gio.content_type_get_symbolic_icon(content_type_for(name, False))


def type_description(name: str, is_dir: bool) -> str:
    if is_dir:
        return "Folder"
    return Gio.content_type_get_description(content_type_for(name, False))
