"""桌面受信任的能力目录。只有宿主可以注册适配器、选择实例和发放一次性确认。"""

from dataclasses import dataclass, field
from copy import deepcopy
import secrets
import time

from ab_de_values import accepts, normalize, require, resolve


@dataclass(frozen=True)
class Target:
    device: str
    session: str
    definition: str
    instance: str
    generation: int
    remote: bool = False


@dataclass
class Reading:
    target: Target
    revision: int
    sampled: float
    values: dict
    missing: dict = field(default_factory=dict)


@dataclass
class Delivery:
    target: Target
    request: str
    outputs: dict = field(default_factory=dict)
    verified: bool = False


def same(a, b):
    return type(a) is type(b) and a == b


class Broker:
    def __init__(self, authorize, ttl=0.1):
        self.authorize = authorize
        self.ttl = ttl
        self.registry = {}
        self.cache = {}
        self.pending = {}
        self.epoch = 0

    def invalidate(self):
        # 焦点、适配器、设备或连接变化时，撤销所有未执行的计划。
        self.epoch += 1
        self.cache.clear()
        self.pending.clear()

    def register(self, target, adapters):
        self.invalidate()
        self.registry[target] = dict(adapters)

    def disconnect(self, target):
        self.invalidate()
        self.registry.pop(target, None)

    def adapter(self, target, key):
        adapter = self.registry.get(target, {}).get(key)
        require(adapter is not None, "缺少已授权的目标适配器")
        return adapter

    def read(self, node, target, keys, fresh=False, deadline=None):
        require(
            target.definition == node["id"] and target in self.registry, "实例不可用"
        )
        grouped = {}
        values, missing = {}, {}
        for name in keys:
            t = node["state"][name]
            grouped.setdefault(t["provider"], {})[name] = t
        for provider, fields in grouped.items():
            names = tuple(sorted({t["field"] for t in fields.values()}))
            cache_key = (target, node["revision"], provider, names)
            try:
                adapter = self.adapter(target, provider)
                sample = self.cache.get(cache_key)
                start = time.monotonic()
                if (
                    fresh
                    or not sample
                    or start - sample.sampled >= self.ttl
                    or sample.revision != adapter.revision
                ):
                    sample = adapter.read(target, names, deadline)
                    now = time.monotonic()
                    require(
                        sample.target == target
                        and sample.revision == adapter.revision
                        and start <= sample.sampled <= now
                        and now - sample.sampled <= self.ttl,
                        "过期或目标不符",
                    )
                    require(self.adapter(target, provider) is adapter, "适配器已变化")
                    self.cache[cache_key] = sample
                for name, t in fields.items():
                    k = t["field"]
                    v = sample.values.get(k)
                    if k not in sample.missing and accepts(t, v):
                        values[name] = v
                    else:
                        missing[name] = sample.missing.get(k, "未知或类型错误")
            except TimeoutError:
                self.cache.pop(cache_key, None)
                if deadline is not None:
                    raise
                missing.update({name: "读取超时" for name in fields})
            except (ValueError, OSError, KeyError, AttributeError):
                self.cache.pop(cache_key, None)
                missing.update({name: "状态不可用" for name in fields})
        return values, missing

    def propose(self, node, args, selected, source):
        require(source in ("manual", "agent"), "入口无效")
        args = normalize(node["spec"]["parameters"], args)
        targets = {}
        budget = 32

        def visit(step, depth):
            nonlocal budget
            budget -= 1
            require(budget >= 0 and depth < 8, "计划过大")
            spec = step["spec"]
            require(
                (depth == 0 or spec.get("composable"))
                and (source != "agent" or spec.get("agent")),
                "未公开",
            )
            target = selected.get(step["id"])
            require(
                isinstance(target, Target)
                and target.definition == step["id"]
                and target in self.registry,
                "目标缺失或不唯一",
            )
            targets[step["id"]] = target
            run = spec["run"]
            if run["type"] == "call":
                self.adapter(target, run["executor"])
            else:
                require(len(run["steps"]) == len(step["children"]), "组合不完整")
                for child in step["children"]:
                    visit(child, depth + 1)

        visit(node, 0)
        # 第一版组合限定在同一设备、会话和连接侧。远端执行器仍需在目标端重新鉴权。
        require(
            len({(t.device, t.session, t.remote) for t in targets.values()}) == 1,
            "禁止跨作用域跳转",
        )

        # 用到的状态参数也属于授权内容，避免预览后重新取值导致实际参数漂移。
        def pin(step):
            keys = {
                v["state"]
                for child in step["spec"]["run"].get("steps", [])
                for v in child["args"].values()
                if type(v) is dict and "state" in v
            }
            if keys:
                values, errors = self.read(
                    step, targets[step["id"]], keys, True, time.monotonic() + 1
                )
                require(not errors, "引用状态不可用")
                step["pinned"] = values
            for child in step["children"]:
                pin(child)

        node = deepcopy(node)
        pin(node)
        token = secrets.token_hex(16)
        self.pending[token] = (
            self.epoch,
            node,
            deepcopy(args),
            targets,
            source,
            time.monotonic() + 60,
        )
        return token

    def execute(self, token, cancel, timeout=120):
        receipt = {
            "request": token,
            "status": "rejected",
            "delivered": False,
            "steps": [],
        }
        item = self.pending.pop(token, None)
        if not item:
            return receipt
        epoch, root, args, targets, source, expires = item
        start = time.monotonic()
        if start >= expires:
            return receipt
        end = start + min(timeout, 120)

        def guard():
            if cancel.is_set():
                raise InterruptedError()
            if time.monotonic() >= end:
                raise TimeoutError()
            require(epoch == self.epoch, "目标已变化")

        def visit(node, args):
            guard()
            spec = node["spec"]
            target = targets[node["id"]]
            args = normalize(spec["parameters"], args)
            run = spec["run"]
            verify = spec.get("verify", {})
            keys = set(spec["when"])
            if "field" in verify:
                keys.add(verify["field"])
            for step in run.get("steps", []):
                keys.update(
                    v["state"]
                    for v in step["args"].values()
                    if type(v) is dict and "state" in v
                )
            require(
                self.authorize(source, target, node["action"], args, run), "权限不足"
            )
            state, missing = self.read(node, target, keys, True, end)
            require(
                not missing and all(same(state[k], v) for k, v in spec["when"].items()),
                "前提未知或已变化",
            )
            guard()
            require(
                all(same(state.get(k), v) for k, v in node.get("pinned", {}).items()),
                "引用状态已变化",
            )
            if run["type"] == "sequence":
                results = []
                names = {s["id"]: i for i, s in enumerate(run["steps"]) if "id" in s}
                for step, child in zip(run["steps"], node["children"]):
                    guard()
                    if results:
                        current, errors = self.read(node, target, keys, True, end)
                        require(
                            not errors
                            and current == state
                            and self.authorize(
                                source, target, node["action"], args, run
                            ),
                            "组合前提已变化",
                        )
                    bound = {
                        k: resolve(v, args, state, results)
                        for k, v in step["args"].items()
                    }
                    for k, ref in step["args"].items():
                        if type(ref) is not dict or "step" not in ref:
                            continue
                        prev = node["children"][ref["step"]]
                        declared = prev["spec"]["returns"][ref["field"]]
                        needed = child["spec"]["parameters"][k]
                        if (
                            needed.get("resource") == "file"
                            and declared.get("resource") != "file"
                        ):
                            require(
                                declared.get("carrier") == "file" and not target.remote,
                                "不能转换资源",
                            )
                            producer = self.adapter(
                                targets[prev["id"]], prev["spec"]["run"]["executor"]
                            )
                            require(
                                hasattr(producer, "file_view")
                                and producer
                                is self.adapter(
                                    targets[child["id"]],
                                    child["spec"]["run"]["executor"],
                                ),
                                "跨执行器资源",
                            )
                            bound[k] = producer.file_view(
                                bound[k],
                                token,
                                targets[prev["id"]],
                                targets[child["id"]],
                            )
                    output = visit(child, bound)
                    if output is None:
                        return None
                    results.append(output)
                returns = spec.get("returns", {})
                projected = {}
                for name, t in returns.items():
                    if "from" in t:
                        step, key = t["from"]
                        projected[name] = results[names[step]][key]
                    else:
                        projected[name] = results[-1][name]
                return normalize(returns, projected)
            adapter = self.adapter(target, run["executor"])
            if hasattr(adapter, "bind"):
                adapter = adapter.bind(node, token)
            # 适配器检查具体方法、参数、资源作用域及目标端授权。验证前绝不调用执行函数。
            adapter.check(target, run["method"], args, source)
            guard()
            entry = {
                "id": node["id"],
                "action": node["action"],
                "delivered": False,
                "verification": "unknown",
            }
            receipt["steps"].append(entry)
            if "field" in verify:
                expected = resolve(verify["equals"], args, {}, [])
                if same(state[verify["field"]], expected):
                    entry["verification"] = "already_satisfied"
                    return {} if not spec["returns"] else None
            request = token + "-" + str(len(receipt["steps"]))
            guard()
            entry["delivered"] = None
            self.cache.clear()
            delivery = adapter.execute(
                target, run["method"], args, request, cancel, end
            )
            require(
                delivery.target == target and delivery.request == request, "回执不匹配"
            )
            entry["delivered"] = True
            receipt["delivered"] = True
            guard()
            if not verify:
                return None
            limit = min(end, time.monotonic() + verify["timeout_ms"] / 1000)
            if "field" in verify:
                field = verify["field"]
                actual, errors = self.read(node, target, [field], True, limit)
                if time.monotonic() >= limit:
                    raise TimeoutError()
                if errors:
                    return None
                if not same(actual[field], expected):
                    entry["verification"] = "mismatch"
                    return None
            elif delivery.verified is not True:
                return None
            guard()
            output = normalize(spec["returns"], delivery.outputs)
            entry["verification"] = "verified"
            entry["outputs"] = deepcopy(output)
            return output

        try:
            result = visit(root, args)
            if result is not None:
                receipt["outputs"] = result
                receipt["status"] = (
                    "verified" if receipt["delivered"] else "already_satisfied"
                )
            elif receipt["steps"][-1]["verification"] == "mismatch":
                receipt["status"] = "failed"
            else:
                receipt["status"] = (
                    "unknown" if not receipt["delivered"] else "delivered"
                )
        except InterruptedError:
            receipt["status"] = "cancelled"
        except TimeoutError:
            receipt["status"] = "timeout"
        except (ValueError, KeyError, TypeError):
            if (
                receipt["steps"]
                and receipt["steps"][-1]["verification"] == "unknown"
                and receipt["steps"][-1]["delivered"] is not False
            ):
                receipt["status"] = "unknown"
        except FileExistsError:
            receipt.update(status="failed", reason="同名文件已存在，未覆盖")
        except PermissionError:
            receipt.update(status="failed", reason="无法读写所选目录，请检查权限")
        except OSError:
            receipt["status"] = "failed"
        if not receipt["delivered"] and any(
            s["delivered"] is None for s in receipt["steps"]
        ):
            receipt["delivered"] = None
        return receipt
