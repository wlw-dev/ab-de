"""系统设置的 GTK 控件和样式。颜色由桌面共享主题提供。"""

from gi.repository import Gtk, Pango

CSS = """
#header {border-bottom:1px solid @line; padding:12px 20px;}
#header label.heading {font-size:20px; font-weight:600;}
#side {padding:12px 10px; background:@base; border-right:1px solid @line;}
#nav {background:transparent; border-color:transparent; padding:8px 12px;}
#nav:hover {background:@field;}
#nav label, #nav image {color:@secondary;}
#nav.chosen {background:@picked;}
#nav.chosen label {color:@ink; font-weight:600;}
#nav.chosen image, #nav:focus image {color:@accent;}
.group {background:@field;}
button.row, box.row {background:transparent; border:0; padding:9px 16px;}
button.row:hover {background:@hover;}
button.row:active {background:@picked;}
button.row:disabled label {color:@muted;}
.row image {color:@secondary;}
.row label.end, label.end {font-size:15px; color:@accent;}
.row label.note, label.note, #header label.note {font-size:14px; color:@secondary;}
label.success {font-size:14px; color:@good;}
label.warning {font-size:14px; color:@warn;}
.track {background:@ledge; padding:3px;}
.track.on {background:@accent;}
.knob {background:@ink;}
.on .knob {background:@base;}
.choices {background:@base; padding:4px;}
.choices button {background:transparent; border:0; min-height:30px;}
.choices button:hover {background:@field;}
.choices .chosen {background:@picked;}
.choices label {font-size:16px;}
.choices .chosen label {color:@accent; font-weight:600;}
#bottom {border-top:1px solid @line; padding:10px 12px;}
#back {min-height:26px; padding:4px 8px;}
#preview {background:@base; padding:15px;}
#preview .tile {background:@field; border:1px solid @line;}
#preview .tile.on {background:@picked; border:2px solid @accent;}
#preview .tile label {font-size:14px; color:@accent;}
#preview button {padding:3px 9px; min-height:30px;}
#preview button label {font-size:15px;}
#action {background:@picked; border-color:@picked;}
#action label {color:@accent; font-weight:600;}
#action:disabled {background:@field; border-color:@line;}
#action:disabled label {color:@muted;}
progressbar trough {background:@line; min-height:5px; border:0;}
progressbar progress {background:@good; min-height:5px; border:0;}
#danger label {color:@error;}
.compact #header {padding:6px 10px;}
.compact #header label.heading {font-size:17px;}
.compact #bottom {padding:6px;}
.compact button.row, .compact box.row {padding:9px;}
.compact #preview {padding:9px;}
.compact .choices button {padding:3px 1px;}
.compact .choices label {font-size:14px;}
.compact #nav {padding:5px 9px;}
"""


def css(widget, *names):
    for name in names:
        widget.get_style_context().add_class(name)
    return widget


def box(vertical=False, gap=0):
    return Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL
        if vertical
        else Gtk.Orientation.HORIZONTAL,
        spacing=gap,
    )


def add(parent, child, expand=False):
    parent.pack_start(child, expand, expand, 0)
    return child


def label(text, kind="", wrap=False):
    widget = Gtk.Label(label=text, xalign=0)
    if kind:
        css(widget, kind)
    if wrap:
        widget.set_line_wrap(True)
        widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        widget.set_max_width_chars(1)
    else:
        widget.set_ellipsize(Pango.EllipsizeMode.END)
    return widget


def icon(name):
    return Gtk.Image.new_from_icon_name(name, Gtk.IconSize.LARGE_TOOLBAR)


def button(child, fn, name=""):
    w = Gtk.Button()
    w.add(label(child) if isinstance(child, str) else child)
    if isinstance(child, str):
        w.get_child().set_xalign(0.5)
    if name:
        w.set_name(name)
    w.connect("clicked", lambda *_: fn())
    return w


def scroller():
    sc = Gtk.ScrolledWindow()
    sc.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.AUTOMATIC)
    return sc


def swatch(theme):
    """预览目标主题自己的窗口、标题、阴影和键面，和当前皮肤无关。"""
    view = Gtk.DrawingArea()
    view.set_size_request(44, 38)

    def paint(widget, cr):
        def rect(name, x, y, width, height, radius=0):
            color = theme.colors[name]
            cr.set_source_rgb(*(int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)))
            if radius:
                from math import pi

                r = min(radius, width / 2, height / 2)
                cr.new_sub_path()
                cr.arc(x + width - r, y + r, r, -pi / 2, 0)
                cr.arc(x + width - r, y + height - r, r, 0, pi / 2)
                cr.arc(x + r, y + height - r, r, pi / 2, pi)
                cr.arc(x + r, y + r, r, pi, 1.5 * pi)
                cr.close_path()
            else:
                cr.rectangle(x, y, width, height)
            cr.fill()

        width = widget.get_allocated_width()
        middle = min(72, width - 16)
        x = (width - middle) // 2
        style = theme.style
        r = style.windowRadius // 3
        key = style.radius // 4
        rect("base", 0, 0, width, 38, style.panelRadius // 2)
        if style.frame != "flat":
            rect("ledge", x + (2 if style.frame == "keycap" else 0), 6, middle, 28, r)
        rect("focus", x, 4, middle, 28, r)
        rect("surface", x + 1, 5, middle - 2, 26, max(0, r - 1))
        if style.header == "striped":
            rect("well", x + 3, 7, middle - 6, 6, key)
            for y in (9, 11):
                rect("readout", x + 8, y, middle - 16, 1)
        else:
            rect("ink", x + 5, 9, middle // 2, 3, key)
        rect("secondary", x + 5, 16, middle // 3, 2, key)
        rect("picked", x + 5, 21, middle // 2 - 6, 6, key)
        rect("hero", x + middle // 2 + 1, 21, middle // 2 - 6, 6, key)

    view.connect("draw", paint)
    return view
