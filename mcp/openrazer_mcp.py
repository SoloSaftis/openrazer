#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""MCP server for OpenRazer: lets an AI assistant read and change Razer devices.

Speaks JSON-RPC over stdin and stdout, one message per line. It needs only
OpenRazer's Python library and talks to the running openrazer-daemon.
"""

import contextlib
import json
import re
import sys
import time

VERSION = "1.0.0"
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
KNOWN_MICE = {"0x009C": "Razer DeathAdder V2 X HyperSpeed"}
PAIR_WAIT = 20  # seconds
UNPAIR_WAIT = 5
EFFECTS = ("off", "spectrum", "wave", "static", "reactive", "breath", "ripple", "starlight")


class ToolError(Exception):
    """A problem to tell the assistant about."""


def get_devices():
    from openrazer.client import DaemonNotFound, DeviceManager
    try:
        return DeviceManager().devices
    except DaemonNotFound as e:
        raise ToolError("The OpenRazer daemon isn't running.") from e


def can(dev, *capabilities):
    return all(dev.has(c) for c in capabilities)


def can_pair(dev):
    return bool(dev._has_feature("razer.device.misc", ("setHyperPollingPair", "setHyperPollingUnpair", "getHyperPollingPairedDevices")))


def find(args, test, what):
    """The device meant by args["device"], or the only one that passes the test."""
    devices = get_devices()
    name = args.get("device")
    if name:
        devices = [d for d in devices if name.lower() in d.name.lower()]
        if not devices:
            raise ToolError(f"No device is called {name!r}. Use the devices tool to list them.")
    fitting = [d for d in devices if test(d)]
    if not fitting:
        raise ToolError(f"{devices[0].name if name else 'No connected device'} {'has no' if name else 'has'} {what}.")
    if len(fitting) > 1:
        raise ToolError("More than one device fits, name one: " + ", ".join(d.name for d in fitting))
    return fitting[0]


def usb_id(text):
    if not re.fullmatch(r"(0[xX])?[0-9a-fA-F]{4}", text) or int(text, 16) in (0, 0xFFFF):
        raise ToolError("The id must be four hexadecimal digits, such as 009C.")
    return f"0x{int(text, 16):04X}"


def paired(dev):
    """Ids of what is paired to the receiver, without the receiver's own keyboard."""
    own = f"0x{dev._pid:04X}"
    ids = [usb_id(str(i)) for i in dev._dbus_interfaces["device"].getHyperPollingPairedDevices()]
    return [i for i in ids if i != own]


def describe_paired(ids):
    return [{"id": i, "name": KNOWN_MICE.get(i, "unknown")} for i in ids]


def describe(dev):
    info = {"name": dev.name, "type": dev.type}

    def add(key, test, read):
        if test:
            try:
                info[key] = read()
            except Exception as e:  # one unreadable value shouldn't hide the rest
                info[key] = f"could not be read: {type(e).__name__}"

    add("firmware", can(dev, "firmware_version"), lambda: str(dev.firmware_version))
    add("battery_percent", can(dev, "battery"), lambda: dev.battery_level)
    add("charging", can(dev, "battery"), lambda: dev.is_charging)
    add("dpi", can(dev, "dpi"), lambda: list(dev.dpi))
    add("max_dpi", can(dev, "dpi"), lambda: dev.max_dpi)
    add("dpi_stages", can(dev, "dpi_stages"), lambda: {"active": dev.dpi_stages[0], "stages": [list(s) for s in dev.dpi_stages[1]]})
    add("poll_rate_hz", can(dev, "poll_rate"), lambda: dev.poll_rate)
    add("sleep_after_seconds", can(dev, "get_idle_time"), dev.get_idle_time if can(dev, "get_idle_time") else None)
    add("brightness_percent", can(dev, "brightness"), lambda: round(dev.brightness))
    add("effect", can(dev, "lighting_none"), lambda: str(dev.fx.effect))
    add("game_mode", can(dev, "game_mode_led"), lambda: bool(dev.game_mode_led))
    add("paired_to_its_receiver", can_pair(dev), lambda: describe_paired(paired(dev)))
    return info


def devices(_args):
    return {"devices": [describe(d) for d in get_devices()]}


def set_dpi(args):
    dev = find(args, lambda d: can(d, "dpi"), "a DPI setting")
    x, y = args["dpi"], args.get("dpi_y", args["dpi"])
    if max(x, y) > dev.max_dpi:
        raise ToolError(f"{dev.name} goes up to {dev.max_dpi} DPI.")
    if can(dev, "available_dpi"):
        if x not in dev.available_dpi:
            raise ToolError(f"{dev.name} has only these: {dev.available_dpi}")
        y = 0
    dev.dpi = (x, y)
    return {"device": dev.name, "dpi": list(dev.dpi)}


def set_poll_rate(args):
    dev = find(args, lambda d: can(d, "poll_rate"), "a poll rate setting")
    rates = dev.supported_poll_rates if can(dev, "supported_poll_rates") else [125, 500, 1000]
    if args["hz"] not in rates:
        raise ToolError(f"{dev.name} has only these: {rates}")
    dev.poll_rate = args["hz"]
    return {"device": dev.name, "poll_rate_hz": dev.poll_rate}


