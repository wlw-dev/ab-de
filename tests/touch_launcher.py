"""在 Wayland 会话中模拟拖动回调和点击，检查滚动、命中区域与菜单复用。"""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gtk, GLib  # noqa: E402

items = [dict(id=f"item-{i}", title=f"应用 {i}", kind="gui", missing=[]) for i in range(20)]
r, w = os.pipe()
os.write(w, (json.dumps(items) + "\n").encode())
with (
    os.fdopen(r, "rb", buffering=0) as source,
    patch("os.fdopen", return_value=source),
    patch.object(Gtk, "main"),
    patch.object(Gtk, "main_quit"),
):
    import launcher as app

    for _ in range(35):
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        time.sleep(0.01)

    def check(target):
        a = target.get_allocation()
        assert min(a.width, a.height) >= 44, (a.width, a.height)
        x, y = target.translate_coordinates(app.win, 0, 0)
        assert (
            0 <= x <= app.rect.width - a.width and 0 <= y <= app.rect.height - a.height
        ), (x, y, a.width, a.height)

    for target in [
        app.prev,
        app.next_btn,
        app.open_btn,
        app.head.get_children()[-1],
    ] + [row[0] for row in app.rows]:
        check(target)
    with redirect_stdout(StringIO()) as out:
        app.begin()
        gesture = Mock()
        app.move(gesture, 0, -147)
        gesture.set_state.assert_called_once()
        app.tap(None, 0)
        assert not out.getvalue() and app.position == 3
        app.release()
        app.begin()
        app.next_btn.clicked()
        app.prev.clicked()
        app.open_btn.clicked()
        assert out.getvalue().strip() == "id:item-3"
    app.release()

    def pump():
        for _ in range(20):
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            time.sleep(0.01)

    pump()
    parent = dict(id="entry", kind="gui", title="很长的快捷动作名称" * 10, missing=[])
    shortcut = dict(parent, action="demo", detail="应用", path="/test/" + "x" * 180)
    parent["shortcuts"] = [shortcut]
    app.items, app.position = [parent], 0
    app.draw()
    pump()
    more = app.rows[0][0].more
    check(more)
    more.clicked()
    pump()
    assert app.items == [shortcut]
    app.rows[0][0].clicked()
    pump()
    assert app.checking
    for target in [app.prev, app.next_btn, app.open_btn]:
        check(target)
    app.next_btn.clicked()
    assert app.review.get_vadjustment().get_value() > 0
    app.action("cancel")
    app.action("cancel")
    assert app.items == [parent]
    app.items = [dict(id=":software", kind="software", title="获取软件", stores=[], missing=[])]
    app.action("open")
    pump()
    assert app.checking and "Flatpak" in app.details.get_text()
    check(app.open_btn)
    app.open_btn.clicked()
    assert not app.checking
    app.win.destroy()
os.close(w)
print("通过可见操作区尺寸、拖动不打开、点击与上下一项")
