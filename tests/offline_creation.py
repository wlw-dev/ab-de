"""嵌套 niri 中实测无模型创作。外部准备无上行的网络命名空间和父 Wayland 显示。"""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import wave

from online import install, ROOT
from virtual import wait

binary = Path(sys.argv[1]).resolve()
worker = Path(sys.argv[2]).resolve()
model = Path(sys.argv[3]).resolve()
speech = Path(sys.argv[4]).resolve()
assert {n for _, n in socket.if_nameindex()} <= {"lo"}
assert os.getuid() != 0
runtime = Path(os.environ["XDG_RUNTIME_DIR"])
with tempfile.TemporaryDirectory(dir="/tmp") as folder:
    home = Path(folder)
    files = home / "files"
    files.mkdir()
    for f in (ROOT / "session").glob("*.py"):
        shutil.copy(f, home)
    shutil.copy(ROOT / "session/launcher.abr", home)
    (home / "bin").mkdir()
    (home / "bin/ab-local-agent").symlink_to(worker)
    (home / model.name).symlink_to(model)
    recipes = ROOT / "session/recipes"
    install(binary, home, recipes / "70-ffmpeg.abr", recipes / "75-copy.abr")
    env = dict(
        os.environ,
        HOME=str(files),
        AB_DE_HOME=folder,
        AB_RECIPES=str(home / "current/apps"),
        XDG_CONFIG_HOME=str(home / "configuration"),
        LIBGL_ALWAYS_SOFTWARE="1",
    )
    for name in ("AB_AGENT_TEST_PORT", "AB_LOCAL_AGENT", "DISPLAY", "NIRI_SOCKET"):
        env.pop(name, None)
    subprocess.run(
        ["python3", "-B", "-c", "import providers;providers.save(dict(offline=True))"],
        cwd=home,
        env=env,
        check=True,
    )
    config = home / "niri.kdl"
    config.write_text(
        "hotkey-overlay { skip-at-startup; }\nxwayland-satellite { off; }\n"
    )
    before = set(runtime.glob("niri.*.sock"))
    with subprocess.Popen(
        ["niri", "-c", config], env=env, stderr=subprocess.DEVNULL
    ) as compositor:
        try:
            wait(lambda: set(runtime.glob("niri.*.sock")) - before)
            (ipc,) = set(runtime.glob("niri.*.sock")) - before
            assert ipc.name.endswith(f".{compositor.pid}.sock")
            env.update(NIRI_SOCKET=str(ipc), WAYLAND_DISPLAY=ipc.name.split(".")[1])
            with subprocess.Popen(
                [binary, "--stdin"], env=env, stdin=subprocess.PIPE, text=True
            ) as host:
                try:

                    def keys(*values):
                        for key in values:
                            print(key, file=host.stdin, flush=True)
                            time.sleep(0.18)

                    def shot(name):
                        time.sleep(0.35)
                        if os.getenv("CAPTURE"):
                            subprocess.run(["grim", name + ".png"], env=env, check=True)

                    def app():
                        return (
                            json.loads(
                                subprocess.check_output(
                                    [binary, "--context"], env=env, timeout=2
                                )
                            )
                            or {}
                        ).get("app")

                    wait(lambda: Path(str(ipc) + ".ab").is_socket())
                    wait(lambda: app() == "launcher")
                    time.sleep(0.6)
                    keys("DOWN", "A")
                    shot("builder")
                    # 先选专用输入，再选择通用文件动作，切换为备份。
                    keys("A", "DOWN", "DOWN", "A", "DOWN", "A")
                    shot("selected")
                    keys("DOWN", "DOWN", "DOWN", "A")
                    shot("manual")
                    keys("B")
                    assert not list((home / "current/apps").glob("personal-*.abr"))
                    keys("MENU")
                    wait(lambda: app() == "launcher")
                    with socket.socket(socket.AF_UNIX) as link:
                        link.settimeout(5)
                        link.connect(str(ipc) + ".ab")
                        link.sendall(b"G")
                        assert link.recv(1) == b"S"
                        with wave.open(str(speech)) as f:
                            assert (
                                f.getframerate(),
                                f.getsampwidth(),
                                f.getnchannels(),
                            ) == (16000, 2, 1)
                            while chunk := f.readframes(320):
                                link.sendall(b"P" + chunk.ljust(640, b"\0"))
                                time.sleep(0.02)
                        link.sendall(b"R")
                        time.sleep(0.45)
                        shot("spoken")
                        keys("A")
                        wait(
                            lambda: list((home / "current/apps").glob("personal-*.abr"))
                        )
                    (tool,) = (home / "current/apps").glob("personal-*.abr")
                    definition = json.loads(tool.read_text().split("---")[1])
                    assert len(definition["actions"]["start"]["returns"]) == 2
                    for i, pattern in enumerate(("testsrc2", "smptebars")):
                        wait(lambda: app() == definition["id"])
                        path = files / f"{i}-示例视频.mp4"
                        subprocess.run(
                            [
                                "ffmpeg",
                                "-v",
                                "error",
                                "-f",
                                "lavfi",
                                "-i",
                                pattern + "=size=320x240:rate=15",
                                "-t",
                                "2",
                                "-c:v",
                                "libx264",
                                path,
                            ],
                            check=True,
                        )
                        original = path.read_bytes()
                        time.sleep(0.6)
                        keys("A", "DOWN", "DOWN", "A")
                        shot("personal")
                        keys("DOWN", "DOWN", "A")
                        shot("review")
                        keys("A")
                        backup = files / (path.stem + "-standard.bak")
                        wait(backup.is_file)
                        out = backup.with_suffix(".mp4")
                        assert (
                            original == path.read_bytes()
                            and out.read_bytes() == backup.read_bytes() != original
                        )
                        subprocess.run(["ffprobe", "-v", "error", out], check=True)
                        shot("success")
                        keys("B", "B")
                        wait(lambda: app() == "launcher")
                        if not i:
                            for file in files.iterdir():
                                file.rename(home / file.name)
                            time.sleep(0.55)
                            keys("A")
                    print(
                        "通过隔离网络、嵌套 niri、真实离线语音、安装与两份不同素材的验证"
                    )
                finally:
                    host.terminate()
        finally:
            compositor.terminate()
