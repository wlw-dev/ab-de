"""桌面共用的 GTK 表面、排版、焦点和短过渡。窗口移动交给 niri。"""

from functools import cache
from pathlib import Path

import language
from language import tr
import motion
import themes
from gi.repository import Gio, GLib, Gtk

CSS = """
window, viewport, scrolledwindow {background:@surface; color:@ink;}
window.overlay {background:transparent;}
window.shade {
    background:alpha(@base, 0.60);
}
.sheet {background:@surface; border:1px solid @ledge;}
.titlebar {background:transparent; box-shadow:none; border:none;}
label, entry, button, spinbutton {font:18px sans-serif; color:@ink;}
#heading, #title {font-size:22px; font-weight:600;}
#title, #status, .accent {color:@accent;}
#detail, #help, .subtle {color:@secondary; font-size:15px;}
#help {padding-top:4px;}
.warning {color:@warn;}
.success {color:@good;}
.keycap {background:@field; color:@ink; border:1px solid @ledge;
         padding:1px 6px; font-size:14px; font-weight:600;}
button, entry, spinbutton, combobox button {
    background:@field; color:@ink; min-height:34px; padding:5px 10px;
    border:1px solid @line; box-shadow:none; text-shadow:none;
    outline:none; transition:background-color 80ms ease-out;
}
button:hover {background:@hover;}
button:active, button:checked, button.selected {background:@picked;}
button:checked label {color:@accent; font-weight:bold;}
button:disabled, button:disabled label {color:@muted;}
button:focus, entry:focus, checkbutton:focus, .current, #primary.current, button.selected {
    box-shadow:inset 0 0 0 2px @accent;
}
#primary {background:@accent; border-color:@accent;}
#primary label {color:@cocoa; font-weight:600;}
#primary:disabled {background:@field; border-color:@line;}
#primary:disabled label {color:@secondary;}
#primary:focus, #primary.current {box-shadow:inset 0 0 0 2px @surface, inset 0 0 0 4px @ink;}
switch {background:@line; border:1px solid @line; padding:3px;}
switch slider {background:@ink; border:none; min-width:20px; min-height:20px;}
switch:checked {background:@accent;}
switch:checked slider {background:@base;}
switch:focus {outline:2px solid @accent; outline-offset:3px;}
separator {background:@line; min-height:1px;}
.list-row {background:transparent; border-color:transparent; padding:5px 14px; min-height:42px;}
.list-row:hover {background:alpha(@accent,0.07);}
.list-row.selected {background:@picked;}
.list-row.selected label {color:@ink;}
.list-row image {color:@secondary;}
.list-row.selected image {color:@accent;}
.compact label, .compact entry, .compact button {font-size:16px;}
.compact #heading, .compact #title {font-size:19px;}
.compact #help, .compact #detail, .compact .subtle, .compact .keycap {font-size:14px;}
.compact button, .compact entry {min-height:36px; padding:3px 7px;}
.compact .list-row {min-height:36px;}
.phase, .ordinal {background:@picked; color:@accent; font-size:14px; font-weight:600;
    padding:4px 10px;}
.ordinal {min-width:20px; padding:4px;}
.ordinal.done {background:@field; color:@good;}
.ordinal.running {background:@accent; color:@base;}
.card {background:@field; border:1px solid @line; padding:12px 14px;}
.compact .card {padding:7px 9px;}
.emphasis {font-weight:600;}
.chooser {background:@field; border:1px dashed @ledge; padding:10px 12px;}
.chooser:hover {background:@picked;}
button.included {background:@picked;}
button.included label {color:@accent; font-weight:600;}
.segment button {padding:5px 4px;}
.segment button:checked {background:@picked; border-color:@accent;}
.segment.current {box-shadow:inset 0 0 0 2px @accent; padding:3px;}
.compact .ordinal,.compact .phase {font-size:13px;}

"""


