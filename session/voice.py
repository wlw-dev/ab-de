"""单次语音交互。采集与请求都在后台，退出时不留录音或转写历史。"""

import json
import os
import subprocess
import threading

from providers import Problem, load


def microphone():
    # 明确选中输入节点。没有麦克风时，默认录音可能悄悄回退到扬声器回放。
    nodes = json.loads(
        subprocess.check_output(["pw-dump"], timeout=2, stderr=subprocess.DEVNULL)
    )
    sources = {}
    preferred = None
    for node in nodes:
        props = node.get("info", {}).get("props", {})
        if (
            node["type"] == "PipeWire:Interface:Node"
            and props.get("media.class") == "Audio/Source"
        ):
            sources[props["node.name"]] = str(props["object.serial"])
        for meta in node.get("metadata", []):
            if meta.get("key") == "default.audio.source" and isinstance(
                meta.get("value"), dict
            ):
                preferred = meta["value"].get("name")
    if not sources:
        raise Problem("未找到麦克风，请连接 USB 麦克风或带麦耳机")
    if preferred in sources:
        return sources[preferred]
    if len(sources) == 1:
        return next(iter(sources.values()))
    raise Problem("检测到多个麦克风，请先设置系统默认输入")


def capture(released, notify):
    import selectors
    import time

    target = microphone()
    if released.is_set():
        raise Problem("按住 RT，看到录音提示再说话")
    cmd = [
        "pw-record",
        "--target",
        target,
        "--raw",
        "--format=s16",
        "--rate=16000",
        "--channels=1",
        "--latency=40ms",
        "-",
    ]
    data = bytearray()
    deadline = time.monotonic() + 30
    with (
        subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        ) as proc,
        selectors.DefaultSelector() as poll,
    ):
        try:
            poll.register(proc.stdout, selectors.EVENT_READ)
            while not released.is_set():
                if time.monotonic() > deadline or len(data) >= 960000:
                    raise Problem("录音超过 30 秒，已取消")
                if not poll.select(1):
                    raise Problem("麦克风没有信号")
                chunk = os.read(proc.stdout.fileno(), 8192)
                if not chunk:
                    raise Problem("麦克风已断开")
                if not data:
                    notify("正在听", "松开 RT 提交")
                data.extend(chunk)
        finally:
            proc.kill()
    if len(data) < 6400:
        raise Problem("录音太短，请按住 RT 说话")
    return bytes(data)


def proposal(reply, spec):
    kind, value = reply.get("kind"), reply.get("value")
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise Problem("回复无效或过长，请换一种说法")
    if kind == "answer":
        return ("助手回复", value, None)
    if not value.isprintable():
        raise Problem("仅支持单行可见文字")
    context = spec.get("context") or {}
    if kind == "open" and value in spec["apps"]:
        heading, detail = "打开应用", spec["apps"][value]
    elif kind == "action" and value in context.get("actions", {}):
        heading, detail = "应用操作", context["actions"][value]
    elif kind == "text" and spec["writable"]:
        heading, detail = (
            "写入 · " + (context.get("title") or context.get("app", "当前应用")),
            value,
        )
    else:
        raise Problem("当前应用不支持此操作")
    return (heading, detail, {"kind": kind, "value": value})


def requested_context(spec, text):
    # 只提供转写中提到的启动候选，避免泄露完整应用清单。
    apps = {
        key: name
        for key, name in spec["apps"].items()
        if name in text or key.casefold() in text.casefold()
    }
    return {"apps": apps, "writable": spec["writable"], "context": spec["context"]}


def process(spec, released, cancelled, notify):
    import asyncio
    from providers import recognize, plan

    keys = load()
    agent = spec["agent"]
    if not keys.get("doubao") or (agent and not keys.get("deepseek")):
        raise Problem(
            "请在「系统设置」中配置"
            + ("豆包语音" if not keys.get("doubao") else "DeepSeek")
        )
    if not agent and not spec["writable"]:
        raise Problem("当前目标无法接收听写，请切换到可输入状态")
    pcm = capture(released, notify)
    if cancelled.is_set():
        return
    notify("豆包 · 正在识别", "等待转写")
    text = asyncio.run(recognize(pcm, keys["doubao"]))
    if cancelled.is_set():
        return
    if agent:
        notify("DeepSeek · 正在处理", text)
        spec = requested_context(spec, text)
        reply = plan(text, spec, keys["deepseek"])
    else:
        reply = {"kind": "text", "value": text}
    notify(*proposal(reply, spec))


