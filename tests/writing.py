"""独立嵌套 niri、真实 foot/Vim 与手柄逻辑事件。父会话需支持 Wayland。"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from online import ROOT, install, repository


def wait(test, message):
    for _ in range(100):
        if test():
            return
        time.sleep(0.05)
    raise AssertionError(message)


def exercise(home, binary):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    if os.getenv("AB_TEST_LANGUAGE") == "en":
        pref = home / "config/ab-de/language"
        pref.parent.mkdir(parents=True)
        pref.write_text("en\n")
    for file in (ROOT / "session").glob("*.py"):
        shutil.copy(file, home)
    shutil.copytree(ROOT / "session/fonts", home / "fonts")
    shutil.copy(ROOT / "session/launcher.abr", home)
    with repository(home) as (source, _, _):
        install(binary, home, ROOT / "session/recipes/50-vim.abr", "--source", source)
    env = dict(
        os.environ,
        AB_DE_HOME=str(home),
        AB_RECIPES=str(home / "current/apps"),
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / "config"),
        GDK_BACKEND="wayland",
        LIBGL_ALWAYS_SOFTWARE="1",
        LC_ALL="C.UTF-8",
    )
    for k in (
        "DISPLAY",
        "NIRI_SOCKET",
        "AB_INPUT_DEVICE",
        "AB_INPUT_MAP",
        "AB_MOTION_DIR",
    ):
        env.pop(k, None)
    config = home / "test.kdl"
    config.write_text(
        "hotkey-overlay { skip-at-startup; }\nxwayland-satellite { off; }\nanimations { off; }\n"
    )
    with subprocess.Popen(
        ["niri", "-c", config], env=env, stderr=subprocess.DEVNULL
    ) as compositor:
        try:
            pattern = f"niri.*.{compositor.pid}.sock"
            wait(lambda: list(runtime.glob(pattern)), "没有启动 niri")
            ipc = next(runtime.glob(pattern))
            env.update(NIRI_SOCKET=str(ipc), WAYLAND_DISPLAY=ipc.name.split(".")[1])
            with subprocess.Popen(
                [binary, "--stdin"], env=env, cwd=home, stdin=subprocess.PIPE, text=True
            ) as host:
                try:
                    run(host, env, binary, home)
                finally:
                    host.terminate()
        finally:
            compositor.terminate()


def run(host, env, binary, home):
    def key(*keys):
        for k in keys:
            print(k, file=host.stdin, flush=True)
            time.sleep(0.075)

    def context():
        return (
            json.loads(
                subprocess.check_output([binary, "--context"], env=env, timeout=2)
            )
            or {}
        )

    def mode(expected):
        wait(lambda: context().get("state", {}).get("mode") == expected, expected)

    def shot(name):
        time.sleep(0.32)
        if os.getenv("CAPTURE"):
            subprocess.run(["grim", name + ".png"], env=env, check=True)

    def panel():
        key("LT", "-LT")
        wait(lambda: not context(), "未打开面板")
        time.sleep(0.3)

    wait(lambda: Path(env["NIRI_SOCKET"] + ".ab").is_socket(), "未启动宿主")
    wait(lambda: context().get("app") == "launcher", "没有启动器")
    shot("start")
    key("A")
    mode("normal")
    assert list(context()["actions"]) == ["insert"]
    panel()
    shot("actions")
    key("A")
    mode("insert")
    panel()
    key("A")
    shot("pad")
    # 切到大写，删除再输入 AB。
    key("LEFT", "A", "A", "RIGHT", "A", "A", "X", "A", "A", "A", "RIGHT", "A")
    shot("text")
    key("Y")
    mode("insert")
    key("LT", "RIGHT", "-LT")
    panel()
    key("A", "LEFT", "A")  # 拼音
    # mno → n，ghi → i，选字 → 你。
    key("RIGHT", "DOWN", "A", "RIGHT", "A", "UP", "RIGHT", "RIGHT", "A", "A")
    shot("spelling")
    key("UP", "A", "A")
    # 继续拼 hao，选中好。
    key("UP", "UP", "A", "RIGHT", "A", "LEFT", "LEFT", "A", "A")
    key("DOWN", "A", "RIGHT", "A", "DOWN", "RIGHT", "RIGHT", "A", "A")
    shot("han")
    key("Y")
    mode("insert")
    key("B")
    mode("normal")
    key("LT", "B", "-LT")
    wait(lambda: not context(), "未保存时没有确认")
    shot("unsaved")
    key("A")  # 默认继续编辑。
    mode("normal")
    panel()
    key("DOWN")
    shot("save")
    key("A")  # 选中保存，走面板动作回执
    docs = home / "Documents/AB"
    wait(lambda: list(docs.glob("*.md")), "没有写入文稿")
    (first,) = docs.glob("*.md")
    assert first.read_text() == "AB\n你好\n", repr(first.read_text())
    shot("saved")
    key("LT", "B", "-LT")
    wait(lambda: context().get("app") == "launcher", "无法关闭")
    key("A")
    mode("normal")
    key("X")
    shot("opened")
    key("LT", "A", "-LT")
    mode("insert")
    panel()
    key("A", "A", "A", "Y")
    mode("insert")
    key("LT", "B", "-LT")
    wait(lambda: not context(), "插入模式未保护文稿")
    key("B")
    mode("insert")
    key("LT", "B", "-LT", "DOWN", "A")
    wait(lambda: len(list(docs.glob("*.md"))) == 2, "续写未保存")
    assert first.read_text() == "AB\n你好\n"
    (second,) = set(docs.glob("*.md")) - {first}
    assert second.read_text() == "AB\n你好a\n", repr(second.read_text())
    wait(lambda: context().get("app") == "launcher", "续写后无法关闭")
    key("B")
    wait(lambda: not context(), "未退出启动器")
    print("通过动作面板、手柄英文与拼音、换行、未保存保护、保存、重新打开与续写")


with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
    exercise(Path(tmp), Path(sys.argv[1]).resolve())
