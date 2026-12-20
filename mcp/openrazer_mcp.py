#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""MCP server for OpenRazer: lets an AI assistant read and change Razer devices.

Speaks JSON-RPC over stdin and stdout, one message per line, or with --http
over a password-protected address that only this computer can reach. It needs
only OpenRazer's Python library and talks to the running openrazer-daemon.
"""

import argparse
import contextlib
import hmac
import http.server
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET

VERSION = "1.2.0"
PORT = 47296
MAX_BODY = 1 << 20
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
KNOWN_MICE = {"0x009C": "Razer DeathAdder V2 X HyperSpeed"}
PAIR_WAIT = 20  # seconds
UNPAIR_WAIT = 5
EFFECTS = ("off", "on", "spectrum", "wave", "wheel", "static", "blinking", "pulsate", "reactive", "breath", "ripple", "starlight")
ZONES = ("logo", "scroll_wheel", "left", "right", "charging", "fast_charging", "fully_charged", "backlight")
# Functions call_function leaves alone, and why
KEPT_OUT = {"getSerial": "Serial numbers stay private.",
            "addMacro": "Use add_macro.",
            "setHyperPollingPair": "Use pair_mouse.",
            "setHyperPollingUnpair": "Use unpair_mouse."}
key_colours = {}  # by device name: the colours set with set_key_colours


class ToolError(Exception):
    """A problem to tell the assistant about."""


def manager():
    from openrazer.client import DaemonNotFound, DeviceManager
    try:
        return DeviceManager()
    except DaemonNotFound as e:
        raise ToolError("The OpenRazer daemon isn't running.") from e


def get_devices():
    return manager().devices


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


def zone_capability(zone):
    return "lighting_" + ("scroll" if zone == "scroll_wheel" else zone)


def zones(dev):
    return [z for z in ZONES if can(dev, zone_capability(z))]


SCROLL = ("scroll_mode", "scroll_acceleration", "scroll_smart_reel")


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
    add("zones", zones(dev), lambda: zones(dev))
    add("key_grid", can(dev, "lighting_led_matrix"), lambda: {"rows": dev.fx.advanced.rows, "columns": dev.fx.advanced.cols})
    add("low_battery_warning_percent", can(dev, "get_low_battery_threshold"), lambda: dev.get_low_battery_threshold())
    for key in SCROLL:
        add(key, can(dev, key), lambda key=key: int(getattr(dev, key)))
    add("game_mode", can(dev, "game_mode_led"), lambda: bool(dev.game_mode_led))
    add("paired_to_its_receiver", can_pair(dev), lambda: describe_paired(paired(dev)))
    return info


def devices(_args):
    service = manager()
    return {"devices": [describe(d) for d in service.devices], "service": describe_service(service)}


def describe_service(service):
    return {"version": str(service.daemon_version), "lights_off_with_screensaver": bool(service.turn_off_on_screensaver),
            "sync_effects": bool(service.sync_effects)}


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


def set_dpi_stages(args):
    dev = find(args, lambda d: can(d, "dpi_stages"), "DPI stages")
    stages, active = args["stages"], args.get("active", 1)
    if not 1 <= len(stages) <= 5 or not all(100 <= s <= dev.max_dpi for s in stages):
        raise ToolError(f"Give 1 to 5 stages, each from 100 to {dev.max_dpi}.")
    if active > len(stages):
        raise ToolError("The active stage must be one of the stages.")
    dev.dpi_stages = (active, [(s, s) for s in stages])
    return {"device": dev.name, "active": dev.dpi_stages[0], "stages": [list(s) for s in dev.dpi_stages[1]]}


def set_scroll_wheel(args):
    wanted = {k: args[k] for k in SCROLL if k in args}
    if not wanted:
        raise ToolError("Give at least one setting.")
    dev = find(args, lambda d: can(d, *wanted), "these scroll wheel settings")
    for key, value in wanted.items():
        setattr(dev, key, int(value == "free_spin") if key == "scroll_mode" else value)
    return {"device": dev.name, **{k: int(getattr(dev, k)) for k in wanted}}


def set_low_battery_warning(args):
    dev = find(args, lambda d: can(d, "set_low_battery_threshold", "get_low_battery_threshold"), "a low battery warning")
    dev.set_low_battery_threshold(args["percent"])
    return {"device": dev.name, "low_battery_warning_percent": dev.get_low_battery_threshold()}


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
    zone = args.get("zone")
    needed = zone_capability(zone) + "_brightness" if zone else "brightness"
    dev = find(args, lambda d: can(d, needed), f"a brightness setting{' for ' + zone if zone else ''}")
    part = getattr(dev.fx.misc, zone) if zone else dev
    part.brightness = float(args["percent"])
    return {"device": dev.name, "brightness_percent": round(part.brightness)}


def set_game_mode(args):
    dev = find(args, lambda d: can(d, "game_mode_led"), "a game mode")
    dev.game_mode_led = args["on"]
    return {"device": dev.name, "game_mode": bool(dev.game_mode_led)}


def colour(text):
    if not isinstance(text, str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}", text):
        raise ToolError("A colour must look like #00FF00.")
    return tuple(bytes.fromhex(text.lstrip("#")))


def set_effect(args):
    effect, zone, colours = args["effect"], args.get("zone"), [colour(c) for c in args.get("colours", [])]
    counts = {"static": (1,), "blinking": (1,), "pulsate": (1,), "reactive": (1,), "ripple": (0, 1),
              "breath": (0, 1, 2) if zone else (0, 1, 2, 3), "starlight": (0, 1, 2)}.get(effect, (0,))
    if len(colours) not in counts:
        raise ToolError(f"The effect {effect} takes {' or '.join(map(str, counts))} colours.")
    kind = {"off": "none", "breath": "breath_" + ("random", "single", "dual", "triple")[len(colours)],
            "starlight": "starlight_" + ("random", "single", "dual", "")[len(colours)],
            "ripple": "ripple" if colours else "ripple_random"}.get(effect, effect)
    needed = f"{zone_capability(zone)}_{kind}" if zone else "lighting_" + kind

    def test(d):
        return can(d, needed) and hasattr(getattr(d.fx.misc, zone) if zone else d.fx, kind)

    dev = find(args, test, f"effect {effect} with {len(colours)} colours{' for ' + zone if zone else ''}")
    fx = getattr(dev.fx.misc, zone) if zone else dev.fx
    values = [v for c in colours for v in c]
    if effect in ("wave", "wheel"):
        values.append({"right": 1, "left": 2}[args.get("direction", "right")])
    elif effect in ("reactive", "starlight"):
        values.append({"fast": 1, "normal": 2, "slow": 3}[args.get("speed", "normal")])
    if getattr(fx, kind)(*values) is False:
        raise ToolError(f"{dev.name} refused the effect.")
    return {"device": dev.name, "effect": str(fx.effect)}


def key_position(dev, name):
    """Row and column of a key, as OpenRazer's own map has it."""
    from openrazer_daemon import keyboard
    name = name.upper()
    if name not in keyboard.KEY_MAPPING:
        raise ToolError(f"No key is called {name}. Some names: ESC, F1, 1, Q, SPACE, RETURN, LEFTSHIFT, UPARROW. Or use cells.")
    row, column = keyboard.KEY_MAPPING[name]
    if dev.fx.advanced.cols == 17:
        column -= 1  # the map has a column of macro keys first, which a keyboard of this size lacks
    return row, column


