"""受管安装。只有显式安装读取软件源。桌面只读取已激活的一代。"""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HOME = Path(
    os.getenv("AB_DE_DATA") or os.getenv("AB_DE_HOME") or Path.home() / ".local/share/ab-de"
).resolve()
HOST = Path(os.environ["AB_INSTALL_HOST"])
CURRENT = HOME / "current"
VERSIONS = HOME / "versions"
NAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"


def check(cond, why):
    if not cond:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def inspect(path):
    return json.loads(subprocess.check_output([HOST, "--inspect", path]))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("源不允许重定向")


def download(source, name):
    check(re.fullmatch(NAME, name), "制品名越界")
    url = urllib.parse.urlsplit(source["url"])
    check(
        (
            url.scheme == "https"
            or (url.scheme == "http" and url.hostname == "127.0.0.1")
        )
        and url.hostname
        and not url.username
        and not url.password
        and not url.query
        and not url.fragment,
        "需要可信 HTTPS 源",
    )
    with urllib.request.build_opener(NoRedirect).open(
        source["url"].rstrip("/") + "/" + name, timeout=8
    ) as resp:
        data = resp.read(262145)
        check(0 < len(data) <= 262144, "下载超过上限或为空")
        return data


def fetch_index(source):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "key").write_text(source["public_key"])
        raw = download(source, "index.json")
        (root / "index").write_bytes(raw)
        (root / "sig").write_bytes(download(source, "index.sig"))
        subprocess.run(
            [
                "/usr/bin/openssl",
                "pkeyutl",
                "-verify",
                "-pubin",
                "-inkey",
                "key",
                "-rawin",
                "-in",
                "index",
                "-sigfile",
                "sig",
            ],
            cwd=root,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        index = json.loads(raw)
        check(
            int(time.time()) < index["expires"] and index["format"] == 1,
            "索引过期或不兼容",
        )
        return index["packages"]


def validate(pkg, dep):
    check(
        pkg["protocol"] == dep["protocol"] == "ab.bridge@1"
        and pkg["id"] == dep["id"]
        and pkg["version"] == dep["version"]
        and type(pkg["capabilities"]) is list
        and type(pkg["fields"]) is list
        and set(dep["capabilities"]) <= set(pkg["capabilities"]),
        "协议或能力不兼容",
    )
    check(
        pkg["transport"] in ("pull", "rpc")
        and re.fullmatch(NAME, pkg["program"])
        and re.fullmatch(NAME, pkg["file"])
        and re.fullmatch("[a-f0-9]{64}", pkg["sha256"])
        and all(re.fullmatch(NAME, x) for x in pkg["fields"] + pkg["capabilities"])
        and type(pkg["args"]) is list
        and 0 < len(pkg["args"]) <= 8
        and any(x == "{file}" or "$AB_BRIDGE_FILE" in x for x in pkg["args"])
        and all(type(x) is str and x.isprintable() for x in pkg["args"]),
        "组件配置或路径无效",
    )
    program = Path("/usr/bin") / pkg["program"]
    check(
        program.is_file() and os.access(program, os.X_OK),
        f"请用系统包管理器安装 {pkg['program']}",
    )
    return program.resolve(strict=True)


def activate(path):
    link = HOME / (".next-" + str(os.getpid()))
    try:
        link.symlink_to(path)
        os.replace(link, CURRENT)
    finally:
        link.unlink(missing_ok=True)


def confirm(changes):
    # JSON 转义所有控制符。用户可以检查真正将被授权的描述和插件。
    print(
        "安装计划（仅 AB 新会话）。插件拥有应用进程的全部用户权限，可读写文件及访问网络。"
        "允许所列命令、集成参数、手动操作与列出的助手提议，执行前仍须通过桌面检查。"
    )
    print(json.dumps(changes, ensure_ascii=False, indent=2))
    check(input("确认本次安装？输入 yes 继续  ") == "yes", "已取消")


def apply(args):
    old = CURRENT.resolve(strict=True) if CURRENT.is_symlink() else None
    previous = read(old / "policy.json") if old else {"apps": {}, "packages": {}}
    if args.derived:
        check(
            old
            and old == args.base
            and len(args.files) == 1
            and not args.source
            and not args.remove
            and not args.rollback,
            "受管版本已切换",
        )
    if args.rollback:
        dest = Path(previous.get("previous", ""))
        check(
            dest.parent == VERSIONS and dest.is_dir() and not dest.is_symlink(),
            "没有可回滚版本",
        )
        policy = read(dest / "policy.json")
        for name, pkg in policy["packages"].items():
            check(
                sha((dest / "code" / name).read_bytes()) == pkg["sha256"]
                and sha((dest / "bin" / pkg["program"]).read_bytes()) == pkg["wrapper"],
                "旧组件已变化",
            )
        for name, entry in policy["apps"].items():
            check(Path(entry["file"]).suffix == ".abr", "只能回滚到 .abr 版本")
            check(
                sha((dest / "apps" / entry["file"]).read_bytes()) == entry["digest"],
                "旧描述已变化",
            )
        confirm(
            {
                "恢复": policy,
                "代码": {
                    k: (dest / "code" / k).read_text() for k in policy["packages"]
                },
            }
        )
        activate(dest)
        return
    stage = Path(tempfile.mkdtemp(dir=VERSIONS))
    try:
        for folder in ["apps", "bin", "code"]:
            (stage / folder).mkdir()
        apps = {}
        packages = {}
        changes = []
        incoming = {}
        for path in args.files:
            check(
                path.suffix == ".abr"
                and path.is_file()
                and path.stat().st_size <= 65536
                and re.fullmatch(NAME, path.name),
                "需要普通 .abr 文件",
            )
            data = path.read_bytes()
            info = inspect(path)
            check(
                info["digest"] == sha(data) and info["id"] not in incoming,
                "描述重复或已变化",
            )
            if args.derived:
                check(
                    info["digest"] == args.derived
                    and info["id"] not in previous["apps"]
                    and not info["bridges"]
                    and not info["commands"],
                    "草稿已变化",
                )
            incoming[info["id"]] = (path.name, data)
        if args.remove:
            check(args.remove in previous["apps"], "未安装该描述")
        for name, entry in previous["apps"].items():
            if name == args.remove or name in incoming:
                continue
            path = old / "apps" / entry["file"]
            data = path.read_bytes()
            check(sha(data) == entry["digest"], "现有描述已变化")
            incoming[name] = (path.name, data)
        for name, (file, data) in incoming.items():
            path = stage / "apps" / file
            check(not path.exists(), "文件名冲突")
            path.write_bytes(data)
            item = inspect(path)
            item["file"] = file
            apps[name] = item
            if previous["apps"].get(name) != item:
                missing = [cmd for cmd in item["requires"] if not shutil.which(cmd)]
                changes.append(
                    {
                        "描述": data.decode(),
                        "摘要": item["digest"],
                        "允许在原终端启动": item["commands"],
                        "需由系统包管理器提供": missing,
                    }
                )
        deps = json.loads(
            subprocess.check_output([HOST, "--check-dir", stage / "apps"])
        )
        source = read(args.source) if args.source else previous.get("source")
        if source != previous.get("source"):
            changes.append({"信任源": source})
        index = None
        for name, refs in deps.items():
            check(source, "未配置信任源，请选择由管理员提供的源公钥文件")
            dep = refs[0]
            cached = previous["packages"].get(name)
            if (
                cached
                and source == previous["source"]
                and cached["version"] == dep["version"]
            ):
                pkg = cached
                data = (old / "code" / name).read_bytes()
            else:
                check(not args.derived, "创建应用不能下载或更新组件")
                if index is None:
                    index = fetch_index(source)
                matches = [
                    x
                    for x in index
                    if x["id"] == name and x["version"] == dep["version"]
                ]
                check(len(matches) == 1, "缺少唯一兼容组件")
                pkg = matches[0]
                validate(pkg, dep)
                data = download(source, pkg["file"])
                changes.append(
                    {"来源": source["url"], "组件": pkg, "代码": data.decode()}
                )
            check(sha(data) == pkg["sha256"], "组件完整性校验失败")
            if any(e["program"] == pkg["program"] for e in packages.values()):
                raise ValueError("重复入口")
            for ref in refs:
                program = validate(pkg, ref)
            check(
                all(e["executable"] != str(program) for e in packages.values()),
                "可执行文件身份冲突",
            )
            script = stage / "code" / name
            script.write_bytes(data)
            wrapper = stage / "bin" / pkg["program"]
            check(not wrapper.exists(), "集成入口冲突")
            # 只有固定启动模板，无 post-install 或描述提供的 Shell 片段。
            wrapper.write_text(
                "#!/bin/sh\nexport AB_BRIDGE_FILE="
                + shlex.quote(str(script))
                + "\nexec "
                + shlex.join(
                    [
                        str(program),
                        *[s.replace("{file}", str(script)) for s in pkg["args"]],
                    ]
                )
                + ' "$@"\n'
            )
            wrapper.chmod(0o700)
            packages[name] = dict(
                pkg, executable=str(program), wrapper=sha(wrapper.read_bytes())
            )
        if not changes and not args.remove:
            print("当前版本已安装")
            return
        if args.derived:
            check(
                len(changes) == 1
                and changes[0].get("摘要") == args.derived
                and not changes[0]["需由系统包管理器提供"],
                "存在未预览的变更",
            )
            approved = old / "approved.sha256"
            check(
                not approved.is_symlink()
                and not approved.stat().st_mode & 0o022
                and approved.stat().st_uid in (0, os.geteuid())
                and set(approved.read_text().splitlines())
                == {v["digest"] for v in previous["apps"].values()},
                "授权已变化，请重新检查受管目录",
            )
        if changes:
            confirm(changes)
        policy = {
            "apps": apps,
            "packages": packages,
            "source": source,
            "previous": str(old or ""),
        }
        (stage / "policy.json").write_text(json.dumps(policy))
        (stage / "approved.sha256").write_text(
            "".join(a["digest"] + "\n" for a in apps.values())
        )
        activate(stage)
    finally:
        if CURRENT.resolve() != stage:
            shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--base", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--derived", help=argparse.SUPPRESS)
    parser.add_argument("--remove")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    check(
        sum(map(bool, [args.files, args.remove, args.rollback])) == 1,
        "请选择安装、移除或回滚",
    )
    os.umask(0o077)
    VERSIONS.mkdir(parents=True, exist_ok=True)
    with (HOME / ".install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if args.derived else 0))
        apply(args)
    print("已激活。请重新进入桌面，新会话握手后启用能力。")


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        EOFError,
        subprocess.SubprocessError,
    ) as e:
        sys.exit(f"未激活 {e}")
