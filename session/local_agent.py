"""桌面与单次助手进程的边界。这里只交换请求和提议，不向助手交付执行通道。"""

from language import tr
import json
import os
import re
from pathlib import Path
import subprocess
import threading

from contextlib import contextmanager

from providers import DEEPSEEK, Problem, complete, effective, load


def creation_request(text):
    if re.search(r"(不要|别|不用|取消|怎么|如何).{0,6}(做|生成|创建|新建|写|建)", text):
        return False
    return bool(
        re.search(
            r"(?:做|生成|创建|制作|开发|设计|新建|搭建|写|建|封装|保存成|变成).{0,120}(?:应用|程序|工具|软件|助手|插件|流程|app|recipe)|(?:create|make|build|generate).{0,120}\b(?:app|tool|recipe|workflow)\b",
            text,
            re.I,
        )
    )


def terms(s):
    s = s.casefold()
    return set(re.findall("[a-z0-9_]+", s)) | {
        s[i : i + 2] for i in range(len(s) - 1) if s[i : i + 2].isalpha()
    }


def matches(text, item):
    from ab_de_values import choices

    # 只从本地动作名和枚举说明推导候选，避免把“文件”等通用名词当成操作。
    hints = terms(item["label"]) - {
        "文件",
        "视频",
        "创建",
        "应用",
        "工具",
        "程序",
        "软件",
    }
    options = {}
    for name, t in item["parameters"].items():
        if t["type"] != "enum":
            continue
        found = [(v, label) for v, label in choices(t) if label in text]
        if found:
            hints.update(label for _, label in found)
            options[name] = [v for v, _ in found]
    return sorted(text.find(x) for x in hints if x in text), options


def candidates(text, library):
    query = terms(text)
    ranked = []
    for key, item in library.items():
        hits, _ = matches(text, item)
        summary = " ".join(str(item.get(k) or "") for k in ("summary", "implements"))
        score = 3 * len(hits) + len(query & terms(key + " " + summary))
        if score:
            ranked.append((-score, key))
    return {key: library[key] for _, key in sorted(ranked)[:6]}


def suggested_name(steps, library):
    names = []
    for step in steps:
        item = library[step["capability"]]
        label = item["label"]
        for name, value in step.get("options", {}).items():
            from ab_de_values import choices

            option = dict(choices(item["parameters"][name]))[value]
            if option in label:
                label = option
        names.append(tr(label))
    return re.sub(r"[^\w ·-]", "", tr("与").join(names))[:20].strip() or tr("我的应用")


def local_choice(text, library):
    # 无模型时仅识别显式的正向动作次序。不猜条件、否定、分支或隐含操作。
    ordered = []
    ambiguous = bool(
        re.search("不要|不必|除了|或者|如果|删除|覆盖|之前|原件|原片", text)
    )
    for key, item in library.items():
        hits, options = matches(text, item)
        if not hits:
            continue
        ambiguous |= any(len(v) != 1 for v in options.values())
        ordered.append(
            (
                hits[0],
                dict(capability=key, options={k: v[0] for k, v in options.items()}),
            )
        )
    if ambiguous or not ordered or len(set(i for i, _ in ordered)) != len(ordered):
        raise Problem(
            tr("请按顺序说出要组合的动作，或在启动器里点「新建应用」手动选择")
        )
    steps = [step for _, step in sorted(ordered)]
    return dict(title=suggested_name(steps, library), steps=steps)


def preview(choice):
    try:
        check = subprocess.run(
            [os.environ["AB_DESIGN_HOST"], "--draft"],
            input=json.dumps(choice, ensure_ascii=False).encode(),
            capture_output=True,
            timeout=3,
        )
        result = json.loads(check.stdout)
        if not check.returncode and result["kind"] == "create":
            return result
        raise Problem(
            {
                "duplicate": tr("已有同名应用，请从启动器打开，或换个名字。"),
                "missing": tr("缺少运行依赖，请先检查安装。"),
            }.get(
                result.get("error"),
                tr("步骤无法衔接或授权已变化，请检查顺序和输入类型。"),
            )
        )
    except (ValueError, OSError, KeyError, subprocess.SubprocessError):
        raise Problem(tr("无法校验草稿，请检查桌面安装。")) from None


