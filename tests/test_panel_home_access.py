"""Core-A home-network access stays on loopback. No real ssh and no network.

The panel host is localhost only. The reverse tunnel is not configured to
listen on a public address. Turning that access off is one documented command.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PANEL = os.path.join(ROOT, "panel.py")
SCRIPT = os.path.join(ROOT, "scripts", "panel-core-a-tunnel.sh")
README = os.path.join(ROOT, "README.md")
OFF = "scripts/panel-core-a-tunnel.sh off"
LOGIN = "A login goes back on before the panel is ever exposed beyond the home network."


def _quad(*parts):
    return ".".join(str(part) for part in parts)


LOOPBACK = _quad(127, 0, 0, 1)
WILDCARD_V4 = _quad(0, 0, 0, 0)


def _assign(text, name):
    found = re.findall(r"^%s=(.+?)\s*$" % re.escape(name), text, re.M)
    if len(found) != 1:
        raise AssertionError("%s should be assigned once, found %s" % (name, found))
    value = found[0]
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value


class PanelHomeAccess(unittest.TestCase):
    def test_panel_host_is_localhost_only(self):
        with open(PANEL, encoding="utf-8") as handle:
            text = handle.read()
        hosts = re.findall(r'^HOST = "([^"]*)"', text, re.M)
        ports = re.findall(r"^PORT = (\d+)", text, re.M)
        self.assertEqual(hosts, ["localhost"])
        self.assertEqual(ports, ["8941"])
        sys.path.insert(0, ROOT)
        import panel
        self.assertEqual(panel.HOST, "localhost")
        self.assertEqual(panel.PORT, 8941)
        self.assertNotEqual(panel.HOST, WILDCARD_V4)
        self.assertNotIn("::", panel.HOST)
        self.assertNotIn("*", panel.HOST)
        self.assertNotIn("tailscale", panel.HOST)

    def test_tunnel_is_not_a_public_listener(self):
        with open(SCRIPT, encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(_assign(text, "SSH_TARGET"), "core-a-vlan")
        self.assertEqual(_assign(text, "GATEWAY_PORTS"), "no")
        self.assertEqual(_assign(text, "EXIT_ON_FORWARD_FAILURE"), "yes")
        forward = _assign(text, "REMOTE_FORWARD")
        self.assertEqual(forward, "%s:8941:%s:8941" % (LOOPBACK, LOOPBACK))
        self.assertNotIn(WILDCARD_V4, text)
        self.assertNotIn("::", text)
        self.assertNotIn("tailscale", text)
        self.assertNotIn("GatewayPorts=yes", text)
        self.assertNotIn("GATEWAY_PORTS=yes", text)
        self.assertNotIn("ClearAllForwardings=yes", text)
        self.assertNotIn("clientspecified", text)
        self.assertNotRegex(text, r"(?m)^REMOTE_FORWARD=:")
        self.assertNotRegex(text, r"-R\s+(\*|:)")
        addresses = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text)
        self.assertTrue(addresses)
        self.assertTrue(all(address == LOOPBACK for address in addresses))
        self.assertIn('-R "$REMOTE_FORWARD"', text)
        self.assertIn('-o "GatewayPorts=${GATEWAY_PORTS}"', text)
        self.assertIn('-o "ExitOnForwardFailure=${EXIT_ON_FORWARD_FAILURE}"', text)
        self.assertNotIn("PasswordAuthentication=yes", text)

    def test_off_command_is_the_one_documented_command(self):
        with open(SCRIPT, encoding="utf-8") as handle:
            script = handle.read()
        with open(README, encoding="utf-8") as handle:
            readme = handle.read()
        self.assertEqual(_assign(script, "OFF_COMMAND"), OFF)
        self.assertEqual(script.count(OFF), 1)
        self.assertEqual(readme.count(OFF), 1)
        self.assertIn("\n    off) off ;;\n", script)
        self.assertEqual(readme.count(LOGIN), 1)
        self.assertNotIn("GatewayPorts=yes", readme)
        self.assertNotIn(WILDCARD_V4, readme)
        off_body = script.split("off() {", 1)[1].split("\non() {", 1)[0]
        self.assertNotIn("-R", off_body)
        self.assertIn('-O exit', off_body)


if __name__ == "__main__":
    unittest.main()
