"""按需打开一个 Wayland 图层。应用数据和按键动作由 Rust 宿主提供。"""

import json
import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell as Layer  # noqa: E402

# 手柄可能在 GTK 初始化期间已有输入，避免文本缓冲吞掉下一行。
source = os.fdopen(0, "rb", buffering=0)
items = json.loads(source.readline())
position = 0
win = Gtk.Window()
Layer.init_for_window(win)
Layer.set_namespace(win, "ab-launcher")
Layer.set_layer(win, Layer.Layer.OVERLAY)
Layer.set_keyboard_mode(win, Layer.KeyboardMode.EXCLUSIVE)
css = Gtk.CssProvider()
css.load_from_data(b"""
window {background:#202328;color:#f3f5f7;border:4px solid #7fc8ff;}
label {font: 22px sans-serif;}
#heading {font-weight:bold;font-size:25px;}
#help, #detail {color:#a7b6c5;font-size:17px;}
button {border:0;border-radius:0;background:none;box-shadow:none;
        color:#f3f5f7;text-shadow:none; padding:12px 16px;}
button.selected {background:#7fc8ff;color:#121c26;}
button.selected #detail {color:#1a435f;}
""")
Gtk.StyleContext.add_provider_for_screen(
    win.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
)
body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
body.set_border_width(18)
body.set_size_request(450, -1)
win.add(body)


def label(text, name=""):
    widget = Gtk.Label(label=text, xalign=0)
    widget.set_name(name)
    widget.set_ellipsize(3)
    return widget


heading = label("应用", "heading")
body.pack_start(heading, False, False, 6)
rows = []
help_text = label("↑ ↓ 选择      A 打开      B 返回", "help")


def draw():
    offset = min(max(0, position - 3), max(0, len(items) - 6))
    heading.set_text(
        f"应用     {position + 1} / {len(items)}" if items else "没有可启动的应用"
    )
    for idx, button in enumerate(rows):
        button.set_visible(offset <= idx < offset + 6)
        style = button.get_style_context()
        if idx == position:
            style.add_class("selected")
        else:
            style.remove_class("selected")
    missing = items[position]["missing"] if items else []
    help_text.set_text(
        "待安装  " + ", ".join(missing) if missing else "↑ ↓ 选择      A 打开      B 返回"
    )


def action(name):
    global position
    if name == "cancel":
        Gtk.main_quit()
    elif items:
        if name == "open" and not items[position]["missing"]:
            print(position, flush=True)
            Gtk.main_quit()
        elif name in ("next", "prev"):
            position = max(
                0, min(len(items) - 1, position + (1 if name == "next" else -1))
            )
            draw()


def tap(_, idx):
    global position
    position = idx
    draw()
    action("open")


for index, item in enumerate(items):
    button = Gtk.Button()
    button.set_can_focus(False)
    row = Gtk.Box(spacing=18)
    row.pack_start(label(item["title"]), True, True, 0)
    row.pack_end(label(item["cmd"], "detail"), False, False, 0)
    button.add(row)
    button.connect("clicked", tap, index)
    rows.append(button)
    body.pack_start(button, False, False, 0)
body.pack_end(help_text, False, False, 6)


def incoming(_, condition):
    data = source.readline()
    if not data:
        Gtk.main_quit()
        return False
    action(data.decode().strip())
    return True


def keypress(_, event):
    key = Gdk.keyval_name(event.keyval)
    action(
        {"Up": "prev", "Down": "next", "Escape": "cancel", "Return": "open"}.get(key)
    )
    return True


GLib.io_add_watch(source.fileno(), GLib.IO_IN | GLib.IO_HUP, incoming)
win.connect("key-press-event", keypress)
win.connect("destroy", lambda *_: Gtk.main_quit())
win.show_all()
draw()
Gtk.main()
