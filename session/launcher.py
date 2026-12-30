"""启动器复用可见行。菜单顺序与动作由宿主和 Recipe 决定。"""

from language import app_title, tr
import json
import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell as Layer  # noqa: E402
from appearance import modal_panel, present, style, stripe, close_button  # noqa: E402

source = os.fdopen(0, "rb", buffering=0)
items = json.loads(source.readline())
if os.getenv("AB_MENU_COMPOSE") == "1":
    items.append(dict(id="", title=tr("新建应用"), kind="compose", missing=[]))
recipes = items
desktop = None
if os.getenv("AB_MENU_DIRECTORY") == "1":
    from native import Desktop

    desktop = Desktop()
    items = desktop.items(recipes)


def finish(choice):
    if desktop:
        desktop.send(choice)
    else:
        print(choice, flush=True)
    Gtk.main_quit()


selection = os.getenv("AB_MENU_SELECTION")
position = next(
    (
        i
        for i, item in enumerate(items)
        if selection and selection in (item["id"], item.get("recipe"))
    ),
    0,
)
offset = 0
win = Gtk.Window()
Layer.init_for_window(win)
Layer.set_namespace(win, "ab-launcher")
Layer.set_layer(win, Layer.Layer.OVERLAY)
Layer.set_keyboard_mode(win, Layer.KeyboardMode.EXCLUSIVE)
rect, compact = style(win)
body = modal_panel(win, compact)
body.set_size_request(min(480, rect.width - (38 if compact else 60)), -1)


def label(text, name=""):
    widget = Gtk.Label(label=text, xalign=0)
    widget.set_name(name)
    widget.set_ellipsize(3)
    return widget


head = Gtk.Box(spacing=10)
head.get_style_context().add_class("titlebar")
grid = Gtk.Image.new_from_icon_name("view-grid-symbolic", Gtk.IconSize.LARGE_TOOLBAR)
grid.get_style_context().add_class("accent")
head.pack_start(grid, False, False, 0)
heading = label(tr("应用") if items else tr("没有可启动的应用"), "heading")
head.pack_start(heading, False, False, 0)
stripe(head, True)
count = label("", "detail")
head.pack_start(count, False, False, 0)
head.pack_end(close_button(lambda: action("cancel")), False, False, 0)
if os.getenv("AB_MENU_ACTIONS") == "1":

    def show_actions(*_):
        win.hide()
        win.get_display().sync()
        finish("actions")

    actions = Gtk.Button(label=tr("动作"))
    actions.set_can_focus(False)
    actions.set_tooltip_text(tr("当前应用动作 · 单点 LT"))
    actions.connect("clicked", show_actions)
    head.pack_end(actions, False, False, 0)
body.pack_start(head, False, False, 0)
listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
body.pack_start(listing, True, True, 0)
review = Gtk.ScrolledWindow()
review.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
review.set_size_request(-1, max(74, min(230, rect.height - 235)))
details = Gtk.Label(xalign=0, yalign=0)
details.set_line_wrap(True)
details.set_line_wrap_mode(2)
details.set_max_width_chars(1)
review.add(details)
body.pack_start(review, True, True, 0)
review.set_no_show_all(True)
details.get_parent().show_all()
checking = False
message = ""
pages = []
blocked = False
if not compact:
    body.pack_start(Gtk.Separator(), False, False, 0)
keys = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
keyboard = not os.environ.get("AB_INPUT_DEVICE") and not os.environ.get("AB_INPUT_MAP")
prev = Gtk.Button.new_from_icon_name("go-up-symbolic", Gtk.IconSize.BUTTON)
next_btn = Gtk.Button.new_from_icon_name("go-down-symbolic", Gtk.IconSize.BUTTON)
prev.get_accessible().set_name(tr("上一项"))
next_btn.get_accessible().set_name(tr("下一项"))
open_btn = Gtk.Button(
    label=(
        tr("打开") if compact else (tr("Enter  打开") if keyboard else tr("A  打开"))
    )
)
open_label = open_btn.get_label()
open_btn.set_name("primary")
open_btn.set_can_focus(False)
prev.set_can_focus(False)
next_btn.set_can_focus(False)
open_btn.set_size_request(112 if compact else 184, -1)
keys.pack_start(prev, False, False, 0)
keys.pack_start(open_btn, True, True, 0)
keys.pack_start(next_btn, False, False, 0)
body.pack_start(keys, False, False, 0)
help_text = label("")
help_text.get_style_context().add_class("warning")
body.pack_start(help_text, False, False, 0)
rows = []


