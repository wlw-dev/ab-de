"""以本地 IPC 测试替身验证真正的宿主二进制。无需图形界面和手柄。"""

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
with TemporaryDirectory(dir="/tmp") as tmp:
    folder = Path(tmp)
    apps = folder / "recipes"
    apps.mkdir()
    shutil.copy(ROOT / "session/launcher.abr", folder)
    (folder / "launcher.py").write_text("""
import json, sys
items=json.loads(sys.stdin.readline())
assert [x["title"] for x in items]==["测试入口"],items
assert sys.stdin.readline().strip()=="open"
print(0)
""")
    source = """---
version: 1
id: demo
kind: gui
match: [demo]
launch: {title: 测试入口, requires: [truecmd], argv: [truecmd, 'a b']}
actions: {}
bindings: []
---
"""
    (apps / "legacy.profile").write_text(source.replace("id: demo", "id: legacy"))
    (apps / "demo.abr").write_text(source)
    (apps / "old.abm").write_text(source)
    cmd = folder / "truecmd"
    cmd.write_text(
        '#!/bin/sh\ntest "$#" = 1 || exit 2\nprintf "%s" "$1" > "$AB_DE_HOME/result"\n'
    )
    cmd.chmod(0o700)
    env = dict(
        os.environ,
        AB_DE_HOME=tmp,
        AB_RECIPES=str(apps),
        NIRI_SOCKET=str(folder / "ipc"),
        PATH=tmp + ":" + os.environ["PATH"],
    )
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(env["NIRI_SOCKET"])
        sock.listen()
        sock.settimeout(5)
        with subprocess.Popen(
            [BIN, "--stdin"], stdin=subprocess.PIPE, env=env, text=True
        ) as p:
            try:
                p.stdin.write("A\n")
                p.stdin.flush()
                with sock.accept()[0] as events:
                    events.settimeout(4)
                    assert json.loads(events.recv(128)) == "EventStream"
                    events.sendall(b'{"Ok":"Handled"}\n{"WorkspacesChanged":{"workspaces":[{"id":1,"is_focused":true,"active_window_id":null}]}}\n')
                    for _ in range(100):
                        if (folder / "result").exists() and (
                            folder / "result"
                        ).read_text() == "a b":
                            break
                        time.sleep(0.04)
                    else:
                        raise AssertionError("应用未按原参数启动")
                assert p.wait(timeout=4) == 0
            finally:
                if p.poll() is None:
                    p.kill()
print("通过 .abr 发现、Menu 应用内 A、独立参数启动、会话断开退出")
