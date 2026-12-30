"""Linux 受控 argv。只接受宿主从已审核定义构造的进程计划，不提供 Shell 或任意命令入口。"""

from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import stat
import subprocess
import tempfile
import time

from ab_de_values import require, resolve
from capabilities import Delivery, same

PROTOCOL = "process.argv@1"
MAX_JSON = 65536
MAX_FILE = 2**30


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def walk(node):
    yield node
    for child in node["children"]:
        yield from walk(child)


def approved():
    # 授权来自宿主独立文件。来源目录不能通过增加一个 .abr 自行获得执行权。
    root = Path(os.getenv("AB_DE_DATA") or os.environ["AB_DE_HOME"])
    path = (
        root / "current" if (root / "current").is_symlink() else root
    ) / "approved.sha256"
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
            info = os.fstat(f.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_mode & 0o022
                or info.st_uid not in (0, os.geteuid())
                or info.st_size > 65536
            ):
                return set()
            return {
                s for s in f.read(65537).splitlines() if re.fullmatch("[0-9a-f]{64}", s)
            }
    except (OSError, UnicodeError):
        return set()


def check_time(cancel, deadline):
    if cancel.is_set():
        raise InterruptedError()
    if time.monotonic() >= deadline:
        raise TimeoutError()


def executable(name):
    require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name), "程序标识无效")
    path = Path("/usr/bin") / name
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == 0
        and not info.st_mode & 0o6022
        and info.st_mode & 0o111,
        "不受信任的系统程序",
    )
    return path, fingerprint(info)


def invoke(argv, fds, program, cancel, end, probe, outfd):
    check_time(cancel, end)
    path, stamp = program
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as binary:
        require(fingerprint(os.fstat(binary.fileno())) == stamp, "程序已更换")
        with (
            subprocess.Popen(
                [str(path), *argv],
                executable=f"/proc/self/fd/{binary.fileno()}",
                cwd="/",
                env={"LANG": "C", "PATH": "/usr/bin:/bin"},
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if probe else subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                pass_fds=(*fds, binary.fileno()),
            ) as proc,
            selectors.DefaultSelector() as poll,
        ):
            data = bytearray()
            try:
                if probe:
                    poll.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    check_time(cancel, end)
                    if os.fstat(outfd).st_size > MAX_FILE:
                        raise OSError("输出超限")
                    left = min(0.1, max(0, end - time.monotonic()))
                    if poll.get_map():
                        if poll.select(left):
                            chunk = os.read(proc.stdout.fileno(), 8192)
                            if not chunk:
                                poll.unregister(proc.stdout)
                            data.extend(chunk)
                            if len(data) > MAX_JSON:
                                raise OSError("探针输出超限")
                    else:
                        try:
                            proc.wait(timeout=left)
                        except subprocess.TimeoutExpired:
                            continue
                        break
                if proc.returncode:
                    raise OSError("进程未成功退出")
                return data
            finally:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass


def verify_json(raw, checks):
    try:

        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError()
            return obj

        data = json.loads(raw, object_pairs_hook=unique)
        for test in checks:
            value = data
            for k in test["path"]:
                if type(k) is int and type(value) is list:
                    value = value[k]
                elif type(k) is str and type(value) is dict:
                    value = value[k]
                else:
                    return False
            if "equals" in test:
                if not same(value, test["equals"]):
                    return False
            elif "integer_gt" in test:
                if type(value) is str and re.fullmatch(
                    r"-?(0|[1-9][0-9]{0,18})", value
                ):
                    value = int(value)
                if (
                    type(value) is not int
                    or not -(2**63) <= value < 2**63
                    or value <= test["integer_gt"]
                ):
                    return False
            else:
                return False
        return bool(checks)
    except (KeyError, IndexError, ValueError, TypeError, RecursionError):
        return False


def mapped(token, args):
    if type(token) is str:
        return token
    return token["map"][args[token["param"]]]


def vector(plan, args, src, dst):
    def arg(x):
        if type(x) is dict and "input" in x:
            return f"/proc/self/fd/{src}"
        if type(x) is dict and "output" in x:
            return f"/proc/self/fd/{dst}"
        return mapped(x, args)

    return [arg(x) for x in plan["argv"]]


