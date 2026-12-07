# NovaRAR 

NovaRAR is an archive manager for the Linux desktop, built with Python, GTK 4 and
libadwaita on top of [libarchive](https://libarchive.org). It opens, browses, tests
and extracts many archive formats (RAR included), and it creates ZIP, 7-Zip and TAR
archives

NovaRAR is an independent project. It is not affiliated with RARLAB or WinRAR and
contains none of their code, assets or algorithms.

## Features

- **Browse** archives like folders: breadcrumbs, sortable columns (name, size, packed
  size, ratio, type, modified), folders listed first, type-ahead filtering.
- **Extract** everything or just the selection, into any folder or a new subfolder
  named after the archive. When a file already exists you can ask, replace, skip or
  keep both.
- **Create** ZIP (optionally AES-256 encrypted), 7-Zip, TAR, TAR.GZ/BZ2/XZ/ZST, and
  single-file GZ/XZ/ZST.
- **Modify** ZIP, 7-Zip and TAR archives: add files or folders, delete entries.
- **Test** integrity and get a per-file report of damaged entries.
- **RAR and RAR 5** reading, including solid archives and multi-volume sets (open any
  part).
- **Encrypted 7-Zip and RAR** archives open through the separately installed `7z` and
  `unrar` tools when they are available. libarchive cannot decrypt these formats.
- **Passwords** are prompted for only when needed and kept in memory for the open
  archive. They are never written to logs or put on command lines.
- **Desktop integration**: drag and drop, recent archives, notifications, keyboard
  shortcuts, light/dark/system style, *Open With* for archive types, Extract Here
  and Compress actions for GNOME Files (Nautilus) and Dolphin.
- **Progress and cancellation** for every long operation.

## Format support

| Format | Read | Create | Add / delete | Encryption |
|---|---|---|---|---|
| ZIP | ✔ | ✔ | ✔ | AES-256 create; AES and ZipCrypto read |
| 7-Zip | ✔ | ✔ | ✔ | read via optional `7z` (encrypted headers too) |
| TAR, TAR.GZ / BZ2 / XZ / ZST / LZ4 / LZMA | ✔ | ✔ (not LZ4/LZMA) | ✔ (not LZ4/LZMA) | — |
| GZ / XZ / ZST single file | ✔ | ✔ | — | — |
| RAR 4, RAR 5 (incl. solid, multi-volume) | ✔ | ✘ | ✘ | read via optional `unrar` |
| ISO 9660, CPIO, AR/DEB, CAB, LHA, XAR, WARC | ✔ | — | — | — |

NovaRAR does **not** create RAR archives, because no free implementation of the RAR
compressor exists.

## Installing

### Debian / Ubuntu package

```sh
packaging/build-deb.sh            # writes dist/novarar_<version>_all.deb
sudo apt install ./dist/novarar_*_all.deb
```

`debian/` also contains a standard source package (`dpkg-buildpackage -b`, which
needs `debhelper`).

Runtime dependencies are `python3`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`
and `libarchive13t64`. Optional: `7zip` (encrypted 7z, recommended), `unrar` (encrypted
RAR) and `python3-nautilus` (GNOME Files context menu).

### From source

```sh
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 libarchive13t64
python3 -m novarar                # run straight from the checkout
sudo make install PREFIX=/usr     # or install system-wide
```

## Usage

```text
novarar [ARCHIVE…]                 open archives (or start a new archive from folders)
novarar --extract-here ARCHIVE…    extract next to each archive, then close
novarar --extract-to=DIR ARCHIVE…  extract into DIR, then close
novarar --compress FILE…           open the New Archive dialog with FILES
```

| Shortcut | Action |
|---|---|
| Ctrl+O / Ctrl+N | Open / new archive |
| Ctrl+E / Ctrl+T | Extract / test |
| Ctrl+Shift+A / Delete | Add files / delete selection |
| Enter, Alt+Up / Backspace | Open item, parent folder |
| Ctrl+F | Filter the current folder |
| Alt+Return | Archive properties |
| Ctrl+, / Ctrl+? / Ctrl+Q | Preferences / shortcuts / quit |

## Security

Extraction treats every archive as untrusted:

- Entry names containing `..`, plus absolute paths, are confined to the destination
  folder or refused. Refused entries are reported, never written.
- Files are never written through an existing symlink, and symbolic and hard links
  are only created when they resolve inside the destination. Links are re-checked on
  disk after extraction, which catches chains of individually harmless links.
- Device nodes, FIFOs and sockets are never created, and setuid/setgid bits are
  dropped.
- Files opened from inside an archive are extracted to a private temporary folder
  with their execute bits removed, and handed to the default application. They are
  never executed.
- External tools (`7z`, `unrar`) run with argument lists and receive passwords on
  stdin. They extract into a private staging folder, which NovaRAR then validates and
  merges with the same rules.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design.

## Development

```sh
python3 -m pytest                    # core, security and integration tests
make test
```

The GTK UI smoke test opens real windows, so it is opt-in. Run it on a headless
Broadway display:

```sh
gtk4-broadwayd :9 &
NOVARAR_UI_TESTS=1 GDK_BACKEND=broadway BROADWAY_DISPLAY=:9 python3 -m pytest tests/test_ui_smoke.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md) before sending changes.

## License

NovaRAR is free software under the GNU General Public License, version 3 or later
(see [LICENSE](LICENSE)). Third-party components and their licenses are listed in
[THIRD_PARTY.md](THIRD_PARTY.md).