TOUCH = """
#pill {background:@surface; border:1px solid @ledge; padding:7px 10px;}
#pill scrolledwindow, #pill viewport {background:transparent;}
#pill button {min-height:30px; padding:2px 10px;}
#pill button label, #pill #mode {font-size:14px;}
#pill #mode {color:@accent; font-weight:600;}
#pill #stage {font-size:16px; font-weight:600;}
#pill #caption {padding:5px 9px 2px 9px;}
#pill #anchor {background:transparent; border:none; padding:2px 5px; color:@secondary;}
#pill #anchor:hover {background:@hover;}
button, .compact button, button.row, .compact button.row, .choices button,
#preview button, #nav, #action, #back, #pill button, #pill #anchor, .segment button,
.compact .choices button, .compact #nav {
    min-height:44px; min-width:44px; padding-top:0; padding-bottom:0;
}
button.row, .compact button.row {padding-top:6px; padding-bottom:6px;}
button.list-row, .compact button.list-row {min-height:48px; padding:0 12px;}
scale, switch, checkbutton {min-height:44px;}
entry, .compact entry {min-height:38px;}
#bottom {padding:6px 10px;}
#pill button, #pill #anchor {padding-left:3px; padding-right:3px;}
#pill #anchor {min-width:42px; border:1px solid transparent;}
#pill button {min-width:48px;}
#pill #anchor image {color:@secondary;}
#close {padding:0; min-width:42px;}
#close image {color:@ink;}
.swatches {padding:3px;}
#preview .tile label {color:@ink;}
#theme-list button {padding:5px 8px; min-height:44px;}
#theme-list label {font-size:16px;}
.compact #theme-list button {padding:4px 2px;}
.compact #theme-list label {font:600 14px sans-serif;}
#theme-list button.chosen, #theme-list button.chosen:hover,
#nav.chosen:hover, .choices button.chosen:hover {background:@picked;}
#theme-list button.chosen label {color:@selectedink; font-weight:bold;}
#theme-list button.chosen image {color:@selectedink;}
.striped {min-width:12px;}
.compact #header #back {padding:0 3px;}
.compact #header .striped {min-width:0;}
"""

KEYCAP = """
window, viewport, scrolledwindow {background:@surface; color:@ink;}
window.overlay {background:transparent;}
window.shade {background:alpha(@base,0.68);}
label,entry,button,spinbutton {font-size:17px; color:@ink;}
#heading,#title {font:800 22px sans-serif; color:@ink;}
.sheet {border:2px solid @line; box-shadow:2px 2px 0 @ledge; margin:3px;}
#bottom {background:@base; border-top:1px solid @line;}
button, entry, spinbutton, combobox button, .chooser, #action, #primary,
#preview button, #theme-list button, #pill button {
    background:@field; color:@ink; border:1px solid @line;
    box-shadow:2px 2px 0 @ledge; text-shadow:none;
}
button:hover, #theme-list button:hover, #preview button:hover, .chooser:hover {background:@hover;}
button:active, button:checked, button.included, #action, #nav.chosen, .choices .chosen, .segment button:checked {
    background:@picked; color:@selectedink; box-shadow:none; border-color:@line;
}
button:active label, button:checked label, button.included label, #action label,
#nav.chosen label, #nav.chosen image, .choices .chosen label, .segment button:checked label {color:@selectedink;}
#primary, #pill #primary {background:@hero; color:@cocoa; border:1px solid @line;}
#primary label {color:@cocoa;}
#primary:hover {background:shade(@hero,1.05);}
#primary:active, #pill #primary:active {box-shadow:none; background:@hero;}
button:focus, entry:focus, .chooser:focus, .current, #theme-list button:focus,
#nav:focus, #action:focus, .choices button:focus, button.row:focus, #preview button:focus {
    box-shadow:inset 0 0 0 2px @focus;
}
#primary:focus, #primary.current, #pill #primary:focus {
    box-shadow:inset 0 0 0 2px @hero, inset 0 0 0 4px @cocoa;
}
button:disabled, #action:disabled, #primary:disabled {background:@field; border-color:@muted; box-shadow:none;}
button:disabled label, #action:disabled label, #primary:disabled label {color:@muted;}
.keycap {border:1px solid @line; box-shadow:1px 1px @ledge;}
button.list-row, button.row, #nav {box-shadow:none; background:transparent; border:0;}
button.row:focus {box-shadow:inset 0 0 0 2px @focus;}
button.list-row {border-bottom:1px solid @ledge;}
button.list-row image {color:@ink;}
button.list-row.selected {background:@well; box-shadow:none;}
button.list-row.selected label, button.list-row.selected #detail, button.list-row.selected image {color:@surfaceText;}
button.list-row:hover, button.row:hover, #nav:hover {background:@hover;}
button.list-row.selected:hover {background:@well;}
.card,.group {background:@surface; border:1px solid @line; box-shadow:2px 2px 0 @ledge;}
.choices {background:@field; border:1px solid @line; padding:3px;}
.choices button {box-shadow:none;}
.choices .chosen {border:1px solid @line;}
#nav.chosen {border:1px solid @line;}
#nav.chosen:focus image {color:@selectedink;}
#side {background:@base;}
#preview {border:1px solid @line;}
#preview .tile.on {background:@blush; border:2px solid @line;}
.track,.track.on {border:1px solid @line; background:@field;}
.track.on {background:@picked;}
.on .knob {background:@selectedink;}
.ordinal {color:@selectedink;}
.ordinal.running {background:@well;color:@readout;}
button:active, #theme-list button:active, #preview button:active, #pill button:active {
    box-shadow:inset 2px 2px 0 @ledge;
}
#pill {background:@surface; border:2px solid @line; box-shadow:2px 2px 0 @ledge; margin:3px;}
#pill #mode {background:@well; color:@readout; padding:5px;}
#pill #anchor {border:1px solid @line; background:@field;}
#pill #anchor image {color:@ink;}
#pill #caption {background:transparent; color:@ink;}
scrollbar slider {background:@ink; min-width:7px; border:0;}
progressbar trough {background:@field; border:1px solid @line;}
progressbar progress {background:@ink;}
"""


