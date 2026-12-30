"""一次性签名源。通过真实 HTTP、OpenSSL 与正式安装入口验证激活状态。"""

from contextlib import contextmanager
import functools
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
APPS = ROOT / "session/recipes"


@contextmanager
def repository(home, packages=None):
    shutil.copy(ROOT / "session/install.py", home)
    repo = home / "repo"
    repo.mkdir()
    key = home / "test.pem"
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "ED25519", "-out", key], check=True
    )
    public = subprocess.check_output(
        ["openssl", "pkey", "-in", key, "-pubout"], text=True
    )
    if packages is None:
        packages = json.loads((ROOT / "bridges/packages.json").read_text())
    for item in packages:
        file = repo / item["file"]
        shutil.copy(
            ROOT / ("tests" if item["id"] == "test.note" else "session") / item["file"],
            file,
        )
        item["sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()

    def sign(expires=3600):
        index = repo / "index.json"
        index.write_text(
            json.dumps(
                dict(format=1, expires=int(time.time()) + expires, packages=packages)
            )
        )
        subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-sign",
                "-inkey",
                key,
                "-rawin",
                "-in",
                index,
                "-out",
                repo / "index.sig",
            ],
            check=True,
        )

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    sign()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=str(repo))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    source = home / "source.json"
    source.write_text(
        json.dumps(
            {"url": f"http://127.0.0.1:{server.server_port}", "public_key": public}
        )
    )
    try:
        yield source, packages, sign
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def install(binary, home, *files, ok=True, answer="yes"):
    result = subprocess.run(
        [binary, "--install", *files],
        env=dict(os.environ, AB_DE_HOME=str(home), HOME=str(home)),
        input=answer + "\n",
        text=True,
        capture_output=True,
        timeout=12,
    )
    assert (result.returncode == 0) == ok, (result.stderr, result.stdout[-180:])
    return result.stdout


def test(binary):
    with tempfile.TemporaryDirectory(dir="/tmp") as name:
        home = Path(name)
        for file in [".bashrc", ".vimrc"]:
            (home / file).write_text("mine")
        current = home / "current"
        shell = APPS / "10-terminal.abr"
        editor = APPS / "50-vim.abr"
        with repository(home) as (source, packages, sign):
            repo = home / "repo"
            old_suffix = home / "monitor.abm"
            old_suffix.write_bytes((APPS / "20-monitor.abr").read_bytes())
            install(binary, home, old_suffix, ok=False)
            assert not current.exists()
            install(binary, home, shell, ok=False)
            install(binary, home, shell, "--source", source, answer="no", ok=False)
            assert not current.exists()
            install(binary, home, shell, "--source", source)
            first = current.resolve()
            assert "已安装" in install(binary, home, shell, answer="no")
            assert first == current.resolve()
            file = repo / "vim.vim"
            original = file.read_bytes()
            file.write_bytes(b"corrupt")
            install(binary, home, editor, ok=False)
            file.write_bytes(original)
            (repo / "index.sig").write_bytes(b"invalid")
            install(binary, home, editor, ok=False)
            sign(-3)
            install(binary, home, editor, ok=False)
            for field, bad in [
                ("file", "../evil"),
                ("protocol", "ab.bridge@2"),
                ("version", "2.0.0"),
                ("capabilities", []),
            ]:
                good = packages[1][field]
                packages[1][field] = bad
                sign()
                install(binary, home, editor, ok=False)
                packages[1][field] = good
            assert current.resolve() == first
            assert len(list((home / "versions").iterdir())) == 1
            sign()
            install(binary, home, editor)
            old = current.resolve()
            update = home / editor.name
            update.write_text(
                editor.read_text().replace(packages[1]["version"], "1.1.0")
            )
            install(binary, home, update, ok=False)
            assert current.resolve() == old
            packages[1]["version"] = "1.1.0"
            sign()
            install(binary, home, update)
            assert current.resolve() != old
            install(binary, home, "--rollback")
            assert current.resolve() == old
        second = home / "other.abr"
        second.write_text(
            editor.read_text()
            .replace("id: vim", "id: other")
            .replace("[vim, vim.basic]", "[other]")
        )
        install(binary, home, second)
        install(binary, home, "--remove", "vim")
        assert (current / "code/org.ab.vim").exists()
        install(binary, home, "--remove", "other")
        assert not (current / "code/org.ab.vim").exists()
        assert (current / "code/org.ab.readline").exists()
        assert all((home / x).read_text() == "mine" for x in [".bashrc", ".vimrc"])
        print("通过签名源、拒绝篡改、更新回滚、离线复用和共享引用卸载")


if __name__ == "__main__":
    test(Path(sys.argv[1]).resolve())
