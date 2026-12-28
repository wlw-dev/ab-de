"""按需生成的标准操作面板。只渲染类型与标签，不解释布局脚本。"""

import json
import os
from pathlib import Path
import threading

from capabilities import Broker, Target
from process import PROTOCOL, Processes, walk
from ab_values import choices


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
            options = choices(t)
            if (
                1 < len(options) <= 4
                and sum(42 + 18 * len(label) for _, label in options) <= width - 32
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
    options = choices(t)
    ids, labels = zip(*options)
    initial = ids.index(default) if default is not None else 0
    if kind == "choice":
        w = Gtk.ComboBoxText()
        for label in labels:
            w.append_text(label)
        w.set_active(initial)
        return w, lambda: ids[w.get_active()]
    w = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    w.buttons = []
    for text in labels:
        button = Gtk.RadioButton.new_with_label_from_widget(
            w.buttons[0] if w.buttons else None, text
        )
        button.set_mode(False)
        w.pack_start(button, True, True, 0)
        w.buttons.append(button)
    w.buttons[initial].set_active(True)
    return w, lambda: next(k for k, b in zip(ids, w.buttons) if b.get_active())


class Panel:
    def __init__(self, spec):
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
        rect = self.window.get_display().get_monitor(0).get_geometry()
        self.compact = rect.height < 410 or rect.width < 400
        self.width = max(168, min(460, rect.width - (42 if self.compact else 72)))
        self.saved = {}
        css = Gtk.CssProvider()
        css.load_from_data(b"""
            window {background:#202328; color:#f3f5f7; border:3px solid #7fc8ff;}
            label {font:17px sans-serif;}
            #heading {font:bold 22px sans-serif; color:#7fc8ff;}
            #help {color:#b0c1d2;font:15px sans-serif;}
            button,entry,spinbutton {background:#303740; color:#f3f5f7; text-shadow:none;
                 min-height:32px; border:1px solid #46515e; border-radius:6px; box-shadow:none;}
            button:hover {background:#424f5e;}
            #primary {background:#325472; color:white;}
            #primary label {font-weight:bold;}
            #compact label {font:15px sans-serif;}
            #compact #heading {font:bold 19px sans-serif;}
            #compact #help {font:14px sans-serif;}
            #compact button {min-height:28px; padding:2px 6px;}
            button:disabled {color:#7c8894;}
            .current button {border:2px solid #7fc8ff;}
            button:checked {background:#7fc8ff;color:#121c26;}
            .current, #primary.current {box-shadow:inset 0 0 0 2px #7fc8ff;}
        """)
        Gtk.StyleContext.add_provider_for_screen(self.window.get_screen(), css, 600)
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6 if self.compact else 14
        )
        box.set_border_width(10 if self.compact else 20)
        if self.compact:
            self.window.set_name("compact")
        self.window.add(box)
        title = Gtk.Label(label=spec["title"], xalign=0)
        title.set_name("heading")
        title.set_ellipsize(3)
        box.pack_start(title, False, False, 0)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_size_request(
            self.width, max(90, min(290, rect.height - (122 if self.compact else 172)))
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
        self.render()
        self.window.show_all()

    def clear(self):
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
        self.getters = {}
        if not self.nodes:
            self.info.set_text("当前没有可用动作，按 B 返回")
            return
        self.node = node = self.nodes[index]
        if len(self.nodes) > 1:
            menu = Gtk.ComboBoxText()
            for item in self.nodes:
                menu.append_text(item["spec"]["label"])
            menu.set_active(index)
            menu.connect(
                "changed",
                lambda w: self.render(w.get_active()) if w.get_active() >= 0 else None,
            )
            self.add(menu, "choice")
        values, errors = self.broker.read(node, self.targets[node["id"]], node["state"])
        for k, t in node["state"].items():
            text = t.get("label", k) + " · " + str(values.get(k, errors.get(k)))
            self.fields.pack_start(Gtk.Label(label=text, xalign=0), False, False, 0)
        for name, kind, t in controls(node, self.width):
            label = Gtk.Label(label=t.get("label", name), xalign=0)
            label.set_ellipsize(3)
            self.fields.pack_start(label, False, False, 0)
            default = self.saved.get((index, name), t.get("default"))
            if kind == "file":
                self.button(
                    self.chosen[name].name + "  ·  更换"
                    if name in self.chosen
                    else "选择文件",
                    lambda n=name: self.browse(n, Path.home(), index),
                )
                self.getters[name] = lambda n=name, r=t["resource"]: self.runner.grant(
                    self.chosen[n], r
                )
                if name in self.chosen and not self.compact:
                    path = self.chosen[name]
                    try:
                        size = path.stat().st_size
                        self.fields.pack_start(
                            Gtk.Label(
                                label=f"{path.suffix.upper()} · {size:,} B", xalign=0
                            ),
                            False,
                            False,
                            0,
                        )
                    except OSError:
                        self.chosen.pop(name, None)
                continue
            if kind == "switch":
                w = Gtk.Switch()
                w.set_active(bool(default))
                get = w.get_active
            elif kind in ("choice", "segmented"):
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
        button = self.button(node["spec"]["label"], self.preview)
        button.set_name("primary")
        unavailable = not self.runner.available(node)
        blocked = any(values.get(k) != v for k, v in node["spec"]["when"].items())
        button.set_sensitive(not (unavailable or blocked))
        self.info.set_text(
            "缺少依赖或计划尚未获批"
            if unavailable
            else "状态未知或条件不满足"
            if blocked
            else "↑↓ 选择   ←→ 调整   A 操作   B 返回"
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
            self.info.set_text("无法读取目录")
            return
        self.clear()
        self.picking = True
        self.back = lambda: self.render(index)
        self.button("返回表单", self.back)
        if folder != folder.parent:
            self.button("上一层", lambda: self.browse(name, folder.parent, index))

        def choose(p):
            if p.is_dir():
                self.browse(name, p, index)
            else:
                self.chosen[name] = p
                self.render(index)

        if resource == "directory":

            def choose_dir():
                self.chosen[name] = folder
                self.render(index)

            self.button("选择此目录", choose_dir)
        for p in options:
            self.button(
                ("目录 · " if p.is_dir() else "") + p.name, lambda p=p: choose(p)
            )
        self.info.set_text("选择本机文件 · B 返回")
        self.fields.show_all()
        self.focus()

    def preview(self):
        try:
            args = {k: get() for k, get in self.getters.items()}
            self.pending = self.broker.propose(self.node, args, self.targets, "manual")
        except (KeyError, TypeError, ValueError, OSError):
            self.info.set_text("请检查输入、文件类型或所需能力")
            return
        self.remember(self.nodes.index(self.node))
        details = [] if self.compact else [self.node["spec"]["label"]]
        for k, v in args.items():
            t = self.node["spec"]["parameters"][k]
            if t["type"] == "enum":
                v = dict(choices(t))[v]
            details.append(
                t.get("label", k)
                + " · "
                + (str(self.chosen[k]) if t["type"] == "resource" else str(v))
            )
        details.extend(
            x["id"] + " · " + x["spec"]["label"] for x in list(walk(self.node))[1:]
        )
        self.clear()
        for text in details:
            row = Gtk.Label(label=text, xalign=0)
            row.set_line_wrap(True)
            row.set_line_wrap_mode(2)
            row.set_max_width_chars(max(12, self.width // 16))
            self.fields.pack_start(row, False, False, 0)
        self.button("确认", self.run, True).set_name("primary")
        self.button("取消", self.reset, True)
        self.fields.show_all()
        self.info.set_text("A 确认 · B 取消")
        self.focus()

    def reset(self):
        self.pending = None
        self.broker.invalidate()
        self.runner.resources.clear()
        self.runner.bound.clear()
        self.render(self.nodes.index(self.node))

    def run(self):
        if self.busy or not self.pending:
            return
        self.busy = True
        self.cancel.clear()
        self.runner.output = None
        self.clear()
        spinner = Gtk.Spinner()
        spinner.start()
        self.fields.pack_start(spinner, False, False, 0)
        self.button("取消", self.cancel.set)
        self.fields.show_all()
        self.info.set_text("正在执行 · B 取消")

        def done(result):
            self.busy = False
            self.reset()
            self.fields.set_sensitive(True)
            label = {
                "verified": "已验证",
                "already_satisfied": "已满足",
                "rejected": "未授权或输入已变化",
                "cancelled": "已取消",
                "failed": "处理失败或目标已存在",
                "timeout": "超时",
                "delivered": "已交付，未验证",
            }.get(result["status"], "结果未知")
            self.info.set_text(
                label + (" · " + self.runner.output.name if self.runner.output else "")
            )

        def work(token):
            try:
                result = self.broker.execute(token, self.cancel)
            except Exception:
                result = {"status": "unknown"}
            GLib.idle_add(done, result)

        threading.Thread(target=work, args=(self.pending,)).start()

    def input(self, key):
        if self.busy:
            if key == "B":
                self.cancel.set()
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
        if key in ("UP", "DOWN"):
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
        }.get(Gdk.keyval_name(event.keyval))
        if key:
            self.input(key)
        return bool(key)


if __name__ == "__main__":
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gtk, GLib, Gdk, GtkLayerShell as Layer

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
