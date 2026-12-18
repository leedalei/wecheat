"""TUI 主题：移植 hurt 的 6 套配色，并按 COLORFGBG 自动判定深浅。

判定规则与 hurt 一致：只有终端明确上报浅色背景（COLORFGBG 的 bg 为 7 或 15）才用浅色，
其余一律深色；不参考 macOS 系统外观，避免深色终端 + 浅色系统外观时整屏发白。
"""
from __future__ import annotations

import os

from textual.theme import Theme

THEME_ENV = "WECHEAT_THEME"

PRESET_LABELS = {
    "github-light": ("GitHub Light", "Light · 极简纯白冷灰，Linear / GitHub 风格"),
    "flexoki-light": ("Flexoki Light", "Light · 温暖纸张与低饱和墨水色卡"),
    "catppuccin-latte": ("Catppuccin Latte", "Light · 柔和柔雾浅灰白，久看不刺眼"),
    "tokyo-night": ("Tokyo Night", "Dark · 深邃静谧暗蓝，终端社区经典"),
    "flexoki-dark": ("Flexoki Dark", "Dark · 沉静墨黑纸感，温润低对比"),
    "catppuccin-mocha": ("Catppuccin Mocha", "Dark · 柔和深炭色卡，层次细腻"),
}

PRESET_ORDER = [
    "github-light", "flexoki-light", "catppuccin-latte",
    "tokyo-night", "flexoki-dark", "catppuccin-mocha",
]

# 每个预设：canvas_bg / modal_bg / select_f / select_u / fg / muted / subtle / separator /
# border_f / border_u / border_e / border_d / accent / accent_fg / success / warning / danger / dark
PALETTES = {
    "github-light": {
        "canvas_bg": (255, 255, 255), "modal_bg": (246, 248, 250),
        "select_f": (235, 240, 247), "select_u": (244, 246, 249),
        "fg": (31, 35, 40), "muted": (101, 109, 118), "subtle": (158, 167, 176),
        "separator": (229, 233, 238),
        "border_f": (87, 96, 106), "border_u": (216, 222, 228),
        "border_e": (26, 127, 55), "border_d": (207, 34, 46),
        "accent": (9, 105, 218), "accent_fg": (255, 255, 255),
        "success": (26, 127, 55), "warning": (154, 103, 0), "danger": (207, 34, 46),
        "dark": False,
    },
    "flexoki-light": {
        "canvas_bg": (255, 252, 240), "modal_bg": (242, 240, 229),
        "select_f": (239, 237, 229), "select_u": (245, 244, 239),
        "fg": (28, 27, 26), "muted": (111, 110, 105), "subtle": (165, 163, 155),
        "separator": (226, 224, 215),
        "border_f": (87, 86, 83), "border_u": (220, 218, 208),
        "border_e": (36, 131, 123), "border_d": (175, 48, 41),
        "accent": (32, 94, 166), "accent_fg": (255, 252, 240),
        "success": (36, 131, 123), "warning": (173, 131, 1), "danger": (175, 48, 41),
        "dark": False,
    },
    "catppuccin-latte": {
        "canvas_bg": (239, 241, 245), "modal_bg": (230, 233, 239),
        "select_f": (220, 224, 232), "select_u": (230, 233, 239),
        "fg": (76, 79, 105), "muted": (108, 111, 133), "subtle": (156, 160, 176),
        "separator": (204, 208, 218),
        "border_f": (108, 111, 133), "border_u": (204, 208, 218),
        "border_e": (64, 160, 43), "border_d": (210, 15, 57),
        "accent": (30, 102, 245), "accent_fg": (239, 241, 245),
        "success": (64, 160, 43), "warning": (223, 142, 29), "danger": (210, 15, 57),
        "dark": False,
    },
    "tokyo-night": {
        "canvas_bg": (26, 27, 38), "modal_bg": (36, 40, 59),
        "select_f": (41, 46, 66), "select_u": (31, 35, 53),
        "fg": (192, 202, 245), "muted": (130, 139, 184), "subtle": (86, 95, 137),
        "separator": (41, 46, 66),
        "border_f": (122, 162, 247), "border_u": (59, 66, 97),
        "border_e": (115, 218, 202), "border_d": (247, 118, 142),
        "accent": (122, 162, 247), "accent_fg": (26, 27, 38),
        "success": (115, 218, 202), "warning": (224, 175, 104), "danger": (247, 118, 142),
        "dark": True,
    },
    "flexoki-dark": {
        "canvas_bg": (16, 15, 15), "modal_bg": (28, 27, 26),
        "select_f": (45, 44, 42), "select_u": (34, 33, 31),
        "fg": (206, 205, 195), "muted": (135, 133, 128), "subtle": (95, 93, 88),
        "separator": (52, 51, 49),
        "border_f": (154, 151, 144), "border_u": (52, 51, 49),
        "border_e": (58, 169, 159), "border_d": (209, 77, 65),
        "accent": (67, 133, 190), "accent_fg": (16, 15, 15),
        "success": (58, 169, 159), "warning": (208, 162, 21), "danger": (209, 77, 65),
        "dark": True,
    },
    "catppuccin-mocha": {
        "canvas_bg": (30, 30, 46), "modal_bg": (49, 50, 68),
        "select_f": (69, 71, 90), "select_u": (49, 50, 68),
        "fg": (205, 214, 244), "muted": (166, 173, 200), "subtle": (108, 112, 134),
        "separator": (69, 71, 90),
        "border_f": (180, 190, 254), "border_u": (69, 71, 90),
        "border_e": (166, 227, 161), "border_d": (243, 139, 168),
        "accent": (137, 180, 250), "accent_fg": (30, 30, 46),
        "success": (166, 227, 161), "warning": (249, 226, 175), "danger": (243, 139, 168),
        "dark": True,
    },
}