@contextmanager
def model_transport(cfg):
    # Pi 默认会跟随重定向。只让它连接一次性回环入口，远端请求集中交给 complete。
    if "AB_AGENT_TEST_PORT" in os.environ:
        yield {}
        return
    import secrets
    from http.server import HTTPServer, BaseHTTPRequestHandler

    ticket = secrets.token_urlsafe(32)

    class Request(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if (
                    self.path != "/v1/chat/completions"
                    or self.headers.get("Authorization") != "Bearer " + ticket
                    or not 0 < size <= 262144
                ):
                    self.send_error(403)
                    return
                body = self.rfile.read(size)
                if len(body) != size:
                    return
                result = complete(cfg, body)
            except (ValueError, Problem, OSError):
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)

    class Single(HTTPServer):
        def get_request(self):
            conn, addr = super().get_request()
            conn.settimeout(3)
            return conn, addr

        def handle_error(self, *args):
            pass

    with Single(("127.0.0.1", 0), Request) as server:
        server.timeout = 5
        threading.Thread(target=server.handle_request, daemon=True).start()
        yield {"ticket": ticket, "port": server.server_port}


class LocalAgent:
    def __init__(self):
        self.lock = threading.Lock()
        self.child = None
        self.cancelled = False

    def cancel(self):
        with self.lock:
            self.cancelled = True
            if self.child is not None:
                self.child.kill()

    def create(self, text, spec):
        found = candidates(text, spec.get("library", {}))
        if not found:
            if spec.get("library"):
                raise Problem(
                    tr("想组合哪些动作？请说出用途和顺序，或从「新建应用」选择。")
                )
            raise Problem(tr("未找到已授权动作，请先安装支持组合的应用"))
        cfg = effective(load())
        if not cfg["agent"] or not cfg["create"]:
            raise Problem(tr("助手或应用创作已关闭"))
        if not cfg.get("deepseek") and "AB_AGENT_TEST_PORT" not in os.environ:
            return preview(local_choice(text, found))
        result = self.request(text, {"context": {}, "apps": {}, "candidates": found})
        if result["kind"] == "answer":
            raise Problem(result["value"])
        return preview(result["choice"])

    def request(self, text, spec):
        cfg = effective(load())
        if not cfg["agent"] or (spec.get("candidates") and not cfg["create"]):
            raise Problem(tr("助手或应用创作已关闭"))
        if "AB_AGENT_TEST_PORT" not in os.environ and not cfg.get("deepseek"):
            raise Problem(tr("请在「系统设置」中配置模型密钥"))
        context = spec.get("context") or {}
        actions = context.get("actions", {})
        visible = {
            k: context[k] for k in ("app", "summary", "manual", "state") if k in context
        }
        visible["actions"] = actions
        payload = {
            "text": text,
            "model": cfg["model"],
            "deepseek": cfg["base"] == DEEPSEEK,
            "context": visible,
            "apps": spec["apps"],
            "candidates": spec.get("candidates"),
        }
        try:
            with model_transport(cfg) as transport:
                data = json.dumps({**payload, **transport}, ensure_ascii=False).encode()
                if len(data) >= 65536:
                    raise Problem(tr("当前应用说明过长"))
                reply = self._exchange(data)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise Problem(tr("助手不可用，请检查模型、网络或安装")) from None
        if isinstance(reply, dict):
            kind, value = reply.get("kind"), reply.get("value")
            if spec.get("candidates") and kind == "draft":
                choice = reply.get("choice")
                if (
                    isinstance(choice, dict)
                    and type(choice.get("steps")) is list
                    and all(
                        type(s) is dict
                        and type(s.get("capability")) is str
                        and s["capability"] in spec["candidates"]
                        for s in choice["steps"]
                    )
                ):
                    return reply
                raise Problem(tr("草稿引用了未发现的动作"))
            if isinstance(value, str) and (
                kind == "answer"
                or (kind == "open" and value in spec["apps"])
                or (kind == "action" and value in actions)
            ):
                return {"kind": kind, "value": value}
        raise Problem(tr("助手返回了未授权的动作"))

    def _exchange(self, payload):
        binary = Path(os.environ["AB_DE_HOME"]) / "bin/ab-local-agent"
        with self.lock:
            if self.cancelled:
                raise Problem(tr("已取消"))
            self.child = child = subprocess.Popen(
                [binary],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={
                    k: os.environ[k] for k in ("AB_AGENT_TEST_PORT",) if k in os.environ
                },
            )
        try:
            result, _ = child.communicate(payload, timeout=30)
            if child.returncode or len(result) > 8192:
                raise ValueError()
            return json.loads(result)
        finally:
            with self.lock:
                self.child = None
            if child.poll() is None:
                child.kill()
            child.wait()
