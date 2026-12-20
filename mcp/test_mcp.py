# SPDX-License-Identifier: GPL-2.0-or-later
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import openrazer_mcp as m


class Receiver:
    """The keyboard's receiver, with one slot for a mouse."""

    def __init__(self, mouse="0x009C", works=True):
        self.mouse, self.works, self.sent = mouse, works, []

    def getHyperPollingPairedDevices(self):
        return [i for i in (self.mouse, "0x0296") if i]

    def setHyperPollingPair(self, pid):
        self.sent.append(("pair", pid))
        if self.works:
            self.mouse = pid

    def setHyperPollingUnpair(self, pid):
        self.sent.append(("unpair", pid))
        self.mouse = None


class Fx:
    effect = "spectrum"

    def __getattr__(self, name):
        def run(*values):
            self.__dict__["last"], self.__dict__["effect"] = (name, values), name
            return True
        return run


class Device:
    def __init__(self, name, kind, pid, capabilities, receiver=None, **values):
        self.name, self.type, self._pid, self._caps, self.fx = name, kind, pid, capabilities, Fx()
        self._dbus_interfaces = {"device": receiver}
        self.serial = "SECRET123"
        self.__dict__.update(values)

    def has(self, capability):
        return capability in self._caps

    def _has_feature(self, _interface, _methods):
        return self._dbus_interfaces["device"] is not None


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.receiver = Receiver()
        lighting = ["lighting_" + e for e in ("none", "wave", "static", "breath_dual", "breath_random", "starlight_single", "ripple", "ripple_random")]
        self.keyboard = Device("Razer Keyboard", "keyboard", 0x0296, ["brightness", "game_mode_led"] + lighting, self.receiver,
                               brightness=75.0, game_mode_led=False)
        self.mouse = Device("Razer Mouse", "mouse", 0x009C, ["dpi", "poll_rate"], dpi=(1600, 1600), max_dpi=14000, poll_rate=1000)
        self.all = [self.keyboard, self.mouse]
        for p in (mock.patch.object(m, "get_devices", lambda: self.all), mock.patch.object(m, "PAIR_WAIT", 0.1), mock.patch.object(m, "UNPAIR_WAIT", 0.1), mock.patch.object(m.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def run_tool(self, name, **args):
        r = m.call({"name": name, "arguments": args})
        return (r["content"][0]["text"], None) if r["isError"] else (None, r["structuredContent"])

    def assert_refused(self, part, name, **args):
        error, _ = self.run_tool(name, **args)
        self.assertIn(part, error or "(not refused)")

    def test_devices(self):
        _, r = self.run_tool("devices")
        self.assertEqual(r["devices"][1]["dpi"], [1600, 1600])
        self.assertEqual(r["devices"][0]["paired_to_its_receiver"], [{"id": "0x009C", "name": "Razer DeathAdder V2 X HyperSpeed"}])
        self.assertNotIn("SECRET123", json.dumps(r))

    def test_unreadable_value_keeps_the_rest(self):
        with mock.patch.object(Device, "poll_rate", mock.PropertyMock(side_effect=OSError), create=True):
            _, r = self.run_tool("devices")
        self.assertIn("could not be read", r["devices"][1]["poll_rate_hz"])
        self.assertEqual(r["devices"][1]["dpi"], [1600, 1600])

    def test_mouse_settings(self):
        self.run_tool("set_dpi", dpi=800)
        self.assertEqual(self.mouse.dpi, (800, 800))
        self.run_tool("set_dpi", dpi=800, dpi_y=400)
        self.assertEqual(self.mouse.dpi, (800, 400))
        self.assert_refused("up to 14000", "set_dpi", dpi=20000)
        self.assert_refused("only these", "set_poll_rate", hz=333)
        self.run_tool("set_poll_rate", hz=500)
        self.assertEqual(self.mouse.poll_rate, 500)

    def test_arguments(self):
        for args in ({}, {"dpi": "800"}, {"dpi": True}, {"dpi": 1}, {"dpi": 800, "x": 1}):
            with self.subTest(args):
                self.assertTrue(self.run_tool("set_dpi", **args)[0])
        self.assertEqual(self.mouse.dpi, (1600, 1600))

    def test_choosing_a_device(self):
        self.assert_refused("No device is called", "set_dpi", dpi=800, device="webcam")
        self.assert_refused("has no", "set_dpi", dpi=800, device="keyboard")
        self.all.append(Device("Razer Other", "mouse", 1, ["dpi"], dpi=(1, 1), max_dpi=9000))
        self.assert_refused("More than one", "set_dpi", dpi=800)
        self.run_tool("set_dpi", dpi=800, device="other")
        self.assertEqual((self.mouse.dpi, self.all[2].dpi), ((1600, 1600), (800, 800)))

    def test_effects(self):
        for args, sent in (({"effect": "off"}, ("none", ())), ({"effect": "wave", "direction": "left"}, ("wave", (2,))),
                           ({"effect": "static", "colours": ["#00FF10"]}, ("static", (0, 255, 16))),
                           ({"effect": "breath", "colours": ["#010203", "040506"]}, ("breath_dual", (1, 2, 3, 4, 5, 6))),
                           ({"effect": "breath"}, ("breath_random", ())), ({"effect": "ripple"}, ("ripple_random", ())),
                           ({"effect": "starlight", "colours": ["#010203"], "speed": "slow"}, ("starlight_single", (1, 2, 3, 3)))):
            with self.subTest(args):
                self.assertIsNone(self.run_tool("set_effect", **args)[0])
                self.assertEqual(self.keyboard.fx.last, sent)
        self.assert_refused("takes 1", "set_effect", effect="static")
        self.assert_refused("look like", "set_effect", effect="static", colours=["green"])
        self.assert_refused("has the effect", "set_effect", effect="reactive", colours=["#010203"])

    def test_unpair_needs_the_users_word(self):
        self.assert_refused("missing", "unpair_mouse", id="009C")
        self.assert_refused("Ask the user", "unpair_mouse", id="009C", user_confirmed=False)
        self.assert_refused("stays paired", "unpair_mouse", id="0296", user_confirmed=True)
        self.assert_refused("isn't paired", "unpair_mouse", id="00CD", user_confirmed=True)
        self.assertEqual(self.receiver.sent, [])
        self.assertEqual(self.run_tool("unpair_mouse", id="009c", user_confirmed=True)[1]["paired"], [])
        self.assertEqual(self.receiver.sent, [("unpair", "0x009C")])

    def test_pair(self):
        self.assert_refused("full", "pair_mouse", id="00CD")
        self.assertIn("already", self.run_tool("pair_mouse", id="009C")[1]["note"])
        for bad in ("", "9C", "0x0000", "FFFF", "00CD\n", "zzzz"):
            self.assert_refused("four hexadecimal", "pair_mouse", id=bad)
        self.assertEqual(self.receiver.sent, [])
        self.receiver.mouse = None
        self.assert_refused("belongs to", "pair_mouse", id="0296")
        self.assertEqual(self.run_tool("pair_mouse", id="0x009C")[1]["paired"][0]["id"], "0x009C")
        self.receiver.mouse, self.receiver.works = None, False
        self.assert_refused("didn't pair", "pair_mouse", id="009C")

    def test_unpair_waits_for_the_receiver(self):
        answers = [["0x009C"], ["0x009C"], OSError(), []]
        with mock.patch.object(m, "paired", side_effect=answers):
            self.assertEqual(self.run_tool("unpair_mouse", id="009C", user_confirmed=True)[1]["paired"], [])
        with mock.patch.object(m, "paired", return_value=["0x009C"]):
            self.assert_refused("Couldn't confirm", "unpair_mouse", id="009C", user_confirmed=True)

    def test_unexpected_error_is_not_fatal(self):
        with mock.patch.object(m, "get_devices", side_effect=RuntimeError("/private/path")), mock.patch("sys.stderr"):
            error, _ = self.run_tool("devices")
        self.assertIn("RuntimeError", error)
        self.assertNotIn("/private/path", error)


class ProtocolTest(unittest.TestCase):
    def test_over_stdio(self):
        lines = ['{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}',
                 '{"jsonrpc":"2.0","method":"notifications/initialized"}', 'not json', '', '[]',
                 '{"jsonrpc":"2.0","id":"a","method":"ping"}', '{"jsonrpc":"2.0","id":2,"method":"tools/list"}',
                 '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"nothing"}}',
                 '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"set_dpi","arguments":[1]}}',
                 '{"jsonrpc":"2.0","id":5,"method":"other"}', '{"jsonrpc":"2.0","id":6,"method":"initialize","params":{"protocolVersion":"1999"}}']
        out = subprocess.run([sys.executable, m.__file__], input="\n".join(lines) + "\n", capture_output=True, text=True, timeout=20, check=True).stdout
        r = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([x["id"] for x in r], [1, None, None, "a", 2, 3, 4, 5, 6])
        self.assertEqual(r[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([r[i]["error"]["code"] for i in (1, 2, 5, 7)], [-32700, -32600, -32602, -32601])
        self.assertTrue(r[6]["result"]["isError"])
        self.assertEqual(r[8]["result"]["protocolVersion"], m.PROTOCOLS[0])
        tools = {t["name"]: t for t in r[4]["result"]["tools"]}
        self.assertEqual(len(tools), 9)
        self.assertEqual([n for n, t in tools.items() if t["annotations"]["destructiveHint"]], ["unpair_mouse"])
        self.assertEqual([n for n, t in tools.items() if t["annotations"]["readOnlyHint"]], ["devices"])


if __name__ == "__main__":
    unittest.main()
