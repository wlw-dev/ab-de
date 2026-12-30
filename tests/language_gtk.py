"""隔离 Wayland 输出中，检查切换语言后现有设置、重开面板和窄屏触控。"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import language
import settings
from settings import GLib, Gtk


def pump():
    for _ in range(32):
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        time.sleep(0.01)


def family(label):
    context = label.get_pango_context()
    return context.load_font(context.get_font_description()).describe().get_family()


def inspect(widget):
    if not widget.get_mapped():
        return
    if isinstance(widget, Gtk.Button):
        a = widget.get_allocation()
        assert min(a.width, a.height) >= 44, (
            widget.get_accessible().get_name(),
            a.width,
            a.height,
        )
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            inspect(child)


def check_about(app, title):
    tab = app.tabs[settings.ABOUT]
    assert tab.get_accessible().get_name() == title
    tab.clicked()
    for _ in range(10):
        pump()
        if not app.busy:
            break
    assert app.info and app.info["os"] and len(app.controls) == 1
    assert app.win.get_preferred_width()[0] <= 320
    inspect(app.win)
    adjustment = app.scroll.get_vadjustment()
    if adjustment.get_upper() > adjustment.get_page_size():
        app.key(None, SimpleNamespace(keyval=settings.Gdk.KEY_Down))
        assert adjustment.get_value() > 0
    previous = app.info
    app.controls[0].clicked()
    for _ in range(10):
        pump()
        if not app.busy:
            break
    assert app.info and app.info is not previous
    app.back()
    assert not app.in_detail


with tempfile.TemporaryDirectory() as tmp:
    os.environ["XDG_CONFIG_HOME"] = tmp
    os.environ.pop("AB_MOTION_DIR", None)
    language.save("zh")
    app = settings.Settings()
    pump()
    app.tabs[0].clicked()
    pump()
    assert app.caption.get_text() == "系统设置"
    original = family(app.caption)
    app.controls[0].clicked()
    pump()
    assert language.read() == "en" and app.caption.get_text() == "Settings"
    assert family(app.caption) == "Space Grotesk", family(app.caption)
    assert app.tabs[0].get_accessible().get_name() == "Desktop"
    assert app.controls[0].get_accessible().get_name() == "Language English"
    assert app.win.get_preferred_width()[0] <= 320
    inspect(app.win)
    for control in app.theme_buttons:
        assert not control.get_child().get_children()[-1].get_layout().is_ellipsized()
    if os.getenv("CAPTURE"):
        subprocess.run(["grim", "settings-en.png"], check=True)
    check_about(app, "About")
    app.win.destroy()
    pump()
    other = settings.Settings()
    other.tabs[0].clicked()
    pump()
    assert other.win.get_title() == "Settings"
    assert family(other.caption) == "Space Grotesk"
    other.controls[0].clicked()
    pump()
    assert language.read() == "zh" and other.caption.get_text() == "系统设置"
    assert family(other.caption) == original
    inspect(other.win)
    check_about(other, "关于本机")
    other.win.destroy()
    print("通过中英文双向切换、重开设置、触控尺寸和窄屏布局")
