"""中文口语变体、按声明匹配以及缺少模型时的保守行为。"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
from local_agent import candidates, creation_request, local_choice, Problem

library = {
    "first/action": dict(label="压缩视频", parameters={}),
    "second/action": dict(
        label="创建副本或备份",
        parameters={
            "option": dict(
                type="enum",
                values=[dict(id="a", label="副本"), dict(id="b", label="备份")],
            )
        },
    ),
    "other/action": dict(label="调整音量", parameters={}),
}


class Composition(unittest.TestCase):
    def test_speech(self):
        for text in [
            "帮我做个压缩视频再备份的工具",
            "创建应用，先压缩视频，然后备份",
            "做个视频压缩并留副本的小程序",
            "把压缩并留副本做成一个工具",
            "生成一个视频压缩后自动备份的应用",
            "写个流程，压缩完做个副本",
        ]:
            self.assertTrue(creation_request(text), text)
            subset = candidates(text, library)
            plan = local_choice(text, subset)
            self.assertEqual(
                [s["capability"] for s in plan["steps"]],
                ["first/action", "second/action"],
            )
            self.assertEqual(
                plan["steps"][1]["options"]["option"], "b" if "备份" in text else "a"
            )
            self.assertNotIn("other/action", subset)

    def test_regular(self):
        for text in [
            "打开视频压缩器",
            "压缩并留副本",
            "不要创建应用",
            "如何创建一个应用",
            "生成压缩文件",
            "打开系统监视器",
        ]:
            self.assertFalse(creation_request(text), text)

    def test_uncertain(self):
        for text in [
            "做个应用",
            "帮我做个删除原片的备份工具",
            "创建副本或者备份的工具",
        ]:
            with self.assertRaises(Problem):
                local_choice(text, library)


if __name__ == "__main__":
    unittest.main()
