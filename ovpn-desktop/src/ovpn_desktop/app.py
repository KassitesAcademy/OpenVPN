"""Gtk.Application: single instance, command line, lifecycle."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, __version__  # noqa: E402
from . import session as S  # noqa: E402
from .controller import Controller  # noqa: E402
from .i18n import _, is_rtl  # noqa: E402
from .ui.tray import Tray  # noqa: E402
from .ui.window import MainWindow  # noqa: E402


def _icon_dir() -> str | None:
    here = Path(__file__).resolve().parents[2] / "data" / "icons"
    return str(here) if here.is_dir() else None


class Application(Gtk.Application):
    def __init__(self, controller_factory=None) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.ctl: Controller | None = None
        self.win: MainWindow | None = None
        self.tray: Tray | None = None
        self.tray_available = False
        self._factory = controller_factory
        self._quitting = False

    # -- lifecycle -------------------------------------------------------
    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        GLib.set_application_name(APP_NAME)
        Gtk.Window.set_default_icon_name("ovpn-desktop")
        if is_rtl():
            Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)
        icons = _icon_dir()
        if icons:
            Gtk.IconTheme.get_default().append_search_path(icons)
        self.ctl = self._factory(self) if self._factory else Controller(self)
        self.win = MainWindow(self, self.ctl)
        self.tray = Tray(self, self.ctl, icons)
        self.tray_available = self.tray.available
        self.hold()  # keep running without a visible window

    def do_command_line(self, cl: Gio.ApplicationCommandLine) -> int:
        ap = argparse.ArgumentParser(prog="ovpn-desktop", add_help=False)
        ap.add_argument("--minimized", action="store_true")
        ap.add_argument("--connect", metavar="NAME")
        ap.add_argument("--import", dest="import_file", metavar="FILE")
        ap.add_argument("--version", action="store_true")
        try:
            args, _unknown = ap.parse_known_args(cl.get_arguments()[1:])
        except SystemExit:
            return 2
        if args.version:
            cl.print_literal(f"{APP_NAME} {__version__}\n")
            return 0

        first_run = not getattr(self, "_started", False)
        self._started = True
        hide = args.minimized or (first_run and self.ctl.settings["start_minimized"] and self.tray_available)
        if not hide or not self.tray_available:
            self.show_window()
        if args.import_file:
            self.win._import(args.import_file)
        if args.connect:
            prof = self.ctl.find(args.connect)
            if prof:
                self.ctl.connect_profile(prof.id)
            else:
                cl.printerr_literal(_("No such profile: %s\n") % args.connect)
        elif first_run and self.ctl.settings["auto_connect_profile"]:
            GLib.idle_add(lambda: self.ctl.connect_profile(self.ctl.settings["auto_connect_profile"]) or False)
        return 0

    def show_window(self) -> None:
        self.win.show_all()
        self.win.present()

    def quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        active = self.ctl.active_sessions()
        if not active:
            self.release()
            self.quit()
            return
        self.win.hide()
        pending = len(active)

        def done(*_a):
            nonlocal pending
            pending -= 1
            if pending <= 0:
                self.release()
                self.quit()
        for s in active:
            s.connect("finished", done)
            s.stop()
        GLib.timeout_add_seconds(20, lambda: (self.release(), self.quit(), False)[2])


def main() -> int:
    return Application().run(sys.argv)
