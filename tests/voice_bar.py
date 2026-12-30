"""在真实 Wayland 图层检查多尺寸、字幕修订、确认区与长文滚动。"""

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import voice_bar as ui

style = ui.style

for w, h in [(320, 360), (480, 320), (900, 540)]:

    def dimensions(win):
        style(win)
        if w < 420 or h < 440:
            win.get_style_context().add_class("compact")
        return SimpleNamespace(width=w, height=h), w < 420 or h < 440

    with patch.object(ui, "style", dimensions):
        bar = ui.Bar(False, lambda *args, **kwargs: None, lambda: None)

    def check():
        width = bar.win.get_preferred_width()[0]
        height = bar.win.get_preferred_height_for_width(width)[0]
        print(w, h, width, height)
        assert width <= w and height < h
        return height

    bar.update("正在听", "")
    check()
    bar.partial("上一个假设", 0)
    bar.partial("你好<朋友>", 2)
    assert bar.caption.get_text() == "你好<朋友>" and not bar.confirm.get_visible()
    check()
    bar.update("正在收尾", "")
    assert not bar.confirm.get_visible()
    act = dict(kind="text", value="终稿")
    bar.update("写入 · 文本编辑器", "终稿", act)
    assert bar.confirm.get_visible()
    small = check()
    bar.update("写入 · 文本编辑器", "滚动阅读" * 95, act)
    assert check() > small
    bar.win.destroy()
