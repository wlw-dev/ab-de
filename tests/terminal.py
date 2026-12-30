"""Linux 真 PTY 测试。模拟 niri 和 foot 外壳，用真实 Bash、Vim、htop 和宿主执行动作。"""

import json
import os
from pathlib import Path
import select
import shutil
import socket
import struct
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
    shutil.copytree(ROOT / "session/recipes", apps)
    from online import install, repository

    # 模拟父进程导出区域设置的终端，确保执行 Vim 后仍能处理中文。
    os.environ["LC_ALL"] = "C.UTF-8"
    scenario = os.environ.get("CASE", "chain")
    selected = {"direct": "vim", "monitor": "monitor", "note": "notebook"}.get(
        scenario, "terminal"
    )
    if scenario == "panel":
        selected = "vim"
    if scenario == "note":
        with repository(
            home,
            [
                dict(
                    id="test.note",
                    version="1.0.0",
                    protocol="ab.bridge@1",
                    program="python3",
                    file="fixture_bridge.py",
                    transport="rpc",
                    args=["{file}"],
                    fields=["phase"],
                    capabilities=["state.get", "input.key", "input.text"],
                )
            ],
        ) as (source, _, _):
            install(BIN, home, ROOT / "tests/alternate.abr", "--source", source)
    elif scenario == "monitor":
        shutil.copy(ROOT / "session/install.py", home)
        install(BIN, home, apps / "20-monitor.abr")
    else:
        with repository(home) as (source, _, _):
            if scenario in ("direct", "panel"):
                install(BIN, home, apps / "50-vim.abr", "--source", source)
            else:
                shell = apps / "10-terminal.abr"
                if scenario == "changed":
                    shell.write_text(
                        shell.read_text().replace("program: vim", "program: htop")
                    )
                install(BIN, home, shell, "--source", source)
                install(BIN, home, apps / "50-vim.abr")
                install(BIN, home, apps / "20-monitor.abr")
    if scenario == "missing":
        (home / "current/code/org.ab.readline").unlink()
    shutil.copy(ROOT / "session/launcher.abr", home)
    (home / ".bashrc").write_text("export TEST_CONFIG=preserved\n")

    # 光标与内容只由测试用 Vim 配置记录，生产通道不传文档内容。
    (home / ".vimrc").write_text("""
set nocompatible noswapfile viminfo= noshowmode
function! TestBusy() abort
  call writefile(['busy'], $HOME . '/busy')
  let start = reltime()
  while reltimefloat(reltime(start)) < 0.4
  endwhile
endfunction
" 模拟耗时超过宿主模式查询期限的启动插件。
if exists('##SafeState')
  autocmd VimEnter * sleep 300m
endif
autocmd VimEnter * call setline(1, ['abcd','efgh']) | set nomodified
autocmd CursorMoved,InsertLeave * call writefile([string(line('.')), string(col('.')), getline('.')], $HOME . '/cursor')
""")
    put(
        home / "launcher.py",
        """
import json,sys
assert json.loads(sys.stdin.readline())
if sys.stdin.readline().strip()=='open':print(0)
""",
    )
    (home / "bin").mkdir()
    (home / "bin/ab-de").symlink_to(BIN)
    put(
        home / "voice.py",
        """
import json, sys
from pathlib import Path
spec = json.loads(sys.stdin.readline())
if spec.get('text'):
    from agent_fixture import preview
    preview(spec)
    sys.exit()
assert 'bindings' not in str(spec)
Path('mode').write_text('agent' if spec['agent'] else 'dictate')
if sys.stdin.readline().strip() != 'release':
    Path('cancelled').touch()
    sys.exit()
plan = {'kind':'text','value':'语音'}
print(json.dumps({'kind':'pending','plan':plan}),flush=True)
if sys.stdin.readline().strip() == 'accept':
    print(json.dumps(plan),flush=True)
    Path('reply').write_text(sys.stdin.readline().strip())
else:
    Path('cancelled').touch()
""",
    )
    if scenario in ("panel", "chain", "monitor"):
        put(
            home / "actions.py",
            """
import json,sys
from pathlib import Path
spec=json.loads(sys.stdin.readline())
Path('rows').write_text(json.dumps(spec))
if sys.stdin.readline().strip() == "A":
    print(Path("choice").read_text())
""",
        )
    put(
        home / "foot",
        """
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
""",
    )
    put(
        home / "wtype",
        r"""
import sys
with open('input','wb',buffering=0) as f:
    f.write({'F5':b'\x1b[15~','F6':b'\x1b[17~','F7':b'\x1b[18~','F10':b'\x1b[21~'}[sys.argv[-1]])
""",
    )
    os.mkfifo(home / "input")
    env = dict(
        os.environ,
        AB_DE_HOME=tmp,
        AB_RECIPES=str(apps),
        HOME=tmp,
        NIRI_SOCKET=str(home / "ipc"),
        TERM="xterm-256color",
        HISTFILE="/dev/null",
        PATH=tmp + ":" + os.environ["PATH"],
    )
    model = None
    if len(sys.argv) > 2:
        from agent_fixture import ask, finish, setup

        model = setup(home, env, sys.argv[2])
    window = {"id": 1, "app_id": "ab." + selected}
    with (
        socket.socket(socket.AF_UNIX) as server,
        open(home / "input", "r+b", buffering=0) as tty,
    ):
        server.bind(env["NIRI_SOCKET"])
        server.listen()
        server.settimeout(4)
        # direct 用同一个 Vim 和 Bridge 验证两种物理键码顺序。
        mapping = os.getenv("AB_TEST_VIM_MAP") if scenario == "direct" else None
        args = [BIN, "--stdin"]
        if mapping:
            codes = dict(zip(("A", "B", "LT"), map(int, mapping.split(",")), strict=True))
            table = home / "map"
            table.write_text("".join(f"{code} {name}\n" for name, code in codes.items()))
            fifo = home / "evdev"
            os.mkfifo(fifo)
            pad = open(fifo, "r+b", buffering=0)
            env.update(AB_INPUT_MAP=str(table), AB_INPUT_DEVICE=str(fifo))
            args = [BIN]
        host = subprocess.Popen(
            args, cwd=tmp, env=env, stdin=subprocess.PIPE, text=True
        )

        def key(name):
            if mapping:
                for value in ((1,) if name == "LT" else (1, 0)):
                    pad.write(struct.pack("=qqHHi", 0, 0, 1, codes[name], value))
            else:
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
                return value.get("app") == app and (
                    mode is None or value["state"].get("mode") == mode
                )

            wait(ready, (app, mode))

        close_requests = []

        def serve():
            while host.poll() is None:
                if not select.select([server], [], [], 0.1)[0]:
                    continue
                with server.accept()[0] as conn:
                    with conn.makefile("rb") as reader:
                        request = json.loads(reader.readline())
                    if request == {"Action": {"CloseWindow": {"id": 1}}}:
                        close_requests.append(request)
                        conn.sendall(b'{"Ok":"Handled"}\n')
                        continue
                    assert request == "FocusedWindow"
                    conn.sendall(
                        (json.dumps({"Ok": {"FocusedWindow": window}}) + "\n").encode()
                    )

        try:
            with server.accept()[0] as events:
                assert json.loads(events.recv(128)) == "EventStream"
                events.sendall(
                    b'{"Ok":"Handled"}\n{"WorkspacesChanged":{"workspaces":[{"id":1,"is_focused":true,"active_window_id":null}]}}\n'
                )
                worker = threading.Thread(target=serve, daemon=True)
                worker.start()
                key("A")

                owner = home / "owner"
                wait(
                    lambda: owner.exists() and owner.read_text().strip(), "没有启动 PTY"
                )
                window["pid"] = int(owner.read_text())
                # 会话外伪造的注册不能替换前台连接。
                with socket.socket(socket.AF_UNIX) as fake:
                    fake.connect(env["NIRI_SOCKET"] + ".ab")
                    fake.sendall(
                        b'H{"protocol":"ab.bridge@1","fields":[],"capabilities":[]}\n'
                    )
                if scenario == "missing":
                    expect("terminal")
                    assert not context()["writable"] and not context()["actions"]
                    key("X")
                    key("Y")
                    expect("terminal")
                    tty.write(b"exit\r")
                elif scenario == "note":
                    wait(
                        lambda: context().get("actions") == {"compose": "开始速记"},
                        "未生成工具",
                    )
                    samples = (home / "samples").read_bytes()
                    proc = Path("/proc") / str(host.pid)

                    def ticks():
                        return sum(map(int, (proc / "stat").read_text().split()[13:15]))

                    start = ticks()
                    time.sleep(0.5)
                    elapsed = ticks() - start
                    rss = next(
                        x
                        for x in (proc / "status").read_text().splitlines()
                        if x.startswith("VmRSS")
                    )
                    print(f"宿主 {rss}，空闲半秒 CPU 时钟增量 {elapsed}")
                    assert samples == (home / "samples").read_bytes()
                    assert not context()["writable"]
                    costs = []
                    for _ in range(50):
                        before = time.perf_counter_ns()
                        assert context()["state"] == {"stage": "idle"}
                        costs.append((time.perf_counter_ns() - before) / 1e6)
                    print(f"50 次完整上下文读取，中位数 {sorted(costs)[25]:.3f} ms")
                    pending = ask(BIN, env, "compose", "开始速记")
                    assert model.requests[-1][1][0]["function"]["parameters"][
                        "properties"
                    ]["id"]["enum"] == ["compose"]
                    key("A")
                    assert "已交付 · 已验证" in finish(pending, True)
                    assert context()["writable"] and context()["state"] == {
                        "stage": "editing"
                    }
                    for k in ("LT", "RT", "-RT", "-LT", "A"):
                        key(k)
                    wait(lambda: (home / "received").exists(), "未写入")
                    assert (home / "received").read_text() == "语音"
                elif scenario == "panel":
                    expect("vim", "normal")
                    rows = home / "rows"

                    def show(choice):
                        rows.unlink(missing_ok=True)
                        (home / "choice").write_text(json.dumps(choice))
                        key("LT")
                        key("-LT")
                        wait(rows.exists, "未打开动作面板")
                        spec = json.loads(rows.read_text())
                        assert not context() and "run" not in str(spec)
                        return [r["key"] for r in spec["rows"]]

                    # 面板不能伪造没有展示的绑定，切走再切回也不执行。
                    assert "Y" not in show({"key": "Y"})
                    key("A")
                    expect("vim", "normal")
                    assert "A" in show({"key": "A"})
                    events.sendall(
                        b'{"WindowFocusChanged":{"id":2}}\n{"WindowFocusChanged":{"id":1}}\n'
                    )
                    expect("vim", "normal")
                    key("A")
                    expect("vim", "insert")
                    show({"text": "不应写入"})
                    tty.write(b"Z")
                    time.sleep(0.15)
                    key("A")
                    expect("vim", "insert")
                    show({"text": "invalid\ntext"})
                    key("A")
                    expect("vim", "insert")
                    key("B")
                    expect("vim", "normal")
                    wait(lambda: (home / "cursor").exists(), "缺少光标状态")
                    assert (home / "cursor").read_text().splitlines()[-1] == "Zabcd"
                    keys = show({"action": "save"})
                    assert "Y" in keys and "fn:B" not in keys
                    (home / "Documents").write_text("保留")
                    key("A")
                    expect("vim", "normal")
                    rows.unlink(missing_ok=True)
                    (home / "choice").write_text(json.dumps({"close": "save"}))
                    key("LT")
                    key("B")
                    key("-LT")
                    wait(rows.exists, "未打开关闭确认")
                    assert json.loads(rows.read_text())["close"] == "save"
                    key("A")
                    expect("vim", "normal")
                    assert (home / "Documents").read_text() == "保留"
                    (home / "Documents").unlink()
                    key("Y")
                    wait(
                        lambda: list((home / "Documents/AB").glob("*.md")),
                        "保存失败后不能重试",
                    )
                    key("LT")
                    key("B")
                    key("-LT")
                    wait(lambda: not context(), "未关闭 Vim")
                elif scenario == "direct":
                    expect("vim", "normal")
                    key("A")
                    expect("vim", "insert")
                    key("B")
                    expect("vim", "normal")
                    key("LT")
                    key("B")
                    wait(lambda: not context(), "独立窗口仍在")
                elif scenario == "monitor":
                    expect("monitor")
                    time.sleep(0.4)
                    rows = home / "rows"
                    for reply in (None, "save", "terminal"):
                        rows.unlink(missing_ok=True)
                        (home / "choice").write_text(json.dumps({"close": reply}))
                        for k in ("LT", "B", "-LT"):
                            key(k)
                        wait(rows.exists, "没有终端确认")
                        assert json.loads(rows.read_text())["close"] == "terminal"
                        assert not close_requests
                        key("A" if reply else "B")
                        expect("monitor")
                    assert len(close_requests) == 1
                    key("B")
                    wait(lambda: not context(), "监视器没有退出")
                elif scenario == "changed":
                    expect("terminal")
                    wait(lambda: context().get("writable"), "桥接未就绪")
                    key("X")
                    expect("monitor")
                    time.sleep(0.4)
                    key("B")
                    expect("terminal")
                    tty.write(b"vim\r")
                    expect("vim", "normal")
                    key("LT")
                    key("B")
                    key("-LT")
                    expect("terminal")
                    tty.write(b"exit\r")
                else:
                    expect("terminal")
                    time.sleep(0.3)
                    # 切换 LT 不能改变已锁定的路径。切走再回到原窗口也会取消。
                    key("RT")
                    key("LT")
                    assert (home / "mode").read_text() == "agent"
                    events.sendall(
                        b'{"WindowFocusChanged":{"id":2}}\n{"WindowFocusChanged":{"id":1}}\n'
                    )
                    wait((home / "cancelled").exists, "切窗未取消")
                    key("-RT")
                    tty.write(b"echo prefix")
                    key("RT")
                    key("-LT")
                    key("-RT")
                    assert (home / "mode").read_text() == "dictate"
                    key("A")
                    wait(
                        lambda: (
                            (home / "reply").exists()
                            and (home / "reply").read_text() == "done"
                        ),
                        "听写未交付",
                    )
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
                    if model:
                        # 让测试缓冲区的 Vim 忙于脚本，触发真实超时。恢复后只能接受新请求。
                        tty.write(b":call TestBusy()\r")
                        wait((home / "busy").exists, "未进入阻塞脚本")
                        stalled = context()
                        assert stalled["app"] == "vim" and not stalled["actions"], (
                            stalled
                        )
                        expect("vim", "normal")
                        # 不允许模型退出编辑器。确认前手动切换模式，旧动作也必须作废。
                        finish(ask(BIN, env, "quit"), False)
                        pending = ask(BIN, env, "insert", "进入插入模式")
                        tty.write(b"i")
                        expect("vim", "insert")
                        key("A")
                        finish(pending, False)
                        key("B")
                        expect("vim", "normal")
                        # 连续切换，覆盖终端把单独的 Esc 当作转义序列前缀的情形。
                        rounds = 5
                        for action, label, mode in [
                            ("insert", "进入插入模式", "insert"),
                            ("normal", "返回普通模式", "normal"),
                        ] * rounds:
                            pending = ask(BIN, env, action, label)
                            task, tools = model.requests[-1]
                            assert list(task["context"]["actions"]) == [action]
                            assert "Vim 编辑器" in task["context"]["manual"]
                            assert "bindings" not in str(task)
                            assert tools[0]["function"]["parameters"]["properties"][
                                "id"
                            ]["enum"] == [action]
                            key("A")
                            assert "已交付 · 已验证" in finish(pending, True)
                            expect("vim", mode)
                        assert len(model.requests) == 2 + rounds * 2
                        print(
                            "通过 Pi 与真实 Vim 的模式往返、越权拒绝、手动接管和状态复核"
                        )
                    key("DOWN")
                    key("RIGHT")
                    cursor = home / "cursor"
                    wait(
                        lambda: (
                            cursor.exists()
                            and cursor.read_text().splitlines() == ["2", "2", "efgh"]
                        ),
                        "光标移动",
                    )
                    key("A")
                    expect("vim", "insert")
                    assert list(context()["actions"]) == ["normal"]
                    for direction in ("UP", "LEFT", "DOWN", "RIGHT"):
                        key(direction)
                    key("B")
                    expect("vim", "normal")
                    assert cursor.read_text().splitlines()[-1] == "efgh"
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
                    wait(lambda: (home / "rows").exists(), "嵌套编辑器未确认")
                    key("B")
                    expect("vim", "normal")
                    assert "语音Z" in cursor.read_text()
                    tty.write(b":q!\r")  # 只退出此临时测试缓冲区。
                    expect("terminal")
                    tty.write(b"sleep 1\r")
                    wait(lambda: not context(), "未知进程仍在使用 Bash 动作")
                    expect("terminal")
                    assert "bindings" not in context()
                    tty.write(b"exit\r")
            assert host.wait(timeout=4) == 0
            worker.join(timeout=1)
        finally:
            if mapping:
                pad.close()
            if model:
                model.shutdown()
            if host.poll() is None:
                host.kill()
                host.wait()
print("通过真实 PTY 与模拟桌面", scenario)
