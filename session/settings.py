"""本机语音配置页。已有密钥只显示状态，空白保留，明确勾选才删除。"""

import gi
from providers import load, save, Problem
from voice import microphone

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk, Gdk, GLib  # noqa: E402

GLib.set_prgname("ab-settings")
win = Gtk.Window(title="系统设置")
win.connect("destroy", Gtk.main_quit)
rect = win.get_display().get_monitor(0).get_geometry()
win.set_default_size(min(570, rect.width - 36), min(580, rect.height - 36))
css = Gtk.CssProvider()
css.load_from_data(b"""
window, viewport {background:#202328;color:#f3f5f7;}
label, entry, button {font:17px sans-serif;color:#f3f5f7;}
#title {font-size:25px;font-weight:bold;}
#detail {color:#b6c9db;font-size:16px;}
#status {color:#7fc8ff;}
entry, button {background:#313740;border:2px solid #444e58;padding:8px;box-shadow:none;text-shadow:none;}
entry:focus, button:focus, checkbutton:focus {border-color:#7fc8ff;outline:2px solid #7fc8ff;}
""")
Gtk.StyleContext.add_provider_for_screen(win.get_screen(), css, 600)
scroll = Gtk.ScrolledWindow()
scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
win.add(scroll)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
box.set_border_width(20)
scroll.add(box)


def label(text, name=""):
    item = Gtk.Label(label=text, xalign=0)
    item.set_name(name)
    item.set_line_wrap(True)
    item.set_max_width_chars(20)
    box.pack_start(item, False, False, 0)
    return item


label("系统设置   /   语音与助手", "title")
label(
    "RT 由豆包转写，DeepSeek 理解意图。\nLT + RT 仅用豆包听写。服务商可能按用量计费。",
    "detail",
)
fields = {}
for key, title in (("doubao", "豆包语音"), ("deepseek", "DeepSeek")):
    row = Gtk.Box(spacing=6)
    caption = Gtk.Label(label=title, xalign=0)
    row.pack_start(caption, True, True, 0)
    clear = Gtk.CheckButton(label="移除")
    row.pack_end(clear, False, False, 0)
    box.pack_start(row, False, False, 0)
    entry = Gtk.Entry()
    entry.set_width_chars(10)
    entry.set_visibility(False)
    entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    clear.connect(
        "toggled", lambda btn, field=entry: field.set_sensitive(not btn.get_active())
    )
    box.pack_start(entry, False, False, 0)
    fields[key] = (entry, clear, caption, title)

try:
    microphone()
    label("麦克风已连接", "detail")
except Exception:
    label("未找到可用麦克风，可以先保存密钥", "detail")
label("API Key 仅保存在本机。使用键盘输入，留空保留原值。", "detail")
status = label("", "status")
button = Gtk.Button(label="保存设置")
box.pack_start(button, False, False, 0)


def update(button=None):
    try:
        values = load()
        if button:
            for key, (entry, clear, caption, title) in fields.items():
                if clear.get_active():
                    values.pop(key, None)
                elif entry.get_text().strip():
                    values[key] = entry.get_text().strip()
            save(values)
        for key, (entry, clear, caption, title) in fields.items():
            entry.set_text("")
            caption.set_text(
                title + ("  ·  已配置" if key in values else "  ·  未配置")
            )
            entry.set_placeholder_text(
                "输入新密钥可替换" if key in values else "输入 API Key"
            )
            clear.set_active(False)
            clear.set_sensitive(key in values)
        status.set_text(
            "已保存，下次按 RT 生效" if button else "↑ ↓ 选择    A 操作    B 关闭"
        )
    except Problem as e:
        status.set_text(str(e))
    except OSError:
        status.set_text("无法保存，请检查用户目录权限")


def keypress(_, event):
    if event.keyval == Gdk.KEY_Escape:
        win.destroy()
    elif event.keyval in (Gdk.KEY_Up, Gdk.KEY_Down):
        direction = (
            Gtk.DirectionType.TAB_FORWARD
            if event.keyval == Gdk.KEY_Down
            else Gtk.DirectionType.TAB_BACKWARD
        )
        win.child_focus(direction)
    elif event.keyval == Gdk.KEY_Return:
        focus = win.get_focus()
        if isinstance(focus, Gtk.Button):
            focus.clicked()
        else:
            win.child_focus(Gtk.DirectionType.TAB_FORWARD)
    else:
        return False
    return True


button.connect("clicked", update)
win.connect("key-press-event", keypress)
update()
win.show_all()
fields["doubao"][0].grab_focus()
Gtk.main()
