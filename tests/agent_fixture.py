"""离线模型和确认浮层替身。保留正式版 Pi、提议过滤、宿主授权和交付路径。"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import select
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v1/chat/completions"
        assert self.headers["Authorization"] == "Bearer offline"
        assert data["model"] == "local-fixture"
        assert data["thinking"] == {"type": "disabled"}
        assert "AB 桌面本机助手" in str(data["messages"][0])
        content = data["messages"][-1]["content"]
        if isinstance(content, list):
            content = content[0]["text"]
        task = json.loads(content)
        text = task["request"]
        self.server.requests.append((task, data.get("tools", [])))
        if text == "慢请求":
            self.server.slow.set()
            time.sleep(5)
        if text == "问答" or text == "慢请求":
            delta, reason = {"content": "你好"}, "stop"
        else:
            kind, name = (
                ("action", text)
                if text in ("normal", "insert", "quit", "compose")
                else ("open", "demo")
            )
            if text == "未知工具":
                kind = "shell"
            delta = {
                "tool_calls": [
                    {
                        "index": i,
                        "id": f"call_{i}",
                        "type": "function",
                        "function": {
                            "name": kind,
                            "arguments": json.dumps({"id": name}),
                        },
                    }
                    for i in range(2 if "重复" in text else 1)
                ]
            }
            if "candidates" in task:
                delta["tool_calls"][0]["function"] = {
                    "name": "draft",
                    "arguments": json.dumps(self.server.draft),
                }
            reason = "tool_calls"

        def chunk(delta, finish=None):
            payload = {
                "id": "chatcmpl-test",
                "object": "chat.completion.chunk",
                "model": "local-fixture",
                "created": 1700000000,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            return "data: " + json.dumps(payload) + "\n\n"

        body = (
            chunk({"role": "assistant"})
            + chunk(delta)
            + chunk({}, reason)
            + "data: [DONE]\n\n"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def setup(home, env, worker):
    model = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    model.requests = []
    model.slow = threading.Event()
    threading.Thread(target=model.serve_forever, daemon=True).start()
    (home / "bin").mkdir(exist_ok=True)
    (home / "bin/ab-local-agent").symlink_to(Path(worker).resolve())
    env.update(
        AB_LOCAL_AGENT="1",
        AB_AGENT_TEST_PORT=str(model.server_port),
        AB_AGENT_MODEL="local-fixture",
        PYTHONPATH=str(ROOT / "tests"),
        PYTHONDONTWRITEBYTECODE="1",
    )
    return model


def preview(spec):
    # 模拟 A/B 的输入与显示，复用正式生产的文本处理。
    sys.path.insert(0, str(ROOT / "session"))
    import voice
    from local_agent import LocalAgent

    local = LocalAgent()
    pending = []

    def notify(heading, detail, action=None):
        if action:
            pending.append(action)
            print(
                json.dumps({"kind": "pending", "value": detail, "plan": action}),
                flush=True,
            )

    thread = threading.Thread(target=voice.ask, args=(spec, local, notify))
    thread.start()
    for line in sys.stdin:
        if line.strip() == "accept" and pending:
            print(json.dumps(pending.pop()), flush=True)
    local.cancel()
    thread.join()


def ask(binary, env, text, preview=None):
    proc = subprocess.Popen(
        [binary, "--ask"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    print(text, file=proc.stdin, flush=True)
    if preview:
        assert select.select([proc.stdout], [], [], 8)[0], "预览超时"
        result = proc.stdout.readline()
        assert preview in result, (
            result,
            proc.stderr.read() if proc.poll() is not None else "",
        )
    return proc


def finish(proc, success):
    stdout, stderr = proc.communicate(timeout=8)
    assert (proc.returncode == 0) == success, (stdout, stderr)
    return stdout
