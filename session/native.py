"""Linux 本机入口。只在启动器存活期间保存 GAppInfo、图标与目录监视器。"""

import json
import os
import socket
import shutil
from collections import Counter

from gi.repository import Gio, GLib
from language import app_title, tr


# 只用于发现软件中心，不根据用户输入合成包名或安装命令。
CENTERS = {
    "org.gnome.Software.desktop",
    "org.kde.discover.desktop",
    "plasma-discover.desktop",
    "snap-store_snap-store.desktop",
    "io.elementary.appcenter.desktop",
    "pamac-manager.desktop",
    "mintinstall.desktop",
}


def stamp(path):
    s = os.stat(path)
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def describe(info):
    if not isinstance(info, Gio.DesktopAppInfo) or not info.should_show():
        return
    key = info.get_id()
    path = info.get_filename()
    title = info.get_display_name()
    if not all(s and s.strip() and s.isprintable() for s in (key, path, title)):
        return
    if not key.endswith(".desktop") or info.get_is_hidden() or info.get_nodisplay():
        return
    exe = info.get_executable() or ""
    # 仅判断是否与无参数终端启动等价，永不展开或执行 Exec。
    plain = (
        info.get_boolean("Terminal")
        and not info.get_boolean("DBusActivatable")
        and not info.get_string("Path")
        and info.get_commandline() in (exe, exe + " %f", exe + " %F")
    )
    # 同名的独立安装不能借用另一个程序的受管终端。
    name = os.path.basename(exe)
    if os.path.isabs(exe) and os.path.realpath(
        shutil.which(name) or ""
    ) != os.path.realpath(exe):
        name = ""
    return dict(
        id=key,
        title=title,
        source=path,
        exe=name,
        terminal=info.get_boolean("Terminal"),
        plain=plain,
    )


def shortcuts(item):
    """桌面动作只可由本机用户手选。标签用于展示，提交使用原始动作 ID。"""
    info = item.get("info")
    if not info or item.get("action"):
        return []
    return [
        dict(
            item,
            action=key,
            title=info.get_action_name(key) or key,
            managed=False,
            recipe=None,
            detail=item["title"],
        )
        for key in info.list_actions()
        if key
    ]


def discover():
    result = {}
    for info in Gio.AppInfo.get_all():
        try:
            row = describe(info)
            if row:
                result[row["id"]] = (row, info, stamp(row["source"]))
        except (OSError, GLib.Error, UnicodeError):
            continue
    return result


class Desktop:
    def __init__(self):
        # 子程序的标准输出不能写回菜单协议。逻辑键仍从独立的标准输入读取。
        self.socket = socket.socket(fileno=os.dup(1))
        os.dup2(2, 1)
        self.reader = self.socket.makefile("rb")
        self.monitor = Gio.AppInfoMonitor.get()
        self.pending = 0

    def send(self, line):
        self.socket.sendall((line + "\n").encode())

    def request(self, line):
        self.send(line)
        return json.loads(self.reader.readline())

    def watch(self, refresh):
        def changed(*_):
            if not self.pending:
                self.pending = GLib.timeout_add(200, update)

        def update():
            self.pending = 0
            refresh()
            return False

        self.monitor.connect("changed", changed)

    def items(self, recipes):
        apps = discover()
        data = self.request("directory:" + json.dumps([a[0] for a in apps.values()]))
        standalone = set(data["standalone"])
        linked = {}
        others = []
        stores = []
        handler = Gio.AppInfo.get_default_for_uri_scheme("appstream")
        store_id = handler.get_id() if handler else None
        for key, (row, info, version) in apps.items():
            link = data["native"][key]
            item = dict(
                id="desktop:" + key,
                desktop=key,
                title=row["title"],
                kind="native",
                path=row["source"],
                stamp=version,
                info=info,
                missing=[],
                **link,
            )
            if (
                key == store_id
                or key in CENTERS
                or "PackageManager" in (info.get_categories() or "").split(";")
            ):
                stores.append(item)
            if link["recipe"]:
                linked[link["recipe"]] = item
            else:
                others.append(item)

        merged = []
        for recipe in recipes:
            key = recipe["id"]
            if key in standalone or recipe["kind"] == "compose":
                merged.append(recipe.copy())
            elif key in linked:
                item = linked.pop(key)
                if item["managed"] and not recipe["missing"]:
                    item.update(title=app_title(key, recipe["title"]))
                else:
                    item["managed"] = False
                merged.append(item)
        others.extend(linked.values())
        merged.extend(sorted(others, key=lambda i: (i["title"].casefold(), i["id"])))
        counts = Counter(app_title(i["id"], i["title"]) for i in merged)
        for item in merged:
            item["shortcuts"] = shortcuts(item)
            if counts[app_title(item["id"], item["title"])] > 1:
                item["detail"] = item.get("desktop", item["id"])
        # 入口即使在没有软件中心时也能解释缺少的能力。
        merged.append(
            dict(
                id=":software",
                title=tr("获取软件"),
                kind="software",
                stores=stores,
                missing=[],
            )
        )
        return merged

    def open(self, item, display):
        key = item["desktop"]
        try:
            # 重新解析 XDG 优先级，复核同 ID 覆盖、删除、更新、TryExec 与可见性。
            try:
                info = Gio.DesktopAppInfo.new(key)
            except TypeError:  # PyGObject 将构造器返回的 NULL 转为 TypeError。
                return tr("入口已失效，请重新选择")
            row = describe(info)
            if (
                not row
                or row["source"] != item["path"]
                or stamp(item["path"]) != item["stamp"]
                or not self.request("activate:" + item["token"])
            ):
                return tr("入口已失效，请重新选择")
            if item["managed"]:
                self.send("id:" + item["recipe"])
                return
            context = display.get_app_launch_context()
            for variable in (
                "AB_BRIDGE_ROOT",
                "AB_MENU_DIRECTORY",
                "NOTIFY_SOCKET",
                "DESKTOP_STARTUP_ID",
                "XDG_ACTIVATION_TOKEN",
            ):
                context.unsetenv(variable)
            if action := item.get("action"):
                if action not in info.list_actions():
                    return tr("入口已失效，请重新选择")
                # GIO 不返回业务结果，不能显示为操作成功。
                info.launch_action(action, context)
            elif not info.launch([], context):
                return tr("无法打开，请检查权限和依赖")
        except (OSError, GLib.Error, UnicodeError) as error:
            if isinstance(error, FileNotFoundError):
                return tr("入口已失效，请重新选择")
            return tr("无法打开，请检查权限和依赖")
