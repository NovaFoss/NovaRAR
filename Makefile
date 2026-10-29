# Installs NovaRAR into $(DESTDIR)$(PREFIX). Used by debian/rules and packaging/build-deb.sh.
PREFIX ?= /usr/local
DESTDIR ?=
PYTHON ?= /usr/bin/python3
APP_ID = io.github.novarar.NovaRAR
DATADIR = $(DESTDIR)$(PREFIX)/share
LIBDIR = $(DATADIR)/novarar

.PHONY: all install uninstall test check clean

all:

install:
	install -d $(LIBDIR)
	cd . && find novarar -name '*.py' -exec install -D -m 0644 {} $(LIBDIR)/{} \;
	install -d $(DESTDIR)$(PREFIX)/bin
	sed -e 's|@PYTHON@|$(PYTHON)|' -e 's|@LIBDIR@|$(PREFIX)/share/novarar|' \
		packaging/novarar.in > $(DESTDIR)$(PREFIX)/bin/novarar
	chmod 0755 $(DESTDIR)$(PREFIX)/bin/novarar
	install -D -m 0644 data/$(APP_ID).desktop $(DATADIR)/applications/$(APP_ID).desktop
	install -D -m 0644 data/$(APP_ID).metainfo.xml $(DATADIR)/metainfo/$(APP_ID).metainfo.xml
	install -D -m 0644 data/icons/hicolor/scalable/apps/$(APP_ID).svg \
		$(DATADIR)/icons/hicolor/scalable/apps/$(APP_ID).svg
	install -D -m 0644 data/icons/hicolor/symbolic/apps/$(APP_ID)-symbolic.svg \
		$(DATADIR)/icons/hicolor/symbolic/apps/$(APP_ID)-symbolic.svg
	install -D -m 0644 data/nautilus/novarar-nautilus.py \
		$(DATADIR)/nautilus-python/extensions/novarar-nautilus.py
	install -D -m 0644 data/dolphin/novarar-servicemenu.desktop \
		$(DATADIR)/kio/servicemenus/novarar-servicemenu.desktop
	install -D -m 0644 data/dolphin/novarar-compress-servicemenu.desktop \
		$(DATADIR)/kio/servicemenus/novarar-compress-servicemenu.desktop

uninstall:
	rm -rf $(LIBDIR)
	rm -f $(DESTDIR)$(PREFIX)/bin/novarar \
		$(DATADIR)/applications/$(APP_ID).desktop \
		$(DATADIR)/metainfo/$(APP_ID).metainfo.xml \
		$(DATADIR)/icons/hicolor/scalable/apps/$(APP_ID).svg \
		$(DATADIR)/icons/hicolor/symbolic/apps/$(APP_ID)-symbolic.svg \
		$(DATADIR)/nautilus-python/extensions/novarar-nautilus.py \
		$(DATADIR)/kio/servicemenus/novarar-servicemenu.desktop \
		$(DATADIR)/kio/servicemenus/novarar-compress-servicemenu.desktop

test check:
	$(PYTHON) -m pytest -q

clean:
	rm -rf build dist .pytest_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
