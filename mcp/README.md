# MCP server for OpenRazer

Lets an AI assistant, such as Claude Code, read and change your Razer devices.
It runs on your computer, needs only OpenRazer's Python library and opens no
network connection. What the tools return goes to the assistant; serial numbers
are left out.

## Set up

On Arch Linux, the [daemon package](../packaging/arch-daemon/PKGBUILD) of this
fork installs it as `openrazer-mcp`. In [this fork of Polychromatic](https://github.com/SoloSaftis/polychromatic),
choose **AI Assistant (MCP)** in the sidebar and press **Connect**. That page also
has the settings for programs other than Claude Code.

Without Polychromatic:

    claude mcp add -s user openrazer -- /usr/bin/openrazer-mcp

Or from a checkout, without installing anything:

    claude mcp add -s user openrazer -- python3 "$PWD/mcp/openrazer_mcp.py"

## Tools

| Tool | What it does |
|---|---|
| `devices` | Lists the devices with battery, DPI, poll rate, lighting and paired mice |
| `set_dpi`, `set_dpi_stages`, `set_poll_rate`, `set_scroll_wheel` | Mouse settings |
| `set_sleep_time`, `set_low_battery_warning` | Battery settings |
| `set_brightness`, `set_effect`, `set_key_colours` | Lighting, for all of a device, one light or single keys |
| `set_game_mode` | Blocks the Windows key |
| `macros`, `add_macro`, `delete_macro` | Let a key press keys, open an address or run a command |
| `pair_mouse`, `unpair_mouse` | The mouse on a receiver |
| `set_service_options`, `restart_service` | The OpenRazer service itself |
| `functions`, `call_function` | Any other function OpenRazer has for a device |

A tool works only if the device has that setting. Pairing also needs the driver
and daemon of this fork, see [the receiver's page](../receiver/README.md).

## Before you allow everything

- An unpaired mouse stops working until it is paired again.
- A macro with a command runs it with all your rights each time you press the key.
- `call_function` passes values on without checking whether they make sense.

`unpair_mouse` and macros with a command refuse unless the assistant states that
you agreed, but they can't check that. Keep your program's own question switched
on for `unpair_mouse`, `add_macro` and `call_function`.

Macros last until the service stops. Saved effects of Polychromatic aren't
covered.

## Tests

    python3 -m unittest mcp/test_mcp.py
