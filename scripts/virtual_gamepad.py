#!/usr/bin/env python3
"""Virtual Xbox 360 gamepad via uinput/evdev, for Phase 0 smoke tests.

Recreates the script that was left empty at scripts/scripts/virtual_gamepad.py
(0 bytes). It creates a uinput device that looks like an Xbox 360 controller so
that udev tags it ID_INPUT_JOYSTICK=1 and SDL2 recognises it as an
SDL_GameController (GUID 030000005e0400008e020000 14010000, version 0x0114,
which matches the xpad-compatible mapping bundled in SDL2).

Modes:
    buttons   create device, wait ~1 s, press a,b,x,y,start,back in sequence
              (~0.4 s hold each), then close.
    hotplug   create -> wait ~2 s -> destroy -> wait ~2 s -> recreate ->
              wait ~2 s -> press 'a' -> close.
    axes      create device with proper axis absinfo, then sweep triggers
              (ABS_Z/ABS_RZ) and sticks (ABS_X/ABS_Y/ABS_RX/ABS_RY) with
              values that clearly cross threshold/deadzone (~0.3 s pauses).

Requires: python3-evdev, access to /dev/uinput (ACL or root).

Usage:
    python3 scripts/virtual_gamepad.py buttons
    python3 scripts/virtual_gamepad.py hotplug
    python3 scripts/virtual_gamepad.py axes
"""

import sys
import time

try:
    from evdev import UInput, ecodes as e
except ImportError:
    sys.stderr.write(
        "error: python3-evdev is required (sudo apt install python3-evdev)\n")
    sys.exit(1)

# Xbox 360 identity. vendor/product match the real pad; bustype BUS_USB (0x03).
# version 0x0114 makes the SDL GUID end in "14010000", which SDL2 maps with the
# xpad-compatible layout (a:b0, b:b1, x:b2, y:b3, back:b6, start:b7,
# guide:b8, leftstick:b9, rightstick:b10, triggers/dpad on axes).
VENDOR = 0x045e
PRODUCT = 0x028e
VERSION = 0x0114
BUSTYPE = 0x03
NAME = "Xbox 360 Controller"

# Button codes used by the xpad driver / SDL xpad mapping.
BTN_A = e.BTN_A
BTN_B = e.BTN_B
BTN_X = e.BTN_X
BTN_Y = e.BTN_Y
BTN_START = e.BTN_START
BTN_SELECT = e.BTN_SELECT
BTN_THUMBL = e.BTN_THUMBL
BTN_THUMBR = e.BTN_THUMBR
BTN_TL = e.BTN_TL
BTN_TR = e.BTN_TR
BTN_MODE = e.BTN_MODE

# Sequence pressed in "buttons" mode, in the order requested by the spec.
BUTTON_SEQUENCE = [
    ("a", BTN_A),
    ("b", BTN_B),
    ("x", BTN_X),
    ("y", BTN_Y),
    ("start", BTN_START),
    ("back", BTN_SELECT),
]


def make_device():
    """Create and return a UInput device emulating an Xbox 360 pad."""
    events = {
        e.EV_KEY: [
            BTN_A, BTN_B, BTN_X, BTN_Y,
            BTN_START, BTN_SELECT, BTN_THUMBL, BTN_THUMBR,
            BTN_TL, BTN_TR, BTN_MODE,
        ],
        e.EV_ABS: [
            # Plain axis codes; the kernel assigns default absinfo. We only
            # exercise buttons in this smoke test, so exact ranges are not
            # critical. (Passing explicit absinfo tuples triggered EINVAL in
            # this evdev build; plain codes are the robust choice here.)
            e.ABS_X,      # left stick X
            e.ABS_Y,      # left stick Y
            e.ABS_RX,     # right stick X
            e.ABS_RY,     # right stick Y
            e.ABS_Z,      # left trigger
            e.ABS_RZ,     # right trigger
            e.ABS_HAT0X,  # dpad X
            e.ABS_HAT0Y,  # dpad Y
        ],
        # NOTE: EV_SYN/SYN_REPORT is intentionally NOT listed here. uinput
        # enables injectable event *codes*; SYN_REPORT is implicit and listing
        # it makes UI_SET_EVBIT fail with EINVAL.
    }
    ui = UInput(events=events, name=NAME, vendor=VENDOR, product=PRODUCT,
                version=VERSION, bustype=BUSTYPE, phys="virtual-xbox360")
    return ui


