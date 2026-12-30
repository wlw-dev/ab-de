"""仅供本机预览隔离虚拟机。HTTP 静态资源白名单，桌面流经 orbctl 的标准输入输出。"""

import asyncio
from pathlib import Path
import signal
import subprocess
import sys
from urllib.parse import urlsplit

HOST = "127.0.0.1"
PORT = 17843
ADDRESS = f"{HOST}:{PORT}"
ROOT = Path(__file__).resolve().parents[2] / "target/orbstack"
PAGES = {
    "/mic.js": Path(__file__).with_name("mic.js"),
    "/pcm.js": Path(__file__).with_name("pcm.js"),
    "/": Path(__file__).with_name("viewer.html"),
    **{
        "/" + f.relative_to(ROOT).as_posix(): f
        for part in ("core", "vendor")
        for f in (ROOT / part).rglob("*.js")
        if f.is_file() and not f.is_symlink()
    },
}


async def relay(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


async def handle(reader, writer):
    child = None
    tasks = []
    try:
        req = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        lines = req.decode("latin1").strip().split("\r\n")
        method, uri, _ = lines[0].split()
        headers = {}
        for line in lines[1:]:
            key, value = line.split(":", 1)
            headers[key.lower()] = value.strip()
        path = urlsplit(uri).path
        if method != "GET" or headers.get("host") != ADDRESS:
            return
        if (
            path in ("/desktop", "/mic")
            and headers.get("upgrade", "").lower() == "websocket"
        ):
            if headers.get("origin") != "http://" + ADDRESS:
                return
            name = "mic" if path == "/mic" else "ws"
            child = await asyncio.create_subprocess_exec(
                "orbctl",
                "run",
                "-m",
                "ab-desktop",
                "-w",
                "/",
                "sh",
                "-c",
                f'exec socat STDIO "UNIX-CONNECT:$XDG_RUNTIME_DIR/ab-view/{name}"',
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )
            child.stdin.write(req)
            tasks = [
                asyncio.create_task(relay(reader, child.stdin)),
                asyncio.create_task(relay(child.stdout, writer)),
            ]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        elif path in PAGES:
            payload = PAGES[path].read_bytes()
            media = "text/html" if path == "/" else "text/javascript"
            writer.write(
                (
                    f"HTTP/1.1 200 OK\r\nContent-Type: {media}; charset=utf-8\r\n"
                    f"Content-Length: {len(payload)}\r\nCache-Control: no-store\r\n"
                    "X-Frame-Options: DENY\r\nCross-Origin-Resource-Policy: same-origin\r\n"
                    "Connection: close\r\n\r\n"
                ).encode()
                + payload
            )
        else:
            writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
    except (
        ConnectionError,
        ValueError,
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
        asyncio.TimeoutError,
    ):
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if child is not None:
            child.stdin.close()
            if child.returncode is None:
                try:
                    child.terminate()
                except ProcessLookupError:
                    pass
            await child.wait()
        writer.close()


async def main():
    if "/core/rfb.js" not in PAGES:
        sys.exit("缺少虚拟机提供的 noVNC 前端资源。")
    server = await asyncio.start_server(handle, HOST, PORT)
    print(f"AB DE 已就绪  http://{ADDRESS}/", flush=True)
    if "--open" in sys.argv:
        subprocess.run(["open", "http://" + ADDRESS + "/"], check=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