# 始终保留系统符号，切换点阵风格时只替换绘制方式。
def icon_for(item):
    if item.get("kind") == "software":
        return "system-software-install-symbolic"
    if item.get("kind") == "compose":
        return "list-add-symbolic"
    if item.get("id", "").startswith("personal-"):
        return "applications-engineering-symbolic"
    icon = {
        "terminal": "utilities-terminal-symbolic",
        "monitor": "power-profile-performance-symbolic",
        "files": "folder-symbolic",
        "editor": "accessories-text-editor-symbolic",
        "vim": "document-edit-symbolic",
        "settings": "preferences-system-symbolic",
        "copy": "edit-copy-symbolic",
        "compressor": "video-x-generic-symbolic",
    }.get(item.get("id"))
    if icon and Gtk.IconTheme.get_default().has_icon(icon):
        return icon
    return {
        "tui": "utilities-terminal-symbolic",
        "cli": "system-run-symbolic",
        "virtual": "view-grid-symbolic",
    }.get(item.get("kind"), "application-x-executable-symbolic")


def show_icon(image, item):
    if "info" in item:
        if hasattr(image, "glyph"):
            del image.glyph
        icon = item["info"].get_icon()
        if icon and Gtk.IconTheme.get_default().lookup_by_gicon(icon, 24, 0):
            image.set_from_gicon(icon, Gtk.IconSize.LARGE_TOOLBAR)
        else:
            image.set_from_icon_name(
                "application-x-executable", Gtk.IconSize.LARGE_TOOLBAR
            )
    else:
        image.set_from_icon_name(icon_for(item), Gtk.IconSize.LARGE_TOOLBAR)
        image.glyph = glyphs.get(item.get("id") or item.get("kind"), glyphs["app"])
    image.queue_draw()


# 12 × 12 逻辑点，按整数倍绘制，避免轮廓发虚。
PIXELS = {
    "terminal": "000 fff 801 fff 801 a01 901 a79 801 801 fff 000",
    "monitor": "000 fff 801 821 921 929 929 801 fff 060 1f8 000",
    "files": "000 780 840 83f fff 801 801 801 801 801 fff 000",
    "editor": "7f0 418 414 41e 402 5fa 402 5fa 402 5e2 402 7fe",
    "vim": "000 c03 603 606 606 30c 30c 198 198 0f0 060 000",
    "settings": "000 060 060 fff 060 000 018 018 fff 018 000 000",
    "copy": "7f0 410 5fc 504 504 504 704 104 104 1fc 000 000",
    "compressor": "000 fff a05 fff 881 8c1 8e1 8c1 881 fff a05 fff",
    "compose": "000 000 060 060 060 7fe 7fe 060 060 060 000 000",
    "app": "000 7de 452 452 7de 000 7de 452 452 7de 000 000",
}


def pixel_icon(image, cr):
    if win.ab_theme.style.icons != "pixel" or not hasattr(image, "glyph"):
        return False
    ink = image.get_style_context().get_color(image.get_state_flags())
    cr.set_source_rgb(ink.red, ink.green, ink.blue)
    for y, row in enumerate(image.glyph):
        for x in range(12):
            if row & (0x800 >> x):
                cr.rectangle(x * 2, y * 2, 2, 2)
    cr.fill()
    return True


glyphs = {
    key: tuple(int(row, 16) for row in value.split()) for key, value in PIXELS.items()
}


