"""Path validation for extraction.

All checks are lexical and conservative; the extractor additionally relies on
libarchive's ``SECURE_SYMLINKS`` / ``SECURE_NODOTDOT`` flags and re-verifies
symlinks against the real filesystem once they exist.
"""

from __future__ import annotations

import os
import re

_DRIVE = re.compile(r"^[A-Za-z]:")


class UnsafePath(ValueError):
    pass


def normalize_member_path(name: str) -> str:
    """Return a safe relative ``/``-separated path for an archive member.

    Leading ``/``, ``./`` and Windows drive prefixes are stripped (the entry is
    then placed inside the destination). Any ``..`` component, whether
    separated by ``/`` or ``\\``, makes the entry unsafe.
    """
    if "\x00" in name:
        raise UnsafePath("path contains a NUL byte")
    path = _DRIVE.sub("", name)
    parts: list[str] = []
    for part in re.split(r"[/\\]", path):
        if part in ("", "."):
            continue
        if part == "..":
            raise UnsafePath("path contains '..'")
        parts.append(part)
    if not parts:
        raise UnsafePath("empty path")
    # Backslashes are kept as literal characters in names on Linux; only the
    # check above treats them as separators.
    return "/".join(p for p in path.split("/") if p not in ("", "."))


def is_within(root: str, path: str) -> bool:
    """True if ``path`` equals or lies beneath ``root`` (both absolute)."""
    root = os.path.normpath(root)
    path = os.path.normpath(path)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def join_inside(root: str, relative: str) -> str:
    """Join a normalised relative path onto ``root``, refusing escapes."""
    target = os.path.normpath(os.path.join(root, relative))
    if not is_within(root, target) or target == os.path.normpath(root):
        raise UnsafePath(f"{relative!r} resolves outside the destination")
    return target


def symlink_target_is_safe(root: str, link_path: str, target: str) -> bool:
    """Lexical check that a symlink at ``link_path`` pointing to ``target`` stays in ``root``."""
    if not target or os.path.isabs(target) or _DRIVE.match(target) or "\x00" in target:
        return False
    resolved = os.path.normpath(os.path.join(os.path.dirname(link_path), target))
    return is_within(root, resolved)


def unique_path(path: str) -> str:
    """Return ``path`` or ``name (2).ext`` style variant that does not exist."""
    if not os.path.lexists(path):
        return path
    directory, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    if stem.endswith(".tar"):
        stem, ext = stem[:-4], ".tar" + ext
    n = 2
    while True:
        candidate = os.path.join(directory, f"{stem} ({n}){ext}")
        if not os.path.lexists(candidate):
            return candidate
        n += 1
