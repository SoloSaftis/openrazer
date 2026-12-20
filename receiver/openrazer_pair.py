#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
List, pair and unpair the devices of a receiver that several devices share.

    openrazer-pair                 list what is paired
    openrazer-pair pair 009C       pair a mouse; switch it on first
    openrazer-pair unpair 009C     unpair it

The id is the second half of the USB id the device has on its own receiver.
"""
import argparse
import glob
import os
import sys
import time

PREFIX = 'hyperpolling_wireless_dongle_'
WAIT_SECONDS = 30


def names():
    """Model names by product id, from openrazer-daemon if it's installed."""
    try:
        from openrazer_daemon.hardware import get_device_classes
        return {c.USB_PID: (c.__doc__ or c.__name__).strip().split('\n')[0].replace('Class for the ', '')
                for c in get_device_classes()}
    except ImportError:
        return {}


def product_id(text):
    value = int(text, 16)
    if not 0 < value < 0xFFFF:
        raise ValueError
    return value


def find_receiver(sysfs='/sys/bus/hid/devices'):
    found = sorted(glob.glob(f'{sysfs}/*/{PREFIX}paired_pids'))
    return os.path.dirname(found[0]) if found else None


def own_id(receiver):
    return int(os.path.basename(receiver).split(':')[2].split('.')[0], 16)


def paired(receiver):
    with open(f'{receiver}/{PREFIX}paired_pids', encoding='ascii') as file:
        return [int(line, 16) for line in file.read().split()]


def write(receiver, action, pid):
    with open(f'{receiver}/{PREFIX}{action}', 'w', encoding='ascii') as file:
        file.write(f'0x{pid:04X}')


def change(receiver, action, pid):
    """Pair or unpair, and return whether the receiver confirms it in time."""
    write(receiver, action, pid)
    end = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < end:
        try:
            if (pid in paired(receiver)) == (action == 'pair'):
                return True
        except OSError:
            pass  # busy while it pairs
        time.sleep(0.5)
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', nargs='?', choices=('list', 'pair', 'unpair'), default='list')
    parser.add_argument('id', nargs='?', type=product_id)
    parser.add_argument('--yes', action='store_true', help="don't ask before unpairing")
    args = parser.parse_args(argv)
    if (args.action == 'list') != (args.id is None):
        parser.error('pair and unpair need an id, list takes none')

    receiver = find_receiver()
    if not receiver:
        sys.exit('No receiver found that can pair devices.')
    known = names()

    def label(pid):
        return f'{pid:04X}  {known.get(pid, "unknown model")}'
    try:
        now = paired(receiver)
        if args.action == 'list':
            for pid in now:
                print(label(pid) + ('  (the receiver itself)' if pid == own_id(receiver) else ''))
            return
        if args.id == own_id(receiver):
            sys.exit("That's the keyboard this receiver belongs to. It stays paired.")
        if (args.id in now) == (args.action == 'pair'):
            sys.exit(f'{label(args.id)} is already {args.action}ed.')
        if args.action == 'unpair' and not args.yes:
            print(f'{label(args.id)}\nIt stops working until you pair it again or use its own receiver.')
            if input('Unpair it? [y/N] ').strip().lower() != 'y':
                sys.exit('Nothing changed.')
        if not change(receiver, args.action, args.id):
            sys.exit(f"The receiver didn't confirm it within {WAIT_SECONDS} seconds. Is the device switched on?")
        print(f'{label(args.id)} {args.action}ed.')
    except PermissionError:
        sys.exit('No permission. Your user has to be in the openrazer (or plugdev) group.')
    except OSError as error:
        sys.exit(f'The receiver refused: {error.strerror}')


if __name__ == '__main__':
    main()