def set_key_colours(args):
    dev = find(args, lambda d: can(d, "lighting_led_matrix") and d.fx.advanced, "lights that can be set one by one")
    rows, columns = dev.fx.advanced.rows, dev.fx.advanced.cols
    new = {key_position(dev, name): colour(c) for name, c in args.get("keys", {}).items()}
    for cell in args.get("cells", []):
        if not isinstance(cell, dict) or set(cell) != {"row", "column", "colour"} or type(cell["row"]) is not int or type(cell["column"]) is not int:
            raise ToolError("A cell needs row, column and colour.")
        new[cell["row"], cell["column"]] = colour(cell["colour"])
    for row, column in new:
        if not (0 <= row < rows and 0 <= column < columns):
            raise ToolError(f"Row {row}, column {column} isn't on {dev.name}. It has rows 0 to {rows - 1} and columns 0 to {columns - 1}.")
    every = {}
    if args.get("keep", False) and "others" not in args:
        every = dict(key_colours.get(dev.name, {}))
    elif "others" in args:
        every = dict.fromkeys(((r, c) for r in range(rows) for c in range(columns)), colour(args["others"]))
    every.update(new)
    for row in range(rows):
        for column in range(columns):
            dev.fx.advanced.matrix[row, column] = every.get((row, column), (0, 0, 0))
    dev.fx.advanced.draw()
    key_colours[dev.name] = every
    return {"device": dev.name, "lit": sum(any(c) for c in every.values())}


