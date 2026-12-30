"""在独立 Wayland 输出比较两份 release 和会话文件。GTK 回调打点不代表屏幕首帧。"""

import json
import os
from pathlib import Path
import shutil
import socket
from statistics import median
import subprocess
import sys
import tempfile
from time import monotonic, sleep


def stats(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().split()
    return int(fields[23]) * os.sysconf("SC_PAGE_SIZE") // 1024, int(fields[13]) + int(
        fields[14]
    )


def measure(path):
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        home = Path(tmp)
        shutil.copytree(path / "session", home, dirs_exist_ok=True)
        launcher = home / "launcher.py"
        # 回执通过独立套接字发送，不改变正式输入与目录协议。
        launcher.write_text(
            launcher.read_text().replace(
                "Gtk.main()\n",
                """
import socket
ack = socket.socket(socket.AF_UNIX)
ack.connect(os.getenv("ACK"))
def ready():
    ack.sendall(str(os.getpid()).encode())
    return False
original = action
def action(name):
    original(name)
    ack.sendall(b"1")
GLib.idle_add(ready)
Gtk.main()
""",
            )
        )
        env = dict(
            os.environ,
            HOME=tmp,
            AB_DE_HOME=tmp,
            AB_RECIPES=str(home / "recipes"),
            ACK=tmp + "/ack",
            NIRI_SOCKET=tmp + "/niri",
            AB_DISABLE_ANIMATIONS="1",
        )
        with (
            socket.socket(socket.AF_UNIX) as events,
            socket.socket(socket.AF_UNIX) as ack,
        ):
            for sock, var in ((events, "NIRI_SOCKET"), (ack, "ACK")):
                sock.bind(env[var])
                sock.listen()
                sock.settimeout(5)
            start = monotonic()
            with subprocess.Popen(
                [path / "ab-de", "--stdin"], env=env, stdin=subprocess.PIPE
            ) as host:
                try:
                    with events.accept()[0] as niri:
                        assert json.loads(niri.recv(100)) == "EventStream"
                        niri.sendall(
                            b'{"Ok":"Handled"}\n{"WorkspacesChanged":{"workspaces":[{"id":1,"is_focused":true,"active_window_id":null}]}}\n'
                        )
                        with ack.accept()[0] as client:
                            client.settimeout(3)
                            gtk = int(client.recv(100))
                            startup = (monotonic() - start) * 1000
                            sleep(0.25)
                            rss, cpu = stats(host.pid)
                            mem, busy = stats(gtk)
                            sleep(1)
                            idle = stats(host.pid)[1] - cpu + stats(gtk)[1] - busy
                            times = []
                            for key in [b"DOWN\n", b"UP\n"] * 25:
                                tick = monotonic()
                                host.stdin.write(key)
                                host.stdin.flush()
                                assert client.recv(1) == b"1"
                                times.append((monotonic() - tick) * 1000)
                    host.wait(timeout=3)
                    return [round(startup, 2), rss, mem, idle, round(median(times), 3)]
                finally:
                    if host.poll() is None:
                        host.kill()


for _ in range(5):
    for root in sys.argv[1:]:
        print(root, measure(Path(root).resolve()), flush=True)
