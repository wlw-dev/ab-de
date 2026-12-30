"""单次语音交互。采集与请求都在后台，退出时不留录音或转写历史。"""

from language import app_title, tr
import json
import os
import subprocess
import threading

from providers import Problem, effective, load


def microphone(describe=False):
    # 明确选中输入节点。没有麦克风时，默认录音可能悄悄回退到扬声器回放。
    nodes = json.loads(
        subprocess.check_output(["pw-dump"], timeout=2, stderr=subprocess.DEVNULL)
    )
    sources = {}
    names = {}
    preferred = None
    for node in nodes:
        props = node.get("info", {}).get("props", {})
        if (
            node["type"] == "PipeWire:Interface:Node"
            and props.get("media.class") == "Audio/Source"
            and not props.get("node.name", "").endswith(".monitor")
            and not props.get("stream.capture.sink")
        ):
            names[props["node.name"]] = (
                props.get("node.description") or props["node.name"]
            )
            sources[props["node.name"]] = str(props["object.serial"])
        for meta in node.get("metadata", []):
            if meta.get("key") == "default.audio.source" and isinstance(
                meta.get("value"), dict
            ):
                preferred = meta["value"].get("name")
    if not sources:
        raise Problem(tr("未找到麦克风，请连接 USB 麦克风或带麦耳机"))
    if preferred in sources or len(sources) == 1:
        name = preferred if preferred in sources else next(iter(sources))
        return (sources[name], names[name]) if describe else sources[name]
    raise Problem(tr("检测到多个麦克风，请先设置系统默认输入"))


def capture(released, notify, meter=None):
    from audio_input import frames

    data = bytearray()
    for chunk in frames(microphone(), None, released):
        if meter:
            meter(chunk)
        else:
            if not data:
                notify("正在听", "")
            if hasattr(notify, "level"):
                notify.level(chunk)
            data.extend(chunk)
    if not meter:
        if len(data) < 6400:
            raise Problem(tr("录音太短，请按住说话"))
        return bytes(data)


def proposal(reply, spec):
    kind, value = reply.get("kind"), reply.get("value")
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise Problem(tr("回复无效或过长，请换一种说法"))
    if kind == "answer":
        return (tr("助手回复"), value, None)
    if not value.isprintable():
        raise Problem(tr("仅支持单行可见文字"))
    context = spec.get("context") or {}
    if kind == "open" and value in spec["apps"]:
        heading, detail = tr("打开应用"), app_title(value, spec["apps"][value])
    elif kind == "action" and value in context.get("actions", {}):
        heading, detail = tr("应用操作"), tr(context["actions"][value])
    elif kind == "text" and spec["writable"]:
        heading, detail = (
            tr("写入 · ")
            + app_title(
                context.get("app"),
                context.get("title") or context.get("app", tr("当前应用")),
            ),
            value,
        )
    else:
        raise Problem(tr("当前应用不支持此操作"))
    return (heading, detail, {"kind": kind, "value": value})


def requested_context(spec, text):
    # 只提供转写中提到的启动候选，避免泄露完整应用清单。
    apps = {
        key: name
        for key, name in spec["apps"].items()
        if name in text
        or key.casefold() in text.casefold()
        or app_title(key, name).casefold() in text.casefold()
    }
    return {"apps": apps, "writable": spec["writable"], "context": spec["context"]}


def can_create():
    # 文字入口仍须显式开启。用户按下 RT 时可使用已安装的工作进程。
    home = os.environ.get("AB_DE_HOME")
    return bool(
        home
        and os.environ.get("AB_LOCAL_AGENT") != "0"
        and os.access(os.path.join(home, "bin", "ab-local-agent"), os.X_OK)
    )


def process(spec, released, cancelled, notify, creator=None):
    import asyncio
    from providers import recognize, plan

    keys = effective(load())
    agent = spec["agent"]
    if not keys["agent" if agent else "dictate"]:
        raise Problem(tr("本机助手已关闭") if agent else tr("听写已关闭"))
    if not keys["offline"] and not keys.get("doubao"):
        raise Problem(tr("请在「系统设置」配置语音服务"))
    if agent and not keys.get("deepseek") and not (creator and keys["create"]):
        raise Problem(tr("请在「系统设置」中配置模型密钥"))
    if not agent and not spec["writable"]:
        raise Problem(tr("当前目标无法接收听写，请切换到可输入状态"))
    link = spec.get("link")
    if keys["offline"] or keys["stream"] or link is not None:
        from audio_input import listen

        text = asyncio.run(
            listen(
                None if link else microphone(), link, released, cancelled, notify, keys
            )
        )
    else:
        pcm = capture(released, notify)
        if cancelled.is_set():
            return
        notify("正在收尾", "")
        text = asyncio.run(recognize(pcm, keys["doubao"], keys["resource"]))
    if cancelled.is_set():
        return
    if agent:
        notify(tr("助手 · 正在处理"), text)
        if creator and keys["create"]:
            from local_agent import creation_request

            if creation_request(text):
                notify(
                    tr("正在组合动作")
                    if keys.get("deepseek")
                    else tr("正在匹配本机动作"),
                    text,
                )
                draft = creator.create(text, spec)
                if not cancelled.is_set():
                    notify(tr("安装并打开"), draft["detail"], draft)
                return
        if not keys.get("deepseek"):
            raise Problem(
                tr("普通指令需要模型密钥。也可以说「做个…工具」组合本机动作。")
            )
        spec = requested_context(spec, text)
        reply = plan(text, spec, keys)
    else:
        reply = {"kind": "text", "value": text}
    notify(*proposal(reply, spec))


