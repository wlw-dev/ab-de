"""非抢焦的语音条。收音与字幕各自更新，末包前没有确认入口。"""

from language import tr
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import GLib, Gtk, GtkLayerShell as Layer  # noqa: E402
from appearance import style, present  # noqa: E402


class Bar:
    def __init__(self, agent, send, cancel):
        self.send = send
        win = self.win = Gtk.Window()
        Layer.init_for_window(win)
        Layer.set_namespace(win, "ab-voice")
        Layer.set_layer(win, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
        self.top = False
        self.anchor()
        rect, compact = style(win)
        self.narrow = compact or rect.width < 540
        win.set_resizable(False)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        panel.set_name("pill")
        win.add(panel)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.width = min(460, rect.width - 52)
        self.scroll.set_size_request(self.width, -1)
        self.limit = max(56, min(228, rect.height - 142))
        self.scroll.set_max_content_height(self.limit)
        self.caption = Gtk.Label(xalign=0, yalign=0)
        self.caption.set_name("caption")
        self.caption.set_line_wrap(True)
        self.caption.set_line_wrap_mode(2)
        self.caption.set_max_width_chars(1)
        self.scroll.add(self.caption)
        panel.add(self.scroll)
        row = Gtk.Box(spacing=3 if self.narrow else 10)
        panel.add(row)
        mode = Gtk.Label(label=tr("助手") if agent else tr("听写"))
        mode.set_name("mode")
        mode.set_margin_start(0 if self.narrow else 6)
        self.mode = mode
        row.add(mode)
        self.history = [0.0] * (8 if self.narrow else 21)
        self.wave = Gtk.DrawingArea()
        self.wave.set_size_request(5 * len(self.history) + 6, 32)
        self.wave.set_valign(Gtk.Align.CENTER)
        self.wave.connect("draw", self.paint)
        row.add(self.wave)
        self.title = Gtk.Label(xalign=0)
        self.title.set_name("stage")
        self.title.set_ellipsize(3)
        self.title.set_width_chars(3 if self.narrow else 10)
        row.pack_start(self.title, True, True, 0)
        self.move = Gtk.Button.new_from_icon_name("go-up-symbolic", Gtk.IconSize.MENU)
        self.move.set_name("anchor")
        self.move.set_tooltip_text(tr("切换到屏幕另一侧"))
        self.move.get_accessible().set_name(tr("移动语音条"))
        self.move.connect("clicked", self.flip)
        row.add(self.move)
        self.dismiss = Gtk.Button(label=tr("取消") if self.narrow else tr("B  取消"))
        self.dismiss.connect("clicked", lambda *_: cancel())
        row.add(self.dismiss)
        self.confirm = Gtk.Button(label=tr("确认") if self.narrow else tr("A  确认"))
        self.confirm.set_name("primary")
        self.confirm.connect("clicked", lambda *_: send("confirm"))
        row.add(self.confirm)
        self.pending = None
        self.listening = False
        self.tail = False
        self.win.on_theme_changed = self.restyle
        self.scroll.get_vadjustment().connect("changed", self.follow)
        present(win)
        panel.show_all()
        self.update("准备中", "")
        win.show()

    def follow(self, adjustment):
        if self.tail:
            adjustment.set_value(
                max(0, adjustment.get_upper() - adjustment.get_page_size())
            )

    def anchor(self):
        for edge, on in [(Layer.Edge.TOP, self.top), (Layer.Edge.BOTTOM, not self.top)]:
            Layer.set_anchor(self.win, edge, on)
            Layer.set_margin(self.win, edge, 18 if on else 0)

    def flip(self, button):
        self.top = not self.top
        self.anchor()
        icon = "go-down-symbolic" if self.top else "go-up-symbolic"
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))

    def level(self, levels):
        if not self.win.get_settings().get_property("gtk-enable-animations"):
            return
        for level in levels:
            self.history.append(max(level, self.history[-1] * 0.72))
            self.history.pop(0)
        self.wave.queue_draw()

    def paint(self, _, cr):
        theme = self.win.ab_theme

        def color(name, alpha=1):
            code = theme.colors[name]
            cr.set_source_rgba(
                *(int(code[i : i + 2], 16) / 255 for i in (1, 3, 5)), alpha
            )

        if theme.style.meter == "blocks":
            color("well")
            cr.paint()
            color("readout")
            for i, v in enumerate(self.history):
                extent = min(3, round(v * 3))
                for y in range(-extent, extent + 1):
                    cr.rectangle(4 + i * 5, 15 + y * 4, 3, 2)
            cr.fill()
            return
        if theme.style.meter == "wave":
            # 每个采样点之间用水平切线衔接，静音时自然收成一条线。
            cr.set_line_cap(1)
            cr.set_line_width(2.6)
            color("accent")
            cr.move_to(3, 16)
            last = 16
            for i, level in enumerate(self.history):
                y = 16 + (1 if i % 2 else -1) * min(12, level * 12)
                x = 8 + i * 5
                cr.curve_to(x - 2.5, last, x - 2.5, y, x, y)
                last = y
            cr.stroke()
            return
        cr.set_line_width(3)
        cr.set_line_cap(1)
        for i, v in enumerate(self.history):
            color("accent", 0.4 + 0.6 * (i + 1) / len(self.history))
            cr.move_to(3 + 5 * i, 15 - 11 * v)
            cr.line_to(3 + 5 * i, 15 + 11 * v + 0.3)
            cr.stroke()

    def partial(self, text, stable):
        if not self.listening:
            return
        self.tail = True
        self.stable = stable
        self.caption.set_markup(
            GLib.markup_escape_text(text[:stable])
            + '<span foreground="'
            + self.win.ab_theme.colors["secondary"]
            + '">'
            + GLib.markup_escape_text(text[stable:])
            + "</span>"
        )
        self.fit(text, 62)

    def restyle(self):
        # 字幕修订段带有显式文字颜色，换肤后同步重绘，不重新发送确认事件。
        text = self.caption.get_text()
        if self.tail and self.listening:
            self.partial(text, self.stable)
        else:
            self.fit(text, self.limit)

    def fit(self, text, limit):
        self.scroll.set_visible(bool(text))
        if text:
            height = self.caption.get_preferred_height_for_width(self.width - 14)[1]
            self.scroll.set_size_request(self.width, min(height + 2, limit))

    def update(self, title, detail, action=None):
        self.pending = None
        self.title.set_text(tr("待确认") if action else tr(title))
        self.title.set_tooltip_text(tr(title))
        self.listening = title in ("正在听", "正在收尾")
        self.wave.set_visible(title in ("准备中", "正在听"))
        self.mode.set_visible(not (self.narrow and action))
        self.confirm.set_visible(bool(action))
        self.confirm.set_sensitive(False)
        if not self.listening:
            self.tail = False
            if action:
                # 目标与确认内容在同一滚动区完整展示，窄屏也不依赖悬停。
                self.caption.set_markup(
                    "<b>"
                    + GLib.markup_escape_text(title)
                    + "</b>\n"
                    + GLib.markup_escape_text(detail)
                )
            else:
                self.caption.set_text(detail)
            self.scroll.get_vadjustment().set_value(0)
            self.fit(self.caption.get_text(), self.limit)
        if action:
            self.pending = action
            self.confirm.set_sensitive(True)
            # 在包含最终预览的帧绘制后才允许宿主处理 A。
            clock = self.win.get_frame_clock()

            def shown(*_):
                clock.disconnect(token)
                if self.pending is action:
                    self.send(
                        "pending",
                        plan=action,
                        value=tr("{0} · {1}（桌面 A 确认，B 取消）").format(
                            title, detail
                        ),
                    )

            token = clock.connect("after-paint", shown)
            self.win.queue_draw()