def destination(path, slot, args):
    suffix = mapped(slot["suffix"], args)
    require(
        re.fullmatch(r"[._-][A-Za-z0-9_.-]{1,79}", suffix) and ".." not in suffix,
        "无效后缀",
    )
    return path.with_name(path.stem + suffix)


def destinations(node, values):
    """预览只推导路径，绝不签发下一步的文件句柄。"""

    def visit(node, args):
        spec = node["spec"]
        plan = spec["run"]
        if plan["type"] == "call":
            slot = plan["output"]
            path = destination(args[slot["from"]], slot, args)
            paths.append(path)
            return {slot["as"]: path}
        results = []
        for step, child in zip(plan["steps"], node["children"]):
            bound = {k: resolve(v, args, {}, results) for k, v in step["args"].items()}
            for k, t in child["spec"]["parameters"].items():
                if k not in bound and "default" in t:
                    bound[k] = t["default"]
            results.append(visit(child, bound))
        names = {step.get("id"): i for i, step in enumerate(plan["steps"])}
        return {
            k: results[names[t["from"][0]]][t["from"][1]]
            for k, t in spec.get("returns", {}).items()
            if "from" in t
        }

    paths = []
    visit(node, values)
    return paths


class Processes:
    def __init__(self, nodes):
        self.resources = {}
        self.output = None
        self.bound = {}
        self.issuers = {}
        self.recipients = {}
        self.published = []
        self.progress = lambda *_: None
        self.programs = {}
        self.plans = {}
        for root in nodes:
            for node in walk(root):
                self.plans[(node["id"], node["action"])] = deepcopy(node)
                spec = node["spec"]
                if spec["run"].get("executor") == PROTOCOL:
                    for plan in [spec["run"], spec["verify"]["probe"]]:
                        try:
                            self.programs[plan["program"]] = executable(plan["program"])
                        except (ValueError, OSError):
                            pass

    def available(self, node):
        trusted = approved()
        for entry in walk(node):
            original = self.plans.get((entry["id"], entry["action"]))
            if (
                not original
                or original["spec"] != entry["spec"]
                or original["digest"] not in trusted
            ):
                return False
            spec = entry["spec"]
            run = spec["run"]
            if run["type"] == "sequence":
                continue
            if run.get("executor") != PROTOCOL or any(
                p["program"] not in self.programs
                for p in (run, spec["verify"]["probe"])
            ):
                return False
        return True

    def authorize(self, source, target, action, args, run):
        node = self.plans.get((target.definition, action))
        return (
            source == "manual"
            and not target.remote
            and node is not None
            and run == node["spec"]["run"]
            and self.available(node)
        )

    def grant(self, path, kind):
        path = Path(path).absolute()
        require(path.resolve(strict=True) == path, "资源路径不可经过链接")
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode), "请选择普通文件")
        handle = secrets.token_hex(16)
        self.resources[handle] = (path, fingerprint(info), kind)
        return {"resource": kind, "handle": handle}

    def file_view(self, grant, token, owner, recipient):
        # 仅从同一请求已发布的普通文件签发只供下一目标使用的句柄。
        key = grant["handle"]
        path, stamp, kind = self.resources[key]
        require(
            not owner.remote
            and not recipient.remote
            and (owner.device, owner.session) == (recipient.device, recipient.session)
            and self.issuers.get(key) == owner
            and self.bound.get(key) == token
            and grant["resource"] == kind
            and fingerprint(path.lstat()) == stamp,
            "结果与当前请求不匹配",
        )
        view = self.grant(path, "file")
        handle = view["handle"]
        require(self.resources[handle][1] == stamp, "输出已替换")
        self.bound[handle] = token
        self.recipients[handle] = recipient
        return view

    def bind(self, node, token):
        original = self.plans[(node["id"], node["action"])]
        require(
            self.available(node) and original["spec"] == node["spec"],
            "尚未批准此进程计划",
        )
        return Job(self, original, token)


