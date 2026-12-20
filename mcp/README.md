# MCP server for OpenRazer

Lets an AI assistant, such as Claude Code, read and change your Razer devices.
It runs on your computer, needs only OpenRazer's Python library and opens no
network connection. What the tools return goes to the assistant; serial numbers
are left out.

## Set up

With Claude Code, from a checkout:

    claude mcp add -s user openrazer -- python3 "$PWD/mcp/openrazer_mcp.py"

Other programs need the command `python3` with the full path of
`openrazer_mcp.py`.

## Tools

| Tool | What it does |
|---|---|
| `devices` | Lists the devices with battery, DPI, poll rate, lighting and paired mice |
| `set_dpi`, `set_poll_rate`, `set_sleep_time` | Mouse settings |
| `set_brightness`, `set_effect`, `set_game_mode` | Keyboard settings and lighting |
| `pair_mouse`, `unpair_mouse` | The mouse on a receiver |

A tool works only if the device has that setting. Pairing also needs the driver
and daemon of this fork, see [the receiver's page](../receiver/README.md).

An unpaired mouse stops working until it is paired again. `unpair_mouse` refuses
unless the assistant states that you agreed, but it can't check that. Keep your
program's own question before a tool runs switched on for it.

## Tests

    python3 -m unittest mcp/test_mcp.py
