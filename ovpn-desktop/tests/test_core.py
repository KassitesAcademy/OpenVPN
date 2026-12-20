import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ovpn_desktop import configscan as cs  # noqa: E402
from ovpn_desktop import protocol as pr  # noqa: E402


class ProtocolTests(unittest.TestCase):
    def test_state(self):
        ev = pr.parse_realtime(
            ">STATE:1700000000,CONNECTED,SUCCESS,10.8.0.2,1.2.3.4,1194,192.168.1.5,53210,fd00::2")
        self.assertIsInstance(ev, pr.StateEvent)
        self.assertEqual((ev.state, ev.local_ip, ev.remote_ip, ev.local_ipv6),
                         ("CONNECTED", "10.8.0.2", "1.2.3.4", "fd00::2"))

    def test_state_short(self):
        ev = pr.parse_realtime(">STATE:1700000000,WAIT,,,,,,")
        self.assertEqual(ev.state, "WAIT")

    def test_log_message_may_contain_commas(self):
        ev = pr.parse_realtime(">LOG:1700000000,I,a, b, c")
        self.assertEqual((ev.flags, ev.msg), ("I", "a, b, c"))

    def test_bytecount(self):
        ev = pr.parse_realtime(">BYTECOUNT:123,456")
        self.assertEqual((ev.rx, ev.tx), (123, 456))

    def test_password_prompts(self):
        p = pr.parse_realtime(">PASSWORD:Need 'Private Key' password")
        self.assertEqual((p.kind, p.need_username, p.need_password), ("Private Key", False, True))
        p = pr.parse_realtime(">PASSWORD:Need 'Auth' username/password")
        self.assertTrue(p.need_username and p.need_password)
        p = pr.parse_realtime(">PASSWORD:Need 'Auth' username")
        self.assertTrue(p.need_username and not p.need_password)
        p = pr.parse_realtime(">PASSWORD:Need 'HTTP Proxy' username/password")
        self.assertEqual(p.kind, "HTTP Proxy")

    def test_static_challenge_and_username_hint(self):
        un = base64.b64encode(b"alice").decode()
        p = pr.parse_realtime(f">PASSWORD:Need 'Auth' username/password UN:{un} SC:1,Please enter token PIN")
        self.assertEqual(p.preset_username, "alice")
        self.assertEqual(p.challenge_text, "Please enter token PIN")
        self.assertTrue(p.challenge_echo)
        self.assertFalse(p.challenge_concat)
        resp = pr.static_challenge_password(p, "pw", "8675309")
        self.assertEqual(resp, "SCRV1:" + base64.b64encode(b"pw").decode() + ":" + base64.b64encode(b"8675309").decode())
        p.challenge_concat = True
        self.assertEqual(pr.static_challenge_password(p, "bar", "8675309"), "bar8675309")

    def test_dynamic_challenge(self):
        line = ">PASSWORD:Verification Failed: 'Auth' ['CRV1:R,E:Om01u7Fh:Y3Ix:Please enter token PIN']"
        f = pr.parse_realtime(line)
        self.assertIsInstance(f, pr.PasswordFailed)
        self.assertEqual(f.crv1.username, "cr1")
        self.assertTrue(f.crv1.echo and f.crv1.response_required)
        self.assertEqual(pr.dynamic_challenge_password(f.crv1, "8675309"), "CRV1::Om01u7Fh::8675309")

    def test_verification_failed_plain(self):
        f = pr.parse_realtime(">PASSWORD:Verification Failed: 'Auth'")
        self.assertEqual((f.kind, f.crv1), ("Auth", None))

    def test_auth_token_is_not_exposed(self):
        ev = pr.parse_realtime(">PASSWORD:Auth-Token:secretvalue")
        self.assertIsInstance(ev, pr.AuthToken)
        self.assertNotIn("secretvalue", repr(ev))

    def test_hold_need_ok_and_infomsg(self):
        self.assertEqual(pr.parse_realtime(">HOLD:Waiting for hold release:10").seconds, 10)
        n = pr.parse_realtime(">NEED-OK:Need 'token-insertion-request' confirmation MSG:Please insert your token")
        self.assertEqual((n.name, n.message), ("token-insertion-request", "Please insert your token"))
        w = pr.parse_realtime(">INFOMSG:WEB_AUTH::https://sso.example.com/a?b=1:2")
        self.assertEqual(w.url, "https://sso.example.com/a?b=1:2")
        c = pr.parse_realtime(">INFOMSG:CR_TEXT:E,R:Enter code")
        self.assertTrue(c.echo and c.response_required)
        self.assertEqual(c.text, "Enter code")

    def test_block_collection_and_interleaving(self):
        m = pr.ManagementProtocol()
        m.expect_block("state")
        self.assertEqual(m.feed_line("1700000000,CONNECTING,,,,,,"), [])
        mid = m.feed_line(">BYTECOUNT:1,2")
        self.assertIsInstance(mid[0], pr.ByteCountEvent)
        out = m.feed_line("END")
        self.assertIsInstance(out[0], pr.Block)
        self.assertEqual(out[0].lines, ["1700000000,CONNECTING,,,,,,"])
        self.assertIsInstance(m.feed_line("SUCCESS: ok")[0], pr.Success)
        self.assertIsInstance(m.feed_line("ERROR: nope")[0], pr.Error)

    def test_quote_escapes_and_rejects_newlines(self):
        self.assertEqual(pr.quote('a"b\\c'), '"a\\"b\\\\c"')
        with self.assertRaises(pr.CommandError):
            pr.quote("x\nsignal SIGTERM")

    def test_password_command_injection_is_impossible(self):
        cmd = pr.cmd_password("Auth", "x\nsignal SIGTERM")
        # falls back to the base64 multi-line form: no raw newline-separated command
        lines = cmd.split("\n")
        self.assertTrue(lines[0].startswith('password "Auth"'))
        self.assertEqual(lines[-1], "END")
        self.assertNotIn("signal SIGTERM", cmd)

    def test_long_password_uses_multiline(self):
        cmd = pr.cmd_password("Auth", "p" * 500)
        self.assertTrue(cmd.endswith("\nEND"))


