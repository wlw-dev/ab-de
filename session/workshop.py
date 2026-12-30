"""手动组合与助手生成共用宿主演练和安装预览。"""

from language import tr
import threading

from gi.repository import Gtk, GLib, Gdk, GtkLayerShell as Layer

from ab_de_values import choices
from appearance import modal_panel, present, style
from local_agent import preview, suggested_name
from providers import Problem
from sheets import add, box, heading, label, step, scroll_by, tag


class Workshop:
    def __init__(self, spec, send, cancel, draft=None):
        self.library = spec["library"]
        self.send = send
        self.cancel = cancel
        self.pending = None
        self.steps = []
        self.buttons = []
        self.busy = False
        self.index = 0
        self.reviewing = False
        self.win = win = Gtk.Window()
        Layer.init_for_window(win)
        Layer.set_namespace(win, "ab-creation")
        Layer.set_layer(win, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.EXCLUSIVE)
        win.connect("key-press-event", self.keyboard)
        rect, self.compact = style(win)
        panel = modal_panel(win, self.compact)
        self.width = min(536, rect.width - (44 if self.compact else 76))
        self.title, self.badge = heading(
            panel, tr("新建应用"), tr("组合动作"), "applications-engineering-symbolic"
        )
        self.scroll = add(panel, Gtk.ScrolledWindow(), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_size_request(
            self.width, max(90, min(348, rect.height - (178 if self.compact else 225)))
        )
        self.body = box(True, 7 if self.compact else 10)
        self.scroll.add(self.body)
        self.note = add(panel, label("", "subtle", True))
        self.note.set_lines(2)
        self.note.set_ellipsize(3)
        self.footer = add(panel, box())
        self.footer.set_homogeneous(True)
        self.name = Gtk.Entry()
        self.name.set_max_length(20)
        self.name.set_placeholder_text(tr("应用名称 · 可使用自动命名"))
        if draft:
            self.review(draft)
        else:
            self.edit()
        present(win)
        win.show_all()

    def clear(self):
        for w in self.body.get_children() + self.footer.get_children():
            if w == self.name:
                self.body.remove(w)
            else:
                w.destroy()
        self.buttons = []
        self.scroll.get_vadjustment().set_value(0)

    def button(self, parent, text, fn, primary=False):
        w = Gtk.Button(label=text)
        w.get_child().set_ellipsize(3)
        w.connect("clicked", lambda *_: fn())
        if primary:
            w.set_name("primary")
        self.buttons.append(w)
        add(parent, w, parent == self.footer)
        return w

    def focus(self, i):
        self.index = i % len(self.buttons)
        self.buttons[self.index].grab_focus()

    def edit(self):
        self.clear()
        add(
            self.body,
            label(tr("按使用顺序选择动作，下一步会处理上一步的结果。"), "subtle", True),
        )
        chosen = [s["capability"] for s in self.steps]

        def order(key):
            item = self.library[key]
            generic = any(
                t.get("resource") == "file" for t in item["parameters"].values()
            )
            return generic, item["label"]

        for key in chosen + sorted(self.library.keys() - set(chosen), key=order):
            item = self.library[key]
            pos = next(
                (i for i, s in enumerate(self.steps) if s["capability"] == key), None
            )

            def toggle(k=key, n=pos):
                if n is not None:
                    self.steps.pop(n)
                elif len(self.steps) < 4:
                    self.steps.append({"capability": k, "options": {}})
                self.edit()

            button = self.button(
                self.body,
                ("＋  " if pos is None else f"{pos + 1}    ") + tr(item["label"]),
                toggle,
            )
            if pos is None:
                button.set_sensitive(len(self.steps) < 4)
                continue
            tag(button, "included")
            for name, t in item["parameters"].items():
                if t["type"] != "enum":
                    continue
                values = {k: tr(v) for k, v in choices(t)}
                opts = self.steps[pos]["options"]
                value = opts.setdefault(name, t.get("default", next(iter(values))))

                def cycle(k=name, opts=opts, keys=list(values)):
                    opts[k] = keys[(keys.index(opts[k]) + 1) % len(keys)]
                    self.edit()

                self.button(
                    self.body,
                    f"{tr(t.get('label', name))}    ·    {values[value]}   ›",
                    cycle,
                )
        add(self.body, label(tr("应用名称"), "subtle"))
        self.name.set_placeholder_text(
            suggested_name(self.steps, self.library)
            if self.steps
            else tr("应用名称 · 可自动命名")
        )
        add(self.body, self.name)
        self.buttons.append(self.name)
        self.button(self.footer, tr("取消"), self.cancel)
        self.button(self.footer, tr("核对应用"), self.simulate, True).set_sensitive(
            bool(self.steps)
        )
        self.note.set_text(
            tr("已选 %d / 4  步    ·    再次点选可移除") % len(self.steps)
        )
        self.win.show_all()
        self.focus(self.index)

    def simulate(self):
        if self.busy or not self.steps:
            return
        self.busy = True
        self.body.set_sensitive(False)
        self.note.set_text(tr("正在检查步骤、依赖与授权…"))
        choice = dict(
            title=self.name.get_text().strip()
            or suggested_name(self.steps, self.library),
            steps=self.steps,
        )

        def check():
            try:
                result = preview(choice)
                GLib.idle_add(self.review, result)
            except Problem as e:
                GLib.idle_add(self.error, str(e))

        threading.Thread(target=check, daemon=True).start()

    def error(self, reason):
        self.busy = False
        self.body.set_sensitive(True)
        self.note.set_text(reason)
        self.note.set_tooltip_text(reason)

    def review(self, draft):
        self.clear()
        self.reviewing = True
        self.scroll.set_size_request(
            self.width, min(272, self.scroll.get_size_request()[1])
        )
        self.busy = False
        self.body.set_sensitive(True)
        self.title.set_text(draft["choice"]["title"])
        self.title.set_tooltip_text(self.title.get_text())
        self.badge.set_text(tr("安装预览"))
        add(self.body, label(tr("每次打开时选择文件"), "accent"))
        for i, s in enumerate(draft["steps"], 1):
            detail = " · ".join(map(tr, s["settings"]))
            origin = tr("所选文件") if i == 1 else tr(draft["steps"][i - 2]["output"])
            output = tr(s["output"])
            if s["same_bytes"]:
                output = tr("同目录副本")
            step(
                self.body,
                i,
                tr(s["label"]) + ("   ·   " + detail if detail else ""),
                f"{origin}  →  {output}"
                + (tr("，逐字节核对") if s["same_bytes"] else ""),
            )
        add(
            self.body,
            label(
                tr("运行时在原目录新增 {0} 份文件，不覆盖已有文件。").format(
                    len(draft["steps"])
                ),
                "subtle",
                True,
            ),
        )
        self.note.set_text(
            tr("↑ ↓ 查看步骤 · 安装不会读取素材")
            if self.compact
            else tr("安装仅添加启动器入口。选好文件后需再次确认执行。")
        )
        self.button(self.footer, tr("取消"), self.cancel)
        self.confirm = self.button(
            self.footer,
            tr("安装并打开"),
            lambda: self.send("confirm") if self.pending else None,
            True,
        )
        self.win.show_all()
        self.confirm.grab_focus()
        clock = self.win.get_frame_clock()

        def ready(*_):
            clock.disconnect(handler)
            self.pending = draft
            self.send(
                "pending",
                plan=draft,
                value=draft["detail"] + tr("（A 安装并打开，B 取消）"),
            )

        handler = clock.connect("after-paint", ready)
        self.win.queue_draw()

    def accept(self):
        if self.pending:
            self.busy = True
            self.confirm.set_sensitive(False)
            self.confirm.set_label(tr("正在安装…"))
            self.send(**self.pending)
            self.pending = None

    def reject(self, installed=False):
        if installed:
            self.confirm.set_label(tr("已安装"))
            self.note.set_text(tr("未能自动打开，请从启动器重新打开应用。"))
            return
        self.confirm.set_label(tr("未安装"))
        self.note.set_text(tr("目标或授权已变化。关闭后请重新检查步骤与权限。"))

    def navigate(self, key):
        if key in ("MENU", "LB", "RB", "RT"):
            self.note.set_text(tr("草稿已保留。请先确认或取消，再切换应用。"))
        elif key == "B":
            self.cancel()
        elif self.pending:
            if key in ("UP", "DOWN"):
                scroll_by(self.scroll, 1 if key == "DOWN" else -1)
            elif key == "A":
                self.send("confirm")
        elif not self.busy and not self.reviewing:
            focus = self.win.get_focus()
            if focus in self.buttons:
                self.index = self.buttons.index(focus)
            if key in ("UP", "DOWN"):
                for _ in self.buttons:
                    self.index = (self.index + (1 if key == "DOWN" else -1)) % len(
                        self.buttons
                    )
                    if self.buttons[self.index].is_sensitive():
                        self.focus(self.index)
                        break
            elif key == "A":
                w = self.buttons[self.index]
                if w == self.name:
                    self.simulate()
                elif w.is_sensitive():
                    w.clicked()

    def keyboard(self, _, event):
        key = {
            "Up": "UP",
            "Down": "DOWN",
            "Escape": "B",
            "Return": "A",
            "KP_Enter": "A",
        }.get(Gdk.keyval_name(event.keyval))
        if key == "A" and self.reviewing and self.win.get_focus() != self.confirm:
            return False
        if key:
            self.navigate(key)
        return bool(key)
