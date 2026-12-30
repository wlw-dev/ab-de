"""跑真实 Pi 进程，用替身截断在出站 HTTPS 前，检查请求和响应。"""

import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
from local_agent import LocalAgent
from providers import save


def complete(cfg, body):
    task = json.loads(body)
    assert cfg["base"] == "https://example.invalid/v1"
    assert cfg["deepseek"] == "model-test-key"
    assert task["model"] == "model-test"
    assert "thinking" not in task
    assert b"model-test-key" not in body
    response = ""
    for delta, reason in [({"role": "assistant"}, None), ({"content": "收到"}, "stop")]:
        message = dict(
            id="local",
            object="chat.completion.chunk",
            model="model-test",
            created=1700000000,
            choices=[dict(index=0, delta=delta, finish_reason=reason)],
        )
        response += "data: " + json.dumps(message) + "\n\n"
    return (response + "data: [DONE]\n\n").encode()


with (
    tempfile.TemporaryDirectory() as tmp,
    patch.dict(os.environ, {"AB_DE_HOME": tmp, "XDG_CONFIG_HOME": tmp}, clear=True),
):
    worker = Path(tmp) / "bin/ab-local-agent"
    worker.parent.mkdir()
    worker.symlink_to(Path(sys.argv[1]).resolve())
    save(
        dict(
            model="model-test",
            base="https://example.invalid/v1",
            deepseek="model-test-key",
        )
    )
    with patch("local_agent.complete", side_effect=complete) as send:
        reply = LocalAgent().request("问答", dict(apps={}, context={}))
        send.assert_called_once()
        assert reply == {"kind": "answer", "value": "收到"}, reply
print("通过真实 Pi 进程的单次请求、兼容模型和凭据隔离")
