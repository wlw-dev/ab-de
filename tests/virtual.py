"""真实目录、菜单协议、表单进程及转码器。只替换 niri 事件源与启动器。"""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "session"))
from capabilities import Broker, Target  # noqa: E402
from process import Processes, PROTOCOL, walk, verify_json  # noqa: E402


def wait(test):
    for _ in range(240):
        if test():
            return
        time.sleep(0.05)
    raise AssertionError("等待虚拟应用超时")


def transcode(nodes, source, scenario):
    runner = Processes(nodes)
    b = Broker(runner.authorize)
    selected = {}
    (node,) = nodes
    for item in walk(node):
        name = item["id"]
        target = Target("local", "test", name, "one", 0)
        selected[name] = target
        b.register(target, {PROTOCOL: runner})

    def run(resource=None, quality=None, cancelled=False, entry="manual", timeout=120):
        args = {"source": resource or runner.grant(source, "video")}
        if quality is not None:
            args["quality"] = quality
        if scenario == "copy":
            args = {"original": runner.grant(source, "file"), "variant": "backup"}
        token = b.propose(node, args, selected, entry)
        stop = threading.Event()
        if cancelled:
            threading.Timer(0.01, stop.set).start()
        result = b.execute(token, stop, timeout)
        assert not list(source.parent.glob(".ab-stage-*"))
        return result

    data = source.read_bytes()
    assert runner.available(node)
    if scenario == "copy":
        result = run()
        assert result["status"] == "verified", result
        assert runner.output.read_bytes() == data and runner.output.suffix == ".bak"
        return
    if scenario == "changed":
        assert run(quality="high")["status"] == "verified"
        high = runner.output.read_bytes()
        assert run(quality="compact")["status"] == "verified"
        assert high == runner.output.read_bytes()
        return
    if scenario in ("probe", "timeout"):
        result = run()
        assert result["status"] == ("timeout" if scenario == "timeout" else "failed"), (
            result
        )
        assert list(source.parent.iterdir()) == [source]
        return
    path = Path(os.environ["AB_DE_HOME"]) / "current/approved.sha256"
    original = path.read_bytes()
    path.write_bytes(b"")
    assert not runner.available(node) and run()["status"] == "rejected"
    path.write_bytes(original)
    programs = runner.programs.copy()
    runner.programs.pop("ffprobe")
    assert not runner.available(node) and run()["status"] == "rejected"
    runner.programs = programs
    assert run(cancelled=True)["status"] == "cancelled"
    assert run(timeout=0.001)["status"] == "timeout"
    assert run(entry="agent")["status"] == "rejected"
    for bad in ["标准", "ultra", 42]:
        try:
            run(quality=bad)
        except ValueError:
            pass
        else:
            raise AssertionError("未拒绝错误枚举")
    outputs = []
    for preset in [None, "high", "compact"]:
        result = run(quality=preset)
        assert result["status"] == "verified", result
        handle = result["outputs"]["output"]["handle"]
        assert runner.resources[handle][0] == runner.output
        quality = preset or "standard"
        assert runner.output.name == f"测试 视频-{quality}.mp4"
        before = runner.output.read_bytes()
        outputs.append(before)
        assert run(quality=quality)["status"] == "failed"
        assert runner.output.read_bytes() == before
        assert data == source.read_bytes()
    assert len(set(outputs)) == 3
    assert run({"handle": "forged", "resource": "video"})["status"] == "rejected"
    resource = runner.grant(source, "video")
    source.write_bytes(b"changed")
    assert run(resource)["status"] == "rejected"
    resource = runner.grant(source, "video")
    source.unlink()
    source.symlink_to(runner.output)
    assert run(resource)["status"] == "rejected"
    check = [{"path": ["n"], "integer_gt": 0}]
    for v in [False, True, 0, 1.5, "0", "01", "-1", "+1", "1x", None]:
        assert not verify_json(json.dumps({"n": v}), check)
    assert verify_json(b'{"n":"1"}', check)


