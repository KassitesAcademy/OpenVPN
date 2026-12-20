"""Drive the real GUI under Xvfb, connect through a real OpenVPN and take screenshots.

    xvfb-run -a python3 tests/gui_screenshots.py OUT_DIR
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/shots")
OUT.mkdir(parents=True, exist_ok=True)

tmp = Path(tempfile.mkdtemp(prefix="ovpnd-gui-"))
os.chmod(tmp, 0o700)
os.environ.update({
    "XDG_RUNTIME_DIR": str(tmp / "run"), "XDG_DATA_HOME": str(tmp / "data"),
    "XDG_CONFIG_HOME": str(tmp / "config"), "HOME": str(tmp),
    "OVPN_DESKTOP_ELEVATE": "", "OVPN_DESKTOP_ASSUME_UID": str(os.geteuid()),
    "OVPN_DESKTOP_HELPER": str(ROOT / "helper" / "ovpn-desktop-helper"),
    "GTK_THEME": os.environ.get("GTK_THEME", "Adwaita"),
})
if os.environ.get("LANGUAGE", "").startswith("fa"):
    os.environ["LANG"] = "fa_IR.UTF-8"

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from ovpn_desktop import session as S  # noqa: E402
from ovpn_desktop.app import Application  # noqa: E402
from ovpn_desktop.controller import Controller  # noqa: E402
from ovpn_desktop.profile import ProfileStore, Settings  # noqa: E402

PKI = Path(os.environ.get("PKI", "/tmp/pki"))
OPENVPN = os.environ.get("OPENVPN_BIN", "/opt/openvpn-2.7.10/sbin/openvpn")
CONFIG = """client
dev tun
proto udp
remote 127.0.0.1 11940
nobind
remote-cert-tls server
ca ca.crt
cert client.crt
key client.key
tls-crypt tc.key
verb 3
"""

store = ProfileStore(tmp / "data" / "profiles")
settings = Settings(tmp / "config" / "settings.json")
settings["openvpn_path"] = OPENVPN
settings["notifications"] = False


def shot(name):
    win = app.win.get_window()
    pb = Gdk.pixbuf_get_from_window(win, 0, 0, win.get_width(), win.get_height())
    pb.savev(str(OUT / f"{name}.png"), "png", [], [])
    print("saved", name)


def pump(ms):
    loop = GLib.MainLoop()
    GLib.timeout_add(ms, loop.quit)
    loop.run()


app = Application(lambda a: Controller(a, store, settings))
app.register(None)
app.activate = lambda: None
app.win.show_all()
app.win.resize(1000, 660)
pump(800)
shot("1-empty")

for n in ("ca.crt", "client.crt", "client.key", "tc.key"):
    (tmp / n).write_bytes((PKI / n).read_bytes())
(tmp / "Office VPN.ovpn").write_text(CONFIG)
(tmp / "Home server.ovpn").write_text(CONFIG.replace("127.0.0.1 11940", "home.example.net 443").replace("udp", "tcp"))
for f in ("Office VPN.ovpn", "Home server.ovpn"):
    plan = store.prepare_import(tmp / f)
    store.commit_import(plan, Path(f).stem)
app.ctl.emit("profiles-changed")
pump(500)
app.win.select(next(p.id for p in store.list() if p.name == "Office VPN"))
pump(500)
shot("2-idle")

state = {}


def on_changed(_c, pid):
    st = app.ctl.status(pid)
    print("state:", st)
    if st == S.CONNECTED and "t" not in state:
        state["t"] = GLib.timeout_add_seconds(7, finish_connected)


def finish_connected():
    shot("3-connected")
    app.win.sub_stack.set_visible_child_name("log")
    pump(400)
    shot("4-log")
    app.win.sub_stack.set_visible_child_name("details")
    pump(400)
    shot("5-details")
    app.win.sub_stack.set_visible_child_name("activity")
    app.ctl.disconnect_all()
    return False


app.ctl.connect("session-changed", on_changed)
app.win._on_main_button()
loop = GLib.MainLoop()


def watchdog():
    print("WATCHDOG")
    loop.quit()
    return False


def check_done():
    sess = app.ctl.session(app.win.selected)
    if sess and "t" in state and sess.status == S.IDLE:
        pump(300)
        shot("6-disconnected")
        loop.quit()
        return False
    return True


GLib.timeout_add(500, check_done)
GLib.timeout_add_seconds(60, watchdog)
loop.run()
print("done")
