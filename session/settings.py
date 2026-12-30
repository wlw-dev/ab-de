"""本机系统设置。用同一套焦点顺序处理键盘、手柄和窄屏返回。"""

import language
from language import tr

# ruff: noqa: E402
import os
from pathlib import Path
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk, Gdk, Gio, GLib

import motion
import themes
import providers as services
import settings_io as devices
from appearance import style, sync_motion, stripe, close_button
from settings_ui import CSS, add, box, button, css, icon, label, scroller, swatch

PAGES = (
    ("桌面", "桌面与动效", "preferences-desktop-display-symbolic"),
    ("模型", "模型与助手", "package-x-generic-symbolic"),
    ("语音", "语音输入", "audio-input-microphone-symbolic"),
    ("网络", "网络", "network-wireless-symbolic"),
    ("关于本机", "本机信息", "help-about-symbolic"),
)
ABOUT = 4


def capacity(available, total):
    unit, scale = ("GiB", 1024**3) if total >= 1024**3 else ("MiB", 1024**2)
    return f"{available / scale:.1f} / {total / scale:.1f} {unit}"


class Settings:
    def __init__(self):
        self.win = Gtk.Window(title=tr("系统设置"))
        rect, self.compact = style(self.win, overlay=False, extra=CSS)
        self.win.set_default_size(min(880, rect.width - 24), min(680, rect.height - 24))
        self.win.set_size_request(220, 180)
        self.page = 0
        self.wide = rect.width >= 570
        self.in_detail = False
        self.last = [0] * len(PAGES)
        self.controls = []
        self.editing = None
        self.busy = False
        self.stop_meter = threading.Event()
        self.stop_meter.set()
        self.closed = False
        self.epoch = 0
        self.feedback = ""
        self.testing = set()
        self.net = None
        self.info = None
        self.mic = None
        self.load_error = None
        self.keyboard = not os.getenv("AB_INPUT_MAP")
        try:
            self.data = services.load()
            services.effective(self.data)
        except services.Problem as exc:
            self.load_error = str(exc)
            self.data = {}
        layout = box(True)
        self.win.add(layout)
        bar = add(layout, box(gap=10))
        bar.set_name("header")
        self.back_btn = add(bar, button(tr("‹ 分类"), self.back, "back"))
        self.back_btn.set_can_focus(False)
        self.gear = add(bar, css(icon("preferences-system-symbolic"), "accent"))
        self.caption = add(bar, label(tr("系统设置"), "heading"))
        self.stripes = stripe(bar, True)
        self.device = add(bar, label(tr("本机"), "note"))
        self.close_btn = close_button(self.win.close)
        bar.pack_end(self.close_btn, False, False, 0)
        split = add(layout, box(), True)
        self.side = add(split, scroller())
        nav = box(True, 5)
        nav.set_name("side")
        nav.set_border_width(0)
        self.side.add(nav)
        self.tabs = []
        self.tab_labels = []
        for i, (title, _, symbol) in enumerate(PAGES):
            line = box(gap=12)
            add(line, icon(symbol))
            self.tab_labels.append(add(line, label(tr(title)), True))
            tab = add(nav, button(line, lambda n=i: self.select(n, True), "nav"))
            tab.get_accessible().set_name(tr(title))
            self.tabs.append(tab)
        self.scroll = add(split, scroller(), True)
        self.content = box(True, 14)
        self.content.set_border_width(22)
        self.scroll.add(self.content)
        footer = add(layout, box())
        footer.set_name("bottom")
        self.bottom = add(footer, box(gap=8), True)
        self.bottom.set_halign(Gtk.Align.CENTER)
        self.win.connect("delete-event", self.request_close)
        self.win.connect("destroy", self.shutdown)
        self.win.connect("key-press-event", self.key)
        self.win.connect("size-allocate", self.resize)
        self.win.connect("set-focus", self.focused)
        root = motion.managed()
        marker = Gio.File.new_for_path(
            str(root / "state" if root else motion.preferences())
        )
        self.monitor = marker.monitor_file(Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", self.state_changed)
        self.draw()
        self.win.show_all()
        self.adapt()
        self.tabs[0].grab_focus()

    def shutdown(self, *_):
        self.closed = True
        self.monitor.cancel()
        self.stop_meter.set()
        if Gtk.main_level():
            Gtk.main_quit()

    def state_changed(self, *_):
        sync_motion(self.win)
        if not self.busy and self.page == 0 and not self.closed:
            self.draw()

    def resize(self, _, area):
        wide = area.width >= 570
        compact = area.width < 435 or area.height < 440
        if (wide, compact) != (self.wide, self.compact):
            self.wide, self.compact = wide, compact
            GLib.idle_add(self.adapt)
        if wide:
            self.side.set_size_request(min(248, int(area.width * 0.285)), -1)

    def adapt(self):
        if self.closed:
            return
        ctx = self.win.get_style_context()
        (ctx.add_class if self.compact else ctx.remove_class)("compact")
        self.side.get_parent().set_child_packing(
            self.side, not self.wide, True, 0, Gtk.PackType.START
        )
        self.side.set_visible(self.wide or not self.in_detail)
        if not self.wide:
            self.side.set_size_request(-1, -1)
        self.scroll.set_visible(self.wide or self.in_detail)
        self.back_btn.set_visible(not self.wide and self.in_detail)
        self.back_btn.get_child().set_text(
            tr("‹ 返回") if self.editing else tr("‹ 分类")
        )
        self.gear.set_visible(not self.back_btn.get_visible())
        self.device.set_visible(self.wide)
        self.stripes.set_visible(not self.compact)
        self.back_btn.get_parent().set_spacing(5 if self.compact else 10)
        self.content.set_border_width(12 if self.compact else 22)
        self.content.set_spacing(10 if self.compact else 14)
        if self.page == 0 and self.theme_grid is not None:
            self.arrange_themes()
        for w in self.bottom.get_children():
            w.destroy()
        # 底栏与键盘共用返回路径。只在宽度足够时展示键盘提示。
        if self.wide:
            hint = (
                tr("↑ ↓ 选择    Enter 操作")
                if self.keyboard
                else tr("方向键选择    A 操作")
            )
            if self.page == ABOUT and self.in_detail:
                hint = (
                    tr("↑ ↓ 滚动    Enter 刷新")
                    if self.keyboard
                    else tr("方向键滚动    A 刷新")
                )
            add(self.bottom, label(hint, "note"))
        back = add(
            self.bottom,
            button(
                ("Esc  " if self.keyboard else "B  ")
                + (tr("返回") if self.in_detail else tr("关闭")),
                self.back,
            ),
        )
        back.set_can_focus(False)
        back.set_size_request(110, -1)
        self.bottom.show_all()

    def focused(self, _, widget):
        if widget not in self.controls:
            return
        if not self.editing:
            self.last[self.page] = self.controls.index(widget)
        if not self.in_detail:
            self.in_detail = True
            self.adapt()
        GLib.idle_add(self.reveal, widget)

    def reveal(self, widget):
        if not self.closed and widget in self.controls and widget.has_focus():
            pos = widget.translate_coordinates(self.content, 0, 0)
            if pos:
                y = pos[1] + self.content.get_border_width()
                self.scroll.get_vadjustment().clamp_page(
                    max(0, y - 6), y + widget.get_allocated_height() + 6
                )

    def focus(self, index=None):
        if self.closed:
            return
        if not self.in_detail:
            self.tabs[self.page].grab_focus()
            return
        items = [w for w in self.controls if w.is_sensitive()]
        if items:
            idx = self.last[self.page] if index is None else index
            w = self.controls[min(idx, len(self.controls) - 1)]
            (w if w in items else items[0]).grab_focus()

    def select(self, n, enter):
        if self.busy:
            self.focus()
            return
        if self.editing:
            if self.editing == "confirm":
                self.focus(0)
                return
            self.leave(lambda: self.select(n, enter))
            return
        self.stop_meter.set()
        self.page, self.in_detail = n, enter
        self.feedback = ""
        self.scroll.get_vadjustment().set_value(0)
        self.draw()
        self.adapt()
        self.focus()
        if n == 2:
            self.inspect_mic()
        if n == 3:
            self.refresh()
        if n == ABOUT and (self.wide or enter):
            self.refresh_info()

    def back(self):
        if self.editing:
            self.leave(self.restore)
        elif self.in_detail:
            self.stop_meter.set()
            self.in_detail = False
            self.adapt()
            self.focus()
        else:
            self.win.destroy()

    def request_close(self, *_):
        if self.editing:
            self.leave(self.win.destroy)
            return True
        return False

    def key(self, _, event):
        key = Gdk.keyval_name(event.keyval)
        focus = self.win.get_focus()
        if self.busy and key not in ("Escape", "Up", "Down", "Tab"):
            return True
        if key == "Escape":
            self.back()
        elif key in ("Return", "KP_Enter", "Right") and focus in self.tabs:
            self.select(self.tabs.index(focus), True)
        elif key in ("Return", "KP_Enter"):
            if isinstance(focus, Gtk.Entry):
                self.submit()
            elif focus and focus.is_sensitive():
                focus.clicked()
        elif key == "Left" and not isinstance(focus, Gtk.Entry) and self.in_detail:
            self.back()
        elif key in ("Down", "Up", "Tab", "ISO_Left_Tab"):
            step = 1 if key in ("Down", "Tab") else -1
            if focus in self.tabs:
                self.select((self.tabs.index(focus) + step) % len(PAGES), False)
            elif self.page == ABOUT and self.in_detail and key in ("Up", "Down"):
                adjustment = self.scroll.get_vadjustment()
                adjustment.set_value(adjustment.get_value() + step * 64)
            else:
                items = [w for w in self.controls if w.is_sensitive()]
                if items:
                    i = items.index(focus) if focus in items else -1
                    items[(i + step) % len(items)].grab_focus()
        else:
            return False
        return True

    def clear(self):
        self.theme_buttons = []
        self.theme_grid = None
        self.epoch += 1
        self.controls = []
        for child in self.content.get_children():
            child.destroy()

    def draw(self):
        if self.closed or self.editing:
            return
        self.stop_meter.set()
        self.clear()
        for i, tab in enumerate(self.tabs):
            ctx = tab.get_style_context()
            (ctx.add_class if i == self.page else ctx.remove_class)("chosen")
        self.heading(tr(PAGES[self.page][1]))
        if self.page in (1, 2) and self.load_error:
            self.note(self.load_error, "warning")
        else:
            (self.desktop, self.models, self.speech, self.network, self.about)[
                self.page
            ]()
        self.content.show_all()
        if self.in_detail:
            self.focus()

    def heading(self, text):
        add(self.content, label(text)).set_name("heading")

    def note(self, text, style="note"):
        return add(self.content, label(text, style, True))

    def group(self):
        return add(self.content, css(box(True), "group"))

    def control(self, parent, widget, active=True, expand=False):
        self.controls.append(widget)
        widget.set_sensitive(active)
        return add(parent, widget, expand)

    def action(self, title, fn, active=True, name="action"):
        return self.control(self.content, button(title, fn, name), active)

    def row(self, group, title, end="", detail="", fn=None, active=True, toggle=None):
        if group.get_children():
            add(group, Gtk.Separator())
        line = box(gap=8)
        text = add(line, box(True, 3), True)
        add(text, label(title, wrap=True))
        if detail:
            add(text, label(detail, "note", True))
        if toggle is not None:
            end = tr("开") if toggle else tr("关")
        if end:
            value = add(line, label(end, "end"))
            value.set_max_width_chars(11 if self.compact else 24)
            value.set_tooltip_text(end)
        if toggle is not None:
            track = add(line, css(box(), "track"))
            track.set_valign(Gtk.Align.CENTER)
            track.set_size_request(42, 24)
            if toggle:
                css(track, "on")
            knob = add(track, css(box(), "knob"), True)
            knob.set_size_request(18, 18)
            knob.set_halign(Gtk.Align.END if toggle else Gtk.Align.START)
        elif fn:
            add(
                line,
                Gtk.Image.new_from_icon_name("go-next-symbolic", Gtk.IconSize.BUTTON),
            )
        if not fn:
            return add(group, css(line, "row"))
        w = self.control(group, css(button(line, fn), "row"), active)
        w.get_accessible().set_name(title + " " + end)
        return w

    def run(self, work, done):
        if self.busy:
            return
        self.busy = True
        self.device.set_text(tr("处理中…"))

        def finish(result, error):
            if self.closed:
                return
            self.busy = False
            self.device.set_text(tr("本机"))
            self.feedback = error or ""
            done(result)

        def worker():
            try:
                value = work()
                GLib.idle_add(finish, value, "")
            except services.Problem as exc:
                GLib.idle_add(finish, None, str(exc))
            except Exception:
                GLib.idle_add(finish, None, tr("操作未完成，请检查系统服务与权限"))

        threading.Thread(target=worker, daemon=False).start()

    def theme_allocated(self, grid, area):
        if grid == self.theme_grid and self.theme_width != area.width:
            self.theme_width = area.width
            GLib.idle_add(self.arrange_themes)

    def arrange_themes(self):
        if self.closed or self.theme_grid is None:
            return
        # 只重排同一组控件，缩放和切换窗口宽度时保留焦点顺序。
        width = self.theme_grid.get_allocated_width()
        if width < 2:
            return
        # 按最长内置主题的选中态留出勾号和按键内边距。
        required = (
            max(
                self.theme_grid.create_pango_layout(
                    "✓" + tr(theme.name)
                ).get_pixel_size()[0]
                for theme in themes.BUILTINS.values()
            )
            + 32
        )
        columns = max(1, min(5, (width + 8) // (required + 8)))
        if columns == 3 and len(self.theme_buttons) == 4:
            columns = 2
        if columns == self.theme_columns:
            return
        self.theme_columns = columns
        for index, control in enumerate(self.theme_buttons):
            self.theme_grid.child_set_property(control, "left-attach", index % columns)
            self.theme_grid.child_set_property(control, "top-attach", index // columns)

    def switch_language(self):
        if self.busy or self.editing:
            return
        try:
            language.save("zh" if language.current() == "en" else "en")
        except OSError:
            self.feedback = tr("语言保存失败，请检查目录权限")
            self.draw()
            return
        self.win.ab_refresh()
        self.win.set_title(tr("系统设置"))
        self.caption.set_text(tr("系统设置"))
        self.device.set_text(tr("本机"))
        self.close_btn.get_accessible().set_name(tr("关闭"))
        for i, (title, _, _) in enumerate(PAGES):
            self.tab_labels[i].set_text(tr(title))
            self.tabs[i].get_accessible().set_name(tr(title))
        self.feedback = ""
        self.draw()
        self.adapt()
        self.focus(0)

    def desktop(self):
        state = motion.current()
        root = motion.directory()
        on, reduced, width = (state[k] for k in ("motion", "reduced", "width"))
        self.row(
            self.group(),
            tr("语言"),
            end="English" if language.current() == "en" else "简体中文",
            detail="切换到 English"
            if language.current() == "zh"
            else "Switch to 简体中文",
            fn=self.switch_language,
        )
        self.note(self.feedback or tr("主题  ·  点击即应用"))
        rack = self.theme_grid = add(
            self.content,
            Gtk.Grid(column_homogeneous=True, column_spacing=8, row_spacing=7),
        )
        rack.set_name("theme-list")
        self.theme_columns = 2
        self.theme_width = 0
        rack.connect("size-allocate", self.theme_allocated)
        for i, theme in enumerate(themes.available()):
            chosen = state["theme"] == theme.key
            content = box(True, 4)
            add(content, swatch(theme))
            name = tr(theme.name) if theme.key in themes.BUILTINS else theme.name
            caption = ("✓" if chosen else "") + name
            add(content, label(caption)).set_xalign(0.5)
            w = button(content, lambda key=theme.key: self.apply_motion(theme=key))
            if len(name) > 3:
                w.set_tooltip_text(name)
            w.get_accessible().set_name(tr("主题 ") + caption)
            if chosen:
                css(w, "chosen")
            w.set_hexpand(True)
            self.theme_buttons.append(w)
            self.controls.append(w)
            rack.attach(w, i % 2, i // 2, 1, 1)
        self.arrange_themes()
        if not motion.managed():
            self.note(tr("仅更改 AB 界面。窗口外观由外部会话管理。"))
        block = self.group()
        self.row(
            block,
            tr("niri 窗口动画"),
            detail=tr("横向切列、打开和关闭"),
            end=tr("外部管理") if not root and on else "",
            toggle=on if root or not on else None,
            fn=lambda: self.apply_motion(turn_on=not on),
            active=bool(root),
        )
        self.row(
            block,
            tr("减少动效"),
            detail=tr("缩短切列时间，关闭开合动画"),
            toggle=on and reduced,
            fn=lambda: self.apply_motion(reduced=not reduced),
            active=bool(root and on),
        )
        self.note(tr("默认列宽"))
        choices = add(self.content, css(box(gap=4), "choices"))
        choices.set_homogeneous(True)
        for pct in motion.WIDTHS:
            picked = pct == width and root
            w = button(
                ("✓  " if picked else "") + f"{pct}%",
                lambda n=pct: self.apply_motion(width=n),
            )
            if picked:
                css(w, "chosen")
            self.control(choices, w, bool(root), True)
        if not root:
            policy = (
                tr("系统兼容策略已关闭动画")
                if not on
                else tr("此会话由外部配置管理，无法确认当前动效")
            )
            pref = motion.read(motion.preferences())
            mode = (
                tr("关闭")
                if not pref["motion"]
                else tr("减少动效")
                if pref["reduced"]
                else tr("原生弹簧")
            )
            self.note(
                tr("{0}。本机偏好为{1}，列宽 {2}%。").format(
                    policy, mode, pref["width"]
                ),
                "warning",
            )
        elif (root / "unknown").exists():
            self.note(tr("无法确认当前生效状态，请重新应用。"), "warning")
        else:
            self.note(
                tr("已保存并生效。新窗口使用此宽度，已有窗口保留原来的列宽。")
                if motion.preferences().is_file()
                else tr("新窗口使用此宽度，已有窗口保留原来的列宽。")
            )
        panel = add(self.content, box(True, 12))
        panel.set_name("preview")
        tiles = add(panel, box(gap=8))
        for i in range(3):
            tile = add(tiles, css(box(), "tile"), i == 1)
            tile.set_size_request(-1 if i == 1 else 10 + (100 - width) * 2, 64)
            if i == 1:
                css(tile, "on")
                value = add(
                    tile, label(f"{width}%" if root else tr("本机"), "end"), True
                )
                value.set_xalign(0.5)
        line = add(panel, box(gap=8))
        status = (
            tr("直接切换") if not on else tr("减少动效") if reduced else tr("原生弹簧")
        )
        add(line, label(status if root else tr("外部管理"), "note"), True)
        self.control(
            line, button(tr("预览切列"), self.preview), bool(os.getenv("NIRI_SOCKET"))
        )
        self.note(tr("预览会切到相邻窗口，再自动返回。"))

    def preview(self):
        def done(result):
            self.feedback = result or self.feedback
            self.draw()

        self.run(motion.preview, done)

    def apply_motion(self, **changes):
        def update():
            error = motion.apply(**changes)
            if error:
                raise services.Problem(error)

        def done(_):
            sync_motion(self.win)
            if "theme" in changes and not self.feedback:
                theme = themes.resolve(changes["theme"])
                self.feedback = tr("已应用 · ") + (
                    tr(theme.name) if theme.key in themes.BUILTINS else theme.name
                )
            self.draw()

        self.run(update, done)

    def persist(self, name, value):
        data = services.change(self.data, name, value)
        try:
            services.save(data, self.data)
        except OSError:
            raise services.Problem(tr("无法写入设置，请检查用户目录权限")) from None
        self.data = data

    def toggle(self, name):
        if self.busy:
            return
        try:
            self.persist(name, not services.effective(self.data)[name])
            self.feedback = ""
        except services.Problem as exc:
            self.feedback = str(exc)
        self.draw()

    def models(self):
        cfg = services.effective(self.data)
        installed = os.access(
            Path(os.getenv("AB_DE_HOME", ".")) / "bin/ab-local-agent", os.X_OK
        )
        flag = os.getenv("AB_LOCAL_AGENT")
        block = self.group()
        for name, title, hint, available in (
            ("agent", tr("本机助手"), tr("RT 理解指令，听写可独立使用"), True),
            (
                "text",
                tr("文字入口"),
                tr("通过 ab-de --ask 提问"),
                installed and cfg["agent"] and flag not in ("0", "1"),
            ),
            (
                "create",
                tr("应用创作"),
                tr("允许助手提议创建本机应用"),
                installed and cfg["agent"] and flag != "0",
            ),
        ):
            if name != "agent":
                if not installed:
                    hint = tr("缺少本机助手工作进程")
                elif not cfg["agent"]:
                    hint = tr("请先开启本机助手")
                elif flag == "0" or (flag == "1" and name == "text"):
                    hint = tr("由 AB_LOCAL_AGENT 控制")
            self.row(
                block,
                title,
                detail=hint,
                toggle=cfg[name] and cfg["agent"] and (name == "agent" or installed),
                fn=lambda n=name: self.toggle(n),
                active=available,
            )
        block = self.group()
        self.row(
            block,
            tr("服务接口"),
            "DeepSeek" if cfg["base"] == services.DEEPSEEK else tr("自定义兼容接口"),
            detail=cfg["base"],
            fn=lambda: self.edit("base"),
        )
        env = bool(os.getenv("AB_AGENT_MODEL"))
        self.row(
            block,
            tr("模型"),
            cfg["model"],
            detail=tr("AB_AGENT_MODEL 覆盖") if env else "",
            fn=lambda: self.edit("model"),
            active=not env,
        )
        self.credential(block, "deepseek", services.check_model)

    def credential(self, block, name, check):
        saved = bool(self.data.get(name))
        self.row(
            block,
            tr("API 密钥"),
            tr("已配置") if saved else tr("未设置"),
            fn=lambda: self.edit(name),
        )
        pending = name in self.testing
        self.action(
            tr("正在测试…") if pending else tr("测试连接"),
            lambda: self.test(name, check),
            saved and not pending,
        )
        note = self.note(
            self.feedback
            or (
                tr("仅在测试时发送最小请求，服务商可能计费。")
                if saved
                else tr("密钥仅保存在本机。配置后可测试连接。")
            ),
            "end" if self.feedback else "note",
        )

        if self.feedback:
            GLib.idle_add(self.see_note, note)

    def see_note(self, note):
        if not self.closed and note.get_parent() == self.content:
            adjustment = self.scroll.get_vadjustment()
            adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())

    def test(self, name, check):
        cfg = services.effective(self.data)
        model = name == "deepseek"
        dest = services.destination(cfg, services.TARGET[name])
        content = tr("一条固定短消息") if model else tr("半秒静音，不启用麦克风")

        def start():
            if name in self.testing:
                self.restore()
                return
            self.testing.add(name)
            self.feedback = tr("正在测试连接…")
            self.restore()
            page = self.page

            def done(result):
                self.testing.discard(name)
                if self.closed or self.page != page or self.editing:
                    return
                self.feedback = (
                    result
                    if services.effective(self.data) == cfg
                    else tr("设置已更改，请重新测试")
                )
                self.draw()

            def worker():
                try:
                    if services.effective(services.load()) != cfg:
                        raise services.Problem(tr("配置已更改，请重新打开设置"))
                    result = check(cfg)
                except services.Problem as exc:
                    result = str(exc)
                except Exception:
                    result = tr("无法完成测试，请检查服务与网络")
                GLib.idle_add(done, result)

            threading.Thread(target=worker, daemon=True).start()

        self.confirm(
            tr("测试连接"),
            tr("将向 {0} 发送{1}。不发送窗口内容，服务商可能计费。").format(
                dest, content
            ),
            tr("开始测试"),
            start,
        )

    def speech(self):
        cfg = services.effective(self.data)
        block = self.group()
        self.mic_label = label(self.mic or tr("正在检测…"), "note", True)
        line = add(block, css(box(gap=6), "row"))
        left = add(line, box(True, 3), True)
        add(left, label(tr("默认麦克风"), wrap=True))
        add(left, self.mic_label)
        self.control(line, button(tr("刷新"), self.inspect_mic))
        self.meter = add(self.content, Gtk.ProgressBar())
        self.meter_button = self.action(
            tr("本地电平检查 · 5 秒"), self.level, bool(self.mic and self.mic_ok)
        )
        self.meter_note = self.note(
            tr("只检查本机设备。外接语音可从预览端按住听写，在语音条查看音量。")
        )
        block = self.group()
        self.row(
            block,
            tr("独立听写"),
            detail=tr("LT + RT，不调用语言模型"),
            toggle=cfg["dictate"],
            fn=lambda: self.toggle("dictate"),
        )
        if cfg["offline"] or services.offline_model().is_dir():
            self.row(
                block,
                tr("离线中文识别"),
                detail=tr(
                    "Vosk · 实时字幕，音频仅在本机处理。助手仍需将终稿发送给配置的模型。"
                ),
                toggle=cfg["offline"],
                fn=lambda: (
                    self.confirm(
                        tr("切换到豆包实时识别"),
                        tr(
                            "开始说话后将实时上传音频，已发送部分无法撤回，服务商可能计费。"
                        ),
                        tr("切换到豆包"),
                        lambda: self.toggle("offline"),
                    )
                    if cfg["stream"] and cfg["offline"]
                    else self.toggle("offline")
                ),
            )

        def stream():
            if cfg["stream"]:
                self.toggle("stream")
            else:
                self.confirm(
                    tr("开启豆包实时识别"),
                    tr(
                        "按下后就会把语音发给豆包，服务商可能计费。取消会立即停止，已上传部分无法撤回。"
                    ),
                    tr("开启并保存"),
                    lambda: self.toggle("stream"),
                )

        if not cfg["offline"]:
            self.row(
                block,
                tr("豆包实时识别"),
                detail=tr("边说边上传，已发送的音频无法撤回。")
                if cfg["stream"]
                else tr("松开后上传，录音中取消不会上传。"),
                toggle=cfg["stream"],
                fn=stream,
            )
        self.row(
            block,
            tr("语音接口"),
            tr("豆包") + (tr(" · 未使用") if cfg["offline"] else ""),
            detail=services.destination(cfg, "speech"),
        )
        self.row(
            block, tr("资源 ID"), cfg["resource"], fn=lambda: self.edit("resource")
        )
        self.credential(block, "doubao", devices.check_voice)

    def inspect_mic(self):
        epoch = self.epoch

        def done(name, ok):
            if not self.closed and epoch == self.epoch:
                self.mic, self.mic_ok = name, ok
                self.mic_label.set_text(name)
                self.meter_button.set_sensitive(ok)

        def probe():
            try:
                GLib.idle_add(done, devices.input_name(), True)
            except services.Problem as exc:
                GLib.idle_add(done, str(exc), False)

        threading.Thread(target=probe, daemon=True).start()

    def level(self):
        if not self.stop_meter.is_set():
            self.stop_meter.set()
            return
        stop = self.stop_meter = threading.Event()
        epoch = self.epoch
        self.meter_button.get_child().set_text(tr("停止检查"))
        self.meter_note.set_text(tr("正在检查本机输入，请对着麦克风说话。"))

        def update(value, result=""):
            if epoch == self.epoch and not self.closed:
                self.meter.set_fraction(value)
                if result:
                    self.meter_note.set_text(result)
                    self.meter_button.get_child().set_text(tr("本地电平检查 · 5 秒"))

        def worker():
            try:
                result = devices.level(stop, lambda value: GLib.idle_add(update, value))
            except services.Problem as exc:
                result = str(exc)
            except Exception:
                result = tr("无法录音，请检查麦克风权限")
            finally:
                stop.set()
            GLib.idle_add(update, 0, result)

        threading.Thread(target=worker, daemon=True).start()

    def refresh_info(self):
        def done(result):
            self.info = result
            self.draw()

        self.run(devices.system_info, done)

    def about(self):
        info = self.info
        if not info:
            self.note(self.feedback or tr("正在读取设备信息…"))
            self.action(tr("刷新"), self.refresh_info)
            return
        header = add(self.content, box(gap=8))
        identity = add(header, box(True, 4), True)
        add(identity, label(info["model"] or tr("本机"), wrap=True))
        version = "AB DE" + (" " + info["version"] if info["version"] else "")
        add(identity, label(version + "  ·  Wayland", "note", True))
        self.control(header, button(tr("刷新"), self.refresh_info))

        details = self.group()

        def field(title, value):
            if details.get_children():
                add(details, Gtk.Separator())
            line = add(details, css(box(gap=10), "row"))
            add(line, label(title, "note"))
            text = add(line, label(value or tr("未知"), wrap=True), True)
            text.set_xalign(1)
            text.set_justify(Gtk.Justification.RIGHT)

        field(tr("操作系统"), info["os"])
        field(tr("内核"), " · ".join(dict.fromkeys((info["kernel"], info["arch"]))))
        cpu = info["cpu"]
        if info["cpus"]:
            cpu = f"{cpu} × {info['cpus']}"
        field(tr("处理器"), cpu)
        display = self.win.get_display()
        monitor = (
            display.get_monitor_at_window(self.win.get_window())
            if self.win.get_window()
            else None
        )
        if monitor:
            rect = monitor.get_geometry()
            field(tr("显示区域"), f"{rect.width} × {rect.height}")
        if info["batteries"]:
            field(tr("电池电量"), " · ".join(f"{p}%" for p in info["batteries"]))
        if info["minutes"] is not None:
            field(
                tr("开机时长"),
                tr("{0} 小时 {1} 分钟").format(*divmod(info["minutes"], 60)),
            )

        self.note(tr("可用 / 总量"))
        resources = self.group()
        for name, pair in (
            (tr("内存"), info["memory"]),
            (tr("主目录存储"), info["storage"]),
        ):
            if resources.get_children():
                add(resources, Gtk.Separator())
            item = add(resources, css(box(True, 6), "row"))
            line = add(item, box(gap=8))
            add(line, label(name, "note"))
            value = capacity(*pair) if pair else tr("未知")
            add(line, label(value, wrap=True), True).set_xalign(1)
            if pair:
                meter = add(item, Gtk.ProgressBar())
                meter.set_fraction(pair[0] / pair[1])
                meter.get_accessible().set_name(
                    name + " " + tr("可用 / 总量") + " " + value
                )

    def network(self):
        data = self.net
        if not data:
            self.note(self.feedback or tr("正在读取网络状态…"))
            self.action(tr("刷新状态"), self.refresh)
            return
        block = self.group()
        reason = data["reason"]
        status = data["connection"] or (
            tr("未连接") if data["wifi"] else tr("无线已关闭")
        )
        if not data["interface"]:
            self.row(block, "Wi-Fi", tr("不可用"), detail=reason)
        else:
            self.row(
                block,
                "Wi-Fi",
                detail=status,
                toggle=data["wifi"],
                fn=self.wifi,
                active=not reason,
            )
            if reason:
                self.note(reason, "warning")
        route = data["route"]
        self.row(block, tr("本机网络"), route, detail=tr("默认路由，不代表互联网可达"))
        if data["wifi"] and data["interface"] and not data["connection"]:
            if data.get("profiles"):
                self.note(tr("重新连接已保存的 Wi-Fi"))
                profiles = self.group()
                for uuid, name in data["profiles"].items():
                    self.row(
                        profiles,
                        name,
                        tr("连接"),
                        fn=lambda choice=(uuid, name): self.wireless(choice),
                    )
            elif not data.get("reconnect"):
                self.note(tr("当前用户没有重连权限。"), "warning")
            else:
                self.note(tr("未找到已保存的无线网络。"))
        elif not data["interface"]:
            self.action(tr("重新连接 Wi-Fi"), self.refresh, False)
        self.action(tr("刷新状态"), self.refresh, name="")
        self.note(
            self.feedback
            or (
                tr("关闭无线会中断相关网络请求和远程会话。本机工具仍可使用。")
                if data["interface"]
                else tr(
                    "此处显示系统实际路由。没有无线控制接口时，仍可通过其他网络连接。"
                )
            ),
            "end" if self.feedback else "note",
        )

    def refresh(self):
        self.wireless(None)

    def wifi(self):
        if self.net["wifi"]:
            self.confirm(
                tr("关闭 Wi-Fi？"),
                tr("无线网络请求和远程会话会中断。请确保可以在本机重新连接。"),
                tr("关闭 Wi-Fi"),
                lambda: self.wireless("off"),
            )
        else:
            self.wireless("on")

    def wireless(self, command):
        if self.editing:
            self.restore()

        def done(result):
            self.net = result
            self.draw()

        self.run(
            lambda: devices.wireless(command) if command else devices.network(), done
        )

    def restore(self):
        self.editing = None
        self.entry = None
        self.in_detail = True
        self.draw()
        self.adapt()
        self.focus()

    def edit(self, name):
        if self.busy:
            return
        self.stop_meter.set()
        self.in_detail = True
        self.editing = name
        self.clear()
        secret = name in services.TARGET
        title, note = {
            "base": (
                tr("模型服务接口"),
                tr(
                    "支持 DeepSeek 或兼容 Chat Completions 的 HTTPS 根地址。不要填写密钥。"
                ),
            ),
            "model": (
                tr("模型名称"),
                tr("填写服务商提供的模型标识。普通 RT 和 Pi 共用此模型。"),
            ),
            "resource": (
                tr("语音资源 ID"),
                tr("填写豆包控制台中已授权的语音识别资源 ID。"),
            ),
            "deepseek": (
                tr("模型 API 密钥"),
                tr("当前服务为 ") + self.data.get("base", services.DEEPSEEK),
            ),
            "doubao": (tr("豆包 API 密钥"), tr("仅供豆包语音识别使用。")),
        }[name]
        self.heading(title)
        self.note(note)
        self.initial = "" if secret else self.data.get(name, services.DEFAULTS[name])
        entry = self.entry = self.control(self.content, Gtk.Entry())
        entry.set_width_chars(8)
        entry.set_visibility(not secret)
        entry.set_max_length(1024)
        if secret:
            entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
            entry.set_placeholder_text(tr("使用键盘输入新密钥"))
        entry.set_text(self.initial)
        entry.get_accessible().set_name(title)
        if secret:
            self.note(
                tr(
                    "已有密钥不会回显。留空保留原值。密钥保存在本机用户私有的明文文件中。"
                )
            )
        elif name == "base":
            self.action(
                tr("使用 DeepSeek 默认地址"),
                lambda: entry.set_text(services.DEEPSEEK),
                name="",
            )
            if self.data.get("deepseek"):
                self.note(tr("保存不同的地址会移除旧模型密钥。"), "warning")
        self.error = self.note("", "warning")
        self.action(tr("保存"), self.submit, name="primary")
        self.action(tr("取消"), self.back, name="")
        if secret and self.data.get(name):
            self.action(
                tr("移除密钥"),
                lambda: self.confirm(
                    tr("移除密钥？"),
                    tr("移除后此服务将不可用，其他设置保持不变。"),
                    tr("确认移除"),
                    lambda: self.commit(""),
                ),
                name="danger",
            )
        self.content.show_all()
        self.adapt()
        self.focus(0)

    def commit(self, value):
        try:
            self.persist(self.editing, value)
        except services.Problem as exc:
            self.error.set_text(str(exc))
            return
        self.feedback = tr("已保存，下次请求生效")
        self.restore()

    def submit(self):
        value = self.entry.get_text().strip()
        if self.editing in services.TARGET and not value:
            self.restore()
        elif (
            self.editing == "base"
            and self.data.get("deepseek")
            and value.rstrip("/") != self.initial
        ):
            self.confirm(
                tr("更换模型服务？"),
                tr("将移除旧模型密钥。新服务需要单独配置密钥。"),
                tr("更换并移除"),
                lambda: self.commit(value),
            )
        else:
            self.commit(value)

    def leave(self, then):
        if self.editing == "confirm":
            self.cancel_confirmation()
        elif self.entry.get_text() != self.initial:

            def discard():
                self.editing = None
                self.entry = None
                then()

            self.confirm(
                tr("放弃未保存的更改？"),
                tr("当前输入还没有写入本机。"),
                tr("放弃更改"),
                discard,
                tr("继续编辑"),
            )
        else:
            self.editing = None
            self.entry = None
            then()

    def confirm(self, title, note, ok, accept, cancel=None):
        cancel = cancel or tr("取消")
        if self.busy or self.editing == "confirm":
            return
        self.stop_meter.set()
        old, previous = self.editing, self.controls
        focused = self.win.get_focus()
        self.editing = "confirm"
        self.controls = []
        children = self.content.get_children()
        for child in children:
            child.hide()

        def close(proceed=False):
            for child in self.content.get_children():
                if child not in children:
                    child.destroy()
                else:
                    child.show()
            self.editing = old
            self.controls = previous
            if focused in previous:
                focused.grab_focus()
            elif old:
                self.focus(0)
            if proceed:
                accept()

        self.cancel_confirmation = close
        self.heading(title)
        self.note(note)
        self.action(cancel, close, name="")
        self.action(ok, lambda: close(True), name="primary")
        for child in self.content.get_children():
            if child not in children:
                child.show_all()
        self.focus(0)


if __name__ == "__main__":
    GLib.set_prgname("ab-settings")
    app = Settings()
    Gtk.main()
