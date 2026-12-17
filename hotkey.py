"""全域快捷鍵的字串正規化與 Windows RegisterHotKey 參數（純 Python）。"""

from __future__ import annotations

from dataclasses import dataclass

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")
_MODIFIER_ALIASES = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "win": "Win",
    "meta": "Win",
    "super": "Win",
    "windows": "Win",
}
_MODIFIER_BITS = {
    "Ctrl": MOD_CONTROL,
    "Alt": MOD_ALT,
    "Shift": MOD_SHIFT,
    "Win": MOD_WIN,
}

# Qt QKeySequence PortableText 與 Windows 常見別名。
_SPECIAL_KEYS = {
    "SPACE": ("Space", 0x20),
    "TAB": ("Tab", 0x09),
    "BACKSPACE": ("Backspace", 0x08),
    "ENTER": ("Enter", 0x0D),
    "RETURN": ("Enter", 0x0D),
    "ESC": ("Esc", 0x1B),
    "ESCAPE": ("Esc", 0x1B),
    "DEL": ("Del", 0x2E),
    "DELETE": ("Del", 0x2E),
    "INS": ("Ins", 0x2D),
    "INSERT": ("Ins", 0x2D),
    "HOME": ("Home", 0x24),
    "END": ("End", 0x23),
    "PGUP": ("PgUp", 0x21),
    "PAGEUP": ("PgUp", 0x21),
    "PGDN": ("PgDown", 0x22),
    "PGDOWN": ("PgDown", 0x22),
    "PAGEDOWN": ("PgDown", 0x22),
    "UP": ("Up", 0x26),
    "DOWN": ("Down", 0x28),
    "LEFT": ("Left", 0x25),
    "RIGHT": ("Right", 0x27),
    "PRINT": ("Print", 0x2C),
    "PRINTSCREEN": ("Print", 0x2C),
    "PAUSE": ("Pause", 0x13),
}


@dataclass(frozen=True, slots=True)
class Hotkey:
    """單一按鍵組合；modifiers 依 Ctrl、Alt、Shift、Win 的固定順序排列。"""

    modifiers: tuple[str, ...]
    key: str
    vk: int

    @property
    def canonical(self) -> str:
        return "+".join((*self.modifiers, self.key))

    def win32_parameters(self) -> tuple[int, int]:
        """回傳 RegisterHotKey 的 fsModifiers（含 MOD_NOREPEAT）與 vk。"""
        modifiers = MOD_NOREPEAT
        for name in self.modifiers:
            modifiers |= _MODIFIER_BITS[name]
        return modifiers, int(self.vk)


def _parse_key(token: str) -> tuple[str, int]:
    token = token.strip()
    if not token:
        raise ValueError("缺少快捷鍵主鍵")
    upper = token.upper()
    if len(token) == 1 and token.isalnum() and token.isascii():
        vk = ord(upper)
        return upper, vk
    if upper.startswith("F") and upper[1:].isdigit():
        number = int(upper[1:])
        if 1 <= number <= 24:
            return f"F{number}", 0x70 + number - 1
    special = _SPECIAL_KEYS.get(upper)
    if special is not None:
        return special
    raise ValueError(f"不支援的快捷鍵主鍵：{token}")


def parse_hotkey(text: str | None) -> Hotkey | None:
    """空字串代表停用；無效字串丟出 ValueError。"""
    if text is None:
        return None
    raw = str(text).strip()
    if not raw:
        return None
    parts = [part.strip() for part in raw.split("+")]
    if any(not part for part in parts):
        raise ValueError("快捷鍵格式錯誤；不支援需要按 Shift 的加號鍵")
    key_token = parts[-1]
    key, vk = _parse_key(key_token)
    modifiers: set[str] = set()
    for token in parts[:-1]:
        canonical = _MODIFIER_ALIASES.get(token.lower())
        if canonical is None:
            raise ValueError(f"無法辨識的修飾鍵：{token}")
        modifiers.add(canonical)
    if not modifiers and not (
        key.startswith("F") and key[1:].isdigit()
    ):
        raise ValueError(
            "快捷鍵至少需要 Ctrl、Alt、Shift 或 Win 修飾鍵（F1–F24 可單獨使用）"
        )
    ordered = tuple(name for name in MODIFIER_ORDER if name in modifiers)
    return Hotkey(ordered, key, vk)


def normalize_hotkey(text: str | None) -> str | None:
    parsed = parse_hotkey(text)
    return None if parsed is None else parsed.canonical