def macro_device(args):
    return find(args, lambda d: can(d, "macro_logic") and d.macro, "macros")


def describe_macros(dev):
    return {"device": dev.name, "macros": {key: [str(step) for step in steps] for key, steps in dev.macro.get_macros().items()}}


def macros(args):
    return describe_macros(macro_device(args))


def add_macro(args):
    from openrazer_daemon import keyboard
    dev, key = macro_device(args), args["key"].upper()
    if key not in keyboard.KEY_MAPPING:
        raise ToolError(f"No key is called {key}.")
    if sum(k in args for k in ("press", "url", "command")) != 1:
        raise ToolError("Give one of press, url and command.")
    if "press" in args:
        steps = []
        for combination in args["press"]:
            names = [n.upper() for n in combination.split("+")]
            for name in names:
                if name not in keyboard.KEY_MAPPING:
                    raise ToolError(f"No key is called {name}.")
            steps += [dev.macro.create_keypress_down_macro_item(n) for n in names]
            steps += [dev.macro.create_keypress_up_macro_item(n) for n in reversed(names)]
        if not steps:
            raise ToolError("press is empty.")
    elif "url" in args:
        if not re.match(r"https?://[^\s]+$", args["url"]):
            raise ToolError("The address must start with http:// or https://.")
        steps = [dev.macro.create_url_macro_item(args["url"])]
    else:
        if not args.get("user_confirmed", False):
            raise ToolError("Show the user the exact command first: the key will run it with all of the user's rights.")
        steps = [dev.macro.create_script_macro_item(args["command"])]
    dev.macro.add_macro(key, steps)
    return describe_macros(dev)


def delete_macro(args):
    dev, key = macro_device(args), args["key"].upper()
    if key not in dev.macro.get_macros():
        raise ToolError(f"{key} has no macro.")
    dev.macro.del_macro(key)
    return describe_macros(dev)


def set_service_options(args):
    service = manager()
    if not args:
        raise ToolError("Give at least one option.")
    if "lights_off_with_screensaver" in args:
        service.turn_off_on_screensaver = args["lights_off_with_screensaver"]
    if "sync_effects" in args:
        service.sync_effects = args["sync_effects"]
    return describe_service(service)


def restart_service(_args):
    done = subprocess.run(["systemctl", "--user", "restart", "openrazer-daemon.service"], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60, check=False)
    if done.returncode:
        raise ToolError("systemd couldn't restart openrazer-daemon.")
    end = time.monotonic() + 15
    while True:
        with contextlib.suppress(Exception):
            names = [d.name for d in get_devices()]
            if names:
                return {"devices": names}
        if time.monotonic() >= end:
            return {"devices": [], "note": "It restarted, but shows no devices yet."}
        time.sleep(0.5)


def device_functions(dev):
    """What the daemon offers for a device: {interface: {function: (types in, types out)}}"""
    found = {}
    for interface in ET.fromstring(str(dev._dbus.Introspect(dbus_interface="org.freedesktop.DBus.Introspectable"))).iter("interface"):
        if interface.get("name").startswith("razer."):
            found[interface.get("name")] = {
                f.get("name"): tuple("".join(a.get("type") for a in f.iter("arg") if a.get("direction", "in") == way) for way in ("in", "out"))
                for f in interface.iter("method")}
    return found


def plain(value):
    """A D-Bus value as ordinary data."""
    if type(value).__name__ in ("Boolean", "bool"):
        return bool(value)
    if isinstance(value, dict):
        return {str(plain(k)): plain(v) for k, v in value.items()}
    if isinstance(value, (bytes, bytearray)):
        return list(value)
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    for kind in (int, float, str):
        if isinstance(value, kind):
            return kind(value)
    return None if value is None else str(value)


def one_device(args):
    return find(args, lambda d: True, "functions")


def functions(args):
    dev = one_device(args)
    return {"device": dev.name, "functions": {
        interface: {name: {"takes": takes, "returns": returns} for name, (takes, returns) in every.items() if name not in KEPT_OUT}
        for interface, every in device_functions(dev).items()}}