class TokenizerTests(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(cs.parse_line("remote vpn.example.com 1194 udp"),
                         ["remote", "vpn.example.com", "1194", "udp"])

    def test_comments_only_at_token_start(self):
        self.assertEqual(cs.parse_line("verb 3 # comment"), ["verb", "3"])
        self.assertEqual(cs.parse_line("verb 3;x"), ["verb", "3;x"])
        self.assertEqual(cs.parse_line("; up /bin/true"), [])
        self.assertEqual(cs.parse_line("   # up /bin/true"), [])

    def test_quotes(self):
        self.assertEqual(cs.parse_line('up "/path with space/x.sh" a'), ["up", "/path with space/x.sh", "a"])
        self.assertEqual(cs.parse_line("up '/a\\b'"), ["up", "/a\\b"])
        # a quote in the middle of a token is literal, exactly like OpenVPN
        self.assertEqual(cs.parse_line('up"/bin/x"'), ['up"/bin/x"'])
        # a quoted token is terminated by the closing quote; the rest is a new token
        self.assertEqual(cs.parse_line('"abc"def'), ["abc", "def"])

    def test_backslashes(self):
        self.assertEqual(cs.parse_line(r"up a\ b"), ["up", "a b"])
        with self.assertRaises(cs.ConfigParseError):
            cs.parse_line(r"ca C:\keys\ca.crt")
        with self.assertRaises(cs.ConfigParseError):
            cs.parse_line('up "unterminated')

    def test_doubledash_and_inline(self):
        names = [d.name for d in cs.iter_directives("--client\n<ca>\nup /bin/true\n</ca>\n")]
        self.assertEqual(names, ["client", "ca"])  # block body is data, not options


class ScanTests(unittest.TestCase):
    BASE = "client\ndev tun\nremote vpn.example.com 443 tcp\n"

    def test_plain_profile_is_clean(self):
        r = cs.scan(self.BASE + "auth-user-pass\n")
        self.assertTrue(r.ok and not r.needs_consent)
        self.assertEqual((r.remotes[0].host, r.remotes[0].port, r.remotes[0].proto),
                         ("vpn.example.com", "443", "tcp"))
        self.assertTrue(r.needs_user_pass)

    def test_scripts_need_consent(self):
        r = cs.scan(self.BASE + "script-security 2\nup /etc/openvpn/update-resolv-conf\n")
        self.assertTrue(r.ok)
        self.assertEqual({f.directive for f in r.dangerous}, {"script-security", "up"})

    def test_double_dash_and_case_of_names(self):
        r = cs.scan(self.BASE + "--up /tmp/x\n")
        self.assertEqual([f.directive for f in r.dangerous], ["up"])

    def test_setenv_opt_injection(self):
        r = cs.scan(self.BASE + "setenv opt up /tmp/x\n")
        self.assertEqual([f.directive for f in r.dangerous], ["up"])
        r = cs.scan(self.BASE + "setenv opt management 127.0.0.1 7505\n")
        self.assertEqual([f.directive for f in r.blocked], ["management"])

    def test_inline_tag_named_like_an_option(self):
        r = cs.scan(self.BASE + "<up>\n/tmp/x\n</up>\n")
        self.assertEqual([f.directive for f in r.dangerous], ["up"])

    def test_connection_block_is_scanned(self):
        r = cs.scan("<connection>\nremote a.example.com\nup /tmp/x\n</connection>\n")
        self.assertEqual([f.directive for f in r.dangerous], ["up"])

    def test_blocked_directives(self):
        for line in ("management 127.0.0.1 7505", "log /tmp/x", "daemon", "config /etc/passwd",
                     "cd /", "writepid /etc/x", "status /tmp/x", "chroot /tmp", "server 10.8.0.0 255.255.255.0"):
            r = cs.scan(self.BASE + line + "\n")
            self.assertFalse(r.ok, line)

    def test_plugin_and_pkcs11_are_dangerous(self):
        for line in ("plugin /tmp/evil.so", "pkcs11-providers /tmp/evil.so", "tls-verify /tmp/x"):
            self.assertTrue(cs.scan(self.BASE + line + "\n").needs_consent, line)

    def test_dns_updown_variants(self):
        self.assertFalse(cs.scan(self.BASE + "dns-updown disable\n").needs_consent)
        self.assertTrue(cs.scan(self.BASE + "dns-updown /tmp/x\n").needs_consent)

    def test_overlong_line_is_rejected(self):
        # OpenVPN would split this line at 255 bytes: a hidden directive could follow
        evil = "# " + "A" * 250 + "up /tmp/x\n"
        r = cs.scan(self.BASE + evil)
        self.assertFalse(r.ok)
        self.assertTrue(r.errors)

    def test_overlong_line_inside_inline_block_is_rejected(self):
        evil = "<ca>\n" + "A" * 250 + "</ca>\nup /tmp/x\n</ca>\n"
        self.assertFalse(cs.scan(self.BASE + evil).ok)

    def test_unterminated_block_is_rejected(self):
        self.assertFalse(cs.scan(self.BASE + "<ca>\nabc\n").ok)

    def test_end_tag_matches_by_prefix_like_openvpn(self):
        # OpenVPN closes the block at the first line that *starts with* </ca>
        r = cs.scan("<ca>\nx\n</ca>up /tmp/x\nclient\n")
        self.assertTrue(r.ok)
        self.assertEqual([d.name for d in r.directives], ["ca", "client"])

    def test_bom_and_crlf(self):
        r = cs.scan("\ufeffclient\r\nup /tmp/x\r\n")
        self.assertEqual([f.directive for f in r.dangerous], ["up"])

    def test_file_refs(self):
        r = cs.scan("ca ca.crt\ncert /abs/client.crt\nkey client.key\ntls-auth ta.key 1\n"
                    "<tls-crypt>\nxx\n</tls-crypt>\nauth-user-pass creds.txt\n")
        self.assertEqual([(f.directive, f.path) for f in r.refs],
                         [("ca", "ca.crt"), ("cert", "/abs/client.crt"), ("key", "client.key"),
                          ("tls-auth", "ta.key"), ("auth-user-pass", "creds.txt")])

    def test_proto_and_port_defaults(self):
        r = cs.scan("client\nproto tcp\nport 443\nremote a.example.com\n")
        self.assertEqual((r.remotes[0].port, r.remotes[0].proto), ("443", "tcp"))

    def test_comment_out(self):
        out = cs.comment_out_lines("a\nlog /x\nb", {2})
        self.assertEqual(out.split("\n")[1], "# [disabled by OVPN Desktop] log /x")


if __name__ == "__main__":
    unittest.main()
