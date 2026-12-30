"""在独立父 Wayland、临时 HOME 下运行暂存的登录入口。只操作本次嵌套 niri。"""

import json
import os
from pathlib import Path
import shutil
import socket
import struct
from contextlib import contextmanager
import subprocess
import sys
import tempfile
import time


def wait(test, label):
    for _ in range(160):
        value = test()
        if value:
            return value
        time.sleep(0.06)
    raise AssertionError(label)


@contextmanager
def keyboard(home):
    # 只在隔离的父 Sway 注入键盘。使用私有 Unix 套接字，不监听网络，不请求图像。
    path = home / "keys.sock"
    with subprocess.Popen(["wayvnc", "-R", "-u", path]) as driver:
        try:
            wait(path.exists, "缺少父会话键盘")
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(3)
                sock.connect(str(path))
                stream = sock.makefile("rb")
                assert stream.read(12) == b"RFB 003.008\n"
                sock.sendall(b"RFB 003.008\n")
                assert 1 in stream.read(stream.read(1)[0])
                sock.sendall(bytes([1]))
                assert stream.read(4) == bytes(4)
                sock.sendall(bytes([1]))
                size = int.from_bytes(stream.read(24)[20:], "big")
                stream.read(size)
                yield sock
        finally:
            driver.terminate()


