DESTDIR ?=
PREFIX ?= /usr
PYTHON ?= python3
APP = com.finntechnologies.finnos-installer
LIB = $(DESTDIR)$(PREFIX)/lib/finnos-installer

.PHONY: install check disk-test

# The app and its polkit action name this path, so PREFIX has to be /usr outside of a test.
install:
	install -d $(LIB)/finnos_installer/engine $(LIB)/finnos_installer/qml $(LIB)/finnos_installer/assets
	install -m644 finnos_installer/*.py $(LIB)/finnos_installer/
	install -m644 finnos_installer/engine/*.py $(LIB)/finnos_installer/engine/
	install -m644 finnos_installer/qml/* $(LIB)/finnos_installer/qml/
	install -m644 finnos_installer/assets/$(APP).png ../shared/finnos-setup.sh $(LIB)/finnos_installer/assets/
	install -m755 data/finnos-installer-helper $(LIB)/
	install -Dm755 data/finnos-installer $(DESTDIR)$(PREFIX)/bin/finnos-installer
	install -Dm644 data/$(APP).desktop $(DESTDIR)$(PREFIX)/share/applications/$(APP).desktop
	install -Dm644 data/$(APP).metainfo.xml $(DESTDIR)$(PREFIX)/share/metainfo/$(APP).metainfo.xml
	install -Dm644 data/$(APP).policy $(DESTDIR)$(PREFIX)/share/polkit-1/actions/$(APP).policy
	install -Dm644 finnos_installer/assets/$(APP).png $(DESTDIR)$(PREFIX)/share/icons/hicolor/256x256/apps/$(APP).png

check:
	$(PYTHON) -m unittest

# Needs root. It only changes a disk image that it makes itself.
disk-test:
	FINNOS_DISK_TESTS=1 $(PYTHON) -m unittest -v tests.test_disk_image
