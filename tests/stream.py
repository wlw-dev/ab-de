"""全程离线，模拟分包、修订、末包、断流、迟到与拥塞。"""

import asyncio
import gzip
import json
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "session"))
import providers as api
import audio_input as audio


def response(text, final=False):
    result = dict(
        text=text,
        utterances=[
            dict(text="你好", definite=True),
            dict(text=text[2:], definite=False),
        ],
    )
    body = gzip.compress(json.dumps(dict(result=result)).encode())
    return (
        struct.pack(
            ">BBBBiI", 17, 0x93 if final else 0x91, 17, 0, -2 if final else 2, len(body)
        )
        + body
    )


class Service:
    def __init__(self, tail):
        self.replies = asyncio.Queue()
        self.sent = []
        self.tail = tail

    async def send(self, data):
        seq = struct.unpack_from(">i", data, 4)[0]
        self.sent.append((seq, gzip.decompress(data[12:])))
        if seq < 0:
            if self.tail is not None:
                self.replies.put_nowait(self.tail)
        else:
            self.replies.put_nowait(response("你好设" if seq == 2 else "你好世界"))

    async def __aiter__(self):
        while packet := await self.replies.get():
            yield packet


async def chunks():
    for n in range(3):
        yield bytes([n]) * 640


class Stream(unittest.IsolatedAsyncioTestCase):
    async def test_full_replacement(self):
        seen = []
        service = Service(response("你好世界。", True))
        result = await api.exchange(service, chunks(), lambda *a: seen.append(a))
        self.assertEqual(seen, [("你好设", 2), ("你好世界", 2)])
        self.assertEqual(result, "你好世界。")
        self.assertEqual(
            service.sent,
            [(2, bytes(640)), (3, bytes([1]) * 640), (-4, bytes([2]) * 640)],
        )

    async def test_no_final(self):
        for tail in [b"", None, b"malformed"]:
            with self.assertRaises(api.Problem):
                await api.exchange(Service(tail), chunks(), None, 0.02)

    async def test_early_final(self):
        service = Service(None)
        service.replies.put_nowait(response("提前", True))

        async def held():
            yield bytes(640)
            await asyncio.sleep(1)

        with self.assertRaisesRegex(api.Problem, "提前"):
            await api.exchange(service, held(), None, 0.05)

    async def test_cancel_during_connect(self):
        closed = asyncio.Event()
        cancel = threading.Event()

        async def waiting(*args, **kwargs):
            try:
                cancel.set()
                await asyncio.sleep(2)
            finally:
                closed.set()

        left, right = socket.socketpair()
        with (
            left,
            right,
            patch("audio_input.recognize", side_effect=waiting) as service,
        ):
            result = await asyncio.wait_for(
                audio.listen(
                    None,
                    left,
                    threading.Event(),
                    cancel,
                    Mock(),
                    dict(stream=True, offline=False, doubao="dummy", resource="test"),
                ),
                1,
            )
            self.assertIsNone(result)
            self.assertTrue(closed.is_set())
            service.assert_awaited_once()

    async def test_congestion(self):
        async def stalled(*args, **kwargs):
            await asyncio.sleep(2)

        with (
            patch("audio_input.frames", return_value=iter([bytes(640)] * 110)),
            patch("audio_input.recognize", side_effect=stalled),
        ):
            with self.assertRaisesRegex(api.Problem, "拥塞"):
                await audio.listen(
                    "source",
                    None,
                    threading.Event(),
                    threading.Event(),
                    Mock(),
                    dict(stream=True, offline=False, doubao="dummy", resource="test"),
                )

    def test_external_release_and_disconnect(self):
        left, right = socket.socketpair()
        with left, right:
            right.sendall(b"P" + bytes(640) + b"R")
            self.assertEqual(
                list(audio.frames(None, left, threading.Event())), [bytes(640)]
            )
            right.close()
            with self.assertRaises(EOFError):
                list(audio.frames(None, left, threading.Event()))

    def test_bound_endpoint(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, XDG_CONFIG_HOME=d),
        ):
            api.save(dict(doubao="dummy", stream=True))
            self.assertEqual(api.load()["doubao"], "dummy")
            path = api.config_file()
            obj = json.loads(path.read_text())
            self.assertEqual(obj["bound"]["doubao"], api.DOUBAO_LIVE)
            path.write_text(json.dumps(dict(obj, stream=False)))
            self.assertNotIn("doubao", api.load())


if __name__ == "__main__":
    unittest.main()