def ask(spec, local, notify):
    text = spec["text"]
    visible = requested_context(spec, text)
    notify("正在处理", text)
    try:
        result = local.request(text, visible)
        heading, detail, action = proposal(result, visible)
    except Problem as e:
        print(json.dumps({"kind": "error", "value": str(e)}), flush=True)
        return
    if action:
        notify(heading, detail, action)
    else:
        print(json.dumps({"kind": "answer", "value": detail}), flush=True)


def main():
    source = os.fdopen(0, "rb", buffering=0)
    spec = json.loads(source.readline())
    local = None
    if spec.get("text"):
        from local_agent import LocalAgent

        local = LocalAgent()
    released = threading.Event()
    cancelled = threading.Event()
    ready = threading.Event()

    # 加载 GTK 时照常排空录音管道，防止丢掉开头几个字。
    early = []
    lock = threading.Lock()

    def notify(title, body, action=None):
        with lock:
            if not ready.is_set():
                early.append((title, body, action))
            else:
                GLib.idle_add(draw, title, body, action)

    def work():
        try:
            if local:
                ask(spec, local, notify)
            else:
                process(spec, released, cancelled, notify)
        except Problem as e:
            notify("未完成", str(e))
        except Exception:
            if local:
                print(
                    json.dumps({"kind": "error", "value": "文字助手异常退出"}),
                    flush=True,
                )
            else:
                notify("未完成", "请检查 PipeWire、麦克风和语音服务")

    def control():
        for line in source:
            if line == b"release\n":
                released.set()
            else:
                ready.wait()
                GLib.idle_add(command, line.strip())
        cancelled.set()
        if local:
            local.cancel()
        released.set()
        ready.wait()
        GLib.idle_add(Gtk.main_quit)

    threading.Thread(target=control, daemon=True).start()
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gtk, GLib, GtkLayerShell as Layer

    win = Gtk.Window()
    Layer.init_for_window(win)
    Layer.set_namespace(win, "ab-voice")
    Layer.set_layer(win, Layer.Layer.OVERLAY)
    Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
    Layer.set_anchor(win, Layer.Edge.BOTTOM, True)
    Layer.set_margin(win, Layer.Edge.BOTTOM, 12)
    css = Gtk.CssProvider()
    css.load_from_data(b"""
    window {background:#202328;color:#f3f5f7;border:3px solid #7fc8ff;}
    label {font:19px sans-serif;}
    #title {font-weight:bold;color:#7fc8ff;}
    #help {font-size:16px;color:#bbccda;}
    """)
    Gtk.StyleContext.add_provider_for_screen(win.get_screen(), css, 600)
    rect = win.get_display().get_monitor(0).get_geometry()
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.set_border_width(16)
    box.set_size_request(min(520, rect.width - 64), -1)
    win.add(box)
    title, body, help_label = [Gtk.Label(xalign=0) for _ in range(3)]
    title.set_name("title")
    help_label.set_name("help")
    body.set_line_wrap(True)
    body.set_line_wrap_mode(2)
    body.set_size_request(min(520, rect.width - 64), -1)
    body.set_max_width_chars(max(10, min(40, (rect.width - 70) // 20)))
    for label in (title, body, help_label):
        box.pack_start(label, False, False, 0)
    pending = None
    prefix = "助手" if spec["agent"] else "听写"

    def draw(heading, detail, action=None):
        nonlocal pending
        pending = None
        title.set_text(prefix + "   /   " + heading)
        body.set_text(detail)
        if (
            body.get_preferred_height_for_width(min(520, rect.width - 64))[1]
            > rect.height - 160
        ):
            body.set_text("内容过长，请分段说话")
            action = None
        if local and action:
            print(
                json.dumps(
                    {
                        "kind": "pending",
                        "plan": action,
                        "value": f"{heading} · {detail}（桌面 A 确认，B 取消）",
                    }
                ),
                flush=True,
            )
        elif local and heading != "正在处理":
            print(
                json.dumps({"kind": "error", "value": "预览空间不足，已取消"}),
                flush=True,
            )
        pending = action
        help_label.set_text("A 确认     B 取消" if action else "B 关闭")

    def command(message):
        nonlocal pending
        if message == b"accept" and pending:
            print(json.dumps(pending), flush=True)
            pending = None
        elif message == b"reject":
            draw("未执行", "焦点、模式已变化或应用不可用")
        elif message == b"done":
            Gtk.main_quit()

    win.show_all()
    if local:
        draw("正在处理", spec["text"])
    else:
        draw("准备中", "请按住 RT")
    with lock:
        if early:
            draw(*early[-1])
            early.clear()
        ready.set()
    GLib.timeout_add_seconds(75, Gtk.main_quit)
    Gtk.main()
    cancelled.set()
    released.set()
    if local:
        local.cancel()
    worker.join(timeout=1.2)


if __name__ == "__main__":
    main()
