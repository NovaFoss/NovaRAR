# Third-party components

NovaRAR is licensed under **GPL-3.0-or-later**. It links to or invokes the following
components at runtime. None of them are bundled in the source tree or the Debian
package, except the test fixtures listed at the end.

| Component | Used for | License | How NovaRAR uses it | Compatible with GPL-3.0+ |
|---|---|---|---|---|
| [libarchive](https://libarchive.org) | reading and writing archives | BSD-2-Clause | loaded with ctypes (`libarchive.so.13`) | yes |
| [GTK 4](https://gtk.org) | user interface | LGPL-2.1-or-later | dynamic, through GObject introspection | yes |
| [libadwaita](https://gnome.pages.gitlab.gnome.org/libadwaita/) | GNOME widgets and styling | LGPL-2.1-or-later | dynamic, through GObject introspection | yes |
| [PyGObject](https://pygobject.gnome.org) | Python bindings | LGPL-2.1-or-later | imported Python module | yes |
| [Python](https://python.org) | runtime | PSF-2.0 | interpreter | yes |
| [nautilus-python](https://gitlab.gnome.org/GNOME/nautilus-python) *(optional)* | GNOME Files context menu | GPL-2.0-or-later | loads `novarar-nautilus.py` inside Nautilus | yes |
| [7-Zip](https://www.7-zip.org) *(optional)* | decrypting encrypted 7z archives | LGPL-2.1-or-later (+ BSD-3-Clause parts) | separate process, only if installed | yes |
| [UnRAR](https://www.rarlab.com/rar_add.htm) *(optional)* | decrypting encrypted RAR archives | proprietary freeware (UnRAR license) | separate process, only if installed by the user | not linked or distributed (see below) |

## UnRAR

`unrar` is not free software. NovaRAR **does not ship, link or embed it**. If the user
has installed it (on Debian/Ubuntu, the `unrar` package from *non-free*/*multiverse*),
NovaRAR runs it as a separate program to open encrypted RAR archives that libarchive
cannot decrypt. The Debian package only *Suggests* it. Without it, everything else
works, including unencrypted RAR and RAR 5 archives through libarchive.

## Test fixtures

`tests/data/rar/*.rar` are copies of RAR samples from libarchive's test suite,
© Tim Kientzle and libarchive contributors, BSD-2-Clause. The full notice is in
[tests/data/rar/README.md](tests/data/rar/README.md).

## Artwork

The NovaRAR icons in `data/icons/` are original work created for this project and
are licensed with the rest of NovaRAR (GPL-3.0-or-later).
