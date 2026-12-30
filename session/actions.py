"""当前应用的手动动作与单行手柄键盘。窗口关闭后才由宿主复核并交付。"""

from language import tr
import json
import os
import gi

# ruff: noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell as Layer
from appearance import modal_panel, present, style, stripe
from sheets import add, box, tag, label
from spelling import GROUPS, PAGES, syllables


def keycap(key):
    arrows = {"LEFT": "←", "RIGHT": "→", "UP": "↑", "DOWN": "↓"}
    layer, _, name = key.rpartition(":")
    return {"fn": "LT + ", "radial": tr("轮盘 ")}.get(layer, "") + arrows.get(
        name, name
    )


def button(text, callback):
    b = Gtk.Button(label=text)
    b.set_can_focus(False)
    b.connect("clicked", lambda *_: callback())
    return b


class Actions:
    def __init__(self, spec):
        self.spec = spec
        self.win = Gtk.Window()
        Layer.init_for_window(self.win)
        Layer.set_namespace(self.win, "ab-actions")
        Layer.set_layer(self.win, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(self.win, Layer.KeyboardMode.EXCLUSIVE)
        rect, compact = style(
            self.win,
            extra="""
        #letters button, .compact #letters button {padding:0 2px;}
        #letters button.selected {background:@picked; box-shadow:inset 0 0 0 2px @focus;}
        #letters button.selected label {color:@selectedink;}
        #letters button label {font-size:16px;}
        """,
        )
        self.body = modal_panel(self.win, compact)
        self.body.set_size_request(min(448, rect.width - (36 if compact else 60)), -1)
        self.height = rect.height
        self.win.connect("key-press-event", self.keyboard)
        self.win.connect("destroy", lambda *_: Gtk.main_quit())
        self.pad = False
        self.text = ""
        self.done = False
        if "close" in spec:
            self.confirm_close()
        else:
            self.listing()
        present(self.win)
        self.win.show_all()

    def clear(self):
        for w in self.body.get_children():
            w.destroy()
        self.keys = []
        self.index = 0

    def finish(self, result=None):
        if self.done:
            return
        self.done = True
        # 在向宿主返回动作前，先把独占键盘焦点交还应用并等待合成器确认。
        self.win.hide()
        self.win.get_display().sync()
        if result:
            print(json.dumps(result, ensure_ascii=False), flush=True)
        Gtk.main_quit()

    def select(self, index):
        self.index = index % len(self.keys)
        for i, b in enumerate(self.keys):
            ctx = b.get_style_context()
            (ctx.add_class if i == self.index else ctx.remove_class)("selected")
        if not self.pad and "close" not in self.spec:
            self.count.set_text(f"{self.index + 1} / {len(self.keys)}")
            a = self.scroll.get_vadjustment()
            r = self.keys[self.index].get_allocation()
            a.clamp_page(r.y, r.y + r.height)

    def confirm_close(self):
        self.clear()
        kind = self.spec["close"]
        head = add(self.body, tag(box(gap=6), "titlebar"))
        add(head, label(tr(self.spec["title"])), True).set_name("heading")
        stripe(head)
        add(head, button(tr("B 返回"), self.finish))
        if kind == "save":
            message = tr("文稿有未保存的更改。保存为新文稿后关闭？")
            keep, confirm = tr("继续编辑"), tr("保存为新文稿并关闭")
        elif kind == "terminal":
            message = tr("关闭终端会结束当前会话，未保存的内容可能丢失。")
            keep, confirm = tr("保留窗口"), tr("关闭终端")
        else:
            message = tr("无法确认文稿已保存。请在应用内保存并退出。")
            keep, confirm = tr("返回"), None
        add(self.body, label(message, wrap=True))
        self.keys.append(add(self.body, button(keep, self.finish)))
        if confirm:
            accept = button(confirm, lambda: self.finish({"close": kind}))
            self.keys.append(add(self.body, accept))
            add(self.body, label(tr("↑ ↓ 选择    A 确定"), "subtle"))
        self.select(0)
        self.body.show_all()

    def listing(self):
        self.clear()
        self.pad = False
        head = add(self.body, tag(box(gap=6), "titlebar"))
        title = label(tr(self.spec["title"]) + tr(" · 动作"))
        title.set_name("heading")
        add(head, title, True)
        stripe(head)
        self.count = add(head, Gtk.Label(label=tr("动作")))
        self.count.set_name("detail")
        add(head, button(tr("B 关闭"), self.finish))
        rows = list(self.spec["rows"])
        # 先列出应用操作，再列方向导航。优先显示没有组合键的操作。
        rows.sort(
            key=lambda r: (
                r["key"].split(":")[-1] in ("UP", "DOWN", "LEFT", "RIGHT"),
                ":" in r["key"],
            )
        )
        if self.spec["writable"]:
            rows.insert(0, dict(key="", label=tr("手柄键盘")))
        if not rows:
            add(
                self.body,
                label(
                    tr("当前没有可用动作。请检查应用、模式或桥接连接。"), "subtle", True
                ),
            )
            self.body.show_all()
            return
        self.scroll = add(self.body, Gtk.ScrolledWindow())
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        content = box(True, 0)
        self.scroll.add(content)
        for item in rows:
            key = item["key"]
            b = add(content, tag(Gtk.Button(), "list-row"))
            b.set_can_focus(False)
            line = box()
            b.add(line)
            caption = add(line, label(tr(item["label"])), True)
            caption.set_has_tooltip(False)
            caption.set_ellipsize(0)
            caption.set_max_width_chars(18)
            caption.set_line_wrap(True)
            caption.set_line_wrap_mode(2)
            action = item.get("action")
            if key or not action:
                add(line, Gtk.Label(label=keycap(key) or tr("输入")))
            b.get_accessible().set_name(tr(item["label"]))
            if action:
                b.connect("clicked", lambda _, name=action: self.finish(dict(action=name)))
            elif key:
                b.connect("clicked", lambda _, k=key: self.finish(dict(key=k)))
            else:
                b.connect("clicked", lambda _: self.start_pad())
            self.keys.append(b)
        foot = add(self.body, box(gap=8))
        add(
            foot, button("↑", lambda: self.select(self.index - 1))
        ).get_accessible().set_name(tr("上一项"))
        add(foot, button(tr("A  执行"), self.activate), True).set_name("primary")
        add(
            foot, button("↓", lambda: self.select(self.index + 1))
        ).get_accessible().set_name(tr("下一项"))
        self.body.show_all()
        room = self.height - self.body.get_preferred_height()[1] - 36
        self.scroll.set_min_content_height(
            min(content.get_preferred_height()[1], max(54, room))
        )
        self.select(0)

    def start_pad(self):
        self.clear()
        self.pad = True
        self.chinese = False
        self.upper = False
        self.spelling = ""
        self.table = syllables()
        self.page = ""
        self.base = 0
        self.offset = 0
        header = add(self.body, box(gap=6))
        add(header, button(tr("B 返回"), self.back))
        self.readout = add(header, Gtk.Entry(), True)
        self.readout.set_editable(False)
        self.readout.set_width_chars(4)
        self.readout.set_placeholder_text(tr(self.spec["title"]) + tr(" · 待写入"))
        self.readout.set_can_focus(False)
        self.grid = add(
            self.body,
            Gtk.Grid(column_homogeneous=True, column_spacing=6, row_spacing=6),
        )
        self.grid.set_name("letters")
        bar = add(self.body, box(gap=6))
        self.mode = add(bar, button(tr("拼音"), self.switch))
        add(bar, button(tr("X 退格"), self.erase))
        self.write = add(bar, button(tr("Y 写入"), self.commit), True)
        self.write.set_name("primary")
        self.render()
        self.body.show_all()

    def switch(self):
        if self.spelling:
            return
        self.chinese = not self.chinese
        self.upper = False
        self.mode.set_label(tr("英文") if self.chinese else tr("拼音"))
        self.home()

    def home(self):
        self.page = ""
        self.offset = 0
        self.render(self.base)

    def render(self, index=0):
        full = len(self.text) >= 512
        suffix = tr("已满") if full else self.spelling
        self.readout.set_text(self.text + ("  · " + suffix if suffix else ""))
        self.readout.set_position(-1)
        self.mode.set_sensitive(not self.spelling and not full)
        self.write.set_sensitive(
            bool(self.text.strip()) and not self.spelling and len(self.text) <= 512
        )
        for b in self.keys:
            b.destroy()
        self.keys = []
        self.grid.set_size_request(-1, 150)
        if self.page:
            chars = self.page[self.offset : self.offset + 10]
            items = list(chars) + ["返回"]
            if len(self.page) > 10:
                items.append("下页")
        else:
            items = [k.upper() if self.upper else k for k in GROUPS]
            items += [
                "选字" if self.spelling else "空格",
                "大写" if self.chinese else "小写" if self.upper else "拼音",
            ]
        for i, token in enumerate(items):
            # 汉字候选即使与“开”“关”等文案相同，也要原样显示和写入。
            caption = token if self.page and len(token) == 1 else tr(token)
            b = button(caption, lambda n=i, t=token: self.choose(n, t))
            if not self.page:
                if full or (self.spelling and token in ("123", "符号", "大写")):
                    b.set_sensitive(False)
                elif token == "选字":
                    b.set_sensitive(self.spelling in self.table)
                elif self.chinese and token in GROUPS[:8]:
                    b.set_sensitive(bool(self.letters(token)))
            self.grid.attach(b, i % 4, i // 4, 1, 1)
            self.keys.append(b)
        self.grid.show_all()
        self.select(min(index, len(items) - 1))

    def letters(self, token):
        if not self.chinese or token in PAGES:
            return PAGES.get(token, token)
        return "".join(
            c for c in token if any(k.startswith(self.spelling + c) for k in self.table)
        )

    def choose(self, index, token):
        if token == "返回":
            self.home()
            return
        if token == "下页":
            self.offset += 10
            if self.offset >= len(self.page):
                self.offset = 0
            self.render()
            return
        if self.page:
            if self.chinese and token.isascii() and token.isalpha():
                self.spelling += token
            else:
                self.text += token
                self.spelling = ""
            self.home()
            return
        self.base = index
        if token == "空格":
            self.text += " "
        elif token == "拼音":
            self.switch()
            return
        elif token in ("大写", "小写"):
            self.chinese = False
            self.mode.set_label(tr("拼音"))
            self.upper = not self.upper
        elif token == "选字":
            self.page = self.table[self.spelling]
        else:
            self.page = self.letters(token)
        self.render(0 if self.page else index)

    def erase(self):
        if self.spelling:
            self.spelling = self.spelling[:-1]
        else:
            self.text = self.text[:-1]
        self.home()

    def commit(self):
        if self.write.get_sensitive():
            self.finish(dict(text=self.text))

    def back(self):
        if not self.pad:
            self.finish()
        elif self.page:
            self.home()
        else:
            self.listing()

    def activate(self):
        if self.keys and self.keys[self.index].get_sensitive():
            self.keys[self.index].clicked()

    def key(self, key):
        if key == "B":
            self.back()
        elif key == "A":
            self.activate()
        elif self.pad and key in ("X", "Y", "L3"):
            {"X": self.erase, "Y": self.commit, "L3": self.switch}[key]()
        elif self.keys and key in ("UP", "DOWN", "LEFT", "RIGHT"):
            step = 4 if self.pad and key in ("UP", "DOWN") else 1
            self.select(self.index + (-step if key in ("UP", "LEFT") else step))

    def keyboard(self, _, event):
        name = Gdk.keyval_name(event.keyval)
        if self.pad and name == "Tab":
            self.switch()
        elif (
            self.pad
            and name in ("Return", "KP_Enter")
            and event.state & Gdk.ModifierType.CONTROL_MASK
        ):
            self.commit()
        elif name in ("Up", "Down", "Left", "Right"):
            self.key(name.upper())
        else:
            self.key(
                {"Escape": "B", "Return": "A", "KP_Enter": "A", "BackSpace": "X"}.get(
                    name
                )
            )
        return True


if __name__ == "__main__":
    source = os.fdopen(0, "rb", buffering=0)
    panel = Actions(json.loads(source.readline()))

    def incoming(*_):
        line = source.readline()
        if not line:
            panel.finish()
            return False
        panel.key(line.decode().strip())
        return True

    GLib.io_add_watch(source.fileno(), GLib.IO_IN | GLib.IO_HUP, incoming)
    Gtk.main()
