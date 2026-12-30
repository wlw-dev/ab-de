"""服务、密钥、最小上下文和取消测试。全程离线，无需麦克风或 GTK。"""

import gzip
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import providers
import voice


class VoiceTests(unittest.TestCase):
    def test_keys(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, XDG_CONFIG_HOME=directory),
        ):
            self.assertEqual(providers.load(), {})
            providers.save({"deepseek": "dummy", "doubao": "demo"})
            path = providers.config_file()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            with self.assertRaises(providers.Problem):
                providers.save({"doubao": "bad\nheader"})
            self.assertIn("deepseek", providers.load())
            providers.save({"doubao": "replacement"})
            self.assertEqual(providers.load(), {"doubao": "replacement"})
            path.chmod(0o644)
            with self.assertRaises(providers.Problem):
                providers.load()

    def test_asr(self):
        data = gzip.compress(json.dumps({"result": {"text": "测试"}}).encode())
        packet = struct.pack(">BBBBiI", 17, 0x93, 17, 0, -2, len(data)) + data
        self.assertEqual(providers.transcript(packet), "测试")
        self.assertIsNone(providers.transcript(packet[:1] + b"\x91" + packet[2:]))
        self.assertEqual(providers.frame(-3, b"test")[1], 0x23)
        with self.assertRaises(providers.Problem):
            providers.transcript(packet[:-1])

    def test_no_monitor(self):
        with patch(
            "subprocess.check_output",
            return_value=b'[{"type":"PipeWire:Interface:Node","info":{"props":{"media.class":"Audio/Sink"}}}]',
        ):
            with self.assertRaises(providers.Problem):
                voice.microphone()

    def test_dictate_and_cancel(self):
        spec = {
            "context": {"app": "terminal"},
            "writable": True,
            "agent": False,
            "apps": {},
        }
        cancel = threading.Event()
        result = []
        with (
            patch("voice.load", return_value={"doubao": "test"}),
            patch("voice.capture", return_value=b"test"),
            patch("providers.recognize", return_value="你好") as asr,
            patch("providers.plan") as model,
        ):
            voice.process(
                spec, threading.Event(), cancel, lambda *args: result.append(args)
            )
            self.assertEqual(result[-1][-1], {"kind": "text", "value": "你好"})
            cancel.set()
            voice.process(
                spec, threading.Event(), cancel, lambda *args: result.append(args)
            )
            asr.assert_awaited_once()
            model.assert_not_called()

    def test_create_or_dictate(self):
        text = "做一个自动归档的小应用"
        spec = {"agent": True, "context": {}, "writable": True, "apps": {}}
        creator = Mock()
        proposal = {"kind": "create", "detail": "创建归档"}
        creator.create.return_value = proposal
        result = []
        with (
            patch.dict(os.environ, AB_LOCAL_AGENT="1"),
            patch("voice.load", return_value={"doubao": "test", "deepseek": "test"}),
            patch("voice.capture", return_value=b"test"),
            patch("providers.recognize", return_value=text),
            patch("providers.plan") as model,
        ):

            def run(agent):
                voice.process(
                    dict(spec, agent=agent),
                    threading.Event(),
                    threading.Event(),
                    lambda *a: result.append(a),
                    creator,
                )
                return result[-1][-1]

            self.assertEqual(run(True), proposal)
            self.assertEqual(run(False), {"kind": "text", "value": text})
            creator.create.assert_called_once_with(text, spec)
            model.assert_not_called()

    def test_public_only(self):
        spec = {
            "context": None,
            "apps": {"foo": "隐私", "monitor": "系统监视器"},
            "writable": False,
            "local": "private",
        }
        visible = voice.requested_context(spec, "打开系统监视器")
        self.assertNotIn("local", visible)
        self.assertEqual(visible["apps"], {"monitor": "系统监视器"})
        for kind, value in [
            ("text", "abc"),
            ("open", "foo"),
            ("action", "secret"),
            ("shell", "ls"),
        ]:
            with self.assertRaises(providers.Problem):
                voice.proposal({"kind": kind, "value": value}, visible)


if __name__ == "__main__":
    unittest.main()
