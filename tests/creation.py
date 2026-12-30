"""真实宿主、Pi、GTK 与文件执行器。niri 事件和模型 SSE 来自测试替身。"""

from pathlib import Path
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from agent_fixture import ROOT, ask, finish, setup
from online import install
from virtual import wait

query = "帮我做一个视频压缩后自动备份的小应用，压缩文件和备份都给我"
binary = Path(sys.argv[1]).resolve()
sample = {
    "title": "视频压缩自动备份",
    "steps": [
        {"capability": "ffmpeg/compress", "options": {"quality": "standard"}},
        {"capability": "copy/duplicate", "options": {"variant": "backup"}},
    ],
}
if len(sys.argv) > 3:
    sample = json.loads(Path(sys.argv[3]).read_text())
with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
    home = Path(tmp)
    files = home / "files"
    files.mkdir()
    current = home / "current"
    for path in (ROOT / "session").glob("*.py"):
        shutil.copy(path, home)
    shutil.copy(ROOT / "session/launcher.abr", home)
    recipes = ROOT / "session/recipes"
    install(binary, home, recipes / "70-ffmpeg.abr", recipes / "75-copy.abr")
    old = current.resolve()
    env = dict(
        os.environ,
        AB_DE_HOME=tmp,
        AB_RECIPES=str(home / "apps"),
        HOME=str(files),
        NIRI_SOCKET=str(home / "ipc"),
    )
    model = setup(home, env, sys.argv[2])
    model.draft = sample
    speech = os.environ.get("SPEECH") == "1"
    if speech:
        # 只替换采音、凭据和转写，保留 RT、正式浮层、Pi、安装与表单。
        (home / "voice.py").rename(home / "real_voice.py")
        (home / "voice.py").write_text(f"""
import real_voice as voice
import providers
voice.load = lambda: dict(doubao="test",deepseek="test")
def capture(released,notify):
    assert released.wait(5)
    return b"sample"
async def recognize(*args):
    return {query!r}
voice.capture = capture
providers.recognize = recognize
voice.main()
""")

    def preview(choice):
        return subprocess.run(
            [binary, "--draft"],
            input=json.dumps(choice),
            text=True,
            capture_output=True,
            env=env,
        )

    for steps in [
        [],
        [sample["steps"][1], sample["steps"][0]],
        [{"capability": "system/run"}],
        [{"capability": "ffmpeg/compress", "options": {"quality": "-y"}}],
        [{"capability": "ffmpeg/compress", "options": {"source": "/etc/hosts"}}],
        [dict(sample["steps"][0], argv=["id"])],
    ]:
        assert preview(dict(sample, steps=steps)).returncode != 0, steps
    draft = json.loads(preview(sample).stdout)
    assert draft["steps"][0]["settings"] == ["标准"]
    assert draft["steps"][1]["same_bytes"]
    assert draft["steps"][0]["output"] == "压缩文件"
    assert current.resolve() == old and not list(files.iterdir())
    source = files / "新的 视频.mp4"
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
            source,
        ],
        check=True,
    )
    before = source.read_bytes()

    def shot(name):
        if os.environ.get("CAPTURE"):
            time.sleep(0.3)
            subprocess.run(["grim", "/tmp/" + name + ".png"], check=True)

    with socket.socket(socket.AF_UNIX) as server:
        server.bind(env["NIRI_SOCKET"])
        server.listen()
        server.settimeout(6)
        host = subprocess.Popen(
            [binary, "--stdin"], cwd=tmp, env=env, stdin=subprocess.PIPE, text=True
        )

        def keys(*seq):
            for key in seq:
                print(key, file=host.stdin, flush=True)
                time.sleep(0.15)

        def context():
            return (
                json.loads(
                    subprocess.check_output([binary, "--context"], env=env, timeout=3)
                )
                or {}
            )

        def active(name):
            wait(lambda: context().get("app") == name)
            time.sleep(0.55)

        try:
            with server.accept()[0] as events:
                events.recv(128)
                events.sendall(
                    b'{"Ok":"Handled"}\n{"WorkspacesChanged":{"workspaces":[{"id":1,"is_focused":true,"active_window_id":null}]}}\n'
                )
                active("launcher")
                pending = ask(binary, env, query, sample["title"])
                keys("B")
                finish(pending, False)
                assert current.resolve() == old
                pending = ask(binary, env, query, sample["title"])
                permissions = old / "approved.sha256"
                original = permissions.read_bytes()
                permissions.write_bytes(b"")
                keys("A")
                finish(pending, False)
                assert current.resolve() == old and not list(home.glob("personal-*"))
                permissions.write_bytes(original)
                if speech:
                    keys("RT", "-RT")
                    wait(lambda: len(model.requests) == 3)
                    time.sleep(0.85)
                else:
                    pending = ask(binary, env, query, sample["title"])
                shot("draft")
                task, tools = model.requests[-1]
                assert list(sorted(task["candidates"])) == [
                    "copy/duplicate",
                    "ffmpeg/compress",
                ]
                assert [x["function"]["name"] for x in tools] == ["draft"]
                for word in (
                    "bindings",
                    "argv",
                    "-crf",
                    "probe",
                    "handle",
                    "绝密",
                    str(files),
                ):
                    assert word not in str(task)
                keys("A")
                if not speech:
                    assert "已安装" in finish(pending, True)
                wait(lambda: current.resolve() != old)
                assert current.resolve() != old
                (path,) = (current / "apps").glob("personal-*.abr")
                definition = json.loads(path.read_text().split("---")[1])
                assert "argv" not in str(definition) and "bridges" not in definition
                assert len(definition["actions"]["start"]["returns"]) == 2
                duplicate = preview(sample)
                assert (
                    duplicate.returncode != 0
                    and json.loads(duplicate.stdout)["error"] == "duplicate"
                )
                active(definition["id"])
                model.shutdown()
                model.server_close()

                def run(name):
                    # 选择器首两项为返回和上一级。默认标准画质。
                    keys("A", "DOWN", "DOWN", "A")
                    keys("MENU", "LB", "RB")
                    assert context()["app"] == definition["id"]
                    shot("generated")
                    keys("DOWN", "DOWN", "A")
                    shot("check")
                    assert not list(files.glob("*.bak"))
                    keys("A")
                    compressed = files / (name + "-standard.mp4")
                    backup = compressed.with_suffix(".bak")
                    wait(backup.is_file)
                    assert compressed.read_bytes() == backup.read_bytes()
                    assert (
                        compressed.read_bytes() != before
                        and source.read_bytes() == before
                    )
                    assert not list(files.glob(".ab-stage-*"))
                    codec = subprocess.check_output(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            "-select_streams",
                            "v:0",
                            "-show_entries",
                            "stream=codec_name",
                            "-of",
                            "csv=p=0",
                            compressed,
                        ],
                        text=True,
                    )
                    assert codec.strip() == "h264"
                    time.sleep(0.2)
                    shot("outputs")
                    keys("B", "B")
                    active("launcher")
                    return compressed, backup

                compressed, backup = run(source.stem)
                if os.environ.get("SAMPLE_DIR"):
                    dest = Path(os.environ["SAMPLE_DIR"])
                    dest.mkdir(mode=0o700)
                    for item in (path, source, compressed, backup):
                        shutil.copy(item, dest)
                # 保留首次结果。另选不同内容、不同名称的视频复用同一入口。
                compressed.rename(home / "kept.mp4")
                backup.rename(home / "kept.bak")
                other = files / "另一段 视频.mp4"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=c=red:s=128x96:r=12",
                        "-t",
                        "1",
                        "-c:v",
                        "libx264",
                        other,
                    ],
                    check=True,
                )
                assert other.read_bytes() != before and source.read_bytes() == before
                source, before = other, other.read_bytes()
                shot("library")
                keys("A")
                active(definition["id"])
                run(source.stem)
                assert len(model.requests) == 3
                print(
                    "通过生成、模拟、取消、批准安装、真实 GTK、双文件验证、断开模型后从启动器再次运行"
                )
        finally:
            model.shutdown()
            model.server_close()
            if host.poll() is None:
                host.terminate()
            host.wait(timeout=4)