def set_sleep_time(args):
    dev = find(args, lambda d: can(d, "set_idle_time", "get_idle_time"), "a sleep setting")
    dev.set_idle_time(args["seconds"])
    return {"device": dev.name, "sleep_after_seconds": dev.get_idle_time()}


def set_brightness(args):
    dev = find(args, lambda d: can(d, "brightness"), "a brightness setting")
    dev.brightness = float(args["percent"])
    return {"device": dev.name, "brightness_percent": round(dev.brightness)}


def set_game_mode(args):
    dev = find(args, lambda d: can(d, "game_mode_led"), "a game mode")
    dev.game_mode_led = args["on"]
    return {"device": dev.name, "game_mode": bool(dev.game_mode_led)}


def set_effect(args):
    effect, colours = args["effect"], []
    for text in args.get("colours", []):
        if not re.fullmatch(r"#?[0-9a-fA-F]{6}", text):
            raise ToolError("A colour must look like #00FF00.")
        colours.append(tuple(bytes.fromhex(text.lstrip("#"))))
    counts = {"static": (1,), "reactive": (1,), "ripple": (0, 1), "breath": (0, 1, 2), "starlight": (0, 1, 2)}.get(effect, (0,))
    if len(colours) not in counts:
        raise ToolError(f"The effect {effect} takes {' or '.join(map(str, counts))} colours.")
    kind = {"off": "none", "breath": "breath_" + ("random", "single", "dual")[len(colours)],
            "starlight": "starlight_" + ("random", "single", "dual")[len(colours)],
            "ripple": "ripple" if colours else "ripple_random"}.get(effect, effect)
    dev = find(args, lambda d: can(d, "lighting_" + kind), f"the effect {effect} with {len(colours)} colours")
    values = [v for c in colours for v in c]
    if effect == "wave":
        values.append({"right": 1, "left": 2}[args.get("direction", "right")])
    elif effect in ("reactive", "starlight"):
        values.append({"fast": 1, "normal": 2, "slow": 3}[args.get("speed", "normal")])
    if getattr(dev.fx, kind)(*values) is False:
        raise ToolError(f"{dev.name} refused the effect.")
    return {"device": dev.name, "effect": str(dev.fx.effect)}


def receiver(args):
    return find(args, can_pair, "a receiver that can pair")


def wait_until(dev, done, seconds):
    """Read what is paired until done(ids) or the time is up."""
    ids, end = None, time.monotonic() + seconds
    while True:
        with contextlib.suppress(Exception):  # the receiver can be busy
            ids = paired(dev)
            if done(ids):
                return ids
        if time.monotonic() >= end:
            return ids
        time.sleep(0.5)


def pair_mouse(args):
    pid, dev = usb_id(args["id"]), receiver(args)
    if pid == f"0x{dev._pid:04X}":
        raise ToolError("That's the keyboard this receiver belongs to.")
    now = paired(dev)
    if pid in now:
        return {"receiver": dev.name, "paired": describe_paired(now), "note": "It was already paired."}
    if now and dev.type == "keyboard":
        raise ToolError(f"The receiver is full, it has {', '.join(now)}. Unpair that first, if the user agrees.")
    dev._dbus_interfaces["device"].setHyperPollingPair(pid)
    now = wait_until(dev, lambda ids: pid in ids, PAIR_WAIT)
    if pid not in (now or []):
        raise ToolError("It didn't pair. Ask the user to switch the mouse off and on, then try again.")
    return {"receiver": dev.name, "paired": describe_paired(now)}


def unpair_mouse(args):
    pid, dev = usb_id(args["id"]), receiver(args)
    if pid == f"0x{dev._pid:04X}":
        raise ToolError("That's the keyboard this receiver belongs to. It stays paired.")
    if not args["user_confirmed"]:
        raise ToolError("Ask the user first: the mouse stops working until it is paired again.")
    if pid not in paired(dev):
        raise ToolError(f"{pid} isn't paired to this receiver.")
    dev._dbus_interfaces["device"].setHyperPollingUnpair(pid)
    now = wait_until(dev, lambda ids: pid not in ids, UNPAIR_WAIT)
    if now is None or pid in now:
        raise ToolError("Couldn't confirm that it was unpaired. Use the devices tool to check.")
    return {"receiver": dev.name, "paired": describe_paired(now)}


DEVICE = {"type": "string", "description": "Part of the device's name. Only needed if more than one device has this setting."}
ID = {"type": "string", "description": "The mouse's USB product id, four hexadecimal digits, such as 009C."}


def tool(function, description, properties=None, required=(), read_only=False, destructive=False, device=True):
    properties = dict(properties or {}, **({"device": DEVICE} if device else {}))
    return function, {
        "name": function.__name__,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False},
        "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive, "idempotentHint": True, "openWorldHint": False},
    }