STRIPED = """
#header, .titlebar {background:@well; padding:5px 12px;}
#header {padding:6px 14px;}
.compact #header {padding:3px 7px;}
#header label.heading, #header label.note, #header .accent,
.titlebar #heading, .titlebar #detail, .titlebar image {
    color:@surfaceText; font-weight:bold;
}
.titlebar #heading {font-size:18px; font-weight:700;}
.titlebar .phase {font-size:14px; font-weight:700; color:@readout; padding:2px; background:none;}
.compact .titlebar {padding:3px 6px;}
.compact .titlebar #heading {font-size:16px;}
.striped {background:repeating-linear-gradient(to bottom, @readout, @readout 1px, @well 1px, @well 3px);}
#header #back, #header #close, .titlebar #close {background:@field; border:1px solid @ink; box-shadow:none;}
#header #back label, .titlebar #close image {color:@ink;}
#header #back:focus, #header #close:focus, .titlebar #close:focus {box-shadow:inset 0 0 0 2px @ink;}
"""

SOFT = """
window.shade {background:alpha(@base,0.86);}
.sheet, #pill {
    background:@surface; border:1px solid alpha(@ink,0.08);
    box-shadow:0 4px 12px alpha(@ink,0.13); margin:6px;
}
#header {background:@surface; padding:9px 18px; border-bottom:1px solid @line;}
#header label.heading, .titlebar #heading {color:@ink; font-weight:bold;}
#header .accent, .titlebar .accent {color:@accent;}
#bottom {background:@surface;}
#side {background:mix(@field,@surface,0.4); border-right:none;}
button, entry, spinbutton, #preview button, #theme-list button {
    border:1px solid transparent; background:@field; box-shadow:none;
}
#theme-list button {padding:7px;}
button:hover, #theme-list button:hover, #preview button:hover {background:@hover;}
button:active, #theme-list button:active {background:@picked;}
button:disabled, button:disabled image {color:@muted;}
button.list-row, button.row, #nav {background:transparent; border:none;}
button.list-row:hover, button.row:hover, #nav:hover {background:alpha(@accent,0.06);}
button.list-row.selected, button.list-row.selected:hover, #nav.chosen,
#theme-list button.chosen, .choices button.chosen, button.included, #action {
    background:@picked;
}
button.list-row.selected label, #nav.chosen label, button.included label,
.choices button.chosen label, #action label {color:@selectedink; font-weight:600;}
button.list-row image.app-icon {
    background:@field; color:@ink; padding:5px;
}
button.list-row.selected image.app-icon {background:@hero; color:@cocoa;}
button.list-row.selected image, #nav.chosen image {color:@selectedink;}
.group, .card, .choices, #preview {
    background:@field; border:1px solid alpha(@ink,0.04);
}
.group separator {margin:0 14px;}
.track {background:@ledge;}
.knob, .on .knob {background:@surface; box-shadow:0 1px 3px alpha(@ink,0.18);}
.track.on {background:@accent;}
#preview .tile {background:@surface; border:1px solid @line;}
#preview .tile.on {background:@blush; border:1px solid alpha(@ink,0.1);}
#primary, #pill #primary {background:@hero; color:@cocoa;}
#primary:hover {background:mix(@hero,@ink,0.1);}
#primary:active {background:mix(@hero,@ink,0.18);}
#primary:disabled, #action:disabled {background:@field;}
#primary:disabled label, #action:disabled label {color:@muted;}
#pill #mode {background:@picked; color:@selectedink; padding:5px;}
#pill #anchor {background:transparent;}
button:focus, entry:focus, .chooser:focus, .current, #theme-list button:focus,
#nav:focus, #action:focus, .choices button:focus, button.row:focus, #preview button:focus {
    box-shadow:inset 0 0 0 2px @focus;
}
#primary:focus, #primary.current {box-shadow:inset 0 0 0 2px @focus, inset 0 0 0 4px @surface;}
"""


