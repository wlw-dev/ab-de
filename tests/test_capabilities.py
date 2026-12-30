"""两个设备共用协议，验证读取、授权、执行和回读边界。"""

from copy import deepcopy
import subprocess
import sys
import tempfile
import unittest
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "session"))
sys.path.insert(1, str(ROOT.parent / "ab-recipe"))
from ab_recipe import Recipe  # noqa: E402
from capability import Catalog  # noqa: E402
from capabilities import Broker, Target, Reading, Delivery  # noqa: E402
from forms import controls  # noqa: E402

SAMPLE = ROOT.parent / "ab-recipe/examples/v2/audio.abr"
AUDIO = Catalog([Recipe(SAMPLE)]).template("audio", "set_volume", True)
LOCAL = Target("local", "s", "audio", "default", 1)
REMOTE = Target("remote", "s", "audio", "default", 1, True)


class TestImports(unittest.TestCase):
    def test_independent_values(self):
        # 每种顺序都从空的模块缓存开始，防止先加载的一方替另一方提供值校验。
        desktop = ("capabilities", ROOT / "session")
        recipe = ("ab_recipe", ROOT.parent / "ab-recipe")
        check = """
import sys
from importlib import import_module

for name, path in (sys.argv[1:3], sys.argv[3:5]):
    sys.path.insert(0, path)
    import_module(name)

import capabilities, capability
assert capabilities.normalize is not capability.normalize
"""
        for first, second in ((desktop, recipe), (recipe, desktop)):
            with self.subTest(first=first[0]):
                subprocess.run(
                    [sys.executable, "-IB", "-c", check, *first, *second],
                    check=True,
                )


class Audio:
    def __init__(self):
        self.revision = 0
        self.data = {"volume": 0, "connected": True}
        self.calls = self.reads = 0
        self.allow = True
        self.effect = True
        self.stale = False
        self.wrong = False
        self.late = False
        self.after = lambda: None

    def read(self, target, names, deadline):
        self.reads += 1
        if self.late and self.calls:
            time.sleep(0.02)
        return Reading(
            target,
            self.revision,
            time.monotonic() - int(self.stale),
            {k: self.data.get(k) for k in names},
        )

    def check(self, target, method, args, source):
        if not self.allow or method != "set_volume":
            raise ValueError("目标端拒绝")

    def execute(self, target, method, args, request, cancel, deadline):
        self.calls += 1
        if self.effect:
            self.data["volume"] = args["volume"]
            self.revision += 1
        self.after()
        return Delivery(
            REMOTE if self.wrong else target,
            request,
            {"volume": args["volume"]} if self.multi else {},
        )

    multi = False


