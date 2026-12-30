"""Linux GIO 在独立子进程内缓存 XDG 目录，避免影响开发者的本机配置。"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SESSION = Path(__file__).resolve().parents[1] / "session"


@unittest.skipUnless(sys.platform == "linux", "需要 Linux GIO")
class Native(unittest.TestCase):
    def test_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            system = home / "system/applications"
            user = home / "user/applications"
            system.mkdir(parents=True)
            user.mkdir(parents=True)

            def add(folder, key, extra):
                (folder / (key + ".desktop")).write_text(
                    "[Desktop Entry]\nType=Application\nName=Browser\nName[zh_CN]=浏览器\n"
                    "Exec=/usr/bin/true %U\nIcon=browser\n" + extra
                )

            add(system, "browser", "OnlyShowIn=AB;\n")
            add(user, "other", "")
            add(user, "hidden", "Hidden=true\n")
            add(system, "hidden", "")
            for key, rule in [
                ("nodisplay", "NoDisplay=true"),
                ("other-env", "OnlyShowIn=Other;"),
                ("excluded", "NotShowIn=AB;"),
                ("missing", "TryExec=ab-no-such-program"),
            ]:
                add(system, key, rule + "\n")
            env = dict(
                os.environ,
                HOME=tmp,
                XDG_DATA_HOME=str(user.parent),
                XDG_DATA_DIRS=str(system.parent),
                XDG_CURRENT_DESKTOP="AB",
                LANGUAGE="zh_CN",
                LC_ALL="C.UTF-8",
            )
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    """
from pathlib import Path
from native import Desktop, discover
from gi.repository import GLib
from unittest.mock import patch
from unittest.mock import Mock

apps = discover()
assert set(apps) == {"browser.desktop", "other.desktop"}, apps
for row, info, version in apps.values():
    assert row["title"] == "浏览器", row
    assert info.get_icon().get_names()[0] == "browser"
    item = dict(desktop=row["id"], path=row["source"], stamp=version)
    desktop = Mock()
    item.update(managed=False, token="once")
    with patch("native.Gio.DesktopAppInfo.new",return_value=info), patch.object(
        info, "launch", side_effect=GLib.Error("permission denied")
    ):
        assert Desktop.open(desktop, item, Mock()) == "无法打开，请检查权限和依赖"
    desktop.reset_mock()
    Path(row["source"]).unlink()
    assert Desktop.open(desktop, item, None)
    desktop.request.assert_not_called()
""",
                ],
                cwd=SESSION,
                env=env,
                check=True,
            )


if __name__ == "__main__":
    unittest.main()
