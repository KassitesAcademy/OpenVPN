"""Render the main dialogs under Xvfb and save screenshots (xvfb-run -a python3 tests/gui_dialog_shots.py OUT)."""
import os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/shots"); OUT.mkdir(parents=True, exist_ok=True)
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk
from ovpn_desktop import protocol as pr, configscan as cs
from ovpn_desktop.profile import ProfileStore
from ovpn_desktop.ui import dialogs
from ovpn_desktop.i18n import is_rtl
if is_rtl():
    Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)

tmp = Path(tempfile.mkdtemp())
(tmp / "corp.ovpn").write_text("client\nremote vpn.corp.example 443 tcp\nscript-security 2\nup /etc/openvpn/update-resolv-conf\ndown /etc/openvpn/update-resolv-conf\nlog /var/log/openvpn.log\nauth-user-pass\n")
plan = ProfileStore(tmp / "s").prepare_import(tmp / "corp.ovpn")

def snap(name, make):
    def go():
        for w in Gtk.Window.list_toplevels():
            if w.get_visible() and w.get_window():
                win = w.get_window()
                Gdk.pixbuf_get_from_window(win, 0, 0, win.get_width(), win.get_height()).savev(str(OUT / f"{name}.png"), "png", [], [])
                print("saved", name)
                w.response(Gtk.ResponseType.CANCEL) if isinstance(w, Gtk.Dialog) else w.destroy()
                return False
        return True
    GLib.timeout_add(600, go)
    make()

prompt = pr.PasswordPrompt("Auth", True, True, challenge_text="Enter your 6-digit token", challenge_echo=True)
snap("d1-auth", lambda: dialogs.ask_credentials(None, "Office VPN", prompt, True, ("alice", ""), True))
snap("d2-import", lambda: dialogs.review_import(None, plan, "corp"))
snap("d3-consent", lambda: dialogs.ask_consent(None, "corp", plan.result.dangerous))
