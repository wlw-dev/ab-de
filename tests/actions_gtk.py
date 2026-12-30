"""在独立 Wayland 输出下验证面板尺寸、纯方向输入、触控回调与拼音候选。"""

from pathlib import Path
import sys
import time
import os

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
from actions import Actions, GLib, Gtk
from spelling import syllables, STARTS


def pump():
    for _ in range(24):
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        time.sleep(0.01)


def check(w):
    if isinstance(w, Gtk.Button):
        a = w.get_allocation()
        assert min(a.width, a.height) >= 44, (w.get_label(), a.width, a.height)
    if isinstance(w, Gtk.Container):
        for sub in w.get_children():
            check(sub)


def size(panel):
    pump()
    win = panel.win
    area = win.get_display().get_monitor(0).get_geometry()
    frame = panel.body.get_parent()
    x, y = frame.translate_coordinates(win, 0, 0)
    w, h = frame.get_allocated_width(), frame.get_allocated_height()
    print(area.width, area.height, win.get_scale_factor(), w, h, x, y)
    assert x >= 0 and y >= 0 and x + w <= area.width and y + h <= area.height
    check(frame)


assert os.getenv("AB_TEST_PANEL") == "1"
table = syllables()
assert all(entry[-1] in table[entry[:-1]] for entry in STARTS.split())
assert all(k in table for k in ("ni", "hao", "shi", "jie"))
panel = Actions(
    dict(
        title="测试应用 · 长名称与触摸",
        rows=[dict(key="fn:LEFT", label="执行当前动作") for i in range(12)],
        writable=True,
    )
)
size(panel)
panel.key("UP")
pump()
assert panel.scroll.get_vadjustment().get_value() > 0
panel.key("DOWN")
panel.keys[0].clicked()
size(panel)
panel.keys[-1].clicked()
assert panel.chinese
panel.keys[4].clicked()
size(panel)
panel.key("B")
assert panel.pad and not panel.page
panel.keys[4].clicked()
panel.keys[1].clicked()
panel.keys[2].clicked()
panel.keys[0].clicked()
assert panel.spelling == "ni" and not panel.write.get_sensitive()
panel.keys[10].clicked()
size(panel)
panel.keys[0].clicked()
assert panel.text == "你"
panel.key("X")
assert not panel.text
panel.page = "开关"
panel.render()
assert [b.get_label() for b in panel.keys[:2]] == ["开", "关"]
panel.keys[1].clicked()
assert panel.text == "关"
panel.key("X")
panel.key("B")
size(panel)
panel.spec = {"title": "测试", "rows": [{"action": "leave", "key": "", "label": "返回"}], "writable": False}
panel.listing()
size(panel)
selected = []
panel.finish = selected.append
panel.keys[0].clicked()
assert selected == [{"action": "leave"}] and not panel.pad
panel.spec = {"title": "未知应用", "rows": [], "writable": False}
panel.listing()
size(panel)
for kind in ("save", "terminal", "blocked"):
    panel.spec = dict(title="Vim", close=kind)
    replies = []
    panel.finish = lambda result=None: replies.append(result)
    panel.confirm_close()
    size(panel)
    panel.key("A")
    panel.key("B")
    assert replies == [None, None]
    if kind != "blocked":
        panel.key("DOWN")
        panel.key("A")
        assert replies[-1] == {"close": kind}
    else:
        assert len(panel.keys) == 1
print("通过动作面板、触控回调、空状态、关闭确认和字键尺寸")
