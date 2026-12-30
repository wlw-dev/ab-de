"""服务适配、网络降级与旧配置迁移。测试全程离线。"""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import providers as p
import settings_io as io
import voice


class Services(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp.name}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_system_info(self):
        root = Path(os.environ["XDG_CONFIG_HOME"])

        def put(name, value):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)

        put("proc/device-tree/model", "示例设备\0")
        put("proc/uptime", "3730.5 11457.3")
        put("proc/meminfo", "MemTotal: 4096 kB\nMemAvailable: 3072 kB\n")
        for name, scope, level in (
            ("base", "System", "78"),
            ("mouse", "Device", "35"),
            ("aux", "", "120"),
        ):
            for key, value in (
                ("type", "Battery"),
                ("scope", scope),
                ("capacity", level),
            ):
                put(f"sys/class/power_supply/{name}/{key}", value)
        with (
            patch.object(io, "run", return_value="Model name:  Example CPU\n"),
            patch.dict(os.environ, AB_DE_VERSION="1.2.3"),
        ):
            data = io.system_info(root)
        self.assertEqual(data["model"], "示例设备")
        self.assertEqual(data["version"], "1.2.3")
        self.assertEqual(data["cpu"], "Example CPU")
        self.assertEqual(data["batteries"], [78])
        self.assertEqual(data["memory"], (3072 * 1024, 4096 * 1024))
        self.assertEqual(data["minutes"], 62)

    def test_system_info_partial(self):
        root = Path(os.environ["XDG_CONFIG_HOME"])
        (root / "proc").mkdir()
        (root / "proc/meminfo").write_text("MemAvailable: bad kB")
        dmi = root / "sys/class/dmi/id"
        dmi.mkdir(parents=True)
        (dmi / "product_name").write_text("Portable\n")
        with (
            patch.object(io, "run", side_effect=p.Problem("不可用")),
            patch.object(io.shutil, "disk_usage", side_effect=PermissionError),
            patch.object(
                io.platform, "freedesktop_os_release", create=True, side_effect=OSError
            ),
        ):
            data = io.system_info(root)
        self.assertEqual(data["model"], "Portable")
        self.assertEqual(data["cpu"], io.platform.machine())
        self.assertEqual(data["batteries"], [])
        for field in ("memory", "storage", "minutes", "version"):
            self.assertIsNone(data[field])

    def test_upgrade(self):
        path = p.config_file()
        path.parent.mkdir()
        path.write_text('{"doubao":"old","deepseek":"demo"}')
        path.chmod(0o600)
        before = p.load()
        p.save(p.change(before, "model", "other"), before)
        self.assertEqual(p.load()["doubao"], "old")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(p.Problem):
            p.save({}, before)
        raw = json.loads(path.read_text())
        raw["base"] = "https://example.invalid/v1"
        path.write_text(json.dumps(raw))
        self.assertNotIn("deepseek", p.load())

    def test_targets(self):
        for addr in [
            "http://example.invalid",
            "https://a@b",
            "https://example.invalid/x?apiKey=y",
            "https://a.invalid/../b",
            "https://a.invalid:70000",
            "https://a.invalid/chat/completions",
        ]:
            with self.assertRaises(p.Problem):
                p.endpoint(addr)
        with self.assertRaises(p.Problem):
            p.validate({"speech": "wss://example.invalid/"})
        with self.assertRaises(p.Problem):
            p.validate({"resource": "name\nx"})
        self.assertEqual(
            p.endpoint("https://a.invalid:123/v1/"), "https://a.invalid:123/v1"
        )

    def test_overrides(self):
        self.assertFalse(p.effective({})["text"])
        os.environ.update(AB_LOCAL_AGENT="0", AB_AGENT_MODEL="override")
        cfg = p.effective({"text": True})
        self.assertFalse(cfg["text"] or cfg["create"])
        self.assertTrue(cfg["dictate"] and cfg["agent"])
        self.assertEqual(cfg["model"], "override")
        with (
            patch("voice.load", return_value={"agent": False}),
            self.assertRaises(p.Problem),
        ):
            voice.process({"agent": True}, None, None, None)

    @patch("http.client.HTTPSConnection")
    def test_custom(self, conn):
        reply = conn.return_value.getresponse.return_value
        cfg = p.effective(
            dict(deepseek="ticket", base="https://example.invalid/v1", model="sample")
        )
        reply.status = 302
        with self.assertRaises(p.Problem):
            p.check_model(cfg)
        self.assertEqual(conn.call_count, 1)
        reply.status = 200
        reply.read.return_value = json.dumps(
            {"choices": [{"message": {"content": '{"kind":"answer","value":"OK"}'}}]}
        )
        self.assertEqual(p.plan("hello", {}, cfg)["value"], "OK")
        args = conn.return_value.request.call_args.args
        self.assertEqual(args[1], "/v1/chat/completions")
        self.assertEqual(json.loads(args[2])["model"], "sample")
        self.assertNotIn("thinking", args[2])

    @patch("settings_io.shutil.which", return_value=None)
    @patch("settings_io.route", return_value="virtual")
    def test_no_wifi(self, *_):
        self.assertEqual(io.network()["route"], "virtual")
        with self.assertRaises(p.Problem):
            io.wireless("off")

    @patch("settings_io.shutil.which", return_value="nmcli")
    @patch("settings_io.route", return_value="radio")
    @patch("settings_io.run")
    def test_permissions(self, run, *_):
        run.side_effect = [
            "wl:wifi:connected:Home:1",
            "enabled",
            "org.freedesktop.NetworkManager.enable-disable-wifi:no",
            "enabled",
        ]
        data = io.network()
        self.assertEqual(data["connection"], "Home:1")
        self.assertTrue(data["reason"])

    @patch("settings_io.run")
    @patch("settings_io.network")
    def test_wifi(self, network, run):
        network.return_value = dict(
            reconnect=True, wifi=True, connection="", interface="radio", reason=""
        )
        run.return_value = "id:wifi:Home:1"
        with self.assertRaises(p.Problem):
            io.wireless(("id", "different"))
        io.wireless(("id", "Home:1"))
        run.assert_called_with(
            "nmcli",
            "-w",
            "12",
            "connection",
            "up",
            "uuid",
            "id",
            "ifname",
            "radio",
            timeout=15,
        )
        io.wireless("off")
        run.assert_called_with("nmcli", "radio", "wifi", "off")

    @patch("settings_io.capture")
    def test_level(self, capture):
        import threading

        def fake(stop, notify, meter):
            meter(b"\x00\x40")

        capture.side_effect = fake
        levels = []
        io.level(threading.Event(), levels.append)
        self.assertEqual(levels, [0.5])

    @patch("voice.subprocess.check_output")
    def test_mic(self, read):
        def mic(name):
            return {
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {
                        "node.name": name,
                        "object.serial": 4,
                        "media.class": "Audio/Source",
                    }
                },
            }

        read.return_value = json.dumps([mic("sound.monitor")])
        with self.assertRaises(p.Problem):
            voice.microphone()
        read.return_value = json.dumps([mic("mic"), mic("sound.monitor")])
        self.assertEqual(voice.microphone(True), ("4", "mic"))


if __name__ == "__main__":
    unittest.main()
