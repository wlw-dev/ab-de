"""在已有 Wayland 会话中验证设置页。只使用临时配置，不显示窗口或读真实密钥。"""
import os
from pathlib import Path
import runpy
import sys
import tempfile

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

session = Path(__file__).resolve().parents[1] / "session"
sys.path.insert(0, str(session))
import providers  # noqa: E402

with tempfile.TemporaryDirectory() as directory:
    os.environ["XDG_CONFIG_HOME"] = directory
    assert not providers.load()
    Gtk.main = lambda: None
    Gtk.Window.show_all = lambda self: self.get_child().show_all()
    app = runpy.run_path(str(session / "settings.py"))
    fields = app["fields"]
    save = app["button"].clicked
    for key, values in fields.items():
        assert not values[0].get_visibility()
        values[0].set_text("mock-" + key)
    save()
    assert providers.load() == {"doubao": "mock-doubao", "deepseek": "mock-deepseek"}
    assert all(not values[0].get_text() for values in fields.values())
    fields["doubao"][0].set_text("replace")
    fields["deepseek"][1].set_active(True)
    save()
    assert providers.load() == {"doubao": "replace"}
    assert not fields["deepseek"][1].get_sensitive()
    assert app["box"].get_preferred_width()[0] <= 320
    heights = [app["box"].get_preferred_height_for_width(w)[0] for w in (320, 480, 900)]
    assert heights[0] >= heights[-1] > 0
print("通过密钥保存、替换、删除与窄屏布局检查")
