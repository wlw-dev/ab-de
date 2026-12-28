"""用两套物理键码驱动同一个二进制，验证键表、阻塞读取、切窗和会话退出。"""

import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(sys.argv[1]).resolve()


def wait_for(path):
    for _ in range(200):
        if path.is_file():
            return
        time.sleep(0.01)
    raise AssertionError(f"启动器状态未更新 {path}")


def exercise(mapping):
    with TemporaryDirectory(dir="/tmp") as tmp:
        home = Path(tmp)
        shutil.copy(ROOT / "session/launcher.abm", home)
        (home / "launcher.py").write_text("""
import os, sys
from pathlib import Path
sys.stdin.readline()
root = Path(os.environ['AB_DE_HOME'])
(root / 'ready').touch()
sys.stdin.read()
(root / 'closed').touch()
""")
        (home / "apps").mkdir()
        table = home / "keys"
        table.write_text(mapping)
        keys = {key: int(code) for code, key in (row.split() for row in mapping.splitlines())}
        fifo = home / "input"
        os.mkfifo(fifo)
        env = dict(os.environ, AB_DE_HOME=tmp, AB_MANUSCRIPTS=str(home / "apps"),
                   NIRI_SOCKET=str(home / "ipc"), AB_INPUT_MAP=str(table),
                   AB_INPUT_DEVICE=str(fifo))
        with socket.socket(socket.AF_UNIX) as sock, open(fifo, "r+b", buffering=0) as pad:
            sock.bind(env["NIRI_SOCKET"])
            sock.listen()
            sock.settimeout(5)
            with subprocess.Popen([BIN], env=env) as proc:
                try:
                    with sock.accept()[0] as events:
                        events.settimeout(4)
                        assert json.loads(events.recv(128)) == "EventStream"
                        events.sendall(b'{"Ok":"Handled"}\n{"WorkspacesChanged":{"workspaces":[{"id":1,"is_focused":true,"active_window_id":null}]}}\n')
                        wait_for(home / "ready")
                        # 会话开始后不再依赖磁盘键表。释放与长按重复不得重复切窗。
                        table.unlink()
                        for key, action in (("LB", "FocusColumnLeft"), ("RB", "FocusColumnRight")):
                            for value in (1, 2, 0):
                                pad.write(struct.pack("=qqHHi", 0, 0, 1, keys[key], value))
                            with sock.accept()[0] as ipc:
                                ipc.settimeout(4)
                                with ipc.makefile("rb") as reader:
                                    assert json.loads(reader.readline()) == {"Action": {action: {}}}
                                ipc.sendall(b'{"Ok":"Handled"}\n')
                        wait_for(home / "closed")
                    assert proc.wait(timeout=4) == 0
                finally:
                    if proc.poll() is None:
                        proc.kill()


exercise("20 LB\n21 RB\n")
exercise("21 LB\n20 RB\n")
for name in sys.argv[2:]:
    exercise(Path(name).read_text())
print("通过多键表、切窗、按键释放与会话退出测试")
