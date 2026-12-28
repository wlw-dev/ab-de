"""另一个可独立注册的应用，用不同状态名和值测试通用路由。"""

import json
import os
from pathlib import Path
import socket

with socket.socket(socket.AF_UNIX) as channel:
    channel.connect(os.environ["AB_TERMINAL_SOCKET"])
    hello = dict(
        protocol="ab.bridge@1",
        capabilities=["state.get", "input.key", "input.text"],
        fields=["phase"],
    )
    channel.sendall(b"H" + json.dumps(hello).encode() + b"\n")
    phase = "idle"
    for line in channel.makefile():
        req = json.loads(line)
        response = {"id": req["id"], "epoch": req["epoch"], "ok": True}
        if req["method"] == "state.get":
            response["state"] = {"phase": phase}
            with Path("samples").open("a") as log:
                print(phase, file=log)
        elif req["require"] != {"phase": phase}:
            response["ok"] = False
        elif req["method"] == "input.key" and req["key"] == "StartWriting":
            phase = "editing"
        elif req["method"] == "input.text" and phase == "editing":
            Path("received").write_text(req["text"])
        else:
            response["ok"] = False
        channel.sendall(json.dumps(response).encode() + b"\n")
