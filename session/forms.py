"""按需生成的标准操作面板。只渲染类型与标签，不解释布局脚本。"""

from language import app_title, tr
import json
import os
from pathlib import Path
import threading

from capabilities import Broker, Target
from process import PROTOCOL, Processes, walk, destinations, fingerprint
from ab_de_values import choices


def controls(node, width=460):
    params = node["spec"]["parameters"]
    fields = node.get("fields") or [{"parameter": name} for name in sorted(params)]
    result = []
    for f in fields:
        name = f["parameter"]
        t = params[name]
        hint = f.get("presentation")
        kind = {
            "integer": "number",
            "enum": "choice",
            "boolean": "switch",
            "resource": "file",
            "string": "text",
        }[t["type"]]
        if kind == "choice" and hint != "select":
            options = [(key, tr(text)) for key, text in choices(t)]
            if (
                1 < len(options) <= 4
                and sum(48 + 18 * len(label) for _, label in options) <= width - 32
            ):
                kind = "segmented"
        if (
            kind == "number"
            and hint != "number"
            and "min" in t
            and "max" in t
            and 1 < t["max"] - t["min"] <= 200
            and width >= 300
            and -(2**53) < t["min"] < t["max"] < 2**53
        ):
            kind = "slider"
        result.append((name, kind, t))
    return result


def selector(t, kind, default):
    options = [(key, tr(text)) for key, text in choices(t)]
    ids, labels = zip(*options)
    initial = ids.index(default) if default is not None else 0
    if kind == "choice":
        w = Gtk.ComboBoxText()
        for label in labels:
            w.append_text(label)
        w.set_active(initial)
        return w, lambda: ids[w.get_active()]
    w = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, homogeneous=True)
    w.get_style_context().add_class("segment")
    w.buttons = []
    for text in labels:
        button = Gtk.RadioButton.new_with_label_from_widget(
            w.buttons[0] if w.buttons else None, text
        )
        button.set_mode(False)
        button.connect(
            "toggled",
            lambda b, title=text: b.set_label(("✓ " if b.get_active() else "") + title),
        )
        w.pack_start(button, True, True, 0)
        w.buttons.append(button)
    w.buttons[initial].set_active(True)
    w.buttons[initial].set_label("✓ " + labels[initial])
    return w, lambda: next(k for k, b in zip(ids, w.buttons) if b.get_active())


