"""Move a tree extracted by an external tool into the destination safely.

External extractors write into a private staging folder inside the
destination. :func:`merge_into` then applies NovaRAR's own rules: paths stay
inside the destination, pre-existing symlinks are never written through,
setuid/setgid bits are dropped, devices and FIFOs are discarded, symlinks are
validated (and re-verified on disk), and the conflict policy is honoured.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable, Iterable

from .jobs import Job
from .models import ConflictPolicy, ExtractResult
from .safety import is_within, symlink_target_is_safe, unique_path

Chooser = Callable[[str], ConflictPolicy]


def _is_real_dir(path: str) -> bool:
    return os.path.isdir(path) and not os.path.islink(path)


def merge_into(staging: str, dest: str, choose: Chooser, result: ExtractResult, job: Job,
               links: Iterable[tuple[str, str]] = (), adopt_links: bool = False) -> None:
    """Move everything below ``staging`` into ``dest``.

    ``links`` are ``(relative path, target)`` symlinks to create afterwards.
    Symlinks the tool itself left in ``staging`` are discarded, or, with
    ``adopt_links``, added to that list so they get the same validation.
    """
    links = list(links)
    dest = os.path.realpath(dest)
    staging = os.path.realpath(staging)
    dest_for = {staging: dest}

    for dirpath, dirnames, filenames in os.walk(staging, topdown=True, followlinks=False):
        job.check()
        parent_dest = dest_for[dirpath]
        rel_parent = os.path.relpath(parent_dest, dest)
        rel_parent = "" if rel_parent == "." else rel_parent

        keep = []
        for name in sorted(dirnames):
            src = os.path.join(dirpath, name)
            rel = os.path.join(rel_parent, name)
            if os.path.islink(src):
                if adopt_links:
                    links.append((rel, os.readlink(src)))
                os.unlink(src)  # links are only created from the validated list
                continue
            target = os.path.join(parent_dest, name)
            if os.path.lexists(target) and not _is_real_dir(target):
                choice = choose(rel)
                if choice is ConflictPolicy.SKIP:
                    result.skipped.append((rel, "already exists"))
                    continue
                if choice is ConflictPolicy.RENAME:
                    target = unique_path(target)
                else:
                    os.unlink(target)
            if not os.path.lexists(target):
                os.mkdir(target, 0o755)
                result.extracted += 1
            dest_for[src] = target
            keep.append(name)
        dirnames[:] = keep

        for name in sorted(filenames):
            src = os.path.join(dirpath, name)
            rel = os.path.join(rel_parent, name)
            st = os.lstat(src)
            if stat.S_ISLNK(st.st_mode):
                if adopt_links:
                    links.append((rel, os.readlink(src)))
                os.unlink(src)
                continue
            if not stat.S_ISREG(st.st_mode):
                result.skipped.append((rel, "device, FIFO or socket entries are not extracted"))
                continue
            target = os.path.join(parent_dest, name)
            if not is_within(dest, target):
                result.skipped.append((rel, "resolves outside the destination"))
                continue
            if os.path.lexists(target):
                if _is_real_dir(target):
                    result.skipped.append((rel, "a folder with this name already exists"))
                    continue
                choice = choose(rel)
                if choice is ConflictPolicy.SKIP:
                    result.skipped.append((rel, "already exists"))
                    continue
                if choice is ConflictPolicy.RENAME:
                    target = unique_path(target)
            os.chmod(src, stat.S_IMODE(st.st_mode) & 0o777 | 0o600)
            os.replace(src, target)  # replaces a symlink itself, never its target
            result.extracted += 1

    created = []
    for rel, link_target in sorted(links, key=lambda item: item[0].count("/")):
        job.check()
        target = os.path.join(dest, rel)
        parent = os.path.dirname(target)
        if not symlink_target_is_safe(dest, target, link_target):
            result.skipped.append((rel, "symbolic link points outside the destination"))
            continue
        if not os.path.isdir(parent) or os.path.realpath(parent) != os.path.normpath(parent):
            result.skipped.append((rel, "parent folder is missing or is a symbolic link"))
            continue
        if os.path.lexists(target):
            if _is_real_dir(target):
                result.skipped.append((rel, "a folder with this name already exists"))
                continue
            choice = choose(rel)
            if choice is ConflictPolicy.SKIP:
                result.skipped.append((rel, "already exists"))
                continue
            if choice is ConflictPolicy.RENAME:
                target = unique_path(target)
            else:
                os.unlink(target)
        os.symlink(link_target, target)
        created.append((target, rel))
        result.extracted += 1
    verify_symlinks(dest, created, result)


def verify_symlinks(dest: str, links: list[tuple[str, str]], result: ExtractResult) -> None:
    """Chains of individually-safe links can still escape; check the real result."""
    changed = True
    while changed:
        changed = False
        for target, rel in links:
            if os.path.islink(target) and not is_within(dest, os.path.realpath(target)):
                os.unlink(target)
                result.extracted -= 1
                result.skipped.append((rel, "symbolic link resolves outside the destination"))
                changed = True


def remove_staging(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)