def main(binary, gtk, scenario="video"):
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        home = Path(tmp)
        files = home / "files"
        files.mkdir()
        apps = home / "apps"
        apps.mkdir()
        for item in ("70-ffmpeg.abm", "80-compressor.abm"):
            shutil.copy(ROOT / "session/manuscripts" / item, apps)
        leaf = apps / "70-ffmpeg.abm"
        if scenario == "copy":
            leaf.unlink()
            (apps / "80-compressor.abm").unlink()
            shutil.copy(ROOT / "tests/copy.abm", apps)
        elif scenario != "video":
            a, z = {
                "probe": ("equals: h264", "equals: bogus"),
                "timeout": ("timeout_ms: 3000", "timeout_ms: 1"),
                "changed": ("high: '20'", "high: '31'"),
            }[scenario]
            assert a in leaf.read_text()
            leaf.write_text(leaf.read_text().replace(a, z))
        no_ui = "--no-ui" in sys.argv
        if no_ui:
            path = apps / "80-compressor.abm"
            text = path.read_text()
            path.write_text(
                text.split("\nui:")[0] + "\nbindings:" + text.split("\nbindings:")[1]
            )
        os.environ["AB_DE_HOME"] = tmp
        from online import install

        shutil.copy(ROOT / "session/install.py", home)
        install(binary, home, *apps.glob("*.abm"))
        for item in ("launcher.abm", "capabilities.py", "ab_values.py", "process.py"):
            shutil.copy(ROOT / "session" / item, home)
        (home / "launcher.py").write_text("""
import sys,json
items=json.loads(sys.stdin.readline())
assert len(items)==1 and items[0]["cmd"]=="表单"
assert not items[0]["missing"],items
if sys.stdin.readline().strip()=="open":print(0)
""")
        if gtk:
            shutil.copy(ROOT / "session/forms.py", home)
        else:
            (home / "forms.py").write_text("""
from pathlib import Path
import sys
Path('bundle').write_text(sys.stdin.readline())
sys.stdin.readline()
""")
        source = files / "测试 视频.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=96x96:rate=10",
                "-t",
                "1",
                "-c:v",
                "libx264",
                str(source),
            ],
            check=True,
        )
        env = dict(
            os.environ,
            HOME=str(files),
            NIRI_SOCKET=str(home / "niri"),
            AB_MANUSCRIPTS=str(apps),
            AB_DE_HOME=tmp,
        )
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(env["NIRI_SOCKET"])
            sock.listen()
            sock.settimeout(4)
            host = subprocess.Popen(
                [binary, "--stdin"], cwd=tmp, env=env, stdin=subprocess.PIPE, text=True
            )

            def keys(*seq):
                for key in seq:
                    print(key, file=host.stdin, flush=True)
                    time.sleep(0.12)

            try:
                with sock.accept()[0] as events:
                    events.recv(128)
                    events.sendall(
                        b'{"Ok":"Handled"}\n{"WorkspacesChanged":{"workspaces":[{"id":1,"is_focused":true,"active_window_id":null}]}}\n'
                    )
                    keys("A")

                    def active():
                        value = json.loads(
                            subprocess.check_output(
                                [binary, "--context"], env=env, timeout=2
                            )
                        )
                        return (
                            value["app"]
                            == ("copy" if scenario == "copy" else "compressor")
                            and value["actions"] == {}
                        )

                    wait(active)
                    if gtk:
                        time.sleep(0.8)
                        if no_ui:
                            keys("DOWN")
                        keys("A", "DOWN", "DOWN", "A")
                        if no_ui:
                            keys("UP", "A")
                        else:
                            keys("DOWN", "DOWN", "A")
                        keys("B")
                        keys("UP", "A")
                        assert not list(files.glob("*-*.mp4"))
                        keys("A")
                        wait(lambda: list(files.glob("*-*.mp4")))
                        assert (
                            source.exists()
                            and (files / "测试 视频-standard.mp4").exists()
                        )
                        keys("B")
                    else:
                        wait(lambda: (home / "bundle").exists())
                        nodes = json.loads((home / "bundle").read_text())["nodes"]
                        assert [n["action"] for n in nodes] == (
                            ["duplicate"] if scenario == "copy" else ["compress"]
                        )
                        assert len(nodes[0]["fields"]) == 2
                        transcode(nodes, source, scenario)
                        keys("B")
                assert host.wait(timeout=5) == 0
            finally:
                if host.poll() is None:
                    host.kill()
                    host.wait()
    print("通过 GTK 表单选择与确认" if gtk else f"通过通用进程测试 {scenario}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), "--gtk" in sys.argv)
    if "--gtk" not in sys.argv:
        for case in ("changed", "probe", "timeout", "copy"):
            main(Path(sys.argv[1]).resolve(), False, case)
