# NovaRAR architecture

## Layers

```
novarar/
  core/                 GTK-free, fully unit-tested
    libarchive_ffi.py   thin ctypes binding to the system libarchive.so.13
    models.py           ArchiveEntry, ArchiveInfo, CreateOptions, error types
    safety.py           destination-path validation (traversal, symlinks, devices)
    backend.py          ArchiveBackend interface, registry and open_archive() router
    libarchive_backend.py   default backend (read/extract/create/test/rewrite)
    external_backend.py base for optional command-line tools (stdin passwords, staging)
    unrar_backend.py    encrypted RAR via a user-installed unrar
    sevenzip_backend.py encrypted 7z via a user-installed 7zz/7z
    staging.py          validated merge of a tool's output into the destination
    volumes.py          multi-volume set detection (x.part1.rar, x.rar/x.r00)
    jobs.py             Progress / cancellation token shared by backends and UI
  ui/                   GTK 4 + libadwaita, never touches libarchive directly
    application.py      Adw.Application, actions, shortcuts, recent files
    window.py           main window: toolbar, file list, drag-and-drop
    ...dialogs
```

The UI runs every backend operation in a worker thread and receives progress
through `GLib.idle_add`. Backends report progress via a `Job` object and check
`job.cancelled` between blocks, so all long operations are cancellable.

## Backend interface

`ArchiveBackend` exposes `list`, `extract`, `test`, `create`, `add` and
`delete`, plus `can_read`. A registry lists the available backends. The libarchive
backend covers ZIP, TAR (+gz/bz2/xz/zst/lz4), 7z, ISO, CPIO, AR, CAB, LHA and
RAR/RAR5 *reading* (including multi-volume sets via
`archive_read_open_filenames`).

`open_archive()` tries backends in order. libarchive lists encrypted RAR/7z
entries but cannot decrypt them, so it raises `UnsupportedEncryption` for them
and the router falls through to the optional `unrar` / `7z` backends. Those
tools are never bundled. They receive the password on stdin and extract into a
private `.novarar-*` staging folder inside the destination, and
`staging.merge_into` moves the result into place under the same rules as the
libarchive path.

Add/delete on an existing archive are implemented by streaming entries from the
original into a new temporary archive in the same directory, then atomically
`os.replace`-ing it. Nothing is loaded fully into memory.

## Security model

* Every entry path is normalised and resolved against the destination; absolute
  paths, `..` components, and entries that would resolve outside the destination
  are rejected (`safety.py`).
* Symlinks and hard links are only created if their target also stays inside
  the destination; device nodes and FIFOs are never created.
* Extracted files never get setuid/setgid bits and are never executed or opened
  automatically.
* Passwords go to libarchive via `archive_read_add_passphrase` /
  `archive_write_set_passphrase` in-process, never on a command line or in logs.
* External tools, if used, run with argument lists (`shell=False`).

## RAR policy

NovaRAR reads RAR archives through libarchive (BSD-licensed, independently
implemented). It does **not** create RAR archives.