def make_device_axes():
    """Create a UInput device with EXPLICIT axis absinfo (needed so SDL2 sees
    trigger/stick axis values; plain-code axes get a degenerate 0..0 range and
    SDL2 then reports 0).

    absinfo tuple order accepted by this evdev build (1.9.3) is
    (value, min, max, fuzz, flat, resolution). Triggers use 0..32767 to match
    the plugin's trigger_threshold*32767 scale; sticks use -32768..32767.

    evdev's _find_device() can race (returns None briefly), so we retry until
    ui.device is populated. Writes go through the uinput fd regardless.
    """
    events = {
        e.EV_KEY: [
            BTN_A, BTN_B, BTN_X, BTN_Y,
            BTN_START, BTN_SELECT, BTN_THUMBL, BTN_THUMBR,
            BTN_TL, BTN_TR, BTN_MODE,
        ],
        e.EV_ABS: [
            (e.ABS_Z,  (0, 0, 32767, 16, 128, 0)),        # left trigger
            (e.ABS_RZ, (0, 0, 32767, 16, 128, 0)),        # right trigger
            (e.ABS_X,  (0, -32768, 32767, 16, 128, 0)),   # left stick X
            (e.ABS_Y,  (0, -32768, 32767, 16, 128, 0)),   # left stick Y
            (e.ABS_RX, (0, -32768, 32767, 16, 128, 0)),   # right stick X
            (e.ABS_RY, (0, -32768, 32767, 16, 128, 0)),   # right stick Y
            (e.ABS_HAT0X, (0, -1, 1, 0, 0, 0)),           # dpad X
            (e.ABS_HAT0Y, (0, -1, 1, 0, 0, 0)),           # dpad Y
        ],
    }
    ui = None
    for _ in range(30):
        ui = UInput(events=events, name=NAME, vendor=VENDOR, product=PRODUCT,
                    version=VERSION, bustype=BUSTYPE, phys="virtual-xbox360")
        if getattr(ui, "device", None) is not None:
            break
        time.sleep(0.15)
    return ui


def mode_axes():
    print(f"[axes] creating virtual gamepad with axis absinfo: {NAME}")
    ui = make_device_axes()
    try:
        path = ui.device.path if getattr(ui, "device", None) else ui.devnode
        print(f"[axes] device created: {path}")

        def ax(code, val):
            ui.write(e.EV_ABS, code, val)
            ui.syn()
            time.sleep(0.3)

        # Triggers: cross the plugin's threshold (trigger_threshold*32767,
        # default 0.5 -> ~16384). 30000 crosses clearly.
        for code, label in ((e.ABS_Z, "lefttrigger/ABS_Z"),
                            (e.ABS_RZ, "righttrigger/ABS_RZ")):
            print(f"[axes] sweep {label}: 0 -> 30000 -> 0")
            ax(code, 30000)
            ax(code, 0)

        # Sticks: cross the deadzone (deadzone*32767, default 0.25 -> ~8192).
        for code, label in ((e.ABS_X, "leftstick/ABS_X"),
                            (e.ABS_Y, "leftstick/ABS_Y"),
                            (e.ABS_RX, "rightstick/ABS_RX"),
                            (e.ABS_RY, "rightstick/ABS_RY")):
            print(f"[axes] sweep {label}: 0 -> +25000 -> -25000 -> 0")
            ax(code, 25000)
            ax(code, -25000)
            ax(code, 0)

        print("[axes] sweep done, closing device")
    finally:
        ui.close()
    print("[axes] closed")


def press(ui, code, hold=0.4, gap=0.1):
    """Press and release a key, with a hold time and a gap afterwards.

    Uses UInput.write(type, code, value) + syn(); this evdev build's
    write_event() expects an InputEvent object, so write() is the direct API.
    """
    ui.write(e.EV_KEY, code, 1)
    ui.syn()
    time.sleep(hold)
    ui.write(e.EV_KEY, code, 0)
    ui.syn()
    time.sleep(gap)


def mode_buttons():
    print(f"[buttons] creating virtual gamepad: {NAME}")
    ui = make_device()
    try:
        path = ui.device.path if hasattr(ui, "device") and ui.device else ui.devnode
        print(f"[buttons] device created: {path}")
        print("[buttons] waiting ~1 s before pressing buttons")
        time.sleep(1.0)
        for name, code in BUTTON_SEQUENCE:
            print(f"[buttons] pressing {name}")
            press(ui, code)
        print("[buttons] sequence done, closing device")
    finally:
        ui.close()
    print("[buttons] closed")


def mode_hotplug():
    print(f"[hotplug] crear: {NAME}")
    ui = make_device()
    try:
        path = ui.device.path if hasattr(ui, "device") and ui.device else ui.devnode
        print(f"[hotplug] device created: {path}")
        time.sleep(2.0)
    finally:
        ui.close()
    print("[hotplug] destruir")
    time.sleep(2.0)

    print(f"[hotplug] recrear: {NAME}")
    ui = make_device()
    try:
        path = ui.device.path if hasattr(ui, "device") and ui.device else ui.devnode
        print(f"[hotplug] device recreated: {path}")
        time.sleep(2.0)
        print("[hotplug] pressing a")
        press(ui, BTN_A)
        print("[hotplug] done, closing device")
    finally:
        ui.close()
    print("[hotplug] closed")


def main(argv):
    if len(argv) != 2 or argv[1] not in ("buttons", "hotplug", "axes"):
        sys.stderr.write("usage: virtual_gamepad.py <buttons|hotplug|axes>\n")
        return 2
    if argv[1] == "buttons":
        mode_buttons()
    elif argv[1] == "hotplug":
        mode_hotplug()
    else:
        mode_axes()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))