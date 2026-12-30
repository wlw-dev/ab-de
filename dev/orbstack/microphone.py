"""仅在实验环境接收本机预览页的麦克风帧。没有输入文本或确认操作的协议。"""

import asyncio
import os
from pathlib import Path

from websockets.asyncio.server import unix_serve
from websockets.exceptions import ConnectionClosed

RUNTIME = Path(os.environ["XDG_RUNTIME_DIR"])


async def bridge(ws):
    writer = None
    tasks = []
    try:
        mode = await asyncio.wait_for(ws.recv(), 5)
        if mode not in ("dictate", "agent"):
            return
        sockets = list(RUNTIME.glob("niri.*.sock"))
        if len(sockets) != 1:
            await ws.send("unavailable")
            return
        reader, writer = await asyncio.open_unix_connection(str(sockets[0]) + ".ab")
        writer.write(b"D" if mode == "dictate" else b"G")
        await writer.drain()

        async def forward():
            async with asyncio.timeout(31):
                async for frame in ws:
                    if frame == "release":
                        writer.write(b"R")
                        await writer.drain()
                        break
                    if not isinstance(frame, bytes) or len(frame) != 640:
                        return
                    writer.write(b"P" + frame)
                    await writer.drain()
                else:
                    return
            # 等待桌面确认或取消。关闭预览时丢弃尚未交付的结果。
            await ws.recv()

        async def feedback():
            if await reader.read(1) != b"S":
                await ws.send("busy")
                return
            await ws.send("ready")
            if await reader.read(1) == b"E":
                await ws.send("error")
                await reader.read(1)
                await ws.send("done")
            else:
                await ws.send("done")

        tasks = [asyncio.create_task(f()) for f in (forward, feedback)]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (OSError, ConnectionClosed, TimeoutError):
        pass
    finally:
        if writer:
            writer.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def main():
    path = RUNTIME / "ab-view/mic"
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.is_socket():
        path.unlink()
    async with unix_serve(
        bridge,
        str(path),
        origins=["http://127.0.0.1:17843"],
        max_size=640,
        max_queue=32,
        compression=None,
        ping_interval=4,
        ping_timeout=3,
        close_timeout=1,
    ):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