def test(home, login, browser, sock):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    user = home / "user/applications"
    system = home / "system/applications"
    recipes = home / "recipes"
    for folder in user, system, recipes:
        folder.mkdir(parents=True)
    for entry in [browser, Path("/usr/share/applications/org.xfce.mousepad.desktop")]:
        shutil.copy(entry, system)
    for resource in ("icons", "glib-2.0", "mime", "themes"):
        (system.parent / resource).symlink_to("/usr/share/" + resource)
    env = dict(
        os.environ,
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / "config"),
        XDG_DATA_HOME=str(user.parent),
        XDG_DATA_DIRS=str(system.parent),
        AB_RECIPES=str(recipes),
        AB_LOCAL_AGENT="0",
        AB_DISABLE_ANIMATIONS="1",
        XDG_CACHE_HOME=str(home / "cache"),
        LC_ALL="C.UTF-8",
    )
    for name in [
        "AB_DE_HOME",
        "AB_DE_DATA",
        "AB_MOTION_DIR",
        "AB_NIRI_CONFIG",
        "NIRI_SOCKET",
        "AB_INPUT_DEVICE",
        "AB_INPUT_MAP",
        "DISPLAY",
    ]:
        env.pop(name, None)

    def msg(command):
        return json.loads(
            subprocess.check_output(["niri", "msg", "-j", command], env=env)
        )

    def layer():
        return any(x["namespace"] == "ab-launcher" for x in msg("layers"))

    def focused():
        return (msg("focused-window") or {}).get("app_id")

    def keys(*names):
        symbols = {
            "F10": 0xFFC7,
            "Home": 0xFF50,
            "End": 0xFF57,
            "Return": 0xFF0D,
            "Escape": 0xFF1B,
            "Down": 0xFF54,
            "Left": 0xFF51,
            "Right": 0xFF53,
            "space": 0x20,
            "q": ord("q"),
            "e": ord("e"),
        }
        for name in names:
            codes = [0xFFE9] if name.startswith("+") else []
            if name.startswith("++"):
                codes.append(0xFFE1)
            codes.append(symbols[name.lstrip("+")])
            for down in (True, False):
                for code in codes if down else reversed(codes):
                    sock.sendall(struct.pack(">BBHI", 4, down, 0, code))
            time.sleep(0.18)

    def capture(name):
        if os.getenv("CAPTURE"):
            subprocess.run(["grim", name + ".png"], env=env, check=True)

    def menu():
        wait(layer, "启动器没有出现")
        time.sleep(0.25)

    def launch_editor():
        keys("Home", "Down", "Return")
        wait(lambda: focused() in ("mousepad", "org.xfce.mousepad"), "未打开 Mousepad")

    def fixture(name, title, command, extra=""):
        file = user / (name + ".desktop")
        file.write_text(
            "[Desktop Entry]\nType=Application\nName="
            + title
            + "\nExec="
            + command
            + "\n"
            + extra
        )
        return file

    with subprocess.Popen([login, "--nested"], env=env) as session:
        try:
            ipc = wait(
                lambda: next(runtime.glob(f"niri.*.{session.pid}.sock"), None), "niri"
            )
            env.update(NIRI_SOCKET=str(ipc), WAYLAND_DISPLAY=ipc.name.split(".")[1])
            menu()
            capture("native")
            keys("Return")
            browser_id = wait(focused, "未打开浏览器")
            assert "firefox" in browser_id.lower(), browser_id
            print("Firefox", browser_id, flush=True)
            time.sleep(1)
            keys("+space")
            menu()
            launch_editor()
            keys("+Left")
            wait(lambda: focused() == browser_id, "未切回浏览器")
            keys("+Right")
            wait(lambda: focused() != browser_id and focused(), "未切回编辑器")
            keys("+q")
            wait(lambda: focused() == browser_id, "编辑器未关闭")
            keys("+q")
            menu()
            print("通过普通 GUI 启动、左右切列、关闭和自动返回", flush=True)

            # 软件中心替身不会调用包管理器。通过 XDG 目录变更模拟安装、更新和卸载。
            marker = home / "launched"
            cmd = "/usr/bin/touch " + str(marker)
            fixture("example.Center", "Store", cmd, "Categories=PackageManager;\n")
            time.sleep(0.7)
            keys("End", "Return", "Return")
            capture("store")
            keys("Escape", "Escape")
            assert layer() and not marker.exists()
            keys("End", "Return", "Return", "Return")
            wait(marker.exists, "未交给软件中心")
            marker.unlink()
            keys("+space")
            menu()
            file = fixture(
                "one",
                "AAAA",
                cmd,
                "Actions=demo;\n[Desktop Action demo]\n"
                "Name=Demo Action\nExec=" + cmd + "-action\n",
            )
            time.sleep(0.7)
            keys("Home", "Return")
            wait(marker.exists, "安装后未刷新")
            marker.unlink()
            keys("+space")
            menu()
            keys("F10", "Return")
            capture("shortcut")
            action_result = home / "launched-action"
            assert layer() and not action_result.exists()
            keys("Return")
            wait(action_result.exists, "未交付 Desktop Action")
            assert not marker.exists()
            keys("+space")
            menu()
            capture("pre-remove")
            file.unlink()
            time.sleep(0.7)
            capture("post-remove")
            keys("Return")
            assert layer() and not marker.exists()
            fixture("one", "AAAA", cmd)
            fixture("two", "AAAA", cmd)
            time.sleep(0.7)
            keys("Home", "Return")
            assert layer() and not marker.exists()
            file.write_text(file.read_text().replace("AAAA", "AAAB"))
            time.sleep(0.7)
            keys("Return")
            assert layer() and not marker.exists()
            print("通过软件中心取消、转交、目录刷新、同名和过期操作", flush=True)
            keys("Escape")
            shutil.copy(
                Path(__file__).resolve().parents[1] / "session/recipes/40-editor.abr",
                recipes,
            )
            keys("+space")
            menu()
            capture("enhanced")
            keys("Home", "Return")
            wait(lambda: focused() in ("mousepad", "org.xfce.mousepad"), "增强入口")
            binary = login.parent / "bin/ab-de"
            context = json.loads(
                subprocess.check_output([binary, "--context"], env=env)
            )
            assert context["app"] == "editor", context
            keys("+q")
            menu()
            keys("++e", "Return")
            assert session.wait(timeout=4) == 0
            print("通过 Recipe 增强与主动退出")
        finally:
            if session.poll() is None:
                session.terminate()


assert os.environ.get("AB_TEST_ISOLATED_PARENT") == "1"
with tempfile.TemporaryDirectory(dir="/tmp", ignore_cleanup_errors=True) as folder:
    with keyboard(Path(folder)) as sock:
        test(
            Path(folder), Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sock
        )
