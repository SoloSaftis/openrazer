# MCP server for OpenRazer

Lets any AI program that supports MCP read and change your Razer devices, with an
online or a local model. It runs on your computer, needs only OpenRazer's Python
library and never connects to the internet. What the tools return goes to the AI
program; serial numbers are left out.

## Set up

On Arch Linux, the [daemon package](../packaging/arch-daemon/PKGBUILD) of this
fork installs it as `openrazer-mcp`. In [this fork of Polychromatic](https://github.com/SoloSaftis/polychromatic),
choose **AI Assistant (MCP)** in the sidebar and press **Connect** next to your
program. It can connect Claude Code, Claude Desktop, Codex, LM Studio, Gemini CLI,
Cursor, VS Code and opencode.

Any other program that supports MCP works too. Most take this in their MCP settings:

    {"mcpServers": {"openrazer": {"command": "/usr/bin/openrazer-mcp"}}}

## Local models

The server doesn't care which model is used or where it runs. Models in LM Studio
work directly. For models in Ollama or llama.cpp, use a program that supports both
them and MCP. The model must support tools.

## Programs in a sandbox, or that ask for a URL

Flatpak programs can't start the server themselves. For those, it can listen on an
address of your computer:

    systemctl --user enable --now openrazer-mcp.service
    openrazer-mcp --show-address

The second command shows the address and its password, which goes in the header
`Authorization: Bearer <password>`. Other computers can't reach the address, and web
pages are refused. A program in a container with its own network can't reach it either.
The password is kept in `~/.config/openrazer/mcp-token`, which only you can read.
Delete the file and restart the service to get a new one.

## Without Polychromatic

With Claude Code:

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