@cache
def space_grotesk():
    """只在当前进程的 Pango 字体表注册，不改系统、终端或其他应用。"""
    try:
        import gi

        gi.require_version("PangoCairo", "1.0")
        from gi.repository import PangoCairo

        font = Path(__file__).with_name("fonts") / "SpaceGrotesk.ttf"
        return font.is_file() and PangoCairo.FontMap.get_default().add_font_file(
            str(font)
        )
    except (ImportError, AttributeError, ValueError, GLib.Error, OSError):
        return False


def geometry(s):
    # 形状独立于材质和调色板。切换皮肤只改变轮廓，不缩减触控区。
    key, panel = s.radius, s.panelRadius
    font = "monospace" if s.font == "mono" else "sans-serif"
    headings = ""
    if (
        language.current() == "en"
        and s.englishFont == "space-grotesk"
        and space_grotesk()
    ):
        font = '"Space Grotesk", sans-serif'
        headings = ", #heading, #title"
    return f"""
    label, entry, button, spinbutton, .titlebar #heading, .compact #theme-list label{headings} {{font-family:{font};}}
    .sheet {{border-radius:{panel}px;}}
    .card, .group, .choices, #preview {{border-radius:{panel}px;}}
    button, entry, spinbutton, combobox button, .chooser, .segment.current,
    button.list-row, button.row, box.row, #nav, #action, #primary, #preview button,
    #theme-list button, .choices button, #pill button, #preview .tile,
    .track, .knob, .keycap, .ordinal, .phase, switch, switch slider, #pill #mode {{
        border-radius:{key}px;
    }}
    .titlebar, button.list-row image.app-icon {{border-radius:{key // 2}px;}}
    progressbar trough, progressbar progress, scrollbar slider {{border-radius:{key // 2}px;}}
    #pill {{border-radius:{s.voiceRadius}px;}}
    """


def stylesheet(theme, extra):
    definitions = "".join(
        f"@define-color {key} {value};\n" for key, value in theme.colors.items()
    )
    s = theme.style
    definitions += (
        "@define-color selectedink " + theme.selected_ink() + ";"
        "@define-color surfaceText @readout;"
        "@define-color hover mix(@field, @ink, 0.09);"
    )
    frame = {"keycap": KEYCAP, "flat": "", "soft": SOFT}[s.frame]
    header = STRIPED if s.header == "striped" else ""
    return (definitions + CSS + extra + TOUCH + frame + header + geometry(s)).encode()


