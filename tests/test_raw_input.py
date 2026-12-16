from __future__ import annotations

import ctypes
from dataclasses import fields

import pytest

from raw_input import (
    MOUSE_BUTTON_DOWN_FLAGS,
    MOUSE_MOVE_ABSOLUTE,
    RAWINPUTDEVICE,
    RAWINPUTHEADER,
    RAWKEYBOARD,
    RAWMOUSE,
    RI_KEY_BREAK,
    RI_MOUSE_BUTTON_4_DOWN,
    RI_MOUSE_BUTTON_4_UP,
    RI_MOUSE_BUTTON_5_DOWN,
    RI_MOUSE_BUTTON_5_UP,
    RI_MOUSE_LEFT_BUTTON_DOWN,
    RI_MOUSE_LEFT_BUTTON_UP,
    RI_MOUSE_MIDDLE_BUTTON_DOWN,
    RI_MOUSE_MIDDLE_BUTTON_UP,
    RI_MOUSE_RIGHT_BUTTON_DOWN,
    RI_MOUSE_RIGHT_BUTTON_UP,
    RI_MOUSE_WHEEL,
    RIM_TYPEHID,
    RIM_TYPEKEYBOARD,
    RIM_TYPEMOUSE,
    RawInputEvent,
    RawInputKind,
    classify_mouse_input,
    parse_raw_input,
)


def _mouse_packet(
    *,
    us_flags: int = 0,
    button_flags: int = 0,
    last_x: int = 0,
    last_y: int = 0,
) -> bytes:
    header = RAWINPUTHEADER()
    header.dwType = RIM_TYPEMOUSE
    header.dwSize = ctypes.sizeof(RAWINPUTHEADER) + ctypes.sizeof(RAWMOUSE)
    mouse = RAWMOUSE()
    mouse.usFlags = us_flags
    mouse.button_union.buttons.usButtonFlags = button_flags
    mouse.lLastX = last_x
    mouse.lLastY = last_y
    return bytes(header) + bytes(mouse)


def _keyboard_packet(*, flags: int = 0, vkey: int = 0, make_code: int = 0) -> bytes:
    header = RAWINPUTHEADER()
    header.dwType = RIM_TYPEKEYBOARD
    header.dwSize = ctypes.sizeof(RAWINPUTHEADER) + ctypes.sizeof(RAWKEYBOARD)
    keyboard = RAWKEYBOARD()
    keyboard.MakeCode = make_code
    keyboard.Flags = flags
    keyboard.VKey = vkey
    return bytes(header) + bytes(keyboard)


def test_win32_struct_sizes_and_offsets_match_64bit_layout():
    pointer_size = ctypes.sizeof(ctypes.c_void_p)
    assert pointer_size == 8  # 本專案目標是 64 位元 Windows 11
    assert ctypes.sizeof(RAWINPUTDEVICE) == 16
    assert ctypes.sizeof(RAWINPUTHEADER) == 24
    assert ctypes.sizeof(RAWMOUSE) == 24
    assert ctypes.sizeof(RAWKEYBOARD) == 16
    assert RAWMOUSE.usFlags.offset == 0
    assert RAWMOUSE.button_union.offset == 4
    assert RAWMOUSE.lLastX.offset == 12
    assert RAWMOUSE.lLastY.offset == 16
    assert RAWKEYBOARD.Flags.offset == 2
    assert RAWKEYBOARD.VKey.offset == 6
    assert MOUSE_BUTTON_DOWN_FLAGS == 0x0155


def test_mouse_motion_requires_nonzero_delta_or_absolute_flag():
    assert classify_mouse_input(0, 0, 0, 0) == []
    assert classify_mouse_input(0, 0, 1, 0) == [RawInputKind.MOUSE_MOVE]
    assert classify_mouse_input(0, 0, 0, -3) == [RawInputKind.MOUSE_MOVE]
    assert classify_mouse_input(0, 0, 7, 9) == [RawInputKind.MOUSE_MOVE]
    # MOUSE_MOVE_ABSOLUTE 即使 lLastX/lLastY 為 0 也算移動。
    assert classify_mouse_input(MOUSE_MOVE_ABSOLUTE, 0, 0, 0) == [
        RawInputKind.MOUSE_MOVE
    ]


@pytest.mark.parametrize(
    "button_flag",
    [
        RI_MOUSE_LEFT_BUTTON_DOWN,
        RI_MOUSE_RIGHT_BUTTON_DOWN,
        RI_MOUSE_MIDDLE_BUTTON_DOWN,
        RI_MOUSE_BUTTON_4_DOWN,
        RI_MOUSE_BUTTON_5_DOWN,
    ],
)
def test_any_mouse_button_down_is_a_click(button_flag):
    assert parse_raw_input(_mouse_packet(button_flags=button_flag)) == [
        RawInputEvent(RawInputKind.MOUSE_CLICK)
    ]


