"""仅在临时目录测试动效状态与回滚，不连接桌面。"""

import os
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import motion  # noqa: E402
import themes  # noqa: E402


class MotionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        env = patch.dict(
            os.environ,
            {"AB_MOTION_DIR": tmp.name, "XDG_CONFIG_HOME": tmp.name},
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)

    def test_external(self):
        os.environ.clear()
        self.assertIsNone(motion.directory())
        self.assertTrue(motion.enabled())
        self.assertIsNotNone(motion.apply(False))

    def test_forced_off(self):
        os.environ["AB_DISABLE_ANIMATIONS"] = "1"
        self.assertFalse(motion.enabled())
        self.assertIsNotNone(motion.apply(True))

    @patch("motion.command")
    @patch("motion.reload_config")
    def test_skin_migration(self, reload, _):
        legacy = dict(width=88, reduced=True, motion=True)
        motion.atomic(motion.preferences(), json.dumps(legacy))
        motion.prepare()
        self.assertEqual(motion.current(), dict(legacy, theme="sunbaked"))
        self.assertIsNone(motion.apply(theme="after-hours"))
        self.assertEqual(
            motion.read(motion.preferences()), dict(legacy, theme="after-hours")
        )
        self.assertIn("#1E1A1B", reload.call_args.args[0].read_text())
        self.assertIsNone(motion.apply(width=94))
        self.assertEqual(motion.current()["theme"], "after-hours")
        os.environ["AB_DISABLE_ANIMATIONS"] = "1"
        self.assertIsNone(motion.apply(theme="night"))
        self.assertFalse(motion.enabled())
        self.assertIn("animations { off; }", reload.call_args.args[0].read_text())
        self.assertEqual(
            motion.read(motion.preferences()), dict(legacy, theme="night", width=94)
        )

    @patch("motion.command")
    @patch("motion.reload_config", side_effect=[TimeoutError, None])
    def test_skin_failure(self, reload, _):
        self.assertIsNotNone(motion.apply(theme="night"))
        self.assertEqual(motion.current(), motion.DEFAULT)
        self.assertFalse(motion.preferences().exists())
        self.assertEqual(reload.call_count, 2)

    def test_custom_theme(self):
        del os.environ["AB_MOTION_DIR"]
        path = themes.config_dir() / "themes/sand/theme.json"
        data = dict(name="砂岩", extends="sunbaked", colors=dict(hero="#F0BB66"))
        motion.atomic(path, json.dumps(data))
        self.assertEqual(list(themes.available())[-1].colors["hero"], "#F0BB66")
        self.assertIsNone(motion.apply(theme="sand"))
        self.assertEqual(motion.current()["theme"], "sand")
        self.assertEqual(themes.resolve("sand").style.englishFont, "inherit")
        for invalid in (
            dict(script="run"),
            dict(colors=dict(text="bad")),
            dict(colors=dict(hero="#123456;")),
            dict(extends=[]),
        ):
            motion.atomic(path, json.dumps({**data, **invalid}))
            self.assertIsNotNone(motion.apply(theme="sand"))
            self.assertEqual(motion.current()["theme"], themes.DEFAULT)
        self.assertIsNotNone(motion.apply(theme="../sand"))

    def test_english_font(self):
        for key in ("sunbaked", "after-hours"):
            self.assertEqual(themes.resolve(key).style.englishFont, "space-grotesk")
        for key in ("night", "cirrus"):
            self.assertEqual(themes.resolve(key).style.englishFont, "inherit")
        with self.assertRaises(ValueError):
            themes.RETRO.override({"englishFont": "other.ttf"})

    @patch("motion.command")
    @patch("motion.reload_config")
    def test_shape_without_recoloring(self, reload, _):
        path = themes.config_dir() / "themes/rounded/theme.json"
        data = dict(
            name="圆角日晒",
            extends="sunbaked",
            style=dict(
                radius=20,
                windowRadius=28,
                frame="soft",
                icons="symbolic",
                meter="wave",
                header="plain",
            ),
        )
        motion.atomic(path, json.dumps(data))
        theme = themes.resolve("rounded")
        self.assertEqual(theme.colors, themes.resolve("sunbaked").colors)
        self.assertEqual(theme.style.font, "mono")
        self.assertEqual(theme.style.radius, 20)
        self.assertEqual(theme.style.frame, "soft")
        self.assertIsNone(motion.apply(theme="rounded"))
        self.assertIn("geometry-corner-radius 28", reload.call_args.args[0].read_text())
        self.assertEqual(motion.prepare(), reload.call_args.args[0])
        self.assertIsNone(motion.apply(theme="sunbaked"))
        self.assertIn("geometry-corner-radius 3", reload.call_args.args[0].read_text())
        for invalid in (
            None,
            [],
            {"radius": -1},
            {"radius": True},
            {"panelRadius": 33},
            {"windowRadius": "5"},
            {"meter": "code"},
            {"header": "striped;"},
            {"font": []},
            {"minHeight": 12},
        ):
            motion.atomic(path, json.dumps(dict(data, style=invalid)))
            self.assertIsNone(themes.custom("rounded"))
            self.assertIsNotNone(motion.apply(theme="rounded"))

    @patch("motion.command")
    @patch("motion.reload_config")
    def test_switch(self, reload, command):
        self.assertIsNone(motion.apply(False))
        self.assertFalse(motion.enabled())
        self.assertIsNone(motion.apply(False))
        self.assertIsNone(motion.apply(True))
        self.assertTrue(motion.enabled())
        self.assertEqual(
            reload.call_args_list,
            [
                call(motion.profile(self.base, dict(motion.DEFAULT, motion=v)))
                for v in (False, True)
            ],
        )
        self.assertEqual(command.call_count, 2)

    @patch("motion.command")
    @patch("motion.reload_config")
    def test_persist(self, _, command):
        self.assertIsNone(motion.apply(True, True, 94))
        self.assertEqual(motion.prepare(), motion.profile(self.base, motion.current()))
        self.assertEqual(motion.current()["width"], 94)
        os.environ["AB_DISABLE_ANIMATIONS"] = "1"
        self.assertEqual(
            motion.prepare(),
            motion.profile(self.base, dict(motion.DEFAULT, motion=False)),
        )
        self.assertEqual(motion.read(motion.preferences())["width"], 94)

    @patch("motion.time.sleep")
    @patch("motion.command")
    @patch("motion.windows")
    def test_preview_takeover(self, windows, command, _):
        def item(i, active):
            return dict(
                id=i,
                pid=os.getpid(),
                workspace_id=1,
                is_focused=active,
                layout={"pos_in_scrolling_layout": [i, 1]},
            )

        windows.side_effect = [
            [item(1, True), item(2, False)],
            [item(2, False), item(3, True)],
        ]
        motion.preview()
        command.assert_called_once_with("msg", "action", "focus-window", "--id", "2")

    @patch("motion.command", side_effect=OSError)
    @patch("motion.reload_config")
    def test_reject(self, reload, _):
        self.assertIsNotNone(motion.apply(False))
        reload.assert_not_called()
        self.assertTrue(motion.enabled())

    @patch("motion.command")
    @patch("motion.reload_config", side_effect=[TimeoutError, None])
    def test_rollback(self, reload, _):
        self.assertIn("已恢复", motion.apply(False))
        reload.assert_called_with(motion.profile(self.base, motion.DEFAULT))
        self.assertTrue(motion.enabled())


if __name__ == "__main__":
    unittest.main()
