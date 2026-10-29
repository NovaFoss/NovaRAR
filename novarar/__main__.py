"""Entry point: ``python3 -m novarar [FILE…]``."""

import sys


def main() -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from .ui.application import NovaApplication

    return NovaApplication().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