class TestHost(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.allow = True
        self.host = Broker(lambda *args: self.allow)
        self.local, self.remote = Audio(), Audio()
        self.host.register(LOCAL, {"audio@1": self.local})
        self.host.register(REMOTE, {"audio@1": self.remote})

    def propose(self, t=LOCAL, v=31, node=AUDIO):
        return self.host.propose(node, {"volume": v}, {"audio": t}, "agent")

    def perform(self, *args, **kwargs):
        return self.host.execute(self.propose(*args, **kwargs), self.cancel)

    def test_two_definitions_same_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / "second.abr"
            other.write_text(
                SAMPLE.read_text()
                .replace("id: audio", "id: headphones")
                .replace("设置音量", "耳机音量")
            )
            catalog = Catalog([Recipe(SAMPLE), Recipe(other)])
            for definition, volume in [("audio", 28), ("headphones", 61)]:
                node = catalog.template(definition, "set_volume", True)
                device = Target("local", "s", definition, "port", 1)
                adapter = Audio()
                self.host.register(device, {"audio@1": adapter})
                token = self.host.propose(
                    node, {"volume": volume}, {definition: device}, "manual"
                )
                self.assertEqual(
                    self.host.execute(token, self.cancel)["status"], "verified"
                )
                self.assertEqual(adapter.data["volume"], volume)

    def test_reads(self):
        self.assertEqual(self.local.reads + self.remote.reads, 0)

        def read():
            return self.host.read(AUDIO, LOCAL, ["connected", "volume"])

        self.assertEqual(read(), ({"volume": 0, "connected": True}, {}))
        read()
        self.assertEqual(self.local.reads, 1)
        self.local.data["connected"] = False
        self.local.revision += 1
        self.assertIs(read()[0]["connected"], False)
        self.assertEqual(self.perform()["status"], "rejected")
        self.local.stale = True
        self.host.invalidate()
        self.assertIn("volume", read()[1])
        self.local.stale = False
        self.local.data["volume"] = False
        self.assertNotIn("volume", read()[0])
        self.assertEqual(self.local.calls, 0)

    def test_reconnected(self):
        self.assertEqual(self.perform(REMOTE)["status"], "verified")
        self.assertEqual(self.local.calls, 0)
        self.assertEqual(self.perform(REMOTE)["status"], "already_satisfied")
        self.assertEqual(self.remote.calls, 1)
        self.remote.allow = False
        self.assertEqual(self.perform(REMOTE, 12)["status"], "rejected")
        ticket = self.propose(REMOTE)
        self.host.disconnect(REMOTE)
        new = Target("remote", "s", "audio", "default", 2, True)
        self.host.register(new, {"audio@1": Audio()})
        self.assertEqual(self.host.execute(ticket, self.cancel)["status"], "rejected")
        for t in [REMOTE, None, [REMOTE, LOCAL]]:
            with self.assertRaises(ValueError):
                self.propose(t)
        self.assertEqual(self.local.calls, 0)

    def test_claims(self):
        self.local.effect = False
        result = self.perform()
        self.assertTrue(result["delivered"])
        self.assertEqual(result["status"], "failed")
        self.local.wrong = True
        self.assertEqual(self.perform()["status"], "unknown")
        self.local.wrong = False
        node = deepcopy(AUDIO)
        node["spec"].pop("verify")
        self.assertEqual(self.perform(node=node)["status"], "delivered")
        node = deepcopy(AUDIO)
        node["spec"]["verify"]["timeout_ms"] = 1
        self.local.late = True
        self.assertEqual(self.perform(node=node)["status"], "timeout")

    def test_revoke(self):
        ticket = self.propose()
        self.allow = False
        self.assertEqual(self.host.execute(ticket, self.cancel)["status"], "rejected")
        self.allow = True
        self.assertEqual(self.host.execute(ticket, self.cancel)["status"], "rejected")
        self.cancel.set()
        self.assertEqual(self.perform()["status"], "cancelled")
        self.assertEqual(self.local.calls, 0)
        self.cancel.clear()
        self.local.after = self.cancel.set
        result = self.perform()
        self.assertEqual(result["status"], "cancelled")
        self.assertTrue(result["delivered"])

    def test_sequence(self):
        node = deepcopy(AUDIO)
        self.local.multi = True
        node["spec"]["returns"] = deepcopy(node["spec"]["parameters"])
        second = deepcopy(node)
        second["spec"]["returns"] = {}
        third = deepcopy(second)
        flow = {
            "id": "routine",
            "action": "run",
            "state": {},
            "revision": 1,
            "children": [node, second, third],
            "spec": {
                "agent": True,
                "parameters": {},
                "when": {},
                "run": {
                    "type": "sequence",
                    "steps": [
                        {"args": {"volume": 30}},
                        {"args": {"volume": {"step": 0, "field": "volume"}}},
                        {"args": {"volume": 60}},
                    ],
                },
            },
        }
        target = Target("local", "s", "routine", "one", 1)
        self.host.register(target, {})

        def apply():
            token = self.host.propose(
                flow, {}, {"routine": target, "audio": LOCAL}, "agent"
            )
            return self.host.execute(token, self.cancel)

        self.local.after = lambda: setattr(self.local, "allow", False)
        result = apply()
        self.assertEqual(
            (result["status"], result["delivered"], self.local.calls),
            ("rejected", True, 1),
        )
        self.assertEqual(result["steps"][0]["verification"], "verified")
        self.local.allow = True
        self.local.after = lambda: None
        self.local.data["volume"] = 0
        self.local.effect = False
        self.assertEqual(len(apply()["steps"]), 1)
        self.local.effect = True
        self.local.data["volume"] = 0
        third["spec"]["returns"] = deepcopy(node["spec"]["returns"])
        success = apply()
        self.assertEqual(success["status"], "verified")
        self.assertEqual(
            [s["verification"] for s in success["steps"]],
            ["verified", "already_satisfied", "verified"],
        )
        self.local.multi = False
        node["spec"]["returns"] = {}
        node["spec"]["agent"] = False
        with self.assertRaises(ValueError):
            apply()

    def test_controls(self):
        spec = {
            "spec": {
                "parameters": {
                    k: {"type": k}
                    for k in ["boolean", "integer", "string", "enum", "resource"]
                }
            }
        }
        spec["spec"]["parameters"]["enum"]["values"] = ["a", "b", "c"]
        spec["spec"]["parameters"]["integer"].update(min=0, max=100)
        self.assertEqual(
            dict((k, kind) for k, kind, _ in controls(spec)),
            {
                "boolean": "switch",
                "integer": "slider",
                "string": "text",
                "enum": "segmented",
                "resource": "file",
            },
        )
        self.assertEqual(
            dict((k, kind) for k, kind, _ in controls(spec, 160))["enum"], "choice"
        )
        self.assertEqual(
            dict((k, kind) for k, kind, _ in controls(spec, 160))["integer"], "number"
        )
        self.assertEqual(controls({"spec": {"parameters": {}}}), [])


if __name__ == "__main__":
    unittest.main()
