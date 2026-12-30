"""在独立受管 niri 会话验证换肤、热重载、点击范围与图层。"""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import settings
import motion
import themes
import voice_bar
from gi.repository import GLib, Gtk

assert (
    os.getenv("AB_TEST_THEME") == "1"
    and motion.managed()
    and os.getenv("XDG_CONFIG_HOME")
)
context = GLib.MainContext.default()


def pump(duration=0.25):
    until = time.monotonic() + duration
    while time.monotonic() < until:
        while context.pending():
            context.iteration(False)
        time.sleep(0.008)


def shot(name):
    if os.getenv("CAPTURE"):
        subprocess.run(["grim", "sun-" + name + ".png"], check=True)


def targets(root):
    if not root.get_mapped():
        return
    if isinstance(root, Gtk.Button):
        width = root.get_allocated_width()
        height = root.get_allocated_height()
        assert min(width, height) >= 44, (
            root.get_accessible().get_name(),
            width,
            height,
        )
    if isinstance(root, Gtk.Container):
        for child in root.get_children():
            targets(child)


settings.GLib.set_prgname("ab-settings")
app = settings.Settings()
pump(0.65)
assert app.win.get_preferred_width()[0] <= 320
app.tabs[0].clicked()
pump()
rect = app.win.get_allocation()
print("设置可用空间", rect.width, rect.height)
available = list(themes.available())
for theme in available[1:] + [themes.BUILTINS[themes.DEFAULT]]:
    control = next(
        w
        for w in app.controls
        if (w.get_accessible().get_name() or "").startswith("主题 ")
        and theme.name in w.get_accessible().get_name()
    )
    control.grab_focus()
    control.clicked()
    for _ in range(80):
        pump(0.07)
        if not app.busy and app.win.ab_theme.key == theme.key:
            break
    assert not app.busy and app.win.ab_theme.key == theme.key, (theme.key, app.feedback)
    pump(0.35)
    targets(app.win)
    assert app.win.get_preferred_width()[0] <= 320
    assert len(app.theme_buttons) == len(available)
    assert app.win.ab_theme.style == theme.style
    # 悬停不能覆盖选中底色，否则深色主题上的深字会消失。
    chosen = next(w for w in app.controls if w.get_style_context().has_class("chosen"))
    style = chosen.get_style_context()
    chosen.set_state_flags(Gtk.StateFlags.PRELIGHT, False)
    pump(0.15)
    assert style.get_property("background-color", chosen.get_state_flags()).equal(
        style.lookup_color("picked")[1]
    )
    chosen.unset_state_flags(Gtk.StateFlags.PRELIGHT)
    for control in app.theme_buttons:
        assert not control.get_child().get_children()[-1].get_layout().is_ellipsized()
    assert motion.read(motion.preferences())["theme"] == theme.key
    assert (
        json.loads((motion.managed() / "state").read_text())["terminal"]
        == theme.terminal()
    )
    print("主题已生效", theme.key)
    if theme.key == "cirrus":
        live_bar = voice_bar.Bar(False, lambda *a, **kw: None, lambda: None)
        live_bar.update("正在听", "")
        live_bar.partial("帮我把视频压缩以后备份", 6)
        live_bar.level([0.1, 0.3, 0.6, 1, 0.7, 0.4, 0.15] * 3)
        pump()
        targets(live_bar.win)
        shot("wave")
    if theme.key == themes.DEFAULT:
        # 重载样式不能丢失尚在修订的字幕。
        assert live_bar.win.ab_theme.key == theme.key
        assert live_bar.caption.get_text() == "帮我把视频压缩以后备份"
        assert theme.colors["secondary"] in live_bar.caption.get_label()
        live_bar.win.destroy()
        pump()
    shot(theme.key)
bar = voice_bar.Bar(False, lambda *a, **kw: None, lambda: None)
bar.update("正在听", "")
bar.partial("帮我把视频压缩以后备份", 6)
bar.level(
    [
        0.15,
        0.4,
        0.81,
        1,
        0.7,
        0.4,
        0.3,
        0.1,
        0.1,
        0.2,
        0.6,
        0.5,
        0.8,
        1,
        0.5,
        0.4,
        0.2,
        0.2,
        0.7,
        0.55,
        0.32,
    ]
)
pump()
targets(bar.win)
shot("listen")
bar.update("写入 · 文本编辑器", "帮我把视频压缩以后备份", dict(kind="text"))
pump()
targets(bar.win)
shot("confirm")
assert "文本编辑器" in bar.caption.get_text()
bar.win.destroy()
app.win.destroy()
print("通过主题热更新、终端颜色、持久化与触控目标检查")
