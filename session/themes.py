"""只接受声明式主题。GTK、niri 和终端分别消费同一份已验证的外观参数。"""

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re

DEFAULT = "sunbaked"
ROLES = (
    "base surface field ink secondary muted line ledge well readout "
    "picked blush hero cocoa good warn error accent focus"
).split()


@dataclass(frozen=True)
class Style:
    radius: int = 10
    panelRadius: int = 16
    windowRadius: int = 16
    voiceRadius: int = 25
    frame: str = "flat"
    header: str = "plain"
    font: str = "sans"
    icons: str = "symbolic"
    meter: str = "bars"
    englishFont: str = "inherit"

    def override(self, values):
        # 样式只能选择宿主提供的绘制方式，不能拼接用户 CSS、KDL 或脚本。
        if type(values) is not dict:
            raise ValueError
        for key, value in values.items():
            if key in ("radius", "panelRadius", "windowRadius", "voiceRadius"):
                if type(value) is not int or not 0 <= value <= 32:
                    raise ValueError
            elif value not in OPTIONS[key]:
                raise ValueError
        return replace(self, **values)


OPTIONS = {
    "frame": ("keycap", "flat", "soft"),
    "header": ("striped", "plain"),
    "font": ("mono", "sans"),
    "englishFont": ("inherit", "space-grotesk"),
    "icons": ("pixel", "symbolic"),
    "meter": ("blocks", "bars", "wave"),
}
RETRO = Style(
    3, 4, 3, 4, "keycap", "striped", "mono", "pixel", "blocks", "space-grotesk"
)


@dataclass(frozen=True)
class Theme:
    key: str
    name: str
    style: Style
    colors: dict

    def selected_ink(self):
        # 色板和键面独立组合时，优先沿用正文色；对比不足再换深浅墨色。
        def luminance(color):
            channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
            return sum(
                w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
                for w, v in zip((0.2126, 0.7152, 0.0722), channels)
            )

        bg = luminance(self.colors["picked"]) + 0.05
        fg = luminance(self.colors["ink"]) + 0.05
        if max(bg / fg, fg / bg) >= 4.5:
            return self.colors["ink"]
        return "#000000" if bg / 0.05 > 1.05 / bg else "#FFFFFF"

    def terminal(self):
        # 终端使用深色读数区，避免浅纸色背景与已配置的 ANSI 亮色冲突。
        c = self.colors
        return [c["well"][1:], c["readout"][1:]]

    def niri(self, width):
        c = self.colors
        return f"""layout {{
    default-column-width {{ proportion 0.{width}; }}
    background-color "{c["base"]}"
    focus-ring {{
        active-color "{c["focus"]}"
        inactive-color "{c["ledge"]}"
    }}
}}
window-rule {{
    geometry-corner-radius {self.style.windowRadius}
    clip-to-geometry true
}}
"""


def palette(values):
    colors = values.split()
    if len(colors) != len(ROLES):
        raise ValueError("内置主题的色板不完整")
    return dict(zip(ROLES, ("#" + c for c in colors)))


BUILTINS = {
    theme.key: theme
    for theme in (
        Theme(
            DEFAULT,
            "日晒",
            RETRO,
            palette(
                "FAF0E8 FFFAF6 F3E8E2 1E1718 6D625F A89C96 1E1718 B4ACA2 191919 D2CEC8 "
                "B0E3DC F2D2E1 FAC869 442E0F 20594F 794400 9A3435 1E1718 1E1718"
            ),
        ),
        Theme(
            "after-hours",
            "暮色",
            RETRO,
            palette(
                "1E1A1B 2A2526 3A3334 F7EEE7 B8ADA8 998C87 F7EEE7 0E0B0C 000000 D2CEC8 "
                "7FBFB6 5A3E4B E8B456 2A1C08 9BDED4 F0C37D FFADA7 F7EEE7 F7EEE7"
            ),
        ),
        Theme(
            "night",
            "夜航",
            Style(),
            palette(
                "0D121B 171F2C 243042 F1F5FB B2BFD1 97A7B9 334052 42536B 171F2C F1F5FB "
                "244A65 202B3B 8DD5FF 0D1A24 80E1BE FFD08A FF9DA6 8DD5FF 8DD5FF"
            ),
        ),
        Theme(
            "cirrus",
            "云岚",
            Style(
                radius=20,
                panelRadius=26,
                windowRadius=24,
                voiceRadius=30,
                frame="soft",
                meter="wave",
            ),
            palette(
                "E8EAF3 FCFDFF F0F2F9 212439 5B6079 8B90A6 DDE1EF BDC3D9 212439 EDF0FC "
                "E2DEFF D8EAE8 5142B3 FFFFFF 166951 8A510A AD3446 5142B3 6452C9"
            ),
        ),
    )
}


def config_dir():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "ab-de"


def custom(key):
    if not isinstance(key, str) or not re.fullmatch("[a-z][a-z0-9-]{0,40}", key):
        return None
    path = config_dir() / "themes" / key / "theme.json"
    try:
        if not path.is_file() or path.stat().st_size > 16384:
            return None
        data = json.loads(path.read_text())
        if type(data) is not dict or data.keys() - {
            "name",
            "extends",
            "colors",
            "style",
        }:
            return None
        name, colors = data["name"], data.get("colors", {})
        if (
            not isinstance(name, str)
            or not name.isprintable()
            or not 1 <= len(name.strip()) <= 18
        ):
            return None
        if type(colors) is not dict or colors.keys() - set(ROLES):
            return None
        if not all(
            isinstance(c, str) and re.fullmatch("#[0-9a-fA-F]{6}", c)
            for c in colors.values()
        ):
            return None
        parent = BUILTINS[data["extends"]]
        return replace(
            parent,
            key=key,
            name=name.strip(),
            colors={**parent.colors, **colors},
            # 旧自定义主题沿用原有字体，只有主动指定时才切换英文字体。
            style=replace(parent.style, englishFont="inherit").override(
                data.get("style", {})
            ),
        )
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def resolve(key):
    if isinstance(key, str):
        if key in BUILTINS:
            return BUILTINS[key]
        theme = custom(key)
        if theme:
            return theme
    return BUILTINS[DEFAULT]


def available():
    yield from BUILTINS.values()
    try:
        folders = sorted((config_dir() / "themes").iterdir())
    except OSError:
        return
    for folder in folders:
        if folder.name not in BUILTINS and (theme := custom(folder.name)):
            yield theme
