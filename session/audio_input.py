"""麦克风和用户主动连接的 PCM 输入共用录音限制、包络与取消语义。"""

from language import tr
import asyncio
from contextlib import contextmanager
import os
import queue
import selectors
import subprocess
import threading
import time

from providers import Problem, offline_recognize, recognize


@contextmanager
def source(target, link):
    if link is not None:
        yield link.fileno()
        return
    with subprocess.Popen(
        [
            "pw-record",
            "--target",
            target,
            "--raw",
            "--format=s16",
            "--rate=16000",
            "--channels=1",
            "--latency=20ms",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    ) as proc:
        try:
            yield proc.stdout.fileno()
        finally:
            proc.kill()


def frames(target, link, stop):
    pending = bytearray()
    size = 641 if link is not None else 640
    with source(target, link) as fd, selectors.DefaultSelector() as poll:
        poll.register(fd, selectors.EVENT_READ)
        start = last = time.monotonic()
        total = 0
        while not stop.is_set():
            now = time.monotonic()
            if now - start > 30:
                raise Problem(tr("录音超过 30 秒，已取消"))
            if now - last > (4 if not total else 1.5):
                raise Problem(tr("麦克风没有信号"))
            if not poll.select(0.04):
                continue
            data = os.read(fd, 8192)
            if not data:
                if link is not None:
                    raise EOFError
                raise Problem(tr("麦克风已断开"))
            last = time.monotonic()
            pending.extend(data)
            while pending:
                if link is not None and pending[0] != ord("P"):
                    if pending == b"R":
                        return
                    raise Problem(tr("音频输入已取消"))
                if len(pending) < size:
                    break
                total += 640
                if total > 960000:
                    raise Problem(tr("录音超过 30 秒，已取消"))
                yield bytes(pending[size - 640 : size])
                del pending[:size]
        if link is None and len(pending) >= 2:
            yield bytes(pending[: len(pending) // 2 * 2])


async def listen(target, link, released, cancelled, notify, cfg):
    # 最多缓冲两秒，消费端退出时不等待读完录音。
    packets = queue.Queue(maxsize=100)
    stopped = threading.Event()
    failed = []
    live = cfg["stream"] and not cfg["offline"]

    def produce():
        try:
            total = 0
            for chunk in frames(target, link, released):
                if stopped.is_set() or cancelled.is_set():
                    return
                if not total:
                    notify("正在听", "")
                notify.level(chunk)
                total += len(chunk)
                packets.put_nowait(chunk)
            if stopped.is_set() or cancelled.is_set():
                return
            if link is not None:
                notify.release()

                def monitor():
                    try:
                        link.recv(1)
                    finally:
                        notify.cancel()

                threading.Thread(target=monitor, daemon=True).start()
            if total < 6400:
                raise Problem(tr("录音太短，请按住说话"))
            notify("正在收尾", "")
            packets.put_nowait(None)
        except (EOFError, ConnectionError):
            notify.cancel()
        except queue.Full:
            failed.append(Problem(tr("语音处理拥塞，已停止录音")))
        except Problem as exc:
            failed.append(exc)
        except Exception:
            failed.append(Problem(tr("无法读取麦克风")))

    async def chunks():
        while True:
            try:
                data = await asyncio.to_thread(packets.get, True, 0.1)
            except queue.Empty:
                continue
            if data is None:
                return
            yield data

    async def run():
        if cfg["offline"]:
            return await offline_recognize(chunks(), notify.partial)
        if live:
            return await recognize(
                chunks(), cfg["doubao"], cfg["resource"], partial=notify.partial
            )
        pcm = bytearray()
        async for chunk in chunks():
            pcm.extend(chunk)
        if not cancelled.is_set():
            return await recognize(bytes(pcm), cfg["doubao"], cfg["resource"])

    threading.Thread(target=produce, daemon=True).start()
    task = asyncio.create_task(run())
    try:
        while not task.done():
            if cancelled.is_set():
                return
            if failed:
                raise failed[0]
            await asyncio.wait([task], timeout=0.035)
        return task.result()
    finally:
        stopped.set()
        released.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
