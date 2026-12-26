"""Fails if Tab or Shift+Tab gets stuck on a page of the installed GTK app. Needs a display."""

import sys

sys.path.insert(0, "/usr/lib/finnos-installer")

from finnos_installer import __main__, gtk_app

page = sys.argv[1]
window = []
create = gtk_app.Window.__init__


def created(self, *arguments):
    create(self, *arguments)
    window.append(self)


def walk():
    for direction in (gtk_app.Gtk.DirectionType.TAB_FORWARD, gtk_app.Gtk.DirectionType.TAB_BACKWARD):
        for _ in range(40):
            before = window[0].get_focus()
            window[0].child_focus(direction)
            if window[0].get_focus() is before:
                print(f"FAILED {page}: {direction.value_nick} stays on {before}", flush=True)
                break
        else:
            print(f"ok {page} {direction.value_nick}", flush=True)
    window[0].get_application().quit()


gtk_app.Window.__init__ = created
gtk_app.GLib.timeout_add(3000, walk)
sys.argv = ["finnos-installer", "--toolkit", "gtk", "--preview", page]
__main__.main()
