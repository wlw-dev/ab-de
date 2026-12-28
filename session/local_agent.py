"""桌面与单次助手进程的边界。这里只交换请求和提议，不向助手交付执行通道。"""

import json
import os
from pathlib import Path
import subprocess
import threading

from providers import Problem, load


class LocalAgent:
    def __init__(self):
        self.lock = threading.Lock()
        self.child = None
        self.cancelled = False

    def cancel(self):
        with self.lock:
            self.cancelled = True
            if self.child is not None:
                self.child.kill()

    def request(self, text, spec):
        key = ""
        if "AB_AGENT_TEST_PORT" not in os.environ:
            key = load().get("deepseek")
            if not key:
                raise Problem("请在「系统设置」中配置 DeepSeek")
        context = spec.get("context") or {}
        actions = context.get("actions", {})
        visible = {
            k: context[k] for k in ("app", "summary", "manual", "state") if k in context
        }
        visible["actions"] = actions
        payload = json.dumps(
            {"text": text, "key": key, "context": visible, "apps": spec["apps"]},
            ensure_ascii=False,
        ).encode()
        if len(payload) >= 65536:
            raise Problem("当前应用说明过长")
        try:
            reply = self._exchange(payload)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise Problem("助手不可用，请检查模型、网络或安装") from None
        if isinstance(reply, dict):
            kind, value = reply.get("kind"), reply.get("value")
            if isinstance(value, str) and (
                kind == "answer"
                or (kind == "open" and value in spec["apps"])
                or (kind == "action" and value in actions)
            ):
                return {"kind": kind, "value": value}
        raise Problem("助手返回了未授权的动作")

    def _exchange(self, payload):
        binary = Path(os.environ["AB_DE_HOME"]) / "bin/ab-local-agent"
        with self.lock:
            if self.cancelled:
                raise Problem("已取消")
            self.child = child = subprocess.Popen(
                [binary],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={
                    k: os.environ[k]
                    for k in ("AB_AGENT_MODEL", "AB_AGENT_TEST_PORT")
                    if k in os.environ
                },
            )
        try:
            result, _ = child.communicate(payload, timeout=30)
            if child.returncode or len(result) > 8192:
                raise ValueError()
            return json.loads(result)
        finally:
            with self.lock:
                self.child = None
            if child.poll() is None:
                child.kill()
            child.wait()
