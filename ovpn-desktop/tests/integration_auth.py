"""Credential prompt flow (wrong password, then right one) against a real OpenVPN server on :11941."""
import os, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
tmp = Path(tempfile.mkdtemp(prefix="ovpnd-auth-")); os.chmod(tmp, 0o700)
os.environ.update({"XDG_RUNTIME_DIR": str(tmp / "run"), "OVPN_DESKTOP_ELEVATE": "",
                   "OVPN_DESKTOP_ASSUME_UID": str(os.geteuid()),
                   "OVPN_DESKTOP_HELPER": str(ROOT / "helper" / "ovpn-desktop-helper")})
from gi.repository import GLib  # noqa: E402
from ovpn_desktop import session as S  # noqa: E402
from ovpn_desktop.profile import ProfileStore, Settings  # noqa: E402

PKI = Path(os.environ.get("PKI", "/tmp/pki"))
for n in ("ca.crt", "client.crt", "client.key", "tc.key"):
    (tmp / n).write_bytes((PKI / n).read_bytes())
(tmp / "a.ovpn").write_text("""client
dev tun
remote 127.0.0.1 11941 udp
nobind
ca ca.crt
cert client.crt
key client.key
tls-crypt tc.key
auth-user-pass
verb 3
""")
store = ProfileStore(tmp / "profiles")
prof = store.commit_import(store.prepare_import(tmp / "a.ovpn"))
settings = Settings(tmp / "s.json"); settings["openvpn_path"] = "/opt/openvpn-2.7.10/sbin/openvpn"

sess = S.VpnSession(prof, settings)
loop = GLib.MainLoop()
attempts = []
events = []

def on_auth(_s, prompt, note):
    attempts.append((prompt.kind, note))
    if len(attempts) > 4:
        sess.stop(); return
    pw = "wrong" if len(attempts) == 1 else "secret123"
    sess.answer_credentials(prompt, "alice", pw)

sess.connect("auth-request", on_auth)
sess.connect("auth-failed", lambda _s, k: events.append(("auth-failed", k)))
sess.connect("status", lambda _s, st: (events.append(st), st == S.CONNECTED and GLib.timeout_add(500, lambda: (sess.stop(), False)[1])))
sess.connect("finished", lambda *_a: loop.quit())
GLib.timeout_add(100, lambda: (sess.start(), False)[1])
GLib.timeout_add_seconds(40, lambda: (print("TIMEOUT"), loop.quit()))
loop.run()
print("attempts:", attempts[:5]); print("distinct events:", [e for i, e in enumerate(events) if i == 0 or e != events[i-1]][:20])
assert attempts == [("Auth", ""), ("Auth", "failed")], attempts
assert ("auth-failed", "Auth") in events and S.CONNECTED in events
print("OK")