def call_function(args):
    dev, name = one_device(args), args["function"]
    if name in KEPT_OUT:
        raise ToolError(KEPT_OUT[name])
    for interface, every in device_functions(dev).items():
        if name in every:
            break
    else:
        raise ToolError(f"{dev.name} has no function {name}. Use the functions tool to list them.")
    try:
        result = dev._dbus.get_dbus_method(name, interface)(*args.get("arguments", []), signature=every[name][0])
    except (TypeError, ValueError, OverflowError) as e:
        raise ToolError(f"{name} takes {every[name][0] or 'no arguments'} in D-Bus types.") from e
    return {"device": dev.name, "function": name, "result": plain(result)}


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
ZONE = {"type": "string", "enum": list(ZONES), "description": "Only for a light of its own, see zones in devices."}
KEY = {"type": "string", "description": "A key, such as F5, M1, RETURN or UPARROW."}
ID = {"type": "string", "description": "The mouse's USB product id, four hexadecimal digits, such as 009C."}


def tool(function, description, properties=None, required=(), read_only=False, destructive=False, device=True, open_world=False):
    properties = dict(properties or {}, **({"device": DEVICE} if device else {}))
    return function, {
        "name": function.__name__,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False},
        "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive, "idempotentHint": True, "openWorldHint": open_world},
    }


