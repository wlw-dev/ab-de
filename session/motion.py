"""由受管会话提供完整入口。仅重载预设配置，不改用户配置或板级文件。"""

from language import tr
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import time

import themes


def managed():
    path = os.environ.get("AB_MOTION_DIR")
    return Path(path) if path else None


def directory():
    root = os.environ.get("AB_MOTION_DIR")
    if not root or os.environ.get("AB_DISABLE_ANIMATIONS") == "1":
        return None
    return Path(root)


def enabled():
    return current()["motion"]


def command(*args):
    subprocess.run(
        ["niri", *args],
        check=True,
        timeout=2,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def reload_config(path):
    # 先消费初始快照，再等待本次加载结果。动作受理本身不能证明加载成功。
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(2)
        conn.connect(os.environ["NIRI_SOCKET"])
        conn.sendall(b'"EventStream"\n')
        with conn.makefile("rb") as stream:

            def loaded():
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    event = json.loads(stream.readline())
                    if "ConfigLoaded" in event:
                        return not event["ConfigLoaded"]["failed"]
                raise TimeoutError

            loaded()
            command("msg", "action", "load-config-file", "--path", str(path))
            if not loaded():
                raise ValueError(tr("重载失败"))


WIDTHS = (84, 88, 94)
DEFAULT = {"motion": True, "reduced": False, "width": 84, "theme": themes.DEFAULT}
ERRORS = (OSError, KeyError, ValueError, subprocess.SubprocessError)
REDUCED = """animations {
    horizontal-view-movement { duration-ms 100; curve "ease-out-quad"; }
    workspace-switch { duration-ms 100; curve "ease-out-quad"; }
    window-open { off; }
    window-close { off; }
}
"""


def preferences():
    return themes.config_dir() / "desktop.json"


def read(path):
    try:
        data = json.loads(path.read_text())
        if (
            type(data) is dict
            and data.get("width") in WIDTHS
            and type(data["width"]) is int
            and type(data.get("motion")) is bool
            and type(data.get("reduced")) is bool
        ):
            data["theme"] = themes.resolve(data.get("theme")).key
            return {key: data[key] for key in DEFAULT}
    except (OSError, ValueError, RecursionError):
        pass
    return DEFAULT.copy()


def current():
    root = managed()
    if root and (root / "state").exists():
        data = read(root / "state")
    else:
        data = dict(DEFAULT, theme=read(preferences())["theme"])
        if root and (root / "disabled").exists():
            data["motion"] = False
    if os.getenv("AB_DISABLE_ANIMATIONS") == "1":
        data.update(motion=False, reduced=False, width=84)
    return data


def save_runtime(root, data):
    theme = themes.resolve(data["theme"])
    atomic(root / "state", json.dumps(dict(data, terminal=theme.terminal())))


def atomic(path, value):
    import tempfile

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        try:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def profile(root, data):
    width = data["width"]
    if type(width) is not int or width not in WIDTHS:
        raise ValueError
    mode = "off" if not data["motion"] else "reduced" if data["reduced"] else "on"
    kdl = 'include "base.kdl"\n'
    if mode == "off":
        kdl += "animations { off; }\n"
    elif mode == "reduced":
        kdl += REDUCED
    kdl += themes.resolve(data.get("theme")).niri(width)
    # 不原地覆盖当前配置，否则 niri 的文件监听会早于校验切换主题。
    stamp = hashlib.sha256(kdl.encode()).hexdigest()[:16]
    target = root / f"{mode}-{width}-{stamp}.kdl"
    if not target.exists() or target.read_text() != kdl:
        atomic(target, kdl)
    return target


def prepare():
    root = Path(os.environ["AB_MOTION_DIR"])
    data = read(preferences())
    forced = os.environ.get("AB_DISABLE_ANIMATIONS") == "1"
    if forced:
        data = dict(DEFAULT, motion=False, theme=data["theme"])
    try:
        path = profile(root, data)
        command("validate", "-c", str(path))
    except ERRORS:
        if forced:
            raise
        data = DEFAULT.copy()
        path = root / "base.kdl"
        command("validate", "-c", str(path))
    (root / "unknown").unlink(missing_ok=True)
    save_runtime(root, data)
    return path


def apply(turn_on=None, reduced=None, width=None, *, theme=None):
    root = managed()
    if not directory() and (
        theme is None or any(v is not None for v in (turn_on, reduced, width))
    ):
        return tr("当前会话不支持切换动画")
    if theme is not None and themes.resolve(theme).key != theme:
        return tr("主题不存在或格式不正确")
    try:
        folder = root or themes.config_dir()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (folder / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not root:
                atomic(
                    preferences(), json.dumps(dict(read(preferences()), theme=theme))
                )
                return None
            old = current()
            new = old.copy()
            if turn_on is not None:
                new["motion"] = turn_on
            if theme is not None:
                new["theme"] = theme
            if reduced is not None:
                new["reduced"] = reduced
            if width is not None:
                new["width"] = width
            if new == old and theme is None and not (root / "unknown").exists():
                return None
            last, target = profile(root, old), profile(root, new)
            command("validate", "-c", str(target))
            try:
                reload_config(target)
                save_runtime(root, new)
                (root / "unknown").unlink(missing_ok=True)
                saved = (
                    new
                    if directory()
                    else dict(read(preferences()), theme=new["theme"])
                )
                atomic(preferences(), json.dumps(saved))
            except ERRORS:
                try:
                    reload_config(last)
                    save_runtime(root, old)
                except ERRORS:
                    (root / "unknown").touch()
                    return tr("无法确认桌面状态，请检查会话配置")
                return tr("加载失败，已恢复原配置")
    except ERRORS:
        return tr("无法切换，请检查配置或稍后重试")
    return None


def windows():
    return json.loads(
        subprocess.check_output(
            ["niri", "msg", "-j", "windows"], timeout=2, stderr=subprocess.DEVNULL
        )
    )


def preview():
    # 只在本窗口仍获焦时切到相邻列。若用户已切走，不再强制夺回焦点。
    items = windows()
    here = next((w for w in items if w["is_focused"] and w["pid"] == os.getpid()), None)
    if not here or not here["layout"]["pos_in_scrolling_layout"]:
        return tr("请先聚焦平铺的设置窗口")
    column = here["layout"]["pos_in_scrolling_layout"][0]
    for delta in (1, -1):
        other = next(
            (
                w
                for w in items
                if w["workspace_id"] == here["workspace_id"]
                and w["layout"]["pos_in_scrolling_layout"]
                and w["layout"]["pos_in_scrolling_layout"][0] == column + delta
            ),
            None,
        )
        if other:
            command("msg", "action", "focus-window", "--id", str(other["id"]))
            time.sleep(0.85)
            if any(w["id"] == other["id"] and w["is_focused"] for w in windows()):
                command("msg", "action", "focus-window", "--id", str(here["id"]))
            return tr("已预览相邻窗口")
    return tr("请先从启动器打开另一扇窗口")


if __name__ == "__main__":
    print(prepare())