def ask(spec, local, notify):
    text = spec["text"]
    visible = requested_context(spec, text)
    try:
        cfg = effective(load())
        if not cfg["agent"] or not cfg["text"]:
            raise Problem(tr("文字助手未启用，请在系统设置中开启"))
        notify(tr("正在处理"), text)
        from local_agent import creation_request

        if cfg["create"] and creation_request(text):
            draft = local.create(text, spec)
            notify(tr("安装并打开"), draft["detail"], draft)
            return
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
    manual = spec.get("manual", False)
    workshop = None
    local = None
    creator = None
    if spec.get("text") or (spec["agent"] and can_create()):
        from local_agent import LocalAgent

        creator = LocalAgent()
        if spec.get("text"):
            local = creator
    released = threading.Event()
    cancelled = threading.Event()
    ready = threading.Event()

    import socket
    from collections import deque
    from array import array

    link = None
    if spec.get("audio_fd") is not None:
        link = socket.socket(fileno=spec.pop("audio_fd"))
        link.set_inheritable(False)
        spec["link"] = link
        link.sendall(b"S")

    def send(kind, **fields):
        print(json.dumps(dict(kind=kind, **fields)), flush=True)

    def cancel():
        if cancelled.is_set():
            return
        cancelled.set()
        released.set()
        send("cancel")
        if creator:
            creator.cancel()
        ready.wait()
        GLib.idle_add(Gtk.main_quit)

    def release():
        send("released")
        released.set()

    # 加载 GTK 时照常读音频。只保留最新字幕与最近一小段音量。
    levels = deque(maxlen=24)
    updates = {}
    lock = threading.Lock()

    def post(name, *values):
        with lock:
            if not updates and ready.is_set():
                GLib.idle_add(render)
            updates[name] = values

    def render():
        nonlocal workshop
        with lock:
            work = updates.copy()
            updates.clear()
            samples = list(levels)
            levels.clear()
        if cancelled.is_set():
            return
        if "status" in work:
            title, detail, action = work["status"]
            if action and action["kind"] == "create":
                from workshop import Workshop

                bar.win.hide()
                workshop = Workshop(spec, send, cancel, action)
            else:
                bar.update(title, detail, action)
        if "partial" in work:
            bar.partial(*work["partial"])
        if samples:
            bar.level(samples)

    def level(chunk):
        samples = array("h", chunk)
        rms = (sum(x * x for x in samples) / len(samples)) ** 0.5
        with lock:
            levels.append(min(1, (max(0, rms - 45) / 3800) ** 0.55))
        post("volume")

    def notify(title, body, action=None):
        if cancelled.is_set():
            return
        if title == "未完成" and link:
            released.set()
            try:
                link.sendall(b"E")
            except OSError:
                pass
        post("status", tr(title) if title == "未完成" else title, body, action)

    notify.level = level
    notify.release = release
    notify.cancel = cancel
    notify.partial = lambda *args: post("partial", *args)

    def work():
        try:
            if local:
                ask(spec, local, notify)
            else:
                process(spec, released, cancelled, notify, creator)
        except Problem as e:
            notify("未完成", str(e))
        except Exception:
            if local:
                print(
                    json.dumps({"kind": "error", "value": tr("文字助手异常退出")}),
                    flush=True,
                )
            else:
                notify("未完成", tr("请检查 PipeWire、麦克风和语音服务"))

    def control():
        for line in source:
            if line == b"release\n":
                released.set()
            else:
                ready.wait()
                GLib.idle_add(command, line.strip())
        cancelled.set()
        if creator:
            creator.cancel()
        released.set()
        ready.wait()
        GLib.idle_add(Gtk.main_quit)

    threading.Thread(target=control, daemon=True).start()
    worker = threading.Thread(target=work, daemon=True)
    if not manual:
        worker.start()
    from voice_bar import Bar, Gtk, GLib

    def command(message):
        if cancelled.is_set():
            return
        if message == b"done":
            Gtk.main_quit()
            return
        if workshop:
            if message == b"accept":
                workshop.accept()
            elif message in (b"reject", b"installed"):
                workshop.reject(message == b"installed")
            elif message.startswith(b"nav "):
                workshop.navigate(message[4:].decode())
            return
        if message == b"accept" and bar.pending:
            print(json.dumps(bar.pending), flush=True)
            bar.pending = None
            bar.confirm.set_sensitive(False)
        elif message == b"reject":
            bar.update(tr("未执行"), tr("焦点、模式已变化或应用不可用"))

    if manual:
        from workshop import Workshop

        workshop = Workshop(spec, send, cancel)
    else:
        bar = Bar(spec["agent"], send, cancel)
    if local:
        bar.update(tr("正在处理"), spec["text"])
    with lock:
        ready.set()
    render()
    GLib.timeout_add_seconds(600 if manual else 75, Gtk.main_quit)
    Gtk.main()
    cancelled.set()
    released.set()
    if creator:
        creator.cancel()
    if not manual:
        worker.join(timeout=1.2)


if __name__ == "__main__":
    main()