TOOLS = {spec["name"]: (function, spec) for function, spec in (
    tool(devices, "List the Razer devices with battery, DPI, poll rate, lighting and what is paired to a receiver. Start here.",
         read_only=True, device=False),
    tool(set_dpi, "Set a mouse's sensitivity.",
         {"dpi": {"type": "integer", "minimum": 100, "maximum": 50000},
          "dpi_y": {"type": "integer", "minimum": 100, "maximum": 50000, "description": "Vertical DPI, if it should differ."}}, ["dpi"]),
    tool(set_poll_rate, "Set how often a mouse reports its position, in Hz.", {"hz": {"type": "integer", "minimum": 125, "maximum": 8000}}, ["hz"]),
    tool(set_sleep_time, "Set after how many idle seconds a wireless device goes to sleep.",
         {"seconds": {"type": "integer", "minimum": 60, "maximum": 900}}, ["seconds"]),
    tool(set_brightness, "Set the brightness of the lighting.", {"percent": {"type": "integer", "minimum": 0, "maximum": 100}}, ["percent"]),
    tool(set_effect, "Set the lighting effect. static and reactive take 1 colour, ripple 0 or 1, breath and starlight 0 to 2; "
         "without a colour, those use random ones.",
         {"effect": {"type": "string", "enum": list(EFFECTS)},
          "colours": {"type": "array", "items": {"type": "string"}, "description": "Such as #00FF00."},
          "direction": {"type": "string", "enum": ["left", "right"], "description": "For wave."},
          "speed": {"type": "string", "enum": ["fast", "normal", "slow"], "description": "For reactive and starlight."}}, ["effect"]),
    tool(set_game_mode, "Turn a keyboard's game mode on or off. It blocks the Windows key.", {"on": {"type": "boolean"}}, ["on"]),
    tool(pair_mouse, f"Pair a mouse to a receiver. The mouse must be on. Takes up to {PAIR_WAIT} seconds.", {"id": ID}, ["id"]),
    tool(unpair_mouse, "Unpair a mouse from a receiver. The mouse STOPS WORKING until it is paired again, so ask the user first.",
         {"id": ID, "user_confirmed": {"type": "boolean", "description": "True only if the user agreed to unpair this mouse."}},
         ["id", "user_confirmed"], destructive=True),
)}


def check(args, schema):
    if not isinstance(args, dict):
        raise ToolError("The arguments must be an object.")
    for name in schema["required"]:
        if name not in args:
            raise ToolError(f"{name} is missing.")
    types = {"string": str, "integer": int, "boolean": bool, "array": list}
    for name, value in args.items():
        rule = schema["properties"].get(name)
        if rule is None:
            raise ToolError(f"Unknown argument {name}.")
        if not isinstance(value, types[rule["type"]]) or (rule["type"] == "integer" and isinstance(value, bool)):
            raise ToolError(f"{name} must be of the type {rule['type']}.")
        if "enum" in rule and value not in rule["enum"]:
            raise ToolError(f"{name} must be one of {', '.join(rule['enum'])}.")
        if "minimum" in rule and not rule["minimum"] <= value <= rule["maximum"]:
            raise ToolError(f"{name} must be from {rule['minimum']} to {rule['maximum']}.")
        if rule["type"] == "array" and not all(isinstance(v, str) for v in value):
            raise ToolError(f"{name} must hold only strings.")


def call(params):
    name = params.get("name")
    if name not in TOOLS:
        raise KeyError(name)
    function, spec = TOOLS[name]
    try:
        args = params.get("arguments") or {}
        check(args, spec["inputSchema"])
        with contextlib.redirect_stdout(sys.stderr):  # stdout carries only the protocol
            result = function(args)
    except ToolError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except Exception as e:
        print(f"{name}: {e!r}", file=sys.stderr)
        return {"content": [{"type": "text", "text": f"OpenRazer gave an error ({type(e).__name__}). The server's log has more."}], "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "structuredContent": result, "isError": False}


def answer(message):
    """The reply to one message, or None if it doesn't want one."""
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        if isinstance(message, dict) and ("result" in message or "error" in message):
            return None
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in message:
        return None
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    method, params = message["method"], message.get("params") or {}
    if not isinstance(params, dict):
        return dict(reply, error={"code": -32602, "message": "Invalid params"})
    if method == "initialize":
        asked = params.get("protocolVersion")
        return dict(reply, result={
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "openrazer", "version": VERSION},
            "instructions": "Reads and changes Razer devices through OpenRazer. Start with devices. "
                            "Never unpair a mouse unless the user agreed: it may be the one they are using."})
    if method == "ping":
        return dict(reply, result={})
    if method == "tools/list":
        return dict(reply, result={"tools": [spec for _, spec in TOOLS.values()]})
    if method == "tools/call":
        try:
            return dict(reply, result=call(params))
        except (KeyError, TypeError):
            return dict(reply, error={"code": -32602, "message": "Unknown tool"})
    return dict(reply, error={"code": -32601, "message": "Method not found"})


def main():
    out = sys.stdout
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            reply = answer(json.loads(line))
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=False), file=out, flush=True)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt, BrokenPipeError):
        main()
