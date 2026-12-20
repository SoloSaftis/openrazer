# A mouse paired to a keyboard's receiver

Razer's HyperSpeed receivers can carry a keyboard and a mouse at once, but have
only one USB id. OpenRazer then shows the keyboard and not the mouse
([#1892](https://github.com/openrazer/openrazer/issues/1892)).

`openrazer-receiver.service` asks the receiver what is paired to it and presents
the mouse as a virtual device. `razermouse` drives that with the code it already
has for the model, so the daemon and Polychromatic show an ordinary mouse.

Tested with one setup: a DeathAdder V2 X HyperSpeed (`1532:009C`) on the
receiver of a DeathStalker V2 Pro TKL (`1532:0296`), Linux 7.3, daemon 3.12.4.
Other receivers have to be added to `RECEIVERS` and tested. A keyboard on a
mouse's receiver isn't supported.

## Install on Arch Linux

    cd packaging/arch && makepkg -si
    sudo systemctl enable --now openrazer-receiver.service

For pairing in Polychromatic or through the MCP server, install the daemon of
this branch too:

    cd packaging/arch-daemon && makepkg -si

Then restart the computer, or reload the drivers. Newer official packages
replace these, and the mouse or the pairing disappears again. To prevent that,
add both to `IgnorePkg` in `/etc/pacman.conf`.

Python still updates when you do that. The daemon is built for one Python version,
so if it stops starting after a big Python update, such as 3.14 to 3.15, rebuild it:

    cd packaging/arch-daemon && makepkg -Csif

The driver is rebuilt by DKMS on kernel updates. If that fails after a big kernel
update, the driver itself needs a newer version.

The pairing window is in [SoloSaftis/polychromatic](https://github.com/SoloSaftis/polychromatic),
the [MCP server](../mcp/README.md) in this repository.

## Pair and unpair

    openrazer-pair                 # list what is paired
    openrazer-pair pair 009C       # pair a mouse; switch it on first
    openrazer-pair unpair 009C

The id is the second half of the mouse's USB id. Tested with the one setup
above: unpairing and pairing it again took about 3 seconds. Keep the mouse's own
receiver at hand in case it fails. The keyboard itself can't be unpaired this
way.

## Good to know

- On first sight of a mouse, openrazer-daemon sets its own defaults: 1800 DPI
  and a poll rate of 500 Hz.
- razerkbd and this service share the receiver. Both check that an answer is
  theirs and ask again if not. A program that queries the keyboard without pause
  makes mouse settings slow (up to 1.6 s measured), not wrong.

## Tests

    python3 -m unittest discover receiver

The driver part follows
[#3005](https://github.com/openrazer/openrazer/pull/3005) by
offalexjackson777-stack, reduced to `razermouse` and ported to 3.12.5.
