"""真实桌面宿主与 Pi 进程。用本地 HTTP、niri 和浮层替身验证文本助手。"""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from tempfile import TemporaryDirectory

from agent_fixture import ROOT, ask, finish, setup

binary = Path(sys.argv[1]).resolve()
with TemporaryDirectory(dir="/tmp") as tmp:
    home = Path(tmp)
    apps = home / "apps"
    apps.mkdir()
    shutil.copy(ROOT / "session/launcher.abr", home)
    if "--gtk" in sys.argv:
        for name in ("voice.py", "voice_bar.py", "local_agent.py", "providers.py", "appearance.py", "motion.py", "themes.py", "language.py", "english.py"):
            shutil.copy(ROOT / "session" / name, home)
    else:
        (home / "voice.py").write_text("""
import json, sys
from agent_fixture import preview
preview(json.loads(sys.stdin.readline()))
""")
    (home / "demo").write_text("#!/bin/sh\necho demo >> launched\n")
    (home / "demo").chmod(0o700)
    (apps / "demo.abr").write_text("""---
version: 1
id: demo
kind: gui
match: [demo]
launch: {title: 演示, requires: [demo], argv: [demo]}
actions:
  private: {label: 不可见, when: {}, run: {type: key, key: Escape}}
bindings:
- {trigger: {kind: press, key: B}, action: private}
---
仅此一份动态说明。
""")
    env = dict(
        os.environ,
        AB_DE_HOME=tmp,
        AB_RECIPES=str(apps),
        NIRI_SOCKET=str(home / "ipc"),
        PATH=tmp + ":" + os.environ["PATH"],
    )
    model = setup(home, env, sys.argv[2])
    window = {"app_id": "demo", "id": 1, "pid": 123, "title": "绝密窗口标题"}
    receipt = home / "launched"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(env["NIRI_SOCKET"])
        server.listen()
        server.settimeout(5)
        host = subprocess.Popen(
            [binary, "--stdin"], env=env, cwd=tmp, stdin=subprocess.PIPE, text=True
        )

        def serve():
            while host.poll() is None:
                try:
                    with server.accept()[0] as conn:
                        with conn.makefile("rb") as reader:
                            assert json.loads(reader.readline()) == "FocusedWindow"
                        conn.sendall(
                            (
                                json.dumps({"Ok": {"FocusedWindow": window}}) + "\n"
                            ).encode()
                        )
                except OSError:
                    return

        def key(name):
            print(name, file=host.stdin, flush=True)

        def start(text="打开演示", expected="演示"):
            return ask(binary, env, text, expected)

        try:
            with server.accept()[0] as events:
                assert json.loads(events.recv(1024)) == "EventStream"
                events.sendall(
                    b'{"Ok":"Handled"}\n{"WorkspacesChanged":{"workspaces":[{"id":1,"is_focused":true,"active_window_id":1}]}}\n'
                )
                threading.Thread(target=serve, daemon=True).start()
                assert "你好" in finish(start("问答", None), True)
                task, tools = model.requests[0]
                assert task["apps"] == {} and not tools
                assert "仅此一份" in task["context"]["manual"]
                assert all(
                    k not in str(task)
                    for k in ("private", "不可见", "绝密", "Escape", "bindings", "pid")
                )
                for text in ("未知工具", "重复打开演示", "未提及应用"):
                    finish(start(text, None), False)
                proc = start()
                key("B")
                finish(proc, False)
                proc = start()
                events.sendall(
                    b'{"WindowFocusChanged":{"id":2}}\n{"WindowFocusChanged":{"id":1}}\n'
                )
                finish(proc, False)
                proc = start()
                window["pid"] = 124
                key("A")
                finish(proc, False)
                proc = start("慢请求", None)
                assert model.slow.wait(5)
                key("B")
                finish(proc, False)
                proc = start()
                proc.terminate()
                proc.wait(timeout=5)
                # 等待桌面消费 EOF，再发新请求。
                time.sleep(0.15)
                worker = home / "bin/ab-local-agent"
                worker.rename(home / "disabled")
                finish(start("问答", None), False)
                assert host.poll() is None
                assert "demo" in subprocess.check_output(
                    [binary, "--context"], env=env, text=True, timeout=4
                )
                (home / "disabled").rename(worker)
                assert not receipt.exists()
                proc = start()
                key("A")
                assert "已交付" in finish(proc, True)
                for _ in range(100):
                    if receipt.exists() and receipt.stat().st_size:
                        break
                    time.sleep(0.01)
                assert receipt.read_text() == "demo\n"
                assert len(model.requests) == 10, len(model.requests)
                window["app_id"] = "unknown"
                assert "你好" in finish(start("问答", None), True)
                assert "manual" not in model.requests[-1][0]["context"]
            assert host.wait(timeout=5) == 0
        finally:
            if host.poll() is None:
                host.kill()
                host.wait()
            model.shutdown()
print("通过最小上下文、无描述问答、拒绝越权和批量请求、取消、切窗、目标复核与单次启动")
