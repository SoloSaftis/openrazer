# SPDX-License-Identifier: GPL-2.0-or-later
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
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
        self.service = types.SimpleNamespace(devices=self.all, daemon_version="3", turn_off_on_screensaver=False, sync_effects=False)
        m.key_colours.clear()
        for p in (mock.patch.object(m, "manager", lambda: self.service), mock.patch.object(m, "PAIR_WAIT", 0.1), mock.patch.object(m, "UNPAIR_WAIT", 0.1), mock.patch.object(m.time, "sleep")):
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
        self.assert_refused("has effect", "set_effect", effect="reactive", colours=["#010203"])

    def test_dpi_stages(self):
        self.mouse._caps.append("dpi_stages")
        self.mouse.dpi_stages = (1, [])
        self.run_tool("set_dpi_stages", stages=[400, 1600], active=2)
        self.assertEqual(self.mouse.dpi_stages, (2, [(400, 400), (1600, 1600)]))
        for args in ({"stages": []}, {"stages": [400] * 6}, {"stages": [99999]}, {"stages": ["400"]}, {"stages": [True]}, {"stages": [400], "active": 2}):
            with self.subTest(args):
                self.assertTrue(self.run_tool("set_dpi_stages", **args)[0])

    def test_zones(self):
        logo = Fx()
        self.keyboard.fx.__dict__["misc"] = types.SimpleNamespace(logo=logo)
        self.keyboard._caps += ["lighting_logo", "lighting_logo_static", "lighting_logo_brightness"]
        self.run_tool("set_effect", effect="static", colours=["#010203"], zone="logo")
        self.assertEqual(logo.last, ("static", (1, 2, 3)))
        self.run_tool("set_brightness", percent=20, zone="logo")
        self.assertEqual((logo.brightness, self.keyboard.brightness), (20.0, 75.0))
        self.assert_refused("has effect", "set_effect", effect="static", colours=["#010203"], zone="left")

    def test_key_colours(self):
        matrix = {}
        self.keyboard._caps.append("lighting_led_matrix")
        self.keyboard.fx.__dict__["advanced"] = types.SimpleNamespace(rows=6, cols=17, matrix=matrix, draw=lambda: None)
        lit = lambda: {k: v for k, v in matrix.items() if any(v)}
        with mock.patch.object(m, "key_position", lambda _d, name: {"W": (2, 2), "FAR": (5, 17)}[name]):
            self.run_tool("set_key_colours", keys={"W": "#FF0000"})
            self.assertEqual(lit(), {(2, 2): (255, 0, 0)})
            self.run_tool("set_key_colours", cells=[{"row": 0, "column": 16, "colour": "#0000FF"}], keep=True)
            self.assertEqual(lit(), {(2, 2): (255, 0, 0), (0, 16): (0, 0, 255)})
            self.assertEqual(self.run_tool("set_key_colours", others="#000001", keys={"W": "#FF0000"})[1]["lit"], 102)
            before = dict(matrix)
            self.assert_refused("isn't on", "set_key_colours", keys={"FAR": "#FF0000"})
            for cells in ([{"row": 6, "column": 0, "colour": "#FF0000"}], [{"row": -1, "column": 0, "colour": "#FF0000"}], [{"row": 0}], [[0, 0]],
                          [{"row": 0, "column": True, "colour": "#FF0000"}], [{"row": 0, "column": 0, "colour": 5}]):
                with self.subTest(cells):
                    self.assertTrue(self.run_tool("set_key_colours", cells=cells)[0])
            self.assertEqual(matrix, before)

    def test_running_a_command_needs_the_users_word(self):
        fake = mock.MagicMock()
        fake.get_macros.return_value = {}
        self.keyboard.macro = fake
        self.keyboard._caps.append("macro_logic")
        with mock.patch.dict(sys.modules, {"openrazer_daemon": types.SimpleNamespace(keyboard=types.SimpleNamespace(KEY_MAPPING={"F5": (0, 0), "A": (1, 1)}))}):
            for args in ({"command": "ls"}, {"command": "ls", "user_confirmed": False}, {"url": "file:///etc"}, {"url": "-x"}, {"press": []}, {"press": ["A+NO"]},
                         {}, {"url": "https://a.b", "press": ["A"]}):
                with self.subTest(args):
                    self.assertTrue(self.run_tool("add_macro", key="F5", **args)[0])
            self.assertTrue(self.run_tool("add_macro", key="NO", press=["A"])[0])
            fake.add_macro.assert_not_called()
            self.assertIsNone(self.run_tool("add_macro", key="f5", command="ls", user_confirmed=True)[0])
            fake.create_script_macro_item.assert_called_once_with("ls")

    def test_call_function(self):
        self.mouse._dbus = mock.MagicMock()
        self.mouse._dbus.Introspect.return_value = """<node><interface name="org.other"><method name="hidden"/></interface>
            <interface name="razer.device.misc"><method name="getSerial"/><method name="setHyperPollingUnpair"/>
            <method name="setMode"><arg direction="in" type="y"/><arg direction="in" type="y"/><arg direction="out" type="b"/></method></interface></node>"""
        listed = self.run_tool("functions", device="mouse")[1]["functions"]
        self.assertEqual(listed, {"razer.device.misc": {"setMode": {"takes": "yy", "returns": "b"}}})
        for name in ("getSerial", "setHyperPollingUnpair", "addMacro", "hidden", "nothing"):
            self.assertTrue(self.run_tool("call_function", device="mouse", function=name)[0])
        self.mouse._dbus.get_dbus_method.assert_not_called()
        self.assertIsNone(self.run_tool("call_function", device="mouse", function="setMode", arguments=[3, 0])[0])
        self.mouse._dbus.get_dbus_method.assert_called_once_with("setMode", "razer.device.misc")
        self.mouse._dbus.get_dbus_method.return_value.assert_called_once_with(3, 0, signature="yy")

    def test_service(self):
        self.run_tool("set_service_options", sync_effects=True)
        self.assertEqual((self.service.sync_effects, self.service.turn_off_on_screensaver), (True, False))
        self.assert_refused("at least one", "set_service_options")
        with mock.patch.object(m.subprocess, "run", return_value=types.SimpleNamespace(returncode=0)) as run:
            self.assertEqual(len(self.run_tool("restart_service")[1]["devices"]), 2)
        self.assertEqual(run.call_args[0][0], ["systemctl", "--user", "restart", "openrazer-daemon.service"])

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
        with mock.patch.object(m, "manager", side_effect=RuntimeError("/private/path")), mock.patch("sys.stderr"):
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
        self.assertEqual(len(tools), 20)
        self.assertEqual([n for n, t in tools.items() if t["annotations"]["destructiveHint"]],
                         ["add_macro", "delete_macro", "restart_service", "call_function", "unpair_mouse"])
        self.assertEqual([n for n, t in tools.items() if t["annotations"]["readOnlyHint"]], ["devices", "macros", "functions"])


class HttpTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.env = dict(os.environ, XDG_CONFIG_HOME=folder.name)
        self.token = json.loads(subprocess.run([sys.executable, m.__file__, "--show-address"], env=self.env, capture_output=True, text=True, check=True).stdout)["token"]
        self.token_file = os.path.join(folder.name, "openrazer", "mcp-token")
        self.server = subprocess.Popen([sys.executable, m.__file__, "--http", "--port", "0"], env=self.env, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.server.stderr.close)
        self.addCleanup(self.server.wait)
        self.addCleanup(self.server.kill)
        self.port = int(self.server.stderr.readline().split(":")[2].split("/")[0])

    def ask(self, body='{"jsonrpc":"2.0","id":1,"method":"ping"}', method="POST", path="/mcp", connection=None, **headers):
        c = connection or http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Authorization": f"Bearer {self.token}", **{k.replace("_", "-"): v for k, v in headers.items()}}
        c.request(method, path, body, {k: v for k, v in headers.items() if v is not None})
        r = c.getresponse()
        text = r.read()
        if connection is None:
            c.close()
        return r.status, json.loads(text) if r.headers.get("Content-Type") == "application/json" else None

    def test_talks(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(c.close)
        self.assertEqual(self.ask(connection=c), (200, {"jsonrpc": "2.0", "id": 1, "result": {}}))
        self.assertEqual(self.ask('{"jsonrpc":"2.0","method":"notifications/initialized"}', connection=c), (202, None))
        status, r = self.ask('{"jsonrpc":"2.0","id":2,"method":"tools/list"}', connection=c, Origin=f"http://localhost:{self.port}")
        self.assertEqual((status, len(r["result"]["tools"])), (200, 20))

    def test_keeps_others_out(self):
        for status, change in ((401, {"Authorization": None}), (401, {"Authorization": "Bearer wrong"}), (401, {"Authorization": "Bearer \u00e6"}), (401, {"Authorization": ""}),
                               (403, {"Origin": "https://example.org"}), (403, {"Origin": "null"}), (403, {"Host": "example.org"}),
                               (404, {"path": "/"}), (405, {"method": "GET"}), (405, {"method": "DELETE"}), (501, {"method": "PUT"}),
                               (400, {"body": "nonsense"}), (400, {"body": "[" * 100000}), (413, {"Content_Length": "99999999"}), (411, {"Content_Length": "x"})):
            with self.subTest(change):
                self.assertEqual(self.ask(**change)[0], status)
        self.assertEqual(self.ask()[0], 200)
        self.assertEqual(os.stat(self.token_file).st_mode & 0o777, 0o600)

    def test_only_this_computer(self):
        with open(f"/proc/{self.server.pid}/net/tcp", encoding="ascii") as f:
            listening = [line.split()[1] for line in f if line.split()[3] == "0A"]
        self.assertEqual([a for a in listening if a.endswith(f":{self.port:04X}")], [f"0100007F:{self.port:04X}"])

    def test_waiting_client_blocks_nobody(self):
        idle = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        idle.connect()
        self.addCleanup(idle.close)
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.ask()[0])) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results, [200] * 20)

    def test_port_in_use(self):
        done = subprocess.run([sys.executable, m.__file__, "--http", "--port", str(self.port)], env=self.env, capture_output=True, text=True, timeout=10, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("can't be used", done.stderr)


if __name__ == "__main__":
    unittest.main()
