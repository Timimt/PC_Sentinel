from __future__ import annotations

import pytest

from hotkey import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    normalize_hotkey,
    parse_hotkey,
)


def test_default_hotkey_parses_to_canonical_and_win32_parameters():
    hotkey = parse_hotkey("Ctrl+Alt+S")
    assert hotkey is not None
    assert hotkey.canonical == "Ctrl+Alt+S"
    assert hotkey.modifiers == ("Ctrl", "Alt")
    assert hotkey.key == "S"
    assert hotkey.vk == ord("S")
    modifiers, vk = hotkey.win32_parameters()
    assert modifiers == MOD_NOREPEAT | MOD_CONTROL | MOD_ALT
    assert vk == ord("S")


def test_hotkey_aliases_order_and_function_keys_are_normalized():
    assert normalize_hotkey("meta+shift+ctrl+f9") == "Ctrl+Shift+Win+F9"
    assert normalize_hotkey("control+Alt+Space") == "Ctrl+Alt+Space"
    assert normalize_hotkey("Ctrl+Del") == "Ctrl+Del"
    assert normalize_hotkey("Alt+PgUp") == "Alt+PgUp"
    assert normalize_hotkey("Win+Space") == "Win+Space"
    assert normalize_hotkey("F8") == "F8"
    assert normalize_hotkey("  CTRL + alt + s  ") == "Ctrl+Alt+S"
    hotkey = parse_hotkey("Meta+Shift+Ctrl+F9")
    assert hotkey is not None
    assert hotkey.vk == 0x78
    assert hotkey.win32_parameters()[0] == (
        MOD_NOREPEAT | MOD_CONTROL | MOD_SHIFT | MOD_WIN
    )


def test_empty_hotkey_means_disabled():
    assert parse_hotkey(None) is None
    assert parse_hotkey("") is None
    assert normalize_hotkey("   ") is None


@pytest.mark.parametrize(
    "text",
    [
        "S",
        "Ctrl",
        "Ctrl+Alt",
        "Ctrl+Alt+?",
        "Ctrl+Alt+S+Extra",
        "Ctrl++",
        "Ctrl+Alt+F25",
        "NotAModifier+X",
    ],
)
def test_invalid_hotkeys_are_rejected(text):
    with pytest.raises(ValueError):
        parse_hotkey(text)


def test_duplicate_modifiers_are_deduplicated_in_canonical_order():
    assert normalize_hotkey("Alt+ctrl+alt+S") == "Ctrl+Alt+S"