def draw():
    global offset
    if not items:
        keys.hide()
        help_text.hide()
        return
    review.set_visible(checking)
    listing.set_visible(not checking)
    shopping = (pages and pages[0][0][pages[0][1]]["kind"] == "software") or (
        checking and items[position]["kind"] == "software"
    )
    heading.set_text(
        tr("获取软件") if shopping else tr("桌面快捷动作") if pages else tr("应用")
    )
    if os.getenv("AB_MENU_ACTIONS") == "1":
        actions.set_visible(not checking and not pages)
    if checking:
        count.hide()
        keys.show()
        prev.set_sensitive(True)
        next_btn.set_sensitive(True)
        open_btn.set_label(
            tr("返回") if items[position]["kind"] == "software" else tr("打开")
        )
        open_btn.set_sensitive(True)
        help_text.set_text(message)
        help_text.set_visible(bool(message))
        return
    open_btn.set_label(open_label)
    count.set_visible(not compact)
    offset = max(0, min(max(0, position - len(rows) // 2), len(items) - len(rows)))
    count.set_text(f"{position + 1}  /  {len(items)}")
    prev.set_sensitive(position > 0)
    next_btn.set_sensitive(position + 1 < len(items))
    for i, (button, image, title, arrow) in enumerate(rows, offset):
        button.get_parent().set_visible(i < len(items))
        if i >= len(items):
            continue
        item = items[i]
        selected = i == position
        ctx = button.get_style_context()
        (ctx.add_class if selected else ctx.remove_class)("selected")
        if button.item is item:
            if not item["missing"]:
                arrow.set_opacity(1 if selected else 0)
            continue
        button.item = item
        button.more.set_visible(bool(item.get("shortcuts")) and not pages)
        title.set_text(app_title(item.get("id"), item["title"]))
        button.tag.set_text(
            tr("我的应用")
            if item.get("id", "").startswith("personal-")
            else tr("组合动作")
            if item.get("kind") == "compose"
            else tr("增强")
            if item.get("recipe")
            else ""
        )
        button.tag.set_visible(bool(button.tag.get_text()))
        show_icon(image, item)
        if item["missing"]:
            arrow.set_from_icon_name("dialog-warning-symbolic", Gtk.IconSize.BUTTON)
            arrow.set_opacity(1)
            title.set_opacity(0.65)
        else:
            arrow.set_from_icon_name("go-next-symbolic", Gtk.IconSize.BUTTON)
            title.set_opacity(1)
            arrow.set_opacity(1 if selected else 0)
    missing = items[position]["missing"]
    keys.set_visible(True)
    open_btn.set_sensitive(not missing and not blocked)
    detail = message or items[position].get("detail", "")
    help_text.set_text(tr("待安装  ") + ", ".join(missing) if missing else detail)
    help_text.set_visible(bool(missing or detail))


def refresh():
    global items, position, message, blocked, checking, invalid_tap
    invalid_tap = pressing
    old = pages[0][0][pages[0][1]] if pages else items[position]
    updated = desktop.items(recipes)
    index = next(
        (
            i
            for i, item in enumerate(updated)
            if item["id"] == old["id"] and item.get("stamp") == old.get("stamp")
        ),
        None,
    )
    # 审批对象、正在触摸的行或当前入口失效，均要求重新选择。
    blocked = blocked or index is None or checking or bool(pages) or pressing
    pages.clear()
    checking = False
    items = updated
    position = index if index is not None else min(position, len(items) - 1)
    message = tr("入口已失效，请重新选择") if blocked else ""
    draw()


def check(text):
    global checking
    checking = True
    details.set_text(text)
    review.get_vadjustment().set_value(0)
    draw()


def action(name):
    global items, position, checking, blocked, message
    if name == "shortcuts" and not pages and not checking and not blocked:
        if items and items[position].get("shortcuts"):
            pages.append((items, position))
            items, position = items[position]["shortcuts"], 0
            draw()
    elif name == "cancel":
        message = ""
        if checking:
            checking = False
        elif pages:
            items, position = pages.pop()
        else:
            Gtk.main_quit()
            return
        draw()
    elif items:
        item = items[position]
        if name == "open" and not item["missing"] and not blocked:
            if item["kind"] == "software":
                if checking:
                    action("cancel")
                elif item["stores"]:
                    pages.append((items, position))
                    items, position = item["stores"], 0
                    draw()
                else:
                    check(
                        tr(
                            "未找到软件中心。请使用发行版的软件包管理器或 Flatpak 安装，再打开应用列表。"
                        )
                    )
            elif not checking and (pages or item.get("detail")):
                text = (
                    app_title(item["id"], item["title"])
                    + "\n"
                    + item.get("path", item["id"])
                )
                if item.get("action"):
                    text = item["detail"] + "\n" + text
                elif pages:
                    text += "\n\n" + tr(
                        "在此软件中心搜索目标应用。请核对来源、权限和依赖后确认安装，也可取消。离线时部分软件不可用。"
                    )
                check(text)
            elif "desktop" in item:
                message = desktop.open(item, win.get_display())
                if message:
                    draw()
                else:
                    Gtk.main_quit()
            else:
                finish("compose" if item["kind"] == "compose" else "id:" + item["id"])
        elif name in ("next", "prev"):
            step = 1 if name == "next" else -1
            if checking:
                adj = review.get_vadjustment()
                adj.set_value(adj.get_value() + step * adj.get_page_size() * 0.8)
                return
            blocked, message = False, ""
            position = max(0, min(len(items) - 1, position + step))
            draw()


def tap(_, idx, choice="open"):
    global position, blocked, message
    if dragging or invalid_tap or idx + offset >= len(items):
        return
    blocked, message = False, ""
    position = offset + idx
    draw()
    action(choice)


def append_row():
    button = Gtk.Button()
    button.get_style_context().add_class("list-row")
    button.set_can_focus(False)
    row = Gtk.Box(spacing=12)
    image = Gtk.Image()
    image.get_style_context().add_class("app-icon")
    image.set_size_request(24, 24)
    image.set_valign(Gtk.Align.CENTER)
    image.connect("draw", pixel_icon)
    title = label("")
    arrow = Gtk.Image.new_from_icon_name("go-next-symbolic", Gtk.IconSize.BUTTON)
    row.pack_start(image, False, False, 0)
    row.pack_start(title, True, True, 0)
    button.tag = label("", "detail")
    row.pack_start(button.tag, False, False, 0)
    row.pack_end(arrow, False, False, 0)
    button.add(row)
    button.connect("clicked", tap, len(rows))
    group = Gtk.Box(spacing=8)
    button.item = None
    button.more = Gtk.Button.new_from_icon_name(
        "view-more-symbolic", Gtk.IconSize.BUTTON
    )
    button.more.set_size_request(44, 44)
    button.more.set_can_focus(False)
    button.more.set_no_show_all(True)
    button.more.get_accessible().set_name(tr("桌面快捷动作"))
    button.more.connect("clicked", tap, len(rows), "shortcuts")
    group.pack_start(button, True, True, 0)
    group.pack_end(button.more, False, False, 0)
    rows.append((button, image, title, arrow))
    listing.pack_start(group, False, False, 0)


scroll_y = 0.0


def scroll(_, event):
    global scroll_y
    if event.direction == Gdk.ScrollDirection.SMOOTH:
        scroll_y += event.delta_y
        if abs(scroll_y) < 1:
            return True
        direction = "next" if scroll_y > 0 else "prev"
    else:
        direction = "next" if event.direction == Gdk.ScrollDirection.DOWN else "prev"
    scroll_y = 0.0
    action(direction)
    return True


def incoming(_, condition):
    data = source.readline()
    if not data:
        Gtk.main_quit()
        return False
    action(data.decode().strip())
    return True


def keypress(_, event):
    global position, blocked, message
    key = Gdk.keyval_name(event.keyval)
    if key in ("Home", "End") and items and not checking:
        blocked, message = False, ""
        position = 0 if key == "Home" else len(items) - 1
        draw()
        return True
    action(
        {
            "F10": "shortcuts",
            "Menu": "shortcuts",
            "Up": "prev",
            "Down": "next",
            "Escape": "cancel",
            "Return": "open",
            "KP_Enter": "open",
        }.get(key)
    )
    return True


pressing = invalid_tap = False
dragging = False
start_row = 0


def begin(*_):
    global dragging, start_row, pressing, invalid_tap
    pressing, invalid_tap = True, False
    dragging, start_row = False, position


def move(gesture, dx, dy):
    global dragging, position
    if not dragging:
        if max(abs(dx), abs(dy)) < 9:
            return
        dragging = True
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
    if rows:
        step = round(dy / max(44, rows[0][0].get_allocated_height()))
        position = min(len(items) - 1, max(0, start_row - step))
        draw()


def release(*_):
    def reset():
        global dragging, pressing, invalid_tap
        pressing = invalid_tap = dragging = False

    GLib.idle_add(reset)


drag = Gtk.GestureDrag.new(listing)
drag.set_touch_only(True)
drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
drag.connect("drag-begin", begin)
drag.connect("drag-update", move)
drag.connect("drag-end", release)
open_btn.connect("clicked", lambda *_: action("open"))
prev.connect("clicked", lambda *_: action("prev"))
next_btn.connect("clicked", lambda *_: action("next"))
GLib.io_add_watch(source.fileno(), GLib.IO_IN | GLib.IO_HUP, incoming)
win.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
win.connect("scroll-event", scroll)
win.connect("key-press-event", keypress)
win.connect("destroy", lambda *_: Gtk.main_quit())
# 用当前字体和装饰实际请求的高度估算行数，避免长目录撑出屏幕。
if items:
    append_row()
    draw()
    body.show_all()
    help_text.set_text(" ")
    help_text.show()
    height = max(1, rows[0][0].get_preferred_height()[1] + listing.get_spacing())
    room = rect.height - body.get_preferred_height()[1] - 24
    for _ in range(max(0, room // height)):
        append_row()
if desktop:
    desktop.watch(refresh)
present(win)
body.show_all()
for button, *_ in rows:
    button.item = None
draw()
win.get_child().show()
win.show()
Gtk.main()
