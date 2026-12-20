"""Negative tests for the privileged helper (must run as root; uses --assume-uid)."""
import os, shutil, socket, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "helper" / "ovpn-desktop-helper"
sys.path.insert(0, str(ROOT / "src"))
from ovpn_desktop import configscan as cs  # noqa: E402
from ovpn_desktop.profile import dangerous_signature  # noqa: E402

OPENVPN = os.environ.get("OPENVPN_BIN", "/opt/openvpn-2.7.10/sbin/openvpn")


@unittest.skipIf(os.geteuid() != 0, "needs root")
class HelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); os.chmod(self.tmp, 0o755)
        self.prof = self.tmp / "prof"; self.prof.mkdir(mode=0o700)
        self.sockdir = self.tmp / "run"; self.sockdir.mkdir(mode=0o700)
        self.sock = self.sockdir / "m.sock"
        self.srv = socket.socket(socket.AF_UNIX); self.srv.bind(str(self.sock)); self.srv.listen(1)

    def tearDown(self):
        self.srv.close(); shutil.rmtree(self.tmp, ignore_errors=True)

    def run_helper(self, config, *extra, openvpn=OPENVPN, sock=None):
        (self.prof / "config.ovpn").write_text(config)
        cmd = [sys.executable, str(HELPER), "start", "--profile", str(self.prof), "--socket", str(sock or self.sock),
               "--assume-uid", "0", "--openvpn", openvpn, *extra]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})

    def test_scripts_without_consent_refused(self):
        r = self.run_helper("client\nscript-security 2\nup /tmp/evil.sh\n")
        self.assertEqual(r.returncode, 4, r.stderr)

    def test_scripts_with_stale_signature_refused(self):
        r = self.run_helper("client\nscript-security 2\nup /tmp/evil.sh\n", "--allow-scripts", "deadbeef")
        self.assertEqual(r.returncode, 4, r.stderr)

    def test_signature_binds_to_exact_commands(self):
        good = dangerous_signature(cs.scan("client\nscript-security 2\nup /tmp/good.sh\n"))
        r = self.run_helper("client\nscript-security 2\nup /tmp/evil.sh\n", "--allow-scripts", good)
        self.assertEqual(r.returncode, 4, r.stderr)

    def test_management_override_refused(self):
        r = self.run_helper("client\nmanagement 127.0.0.1 7505\n")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("not allowed", r.stderr)

    def test_hidden_directive_via_long_line_refused(self):
        r = self.run_helper("client\n# " + "A" * 250 + "up /tmp/x\n")
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_untrusted_openvpn_binary_refused(self):
        fake = self.tmp / "openvpn"; shutil.copy(OPENVPN, fake)
        r = self.run_helper("client\n", openvpn=str(fake))
        self.assertEqual(r.returncode, 5, r.stderr)

    def test_socket_in_unsafe_directory_refused(self):
        os.chmod(self.sockdir, 0o777)
        r = self.run_helper("client\n")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_requires_pkexec(self):
        (self.prof / "config.ovpn").write_text("client\n")
        r = subprocess.run([sys.executable, str(HELPER), "start", "--profile", str(self.prof),
                            "--socket", str(self.sock)], capture_output=True, text=True, env={"PATH": "/usr/bin"})
        self.assertEqual(r.returncode, 2)

    def test_pkexec_uid_overrides_assume_uid(self):
        env = {"PATH": "/usr/bin:/bin", "PKEXEC_UID": "12345"}   # not the owner of the dirs
        (self.prof / "config.ovpn").write_text("client\n")
        r = subprocess.run([sys.executable, str(HELPER), "start", "--profile", str(self.prof), "--socket",
                            str(self.sock), "--assume-uid", "0", "--openvpn", OPENVPN],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stderr)


if __name__ == "__main__":
    unittest.main()
