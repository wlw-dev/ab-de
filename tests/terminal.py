"""Linux 真 PTY 测试。模拟 niri 和 foot 外壳，用真实 Bash、Vim、htop 和宿主执行动作。"""

import json
import os
from pathlib import Path
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(sys.argv[1]).resolve()
if not sys.platform.startswith("linux"):
    sys.exit("需要 Linux 的 PTY、/proc 和本地套接字凭据")
for program in ["vim", "htop", "bash"]:
    assert shutil.which(program), program


def wait(predicate, label):
    limit = time.monotonic() + 5
    while time.monotonic() < limit:
        if predicate():
            return
        time.sleep(0.04)
    raise AssertionError(label)


def put(path, text):
    path.write_text("#!/usr/bin/env python3\n" + text)
    path.chmod(0o700)


with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
    home = Path(tmp)
    apps = home / "apps"
    shutil.copytree(ROOT / "session/manuscripts", apps)
    for name in ("bash.rc", "vim.vim", "launcher.abm"):
        shutil.copy(ROOT / "session" / name, home)
    # 光标与内容只由测试用 Vim 配置记录，生产通道不传文档内容。
    (home / ".vimrc").write_text("""
set nocompatible noswapfile viminfo= noshowmode
autocmd VimEnter * call setline(1, ['abcd','efgh']) | set nomodified
autocmd CursorMoved,InsertLeave * call writefile([string(line('.')), string(col('.')), getline('.')], $HOME . '/cursor')
""")
    put(home / "launcher.py", """
import json,sys
assert json.loads(sys.stdin.readline())[0]['cmd']=='bash'
if sys.stdin.readline().strip()=='open':print(0)
""")
    (home / "bin").mkdir()
    (home / "bin/ab-de").symlink_to(BIN)
    put(home / "voice.py", """
import json, sys
from pathlib import Path
spec = json.loads(sys.stdin.readline())
assert 'bindings' not in str(spec)
Path('mode').write_text('agent' if spec['agent'] else 'dictate')
if sys.stdin.readline().strip() == 'release' and sys.stdin.readline().strip() == 'accept':
    print(json.dumps({'kind':'text','value':'语音'}),flush=True)
    Path('reply').write_text(sys.stdin.readline().strip())
else:
    Path('cancelled').touch()
""")
    put(home / "foot", """
import os,pty,sys,select
pid,fd=pty.fork()
if pid==0:
    args=sys.argv[sys.argv.index('--')+1:]
    os.execv(args[0],args)
with open('owner','w') as owner:print(os.getpid(),file=owner)
with open('input','r+b',buffering=0) as fifo:
    while True:
        ready=select.select([fd,fifo],[],[])[0]
        if fd in ready:
            try:
                if not os.read(fd,4096):break
            except OSError:break
        if fifo in ready:os.write(fd,fifo.read(1024))
os.waitpid(pid,0)
""")
    put(home / "wtype", r"""
import sys
with open('input','wb',buffering=0) as f:
    f.write({'F5':b'\x1b[15~','F6':b'\x1b[17~','F7':b'\x1b[18~','F10':b'\x1b[21~'}[sys.argv[-1]])
""")
    os.mkfifo(home / "input")
    env = dict(os.environ, AB_DE_HOME=tmp, AB_MANUSCRIPTS=str(apps), HOME=tmp,
               NIRI_SOCKET=str(home / "ipc"), TERM="xterm-256color",
               HISTFILE="/dev/null", PATH=tmp + ":" + os.environ["PATH"])
    window = {"id": 1, "app_id": "ab.terminal"}
    with socket.socket(socket.AF_UNIX) as server, open(home / "input", "r+b", buffering=0) as tty:
        server.bind(env["NIRI_SOCKET"])
        server.listen()
        server.settimeout(4)
        host = subprocess.Popen([BIN, "--stdin"], cwd=tmp, env=env, stdin=subprocess.PIPE, text=True)

        def key(name):
            print(name, file=host.stdin, flush=True)
            time.sleep(0.12)

        def context():
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(2)
                client.connect(env["NIRI_SOCKET"] + ".ab")
                client.sendall(b"C")
                with client.makefile("rb") as reader:
                    return json.loads(reader.readline()) or {}

        def expect(app, mode=None):
            def ready():
                value = context()
                return value.get("app") == app and (mode is None or value["state"].get("mode") == mode)
            wait(ready, (app, mode))

        def serve():
            while host.poll() is None:
                if not select.select([server], [], [], 0.1)[0]:
                    continue
                with server.accept()[0] as conn:
                    with conn.makefile("rb") as reader:
                        assert json.loads(reader.readline()) == "FocusedWindow"
                    conn.sendall((json.dumps({"Ok": {"FocusedWindow": window}}) + "\n").encode())

        try:
            with server.accept()[0] as events:
                assert json.loads(events.recv(128)) == "EventStream"
                events.sendall(b'{"Ok":"Handled"}\n{"WorkspacesChanged":{"workspaces":[{"id":1,"is_focused":true,"active_window_id":null}]}}\n')
                worker = threading.Thread(target=serve, daemon=True)
                worker.start()
                key("A")

                owner = home / "owner"
                wait(lambda: owner.exists() and owner.read_text().strip(), "没有启动 PTY")
                window["pid"] = int(owner.read_text())
                expect("terminal")
                time.sleep(0.3)
                # 切换 LT 不能改变已锁定的路径。切走再回到原窗口也会取消。
                key("RT")
                key("LT")
                assert (home / "mode").read_text() == "agent"
                events.sendall(b'{"WindowFocusChanged":{"id":2}}\n{"WindowFocusChanged":{"id":1}}\n')
                wait((home / "cancelled").exists, "切窗未取消")
                key("-RT")
                tty.write(b"echo prefix")
                key("RT")
                key("-LT")
                key("-RT")
                assert (home / "mode").read_text() == "dictate"
                key("A")
                wait(lambda: (home / "reply").read_text()=="done", "听写未交付")
                tty.write(b"suffix > written\r")
                wait((home / "written").exists, "意外提交了听写内容")
                assert (home / "written").read_text() == "prefix语音suffix\n"
                tty.write(b"echo keep > kept")
                key("X")
                key("Y")
                expect("terminal")
                tty.write(b"\r")
                wait((home / "kept").exists, "原输入行被修改")
                assert (home / "kept").read_text() == "keep\n"
                key("Y")
                expect("monitor")
                time.sleep(0.3)
                key("B")
                expect("terminal")
                key("X")
                expect("vim", "normal")
                assert list(context()["actions"]) == ["insert"]
                key("DOWN")
                key("RIGHT")
                cursor = home / "cursor"
                wait(lambda: cursor.exists() and cursor.read_text().splitlines()==["2","2","efgh"], "光标移动")
                key("A")
                expect("vim", "insert")
                assert list(context()["actions"]) == ["normal"]
                for direction in ("UP","LEFT","DOWN","RIGHT"):
                    key(direction)
                key("B")
                expect("vim", "normal")
                assert cursor.read_text().splitlines()[-1]=="efgh"
                key("A")
                key("LT")
                key("RT")
                key("-LT")
                key("-RT")
                key("A")
                tty.write(b"Z")
                key("B")
                key("LT")
                key("B")
                key("-LT")
                expect("vim","normal")
                assert "语音Z" in cursor.read_text()
                tty.write(b":q!\r")  # 只退出此临时测试缓冲区。
                expect("terminal")
                tty.write(b"sleep 1\r")
                wait(lambda: not context(), "未知进程仍在使用 Bash 动作")
                expect("terminal")
                assert "bindings" not in context()
                tty.write(b"exit\r")
            assert host.wait(timeout=4)==0
            worker.join(timeout=1)
        finally:
            if host.poll() is None:
                host.kill()
                host.wait()
print("通过 Bash 输入行保护、htop、Vim 模式与光标、未保存保护和未知程序恢复")
