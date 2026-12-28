"""以本地 IPC 测试替身验证真正的宿主二进制。无需图形界面和手柄。"""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(sys.argv[1]).resolve()
with TemporaryDirectory(dir="/tmp") as tmp:
    folder = Path(tmp)
    apps = folder / "manuscripts"
    apps.mkdir()
    shutil.copy(ROOT / "session/launcher.abm", folder)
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
    (apps / "demo.abm").write_text(source)
    cmd = folder / "truecmd"
    cmd.write_text('#!/bin/sh\nprintf "%s" "$1" > "$AB_DE_HOME/result"\n')
    cmd.chmod(0o700)
    env = dict(
        os.environ,
        AB_DE_HOME=tmp,
        AB_MANUSCRIPTS=str(apps),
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
                    with sock.accept()[0] as client:
                        client.settimeout(4)
                        req = json.loads(client.makefile("rb").readline())
                        args = req["Action"]["Spawn"]["command"]
                        assert args == ["truecmd", "a b"]
                        subprocess.run(args, env=env, check=True)
                        assert (folder / "result").read_text() == "a b"
                        client.sendall(b'{"Ok":"Handled"}\n')
                assert p.wait(timeout=4) == 0
            finally:
                if p.poll() is None:
                    p.kill()
print("通过 .abm 发现、Menu 应用内 A、独立参数启动、会话断开退出")
