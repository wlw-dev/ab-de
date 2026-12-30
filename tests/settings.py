"""在隔离配置中验证 GTK 分类、窄屏、保存、放弃和移除。"""

import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import providers
import settings

with (
    tempfile.TemporaryDirectory() as directory,
    patch.dict(os.environ, XDG_CONFIG_HOME=directory),
):
    os.environ.pop("AB_MOTION_DIR", None)
    os.environ.pop("AB_AGENT_MODEL", None)
    os.environ.pop("AB_LOCAL_AGENT", None)
    assert not providers.load()
    settings.GLib.set_prgname("ab-settings")
    app = settings.Settings()
    app.win.hide()
    assert app.controls[0].is_sensitive()
    assert not next(w for w in app.controls if (w.get_accessible().get_name() or "").startswith("niri")).is_sensitive()
    for width in (320, 480, 900):
        app.win.resize(width, 400)
        app.resize(app.win, type("Rect", (), {"width": width, "height": 400}))
        app.adapt()
        assert app.wide == (width >= 570)
        app.select(1, True)
        assert app.side.get_visible() == app.wide
        assert app.scroll.get_visible()
        app.back()
        assert app.side.get_visible()
        assert app.scroll.get_visible() == app.wide
        assert app.win.get_preferred_width()[0] <= 320

    app.select(1, True)
    app.edit("deepseek")
    assert not app.entry.get_visibility()
    app.entry.set_text("demo")
    app.submit()
    assert providers.load() == {"deepseek": "demo"}
    app.edit("deepseek")
    assert not app.entry.get_text()
    app.entry.set_text("discard")
    assert app.request_close()
    assert app.editing == "confirm"
    app.back()
    assert not app.closed and app.entry.get_text() == "discard"
    app.back()
    assert app.editing == "confirm"
    app.back()
    assert app.entry.get_text() == "discard"
    app.select(2, True)
    app.controls[-1].clicked()
    assert app.page == 2 and app.editing is None
    app.edit("doubao")
    app.entry.set_text("speech-test")
    app.submit()
    assert providers.load() == {"doubao": "speech-test", "deepseek": "demo"}
    app.edit("doubao")
    app.entry.set_text("replace")
    app.submit()
    assert providers.load()["doubao"] == "replace"
    app.select(1, True)
    app.edit("base")
    app.entry.set_text("https://model.example.invalid/v1")
    app.submit()
    assert app.editing == "confirm"
    app.controls[-1].clicked()
    assert providers.load() == {
        "doubao": "replace",
        "base": "https://model.example.invalid/v1",
    }
    app.select(2, True)
    app.edit("doubao")
    app.controls[-1].clicked()
    assert app.editing == "confirm"
    app.controls[-1].clicked()
    assert "doubao" not in providers.load()

    def toggle_stream():
        next(
            w
            for w in app.controls
            if (w.get_accessible().get_name() or "").startswith("豆包实时识别")
        ).clicked()

    toggle_stream()
    assert app.editing == "confirm"
    app.back()
    assert not providers.load().get("stream")
    toggle_stream()
    app.controls[-1].clicked()
    assert providers.load()["stream"]
    toggle_stream()
    assert not providers.load()["stream"]
    app.win.destroy()
print("通过宽窄布局、导航、放弃/继续编辑、两项凭据保存、替换、换源解绑与确认移除")