TOOLS = {spec["name"]: (function, spec) for function, spec in (
    tool(devices, "List the Razer devices with battery, DPI, poll rate, lighting and what is paired to a receiver. Start here.",
         read_only=True, device=False),
    tool(set_dpi, "Set a mouse's sensitivity.",
         {"dpi": {"type": "integer", "minimum": 100, "maximum": 50000},
          "dpi_y": {"type": "integer", "minimum": 100, "maximum": 50000, "description": "Vertical DPI, if it should differ."}}, ["dpi"]),
    tool(set_dpi_stages, "Set the DPI steps that the mouse's DPI button goes through.",
         {"stages": {"type": "array", "items": {"type": "integer"}, "description": "1 to 5 DPI values."},
          "active": {"type": "integer", "minimum": 1, "maximum": 5, "description": "Which one to use now, the first is 1."}}, ["stages"]),
    tool(set_scroll_wheel, "Set how the scroll wheel of some mice works.",
         {"scroll_mode": {"type": "string", "enum": ["tactile", "free_spin"]}, "scroll_acceleration": {"type": "boolean"},
          "scroll_smart_reel": {"type": "boolean", "description": "Spin freely when scrolled fast."}}),
    tool(set_low_battery_warning, "Set at which battery level a wireless device warns.",
         {"percent": {"type": "integer", "minimum": 5, "maximum": 100}}, ["percent"]),
    tool(set_poll_rate, "Set how often a mouse reports its position, in Hz.", {"hz": {"type": "integer", "minimum": 125, "maximum": 8000}}, ["hz"]),
    tool(set_sleep_time, "Set after how many idle seconds a wireless device goes to sleep.",
         {"seconds": {"type": "integer", "minimum": 60, "maximum": 900}}, ["seconds"]),
    tool(set_brightness, "Set the brightness of the lighting.", {"percent": {"type": "integer", "minimum": 0, "maximum": 100}, "zone": ZONE}, ["percent"]),
    tool(set_effect, "Set the lighting effect. static, reactive, blinking and pulsate take 1 colour, ripple 0 or 1, starlight 0 to 2, breath 0 to 3; "
         "without a colour, those use random ones.",
         {"effect": {"type": "string", "enum": list(EFFECTS)},
          "colours": {"type": "array", "items": {"type": "string"}, "description": "Such as #00FF00."},
          "direction": {"type": "string", "enum": ["left", "right"], "description": "For wave and wheel."},
          "speed": {"type": "string", "enum": ["fast", "normal", "slow"], "description": "For reactive and starlight."},
          "zone": ZONE}, ["effect"]),
    tool(set_key_colours, "Give single keys their own colour. Keys that aren't named go dark, unless others or keep is used. "
         "Lasts until another effect is set or the computer restarts.",
         {"keys": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Colours by key, such as {\"W\": \"#FF0000\"}."},
          "cells": {"type": "array", "items": {"type": "object"}, "description": "By place instead: {\"row\": 0, \"column\": 0, \"colour\": \"#FF0000\"}."},
          "others": {"type": "string", "description": "Colour of all other keys."},
          "keep": {"type": "boolean", "description": "Keep the colours set earlier with this tool."}}),
    tool(set_game_mode, "Turn a keyboard's game mode on or off. It blocks the Windows key.", {"on": {"type": "boolean"}}, ["on"]),
    tool(macros, "List the macros. They last until the OpenRazer service stops.", read_only=True),
    tool(add_macro, "Make a key do something else: press keys, open an address or run a command. "
         "Pressed keys may not reach every program under Wayland.",
         {"key": KEY, "press": {"type": "array", "items": {"type": "string"}, "description": "Keys in order, with + for together: [\"LEFTCTRL+C\"]."},
          "url": {"type": "string"}, "command": {"type": "string", "description": "Runs in a shell each time the key is pressed."},
          "user_confirmed": {"type": "boolean", "description": "For command: true only if the user saw it and agreed."}},
         ["key"], destructive=True, open_world=True),
    tool(delete_macro, "Remove the macro of a key.", {"key": KEY}, ["key"], destructive=True),
    tool(set_service_options, "Options for all devices.",
         {"lights_off_with_screensaver": {"type": "boolean"},
          "sync_effects": {"type": "boolean", "description": "Give all devices the same effect when one changes."}}, device=False),
    tool(restart_service, "Restart the OpenRazer service, if a device is missing or doesn't react. Macros are lost.", destructive=True, device=False),
    tool(functions, "List every function OpenRazer has for a device, with D-Bus types. For what no other tool covers.", read_only=True),
    tool(call_function, "Call any of those functions. Prefer the other tools: this one doesn't check whether a value makes sense.",
         {"function": {"type": "string"}, "arguments": {"type": "array", "items": {}, "description": "In order."}}, ["function"], destructive=True),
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
    types = {"string": str, "integer": int, "boolean": bool, "array": list, "object": dict}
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
        item = rule.get("items", {}).get("type")
        if item and not all(isinstance(v, types[item]) and not (item == "integer" and isinstance(v, bool)) for v in value):
            raise ToolError(f"{name} must hold only the type {item}.")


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


def get_token():
    """The password of the address, made on first use and readable only by the user."""
    folder = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "openrazer")
    path = os.path.join(folder, "mcp-token")
    os.makedirs(folder, exist_ok=True)
    with contextlib.suppress(FileExistsError):
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    with open(path, encoding="ascii") as f:
        token = f.read().strip()
    if len(token) < 32:
        sys.exit(f"{path} is damaged. Delete it and try again.")
    return token


class Handler(http.server.BaseHTTPRequestHandler):
    """MCP's streamable HTTP transport, with one plain answer for each message."""
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "openrazer-mcp", ""
    timeout = 120
    one_at_a_time = threading.Lock()

    def reply(self, status, data=None, **headers):
        body = b"" if data is None else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        if body:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name, value)
        if status >= 400:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        """Answers and returns False if this isn't a program with the password."""
        here = {f"{host}:{self.server.server_port}" for host in ("127.0.0.1", "localhost")}
        origin = self.headers.get("Origin")
        # A web page could reach this address through the user's browser
        if self.headers.get("Host") not in here or (origin is not None and origin.removeprefix("http://") not in here):
            self.reply(403)
        elif not hmac.compare_digest(self.headers.get("Authorization", "").encode(), b"Bearer " + self.server.token.encode()):
            self.reply(401, **{"WWW-Authenticate": "Bearer"})
        elif self.path != "/mcp":
            self.reply(404)
        else:
            return True
        return False

    def do_GET(self):
        if self.allowed():
            self.reply(405, Allow="POST")

    do_DELETE = do_GET

    def do_POST(self):
        if not self.allowed():
            return
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,9}", length):
            self.reply(411)
            return
        if int(length) > MAX_BODY:
            self.reply(413)
            return
        try:
            message = json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError):
            self.reply(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            return
        with self.one_at_a_time:
            reply = answer(message)
        if reply is None:
            self.reply(202)
        else:
            self.reply(200, reply)

    def log_message(self, *_args):
        pass


def serve_http(port):
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as e:
        sys.exit(f"Port {port} can't be used: {e.strerror}")
    server.daemon_threads = True
    server.token = get_token()
    print(f"Listening on http://127.0.0.1:{server.server_port}/mcp", file=sys.stderr, flush=True)
    server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description="MCP server for OpenRazer. Without options it talks over stdin and stdout.")
    parser.add_argument("--http", action="store_true", help="listen on an address of this computer instead")
    parser.add_argument("--port", type=int, default=PORT, help=f"port for --http, {PORT} if not given")
    parser.add_argument("--show-address", action="store_true", help="print the address and its password, then stop")
    args = parser.parse_args()
    if args.show_address:
        print(json.dumps({"url": f"http://127.0.0.1:{args.port}/mcp", "token": get_token()}))
    elif args.http:
        serve_http(args.port)
    else:
        serve_stdio()


def serve_stdio():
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