@pytest.mark.parametrize(
    "button_flag",
    [
        RI_MOUSE_LEFT_BUTTON_UP,
        RI_MOUSE_RIGHT_BUTTON_UP,
        RI_MOUSE_MIDDLE_BUTTON_UP,
        RI_MOUSE_BUTTON_4_UP,
        RI_MOUSE_BUTTON_5_UP,
    ],
)
def test_mouse_button_up_flags_are_not_effective_input(button_flag):
    assert classify_mouse_input(0, button_flag, 0, 0) == []
    assert parse_raw_input(_mouse_packet(button_flags=button_flag)) == []


def test_mouse_wheel_counts_as_input_without_storing_direction():
    events = parse_raw_input(_mouse_packet(button_flags=RI_MOUSE_WHEEL))
    assert events == [RawInputEvent(RawInputKind.MOUSE_WHEEL)]
    # 方向值（usButtonData）不在 RawInputEvent 中，兩種方向的事件完全相同。
    header = RAWINPUTHEADER()
    header.dwType = RIM_TYPEMOUSE
    mouse_up = RAWMOUSE()
    mouse_up.button_union.buttons.usButtonFlags = RI_MOUSE_WHEEL
    mouse_up.button_union.buttons.usButtonData = 120
    mouse_down = RAWMOUSE()
    mouse_down.button_union.buttons.usButtonFlags = RI_MOUSE_WHEEL
    mouse_down.button_union.buttons.usButtonData = 0xFF88  # -120
    assert parse_raw_input(bytes(header) + bytes(mouse_up)) == parse_raw_input(
        bytes(header) + bytes(mouse_down)
    )


def test_combined_mouse_packet_returns_kinds_only():
    packet = _mouse_packet(
        us_flags=MOUSE_MOVE_ABSOLUTE,
        button_flags=RI_MOUSE_RIGHT_BUTTON_DOWN | RI_MOUSE_WHEEL,
        last_x=1234,
        last_y=-567,
    )
    events = parse_raw_input(packet)
    assert events == [
        RawInputEvent(RawInputKind.MOUSE_MOVE),
        RawInputEvent(RawInputKind.MOUSE_CLICK),
        RawInputEvent(RawInputKind.MOUSE_WHEEL),
    ]
    # RawInputEvent 只有 kind 一個欄位，不帶座標、按鈕或任何按鍵資訊。
    assert [field.name for field in fields(RawInputEvent)] == ["kind"]
    assert "1234" not in repr(events)
    assert "567" not in repr(events)


def test_keyboard_only_key_down_and_vkey_is_not_exposed():
    key_a = parse_raw_input(_keyboard_packet(vkey=0x41, make_code=0x1E))
    key_z = parse_raw_input(_keyboard_packet(vkey=0x5A, make_code=0x2C))
    assert key_a == [RawInputEvent(RawInputKind.KEY_DOWN)]
    # 不同按鍵產生完全相同的回報，repr 不含 VKey 或掃描碼。
    assert key_z == key_a
    assert "65" not in repr(key_a)
    assert "90" not in repr(key_z)
    assert "0x41" not in repr(key_a)

    # RI_KEY_BREAK 代表放開，不算有效輸入。
    assert parse_raw_input(_keyboard_packet(flags=RI_KEY_BREAK, vkey=0x41)) == []
    assert (
        parse_raw_input(_keyboard_packet(flags=RI_KEY_BREAK | 0x02, vkey=0x41))
        == []
    )


def test_hid_unknown_and_truncated_packets_are_ignored():
    header = RAWINPUTHEADER()
    header.dwType = RIM_TYPEHID
    assert parse_raw_input(bytes(header) + bytes(32)) == []
    assert parse_raw_input(b"") == []
    assert parse_raw_input(bytes(RAWINPUTHEADER())) == []
    mouse_header = RAWINPUTHEADER()
    mouse_header.dwType = RIM_TYPEMOUSE
    assert parse_raw_input(bytes(mouse_header) + bytes(8)) == []
    keyboard_header = RAWINPUTHEADER()
    keyboard_header.dwType = RIM_TYPEKEYBOARD
    assert parse_raw_input(bytes(keyboard_header) + bytes(8)) == []


def test_bytearray_and_memoryview_inputs_are_accepted():
    packet = _mouse_packet(last_x=1)
    expected = [RawInputEvent(RawInputKind.MOUSE_MOVE)]
    assert parse_raw_input(bytearray(packet)) == expected
    assert parse_raw_input(memoryview(packet)) == expected
