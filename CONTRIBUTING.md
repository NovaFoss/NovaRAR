# Contributing to NovaRAR

Thanks for helping. Bug reports, fixes, translations and new backends are all welcome.

## Getting set up

```sh
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 libarchive13t64 \
                 python3-pytest zip cpio desktop-file-utils appstream
python3 -m novarar          # run from the checkout
python3 -m pytest           # run the tests
```

Optional, for the RAR fallback tests: `unrar`. For the UI smoke test, see the README.

## Code layout

| Path | What lives there |
|---|---|
| `novarar/core/` | GTK-free archive logic. Everything here is unit-tested. |
| `novarar/core/libarchive_ffi.py` | ctypes binding; keep it thin and policy-free |
| `novarar/core/libarchive_backend.py` | default backend |
| `novarar/core/unrar_backend.py` | optional external-tool backend |
| `novarar/core/safety.py`, `staging.py` | path validation and safe merging |
| `novarar/ui/` | GTK 4 / libadwaita interface |
| `data/` | desktop entry, AppStream metadata, icons, file-manager extensions |
| `debian/`, `packaging/` | Debian packaging |

## Guidelines

- **Run `python3 -m pytest` before every commit.** Add tests with each change,
  especially anything that touches extraction.
- **Security first.** Treat all archive content as hostile, and keep the rules in
  `safety.py`/`staging.py` intact. Never pass passwords on command lines or log
  them. Call external programs with argument lists, never through a shell.
- **The UI never touches libarchive directly.** It goes through `ArchiveBackend`,
  and long work runs through `OperationRunner`, so every operation keeps its
  progress and cancel support.
- **Accessibility.** Icon-only buttons need a tooltip and an accessible label, and
  every action needs a keyboard path.
- **Style.** Follow PEP 8 with a line length of about 100. Match the surrounding
  code's naming and comment density.

## Adding a backend

Subclass `novarar.core.backend.ArchiveBackend`, implement `can_read`, `list`,
`test` and `extract` (plus `create`/`add`/`delete` if supported), and register it in
`backend.backends()`. A backend that recognises a file but cannot decrypt it should
raise `UnsupportedEncryption` so the router can try the next one. If it shells out
to a tool, extract into a staging folder and finish with `staging.merge_into`.

## Legal ground rules

- Contribute only code you wrote or that is under a GPL-3.0-compatible license, and
  say where any borrowed code came from.
- Do not decompile, disassemble or otherwise reverse engineer proprietary software
  (including WinRAR/RAR) to reproduce its implementation. Work from public format
  documentation and open-source implementations.
- Do not add RAR *creation*. No free implementation of the RAR compressor exists.
- Do not commit proprietary binaries (for example `unrar` or `rar`). Optional tools
  are detected at runtime only.
- Keep NovaRAR's own name, icon and visual identity. Do not use other products'
  icons, artwork or trademarks.

## Commit messages

Use a short imperative summary line (≤ 72 characters), a blank line, then explain
*why* the change is needed when that isn't obvious.