class Job:
    def __init__(self, owner, node, token):
        self.owner = owner
        self.node = node
        self.spec = node["spec"]
        self.run = self.spec["run"]
        self.slot = self.run["output"]
        self.token = token

    def check(self, target, method, args, source):
        require(
            method == "run"
            and self.owner.authorize(
                source, target, self.node["action"], args, self.run
            ),
            "进程未经授权",
        )
        grant = args[self.slot["from"]]
        key = grant["handle"]
        path, stamp, kind = self.owner.resources[key]
        require(self.owner.recipients.get(key, target) == target, "接收方不匹配")
        require(
            grant["resource"] == kind
            and path.resolve(strict=True) == path
            and fingerprint(path.lstat()) == stamp,
            "所选资源已变化",
        )
        require(
            self.owner.bound.setdefault(key, self.token) == self.token, "跨请求资源"
        )
        self.path, self.stamp = path, stamp
        self.dest = destination(path, self.slot, args)
        self.target = target

    def execute(self, target, method, args, request, cancel, deadline):
        require(
            target == self.target and request.startswith(self.token + "-"), "请求已变化"
        )
        stage = len(self.owner.published)
        self.owner.progress(stage, "运行中")
        if os.path.lexists(self.dest):
            raise FileExistsError()
        with ExitStack() as stack:
            src = stack.enter_context(
                os.fdopen(
                    os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),
                    "rb",
                )
            )
            require(fingerprint(os.fstat(src.fileno())) == self.stamp, "资源失效")
            parent = os.open(
                self.path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
            )
            stack.callback(os.close, parent)
            directory = stack.enter_context(
                tempfile.TemporaryDirectory(
                    dir=f"/proc/self/fd/{parent}", prefix=".ab-stage-"
                )
            )
            temp = Path(directory) / "result"
            dst = stack.enter_context(temp.open("xb"))
            os.fchmod(dst.fileno(), 0o600)

            def check():
                check_time(cancel, deadline)
                require(
                    self.owner.available(self.node)
                    and os.path.samestat(self.path.parent.stat(), os.fstat(parent))
                    and self.path.resolve(strict=True) == self.path
                    and fingerprint(self.path.lstat()) == self.stamp,
                    "授权或资源已变化",
                )

            check()
            invoke(
                vector(self.run, args, src.fileno(), dst.fileno()),
                (src.fileno(), dst.fileno()),
                self.owner.programs[self.run["program"]],
                cancel,
                deadline,
                False,
                dst.fileno(),
            )
            check()
            info = os.fstat(dst.fileno())
            if not 0 < info.st_size <= MAX_FILE:
                raise OSError("输出大小无效")
            self.owner.progress(stage, "正在校验")
            verification = self.spec["verify"]
            limit = min(deadline, time.monotonic() + verification["timeout_ms"] / 1000)
            probe = verification["probe"]
            with temp.open("rb") as readonly:
                require(
                    os.path.samestat(info, os.fstat(readonly.fileno())),
                    "暂存资源被替换",
                )
                raw = invoke(
                    vector(probe, args, None, readonly.fileno()),
                    (readonly.fileno(),),
                    self.owner.programs[probe["program"]],
                    cancel,
                    limit,
                    True,
                    readonly.fileno(),
                )
                if "same_bytes" in verification:
                    require(
                        verification["same_bytes"] == self.slot["from"],
                        "比对输入不匹配",
                    )
                    if info.st_size != self.stamp[2]:
                        raise OSError("文件长度不同")
                    # 不信任子进程留下的文件偏移。分块比对，避免把大文件读到内存中。
                    block = 256 * 1024
                    for pos in range(0, info.st_size, block):
                        check_time(cancel, limit)
                        size = min(block, info.st_size - pos)
                        data = os.pread(src.fileno(), size, pos)
                        if len(data) != size or data != os.pread(
                            readonly.fileno(), size, pos
                        ):
                            raise OSError("文件内容不同")
            if not verify_json(raw, probe["checks"]):
                raise OSError("探针未能验证结果")
            check_time(cancel, limit)
            check()
            require(fingerprint(temp.lstat()) == fingerprint(info), "暂存结果已变化")
            os.link(temp, self.dest.name, dst_dir_fd=parent, follow_symlinks=False)
        self.owner.output = self.dest
        self.owner.published.append(self.dest)
        slot = self.slot["as"]
        grant = self.owner.grant(self.dest, self.spec["returns"][slot]["resource"])
        if (
            not os.path.samestat(info, self.dest.lstat())
            or self.owner.resources[grant["handle"]][1][:4] != fingerprint(info)[:4]
        ):
            raise OSError("发布的结果已被替换")
        self.owner.bound[grant["handle"]] = self.token
        self.owner.issuers[grant["handle"]] = target
        self.owner.progress(stage, "已验证")
        return Delivery(target, request, {slot: grant}, True)