def stripe(parent, expand=False):
    """原生条纹标题栏。无装饰主题保留同样的标题空间。"""
    band = Gtk.Box()
    band.get_style_context().add_class("striped")
    band.set_valign(Gtk.Align.CENTER)
    band.set_size_request(24, 12)
    parent.pack_start(band, expand, expand, 0)
    return band


def close_button(callback):
    button = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.BUTTON)
    button.set_name("close")
    button.get_accessible().set_name(tr("关闭"))
    button.set_can_focus(False)
    button.connect("clicked", lambda *_: callback())
    return button


def sync_motion(win):
    state = motion.current()
    settings = win.get_settings()
    settings.set_property(
        "gtk-enable-animations", state["motion"] and not state["reduced"]
    )


def style(win, overlay=True, extra=""):
    display = win.get_display()
    monitor = display.get_primary_monitor() or display.get_monitor(0)
    rect = monitor.get_geometry()
    provider = Gtk.CssProvider()

    def refresh(*_):
        theme = themes.resolve(motion.current()["theme"])
        if (
            getattr(win, "ab_theme", None) != theme
            or getattr(win, "ab_language", None) != language.current()
        ):
            provider.load_from_data(stylesheet(theme, extra))
            win.ab_theme = theme
            win.ab_language = language.current()
            if hasattr(win, "on_theme_changed"):
                win.on_theme_changed()
            win.queue_draw()
        sync_motion(win)

    win.ab_refresh = refresh
    refresh()
    root = motion.managed()
    path = root / "state" if root else motion.preferences()
    marker = Gio.File.new_for_path(str(path))
    try:
        watch = marker.monitor_file(Gio.FileMonitorFlags.NONE, None)
        watch.connect("changed", refresh)
        win.connect("destroy", lambda *_: watch.cancel())
    except GLib.Error:
        pass
    win.connect(
        "destroy",
        lambda *_: Gtk.StyleContext.remove_provider_for_screen(
            win.get_screen(), provider
        ),
    )
    # GTK3 的样式作用于整个屏幕，同一进程新建的浮层不能覆盖设置页的专用规则。
    Gtk.StyleContext.add_provider_for_screen(
        win.get_screen(),
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + bool(extra),
    )
    compact = rect.width < 420 or rect.height < 440
    if compact:
        win.get_style_context().add_class("compact")
    if overlay:
        win.get_style_context().add_class("overlay")
        visual = win.get_screen().get_rgba_visual()
        if visual:
            win.set_visual(visual)
    return rect, compact


def panel(win, compact, spacing=None):
    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL,
        spacing=spacing if spacing is not None else (6 if compact else 12),
    )
    box.get_style_context().add_class("sheet")
    box.set_border_width(0)
    inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=box.get_spacing())
    inner.set_border_width(9 if compact else 16)
    box.add(inner)
    win.add(box)
    return inner


def modal_panel(win, compact):
    from gi.repository import GtkLayerShell as Layer

    for edge in (Layer.Edge.TOP, Layer.Edge.BOTTOM, Layer.Edge.RIGHT, Layer.Edge.LEFT):
        Layer.set_anchor(win, edge, True)
    win.get_style_context().add_class("shade")
    inner = panel(win, compact)
    inner.get_parent().set_halign(Gtk.Align.CENTER)
    inner.get_parent().set_valign(Gtk.Align.CENTER)
    return inner


def present(win):
    # 保持最终几何尺寸，只在首次映射时短暂淡入。输入始终可用。
    if not motion.enabled() or not win.get_settings().get_property(
        "gtk-enable-animations"
    ):
        return
    start = None

    def tick(widget, clock):
        nonlocal start
        now = clock.get_frame_time()
        if start is None:
            start = now
        t = min(1, (now - start) / 140000)
        widget.set_opacity(1 - 0.65 * (1 - t) ** 3)
        return t < 1

    win.add_tick_callback(tick)
