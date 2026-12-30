"""原生任务面板的公共控件。应用描述只能提供语义和数据。"""

from gi.repository import Gtk


def box(vertical=False, gap=8):
    return Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL
        if vertical
        else Gtk.Orientation.HORIZONTAL,
        spacing=gap,
    )


def add(parent, child, expand=False):
    parent.pack_start(child, expand, expand, 0)
    return child


def tag(widget, name):
    widget.get_style_context().add_class(name)
    return widget


def label(text, style="", wrap=False):
    w = Gtk.Label(label=text, xalign=0)
    if style:
        tag(w, style)
    w.set_max_width_chars(1)
    if wrap:
        w.set_line_wrap(True)
        w.set_line_wrap_mode(2)
        w.set_max_width_chars(32)
    else:
        w.set_ellipsize(3)
        w.set_tooltip_text(text)
    return w


def icon(name):
    return tag(Gtk.Image.new_from_icon_name(name, Gtk.IconSize.LARGE_TOOLBAR), "accent")


def heading(parent, title, phase, symbol):
    from appearance import stripe
    line = add(parent, tag(box(gap=8), "titlebar"))
    add(line, icon(symbol))
    name = add(line, label(title))
    name.set_max_width_chars(20)
    name.set_name("heading")
    stripe(line, True)
    badge = add(line, Gtk.Label(label=phase))
    tag(badge, "phase")
    return name, badge


def card(parent):
    return add(parent, tag(box(True, 4), "card"))


def step(parent, i, title, detail="", state=""):
    row = add(parent, tag(box(gap=12), "card"))
    number = add(
        row, tag(Gtk.Label(label="✓" if state == "done" else str(i)), "ordinal")
    )
    number.set_valign(Gtk.Align.START)
    if state:
        tag(number, state)
    group = add(row, box(True, 3), True)
    add(group, label(title, "emphasis", True))
    if detail:
        add(group, label(detail, "subtle", True))
    if state == "running":
        spinner = add(row, Gtk.Spinner())
        spinner.start()
    return row


def size_text(n):
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024
        if n < 1024:
            return f"{n:.1f} {unit}"


def scroll_by(scroll, direction):
    a = scroll.get_vadjustment()
    a.set_value(
        max(
            0,
            min(
                a.get_upper() - a.get_page_size(),
                a.get_value() + direction * max(36, a.get_page_size() * 0.7),
            ),
        )
    )
