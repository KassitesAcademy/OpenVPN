"""End-to-end test against a real OpenVPN server on loopback.

Prerequisites (see tests/README.md): a server listening on 127.0.0.1:11940/udp
using the PKI in $PKI, run as root.  The test elevates with nothing (we are
root) and tells the helper which uid to act for.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["OVPN_DESKTOP_ELEVATE"] = ""
os.environ["OVPN_DESKTOP_ASSUME_UID"] = str(os.geteuid())
os.environ.setdefault("OVPN_DESKTOP_HELPER", str(ROOT / "helper" / "ovpn-desktop-helper"))
tmp = Path(tempfile.mkdtemp(prefix="ovpnd-"))
os.environ["XDG_RUNTIME_DIR"] = str(tmp / "run")
os.chmod(tmp, 0o700)

from gi.repository import GLib  # noqa: E402

from ovpn_desktop import session as S  # noqa: E402
from ovpn_desktop.profile import ProfileStore, Settings  # noqa: E402

PKI = Path(os.environ.get("PKI", "/tmp/pki"))
OPENVPN = os.environ.get("OPENVPN_BIN", "/opt/openvpn-2.7.10/sbin/openvpn")

CONFIG = f"""client
dev tun
proto udp
remote 127.0.0.1 11940
nobind
persist-key
persist-tun
remote-cert-tls server
ca ca.crt
cert client.crt
key client.key
tls-crypt tc.key
verb 3
# things the importer must neutralise:
log /tmp/should-not-be-written
management 127.0.0.1 7505
"""

for n in ("ca.crt", "client.crt", "client.key", "tc.key"):
    (tmp / n).write_bytes((PKI / n).read_bytes())
(tmp / "test.ovpn").write_text(CONFIG)

store = ProfileStore(tmp / "profiles")
plan = store.prepare_import(tmp / "test.ovpn")
assert {f.directive for f in plan.disabled} == {"log", "management"}, plan.disabled
prof = store.commit_import(plan, "integration")

settings = Settings(tmp / "settings.json")
settings["openvpn_path"] = OPENVPN

loop = GLib.MainLoop()
sess = S.VpnSession(prof, settings)
seen_states, seen_stats, logs = [], [], []
result = {}


def on_status(_s, st):
    seen_states.append(st)
    print("status:", st, sess.detail)
    if st == S.CONNECTED:
        result["ip"] = sess.local_ip
        GLib.timeout_add_seconds(5, lambda: (sess.stop(), False)[1])
    if st in (S.IDLE, S.FAILED) and "started" in result:
        loop.quit()


def on_stats(_s, rx, tx):
    seen_stats.append((rx, tx))


sess.connect("status", on_status)
sess.connect("stats", on_stats)
sess.connect("log", lambda _s, t: logs.append(t))
sess.connect("error", lambda _s, m: print("ERROR:", m))
sess.connect("finished", lambda _s, c, r: print("finished", c, r))


def go():
    result["started"] = True
    sess.start()
    return False


GLib.timeout_add(100, go)
GLib.timeout_add_seconds(45, lambda: (print("TIMEOUT"), result.setdefault("timeout", True), loop.quit())[2])
loop.run()

print("states:", seen_states)
print("tunnel ip:", result.get("ip"), "| bytecounts:", seen_stats[-1:] or None, "| log lines:", len(logs))
assert not result.get("timeout"), "timed out"
assert S.CONNECTED in seen_states, "never connected"
assert result["ip"].startswith("10.77.0."), result
assert seen_stats, "no byte counters received"
assert sess.status == S.IDLE, sess.status
assert not os.path.exists("/tmp/should-not-be-written"), "blocked 'log' directive was honoured"
assert not list((tmp / "run" / "ovpn-desktop").glob("*.sock")), "socket not cleaned up"
assert not list(Path("/run/ovpn-desktop").glob("p-*")), "snapshot not cleaned up"
print("OK")