MODE_ALIASES = {
    "auto": None,
    "light": "github-light",
    "dark": "tokyo-night",
    "github": "github-light",
    "latte": "catppuccin-latte",
    "tokyo": "tokyo-night",
    "tokyonight": "tokyo-night",
    "mocha": "catppuccin-mocha",
}


def _hex(rgb):
    return "#%02x%02x%02x" % rgb


def detect_mode() -> str:
    value = os.environ.get("COLORFGBG", "")
    if value:
        background = value.split(";")[-1].strip()
        if background.isdigit() and int(background) in (7, 15):
            return "light"
    return "dark"


def resolve(name):
    """把用户输入（auto/light/dark/预设名/别名）解析成预设名。"""
    key = (name or "auto").strip().lower()
    if key in PALETTES:
        return key
    if key in MODE_ALIASES:
        target = MODE_ALIASES[key]
        if target:
            return target
        return "github-light"
    raise ValueError("未知主题：" + str(name))


def build_theme(preset: str) -> Theme:
    palette = PALETTES[preset]
    return Theme(
        name=preset,
        primary=_hex(palette["accent"]),
        secondary=_hex(palette["border_f"]),
        accent=_hex(palette["accent"]),
        foreground=_hex(palette["fg"]),
        background=_hex(palette["canvas_bg"]),
        surface=_hex(palette["modal_bg"]),
        panel=_hex(palette["select_u"]),
        boost=_hex(palette["select_f"]),
        success=_hex(palette["success"]),
        warning=_hex(palette["warning"]),
        error=_hex(palette["danger"]),
        dark=palette["dark"],
        variables={
            "text-muted": _hex(palette["muted"]),
            "text-subtle": _hex(palette["subtle"]),
            "separator": _hex(palette["separator"]),
            "border-focused": _hex(palette["border_f"]),
            "border-unfocused": _hex(palette["border_u"]),
            "border-editing": _hex(palette["border_e"]),
            "border-danger": _hex(palette["border_d"]),
            "accent-fg": _hex(palette["accent_fg"]),
            "select-focused": _hex(palette["select_f"]),
            "select-unfocused": _hex(palette["select_u"]),
        },
    )


def register_all(app):
    for preset in PRESET_ORDER:
        app.register_theme(build_theme(preset))


def next_preset(current: str) -> str:
    if current not in PRESET_ORDER:
        return PRESET_ORDER[0]
    return PRESET_ORDER[(PRESET_ORDER.index(current) + 1) % len(PRESET_ORDER)]


def preset_label(preset: str) -> str:
    label, description = PRESET_LABELS.get(preset, (preset, ""))
    return label + "（" + description + "）"


def palette_hex(preset: str) -> dict:
    """返回指定预设的十六进制色卡，供 Rich 气泡与顶/底栏使用。"""
    raw = PALETTES.get(preset) or PALETTES["github-light"]
    return {k: (_hex(v) if isinstance(v, tuple) else v) for k, v in raw.items()}