class Panel:
    def __init__(self, spec):
        self.keyboard_only = not os.environ.get(
            "AB_INPUT_DEVICE"
        ) and not os.environ.get("AB_INPUT_MAP")
        self.back_key = "Esc" if self.keyboard_only else "B"
        self.accept_key = "Enter" if self.keyboard_only else "A"
        self.nodes = spec["nodes"]
        self.runner = Processes(self.nodes)
        self.broker = Broker(self.runner.authorize)
        self.targets = {}
        for root in self.nodes:
            for node in walk(root):
                name = node["id"]
                target = Target("local", str(os.getpid()), name, "default", 1)
                self.targets[name] = target
                self.broker.register(target, {PROTOCOL: self.runner})
        self.pending = None
        self.busy = False
        self.cancel = threading.Event()
        self.entries = []
        self.index = 0
        self.window = Gtk.Window()
        Layer.init_for_window(self.window)
        Layer.set_namespace(self.window, "ab-form")
        Layer.set_layer(self.window, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(self.window, Layer.KeyboardMode.EXCLUSIVE)
        self.window.connect("key-press-event", self.keyboard)
        from appearance import modal_panel, present, style, close_button

        rect, self.compact = style(self.window)
        self.width = max(168, min(540, rect.width - (46 if self.compact else 78)))
        self.saved = {}
        box = modal_panel(self.window, self.compact)
        caption = app_title(self.nodes[0]["id"] if self.nodes else None, spec["title"])
        self.title, self.phase = ui.heading(
            box, caption, tr("设置参数"), "applications-engineering-symbolic"
        )
        self.title.set_tooltip_text(caption)
        self.title.get_parent().pack_end(
            close_button(lambda: self.input("B")), False, False, 0
        )
        self.scroll_only = False
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_size_request(
            self.width, max(76, min(286, rect.height - (202 if self.compact else 238)))
        )
        self.fields = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=4 if self.compact else 9
        )
        self.scroll.add(self.fields)
        box.pack_start(self.scroll, True, True, 0)
        self.footer = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=6, homogeneous=True
        )
        box.pack_start(self.footer, False, False, 0)
        self.info = Gtk.Label(xalign=0)
        self.info.set_name("help")
        self.info.set_lines(2)
        self.info.set_ellipsize(3)
        self.info.set_line_wrap(True)
        self.info.set_line_wrap_mode(2)
        self.info.set_max_width_chars(max(12, min(32, (rect.width - 64) // 19)))
        box.pack_start(self.info, False, False, 0)
        self.chosen = {}
        self.window.connect("set-focus", self.sync_focus)
        self.render()
        present(self.window)
        self.window.show_all()

    def clear(self):
        self.scroll_only = False
        for widget in self.fields.get_children() + self.footer.get_children():
            widget.destroy()
        self.entries = []
        self.index = 0
        self.scroll.get_vadjustment().set_value(0)

    def add(self, widget, kind="button"):
        self.fields.pack_start(widget, False, False, 0)
        self.entries.append((widget, kind))

    def button(self, label, callback, footer=False):
        widget = Gtk.Button(label=label)
        widget.get_child().set_ellipsize(3)
        widget.connect("clicked", lambda *_: callback())
        if footer:
            self.footer.pack_start(widget, True, True, 0)
            self.entries.append((widget, "button"))
            widget.show_all()
        else:
            self.add(widget)
        return widget

    def sync_focus(self, window, widget):
        if not widget:
            return
        for i, (w, _) in enumerate(self.entries):
            if w == widget or widget.is_ancestor(w):
                self.index = i
                for j, (item, _) in enumerate(self.entries):
                    ctx = item.get_style_context()
                    (ctx.add_class if j == i else ctx.remove_class)("current")
                break

    def focus(self):
        for i, (w, _) in enumerate(self.entries):
            if i == self.index:
                w.get_style_context().add_class("current")
                w.grab_focus()
                if w.get_parent() == self.footer:
                    continue
                self.scroll.get_vadjustment().clamp_page(
                    w.get_allocation().y,
                    w.get_allocation().y + w.get_allocated_height(),
                )
            else:
                w.get_style_context().remove_class("current")

    def render(self, index=0):
        self.clear()
        self.picking = False
        self.phase.set_text(tr("设置参数"))
        self.getters = {}
        if not self.nodes:
            self.info.set_text(
                tr("当前没有可用动作，按 {0} 返回").format(self.back_key)
            )
            return
        self.node = node = self.nodes[index]
        self.leaves = [item for item in walk(node) if not item["children"]]
        if len(self.leaves) > 1 and not self.compact:
            ui.add(
                self.fields,
                ui.label(
                    "   →   ".join(tr(item["spec"]["label"]) for item in self.leaves),
                    "accent",
                    True,
                ),
            )
        if len(self.nodes) > 1:
            menu = Gtk.ComboBoxText()
            for item in self.nodes:
                menu.append_text(tr(item["spec"]["label"]))
            menu.set_active(index)
            menu.connect(
                "changed",
                lambda w: self.render(w.get_active()) if w.get_active() >= 0 else None,
            )
            self.add(menu, "choice")
        values, errors = self.broker.read(node, self.targets[node["id"]], node["state"])
        for k, t in node["state"].items():
            text = tr(t.get("label", k)) + " · " + str(values.get(k, errors.get(k)))
            ui.add(self.fields, ui.label(text, "subtle", True))
        for name, kind, t in controls(node, self.width):
            ui.add(self.fields, ui.label(tr(t.get("label", name)), "emphasis", True))
            default = self.saved.get((index, name), t.get("default"))
            if kind == "file":
                path = self.chosen.get((index, name))
                if path:
                    try:
                        size = ui.size_text(path.stat().st_size)
                    except OSError:
                        self.chosen.pop((index, name), None)
                        path = None
                w = Gtk.Button()
                ui.tag(w, "chooser")
                row = ui.box(gap=12)
                ui.add(row, ui.icon("document-open-symbolic"))
                group = ui.add(row, ui.box(True, 3), True)
                text = ui.add(group, ui.label(path.name if path else tr("选择文件")))
                text.set_ellipsize(2)
                hint = {"video": "MP4、MOV、M4V", "image": "JPG、PNG、WEBP"}.get(
                    t["resource"], tr("浏览本机文件")
                )
                ui.add(
                    group,
                    ui.label(
                        size + "  ·  " + str(path.parent) if path else hint, "subtle"
                    ),
                )
                if path:
                    w.set_tooltip_text(str(path))
                ui.add(row, ui.icon("go-next-symbolic"))
                w.add(row)
                folder = path.parent if path else Path.home()
                w.connect(
                    "clicked", lambda _, n=name, d=folder: self.browse(n, d, index)
                )
                self.add(w)
                self.getters[name] = lambda n=name, r=t["resource"]: self.runner.grant(
                    self.chosen[index, n], r
                )
                continue
            if kind == "switch":
                w = Gtk.Switch()
                w.set_active(bool(default))
                get = w.get_active
            elif kind in ("choice", "segmented"):
                if kind == "segmented":
                    sizes = [
                        self.window.create_pango_layout("✓ " + tr(v)).get_pixel_size()[
                            0
                        ]
                        + 36
                        for _, v in choices(t)
                    ]
                    if max(sizes) * len(sizes) > self.width - 16:
                        kind = "choice"
                w, get = selector(t, kind, default)
            elif kind == "slider":
                w = Gtk.Scale.new_with_range(
                    Gtk.Orientation.HORIZONTAL, t["min"], t["max"], 1
                )
                w.set_digits(0)
                w.set_value(default if default is not None else t["min"])

                def get(widget=w):
                    return int(widget.get_value())
            elif (
                kind == "number"
                and "min" in t
                and "max" in t
                and -(2**53) < t["min"] < t["max"] < 2**53
            ):
                w = Gtk.SpinButton.new_with_range(t["min"], t["max"], 1)
                w.set_value(default if default is not None else t["min"])

                def get(widget=w):
                    return int(widget.get_value())
            else:
                w = Gtk.Entry()
                w.set_text(str(default) if default is not None else "")
                get = (
                    (lambda widget=w: int(widget.get_text()))
                    if kind == "number"
                    else w.get_text
                )
                kind = "text"
            self.add(w, kind)
            self.getters[name] = get
        button = self.button(tr("核对并继续"), self.preview, True)
        button.set_name("primary")
        unavailable = not self.runner.available(node)
        blocked = any(values.get(k) != v for k, v in node["spec"]["when"].items())
        button.set_sensitive(not (unavailable or blocked))
        self.info.set_text(
            tr("缺少依赖或计划尚未获批")
            if unavailable
            else tr("状态未知或条件不满足")
            if blocked
            else tr("↑↓ 选择   ←→ 调整   {0} 操作   {1} 返回").format(
                self.accept_key, self.back_key
            )
        )
        self.fields.show_all()
        self.focus()

    def remember(self, index):
        for key, get in self.getters.items():
            if self.node["spec"]["parameters"][key]["type"] != "resource":
                try:
                    self.saved[index, key] = get()
                except ValueError:
                    pass

    def browse(self, name, folder, index):
        if not self.picking:
            self.remember(index)
        resource = self.node["spec"]["parameters"][name]["resource"]
        extensions = {
            "video": (".mov", ".mp4", ".m4v"),
            "image": (".jpg", ".png", ".jpeg", ".webp"),
        }.get(resource, ())
        try:
            options = sorted(
                (
                    p
                    for p in folder.iterdir()
                    if not p.name.startswith(".")
                    and not p.is_symlink()
                    and (
                        p.is_dir()
                        or (
                            p.is_file()
                            and (resource == "file" or p.suffix.lower() in extensions)
                        )
                    )
                ),
                key=lambda p: (not p.is_dir(), p.name),
            )
        except OSError:
            self.info.set_text(tr("无法读取目录"))
            return
        self.clear()
        self.picking = True
        self.phase.set_text(tr("选择文件"))
        self.back = lambda: self.render(index)
        self.button(tr("返回表单"), self.back)
        if folder != folder.parent:
            self.button(tr("上一层"), lambda: self.browse(name, folder.parent, index))

        def choose(p):
            if p.is_dir():
                self.browse(name, p, index)
            else:
                self.chosen[index, name] = p
                self.render(index)

        if resource == "directory":

            def choose_dir():
                self.chosen[index, name] = folder
                self.render(index)

            self.button(tr("选择此目录"), choose_dir)
        ui.add(self.fields, ui.label(str(folder), "subtle", True))
        if not options:
            ui.add(self.fields, ui.label(tr("此目录没有可选文件"), "subtle", True))
        for p in options:
            w = self.button(
                (tr("目录 · ") if p.is_dir() else "") + p.name, lambda p=p: choose(p)
            )
            w.get_child().set_ellipsize(2)
            w.set_tooltip_text(str(p))
            w.get_child().set_xalign(0)
        self.info.set_text(tr("选择本机文件 · {0} 返回").format(self.back_key))
        self.fields.show_all()
        self.focus()

    def preview(self):
        if self.busy or self.pending:
            return
        self.runner.resources.clear()
        index = self.nodes.index(self.node)
        try:
            args = {k: get() for k, get in self.getters.items()}
            values = {
                k: self.chosen[index, k]
                if self.node["spec"]["parameters"][k]["type"] == "resource"
                else v
                for k, v in args.items()
            }
            paths = destinations(self.node, values)
            self.pending = self.broker.propose(self.node, args, self.targets, "manual")
        except (KeyError, TypeError, ValueError, OSError):
            self.info.set_text(tr("请先选择有效文件，并检查输入和参数"))
            return
        self.remember(index)
        self.clear()
        self.phase.set_text(tr("核对") if self.compact else tr("执行前核对"))
        self.scroll_only = True
        self.original = list(self.runner.resources.values())
        group = ui.card(self.fields)
        for k, v in values.items():
            t = self.node["spec"]["parameters"][k]
            if t["type"] == "enum":
                v = tr(dict(choices(t))[v])
            ui.add(
                group,
                ui.label(tr(t.get("label", k)) + "   ·   " + str(v), "subtle", True),
            )
        conflict = False
        for i, (node, path) in enumerate(zip(self.leaves, paths), 1):
            exists = os.path.lexists(path)
            conflict |= exists
            ui.step(
                self.fields,
                i,
                tr(node["spec"]["label"]),
                path.name + (tr("  ·  已存在") if exists else ""),
            )
        self.button(tr("确认执行"), self.run, True).set_name("primary")
        self.button(tr("返回修改"), self.reset, True)
        self.fields.show_all()
        self.info.set_text(
            tr("同名文件已存在，无法覆盖，请换文件或调整参数")
            if conflict
            else tr("↑ ↓ 查看 · 原目录新增 {0} 份，保留原件").format(len(paths))
        )
        if conflict:
            self.entries[0][0].set_sensitive(False)
            self.index = 1
        self.focus()

    def reset(self):
        self.pending = None
        self.broker.invalidate()
        self.runner.resources.clear()
        self.runner.bound.clear()
        self.runner.issuers.clear()
        self.runner.recipients.clear()
        self.render(self.nodes.index(self.node))

    def running(self, index, phase):
        if not self.busy:
            return
        for w in self.fields.get_children():
            w.destroy()
        self.phase.set_text(f"{index + 1} / {len(self.leaves)}")
        for i, node in enumerate(self.leaves):
            done = i < index or (i == index and phase == "已验证")
            state = "done" if done else "running" if i == index else ""
            description = (
                tr("已验证") if done else tr(phase) if i == index else tr("等待上一步")
            )
            row = ui.step(
                self.fields, i + 1, tr(node["spec"]["label"]), description, state
            )
            if i == index:
                row.connect(
                    "size-allocate",
                    lambda w, a: self.scroll.get_vadjustment().clamp_page(
                        a.y, a.y + a.height
                    ),
                )
        self.fields.show_all()
        self.info.set_text(
            tr("正在停止，保留已保存的文件")
            if self.cancel.is_set()
            else tr("取消后保留已保存的文件")
        )

    def stop(self):
        self.cancel.set()
        self.info.set_text(tr("正在停止，保留已保存的文件"))

    def run(self):
        if self.busy or not self.pending:
            return
        self.busy = True
        self.cancel.clear()
        self.runner.output = None
        self.runner.published.clear()
        self.clear()
        self.button(tr("取消处理"), self.stop, True)
        self.focus()
        self.running(0, tr("检查输入与权限"))
        self.runner.progress = lambda *args: GLib.idle_add(self.running, *args)

        def work(token):
            try:
                result = self.broker.execute(token, self.cancel)
            except Exception:
                result = {"status": "unknown"}
            GLib.idle_add(self.finished, result)

        threading.Thread(target=work, args=(self.pending,)).start()

    def finished(self, result):
        self.busy = False
        self.pending = None
        self.picking = True
        self.back = self.reset
        self.clear()
        self.scroll_only = True
        status = result["status"]
        success = status == "verified"
        message = tr(result.get("reason")) or {
            "verified": tr("全部步骤已验证"),
            "already_satisfied": tr("已满足"),
            "rejected": tr("授权、输入或确认有效期已变化"),
            "cancelled": tr("已取消"),
            "failed": tr("处理或校验失败"),
            "timeout": tr("处理超时"),
            "delivered": tr("已交付，未验证"),
        }.get(status, tr("结果未知，请核对文件"))
        files = list(self.runner.published)
        self.phase.set_text(
            tr("已完成")
            if success
            else tr("已取消")
            if status == "cancelled"
            else tr("未完成")
        )
        ui.add(
            self.fields, ui.label(message, "success" if success else "warning", True)
        )
        if not success:
            total = len(self.leaves)
            current = min(total, len(files) + 1)
            ui.add(
                self.fields,
                ui.label(
                    tr("第 {0}/{1} 步停止，已保留 {2} 份，另有 {3} 步未执行。").format(
                        current, total, len(files), total - current
                    ),
                    "subtle",
                    True,
                ),
            )
        for i, path in enumerate(files):
            node = self.leaves[i]
            try:
                count = path.stat().st_size
                size = ui.size_text(count)
                if i == 0 and len(self.original) == 1 and self.original[0][1][2]:
                    delta = count / self.original[0][1][2] - 1
                    if abs(delta) >= 0.001:
                        size += f"  ({delta:+.1%})"
            except OSError:
                size = tr("文件已移动或不可读")
            verified = (
                i < len(result["steps"])
                and result["steps"][i]["verification"] == "verified"
                if "steps" in result
                else False
            )
            what = (
                tr("逐字节一致")
                if "same_bytes" in node["spec"]["verify"]
                else tr("通过输出校验")
            )
            row = ui.step(
                self.fields,
                i + 1,
                path.name,
                size + "   ·   " + (what if verified else tr("请复核")),
                "done" if verified else "",
            )
            row.set_tooltip_text(str(path))
        if files:
            ui.add(
                self.fields,
                ui.label(tr("保存位置    ") + str(files[0].parent), "subtle", True),
            )
        try:
            unchanged = all(
                fingerprint(path.lstat()) == stamp for path, stamp, _ in self.original
            )
        except OSError:
            unchanged = False
        self.info.set_text(
            tr("原文件未变  ·  ↑ ↓ 滚动查看")
            if unchanged
            else tr("原文件状态已变化，请检查")
        )
        self.button(tr("返回表单"), self.reset, True).set_name("primary")
        self.fields.show_all()
        self.focus()

    def input(self, key):
        if key == "LEAVE":
            self.info.set_text(
                tr("正在处理，按 {0} 取消并保留已保存文件").format(self.back_key)
                if self.busy
                else tr("表单已保留，按 {0} 返回后再切换").format(self.back_key)
            )
            return
        if self.busy:
            if key == "B":
                self.stop()
            return
        if key == "B":
            if self.pending:
                self.reset()
            elif self.picking:
                self.back()
            else:
                Gtk.main_quit()
            return
        if not self.entries:
            return
        w, kind = self.entries[self.index]
        delta = 1 if key in ("RIGHT", "DOWN") else -1
        if self.scroll_only and key in ("UP", "DOWN"):
            ui.scroll_by(self.scroll, delta)
        elif self.scroll_only and key in ("LEFT", "RIGHT") and len(self.entries) > 1:
            self.index = (self.index + delta) % len(self.entries)
            self.focus()
        elif key in ("UP", "DOWN"):
            self.index = (self.index + delta) % len(self.entries)
            self.focus()
        elif kind == "segmented" and key in ("A", "LEFT", "RIGHT"):
            pos = next(i for i, b in enumerate(w.buttons) if b.get_active())
            w.buttons[(pos + (1 if key == "A" else delta)) % len(w.buttons)].set_active(
                True
            )
        elif key in ("LEFT", "RIGHT") and w.is_sensitive():
            if kind == "choice":
                w.set_active(
                    max(0, min(w.get_active() + delta, len(w.get_model()) - 1))
                )
            if kind in ("number", "slider"):
                w.set_value(w.get_value() + delta)
            if kind == "switch":
                w.set_active(delta > 0)
        elif key == "A" and w.is_sensitive():
            if kind == "button":
                w.clicked()
            if kind == "switch":
                w.set_active(not w.get_active())
            if kind == "choice":
                w.set_active((w.get_active() + 1) % len(w.get_model()))

    def keyboard(self, _, event):
        key = {
            "Up": "UP",
            "Down": "DOWN",
            "Left": "LEFT",
            "Right": "RIGHT",
            "Escape": "B",
            "Return": "A",
            "KP_Enter": "A",
        }.get(Gdk.keyval_name(event.keyval))
        if (
            key in ("LEFT", "RIGHT")
            and self.entries
            and self.entries[self.index][1] == "text"
        ):
            return False
        if key:
            self.input(key)
        return bool(key)


if __name__ == "__main__":
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gtk, GLib, Gdk, GtkLayerShell as Layer

    import sheets as ui

    source = os.fdopen(0, "rb", buffering=0)
    panel = Panel(json.loads(source.readline()))

    def incoming(*_):
        data = source.readline()
        if not data:
            panel.cancel.set()
            Gtk.main_quit()
            return False
        panel.input(data.decode().strip())
        return True

    GLib.io_add_watch(source, GLib.IO_IN | GLib.IO_HUP, incoming)
    Gtk.main()
    panel.cancel.set()
