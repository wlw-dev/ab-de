"""以 niri 事件流替身验证工作区切换。按键、菜单管道与子进程由真实宿主处理。"""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(sys.argv[1]).resolve()


def emit(events, name, **payload):
    events.sendall((json.dumps({name: payload}) + "\n").encode())


def snapshot(events, active):
    emit(events, "WorkspacesChanged", workspaces=[
        {"id": 1, "is_focused": True, "active_window_id": active},
        {"id": 2, "is_focused": False, "active_window_id": None},
    ])


def expect(log, text):
    for _ in range(200):
        if log.exists() and log.read_text() == text:
            return
        time.sleep(0.01)
    raise AssertionError((text, log.read_text() if log.exists() else None))


with TemporaryDirectory(dir="/tmp") as tmp:
    folder = Path(tmp)
    log = folder / "log"
    apps = folder / "apps"
    apps.mkdir()
    (apps / "window.abr").write_text("""---
version: 1
id: example
kind: gui
match: [example]
launch: {title: 测试窗口, requires: [example], argv: [example]}
actions:
  close: {label: 关闭, when: {}, run: {type: app.action, name: window.close}}
bindings:
- {trigger: {kind: press, key: B}, action: close}
---
""")
    shutil.copy(ROOT / "session/launcher.abr", folder)
    (folder / "launcher.py").write_text("""
import os, sys
from pathlib import Path
log = Path(os.environ['AB_DE_HOME']) / 'log'
sys.stdin.readline()
with log.open('a') as f:
    print('open', file=f, flush=True)
    for line in sys.stdin:
        if line.strip() == 'cancel':
            print('cancel', file=f, flush=True)
            sys.exit()
    print('closed', file=f, flush=True)
""")
    env = dict(os.environ, AB_DE_HOME=tmp, NIRI_SOCKET=str(folder / "ipc"),
               AB_RECIPES=str(apps))
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(env["NIRI_SOCKET"])
        sock.listen()
        sock.settimeout(4)
        with subprocess.Popen([BIN, "--stdin"], env=env, stdin=subprocess.PIPE) as proc:
            try:
                with sock.accept()[0] as events:
                    events.settimeout(4)
                    assert json.loads(events.recv(128)) == "EventStream"
                    events.sendall(b'{"Ok":"Handled"}\n')
                    snapshot(events, 31)
                    # 在已有窗口启动，首次 B 应交给当前窗口，不能被启动器拦截。
                    proc.stdin.write(b"B\n")
                    proc.stdin.flush()
                    for req, reply in [
                        ("FocusedWindow", {"FocusedWindow": {"app_id": "example", "id": 31}}),
                        ("FocusedWindow", {"FocusedWindow": {"app_id": "example", "id": 31}}),
                        ({"Action": {"CloseWindow": {"id": 31}}}, "Handled"),
                    ]:
                        with sock.accept()[0] as ipc:
                            ipc.settimeout(4)
                            with ipc.makefile("rb") as reader:
                                assert json.loads(reader.readline()) == req
                            ipc.sendall((json.dumps({"Ok": reply}) + "\n").encode())
                    # 无描述的原生窗口也能请求关闭。焦点变化或空焦点不能误关新窗口。
                    unknown = {"app_id": "other", "id": 32, "pid": 1234}
                    for windows in [[None], [unknown, {"id": 33}], [unknown, unknown]]:
                        proc.stdin.write(b"LT\nB\n-LT\n")
                        proc.stdin.flush()
                        for window in windows:
                            with sock.accept()[0] as ipc:
                                assert json.loads(ipc.makefile("rb").readline()) == "FocusedWindow"
                                reply = {"Ok": {"FocusedWindow": window}}
                                ipc.sendall((json.dumps(reply) + "\n").encode())
                    with sock.accept()[0] as ipc:
                        assert json.loads(ipc.makefile("rb").readline()) == {"Action": {"CloseWindow": {"id": 32}}}
                        ipc.sendall(b'{"Ok":"Handled"}\n')
                    emit(events, "WindowFocusChanged", id=None)
                    emit(events, "WorkspaceActivated", id=2, focused=False)
                    emit(events, "WorkspaceActiveWindowChanged", workspace_id=1, active_window_id=None)
                    expect(log, "open\n")
                    proc.stdin.write(b"LT\nB\n-LT\n")
                    proc.stdin.flush()
                    expect(log, "open\ncancel\n")
                    # 重复快照、背景屏幕活动和普通失焦不能重新弹出。
                    snapshot(events, None)
                    emit(events, "WorkspaceActivated", id=2, focused=False)
                    emit(events, "WindowFocusChanged", id=None)
                    emit(events, "WorkspaceActiveWindowChanged", workspace_id=2, active_window_id=40)
                    emit(events, "WorkspaceActivated", id=2, focused=True)
                    emit(events, "WorkspaceActivated", id=1, focused=True)
                    expect(log, "open\ncancel\nopen\n")
                    # 切回已有窗口时收起。重复快照不应导致反复启停。
                    emit(events, "WorkspaceActivated", id=2, focused=True)
                    expect(log, "open\ncancel\nopen\nclosed\n")
                    snapshot(events, None)
                    expect(log, "open\ncancel\nopen\nclosed\nopen\n")
                    snapshot(events, None)
                    snapshot(events, 80)
                    expect(log, "open\ncancel\nopen\nclosed\nopen\nclosed\n")
                    # 键盘快捷键可收起、再开菜单；不需要 evdev。
                    for suffix in ("open", "closed"):
                        before = log.read_text()
                        subprocess.run([BIN, "--menu"], env=env, check=True, timeout=2)
                        expect(log, before + suffix + "\n")
                assert proc.wait(timeout=4) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
print("通过有窗口启动、最后窗口关闭、主动取消、重复快照、多屏切换和外部窗口接管")
