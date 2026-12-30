"""离线验证语言持久化、翻译表与动态文本隔离。"""

import ast
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "session"
sys.path.insert(0, str(ROOT))
import language
from english import MESSAGES


class Language(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for mock in (
            patch.dict(os.environ, XDG_CONFIG_HOME=self.tmp.name),
            patch.object(language, "_language", "zh"),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def test_preference(self):
        self.assertEqual(language.read(), "zh")
        self.assertEqual(language.tr("应用"), "应用")
        language.save("en")
        self.assertEqual(language.read(), "en")
        self.assertEqual(language.preference().stat().st_mode & 0o777, 0o600)
        self.assertEqual(language.tr("应用"), "Apps")
        self.assertEqual(language.tr("测试原文"), "测试原文")
        self.assertEqual(language.app_title("personal-123", "终端"), "终端")
        self.assertEqual(language.app_title("terminal", "终端"), "Terminal")
        with self.assertRaises(ValueError):
            language.save("invalid")
        with patch.object(os, "replace", side_effect=PermissionError):
            self.assertRaises(PermissionError, language.save, "zh")
        self.assertEqual(language.current(), "en")
        self.assertEqual(language.read(), "en")
        language.save("zh")
        self.assertEqual(language.read(), "zh")
        language.preference().write_bytes(b"\xff")
        self.assertEqual(language.read(), "zh")

    def test_catalog(self):
        for path in ROOT.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "tr"
                    and isinstance(node.args[0], ast.Constant)
                ):
                    self.assertIn(node.args[0].value, MESSAGES, path.name)
        for path in (ROOT / "recipes").glob("*.abr"):
            for label in re.findall(r"(?:title|label): ([^,}\n]+)", path.read_text()):
                if re.search("[一-龥]", label):
                    self.assertIn(label, MESSAGES, path.name)
        for key, value in MESSAGES.items():
            self.assertEqual(
                sorted(re.findall(r"{\d+}|%d", key)),
                sorted(re.findall(r"{\d+}|%d", value)),
                key,
            )

    def test_english_keeps_dictation(self):
        from voice import proposal

        language.save("en")
        title, text, action = proposal(
            {"kind": "text", "value": "系统设置"}, {"writable": True}
        )
        self.assertEqual(
            (title, text, action["value"]),
            ("Insert · Current app", "系统设置", "系统设置"),
        )
