"""系统设置的 Linux 适配。网络只走普通用户权限，录音检查不发网络请求。"""

from language import tr
import asyncio
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import threading
from array import array

from providers import Problem, recognize
from voice import capture, microphone


def _read(path):
    try:
        with path.open(encoding="utf-8") as source:
            return source.read(4096).strip("\0 \r\n")
    except (OSError, UnicodeError):
        return ""


def _memory(path):
    try:
        fields = {}
        for line in _read(path).splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                fields[key] = int(value.split()[0]) * 1024
        total, available = fields["MemTotal"], fields["MemAvailable"]
        if total > 0 and 0 <= available <= total:
            return available, total
    except (ValueError, KeyError, IndexError):
        pass
    return None


def _processor():
    try:
        # 沿用 C locale，避免把架构或厂商编号误当作 CPU 型号。
        for line in run("lscpu", timeout=2).splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "Model name" and value.strip():
                return value.strip()
    except Problem:
        pass
    return platform.machine()


def system_info(root=Path("/")):
    """按需采样。缺少某个接口时只省略对应读数，不读取序列号或网络标识。"""
    model = (
        _read(root / "proc/device-tree/model")
        or _read(root / "sys/class/dmi/id/product_name")
        or _read(root / "sys/devices/soc0/machine")
    )
    try:
        distro = platform.freedesktop_os_release().get("PRETTY_NAME")
    except (AttributeError, OSError, ValueError):
        distro = None
    try:
        disk = shutil.disk_usage(Path.home())
        storage = (disk.free, disk.total) if disk.total else None
    except OSError:
        storage = None
    try:
        minutes = int(float(_read(root / "proc/uptime").split()[0]) // 60)
    except (ValueError, IndexError, OverflowError):
        minutes = None
    batteries = []
    for supply in (root / "sys/class/power_supply").glob("*"):
        if _read(supply / "type") != "Battery" or _read(supply / "scope") == "Device":
            continue
        value = _read(supply / "capacity")
        if len(value) <= 3 and value.isdecimal() and int(value) <= 100:
            batteries.append(int(value))
    return dict(
        model=model,
        version=os.getenv("AB_DE_VERSION"),
        os=distro or platform.system(),
        kernel=platform.release(),
        arch=platform.machine(),
        cpu=_processor(),
        cpus=os.cpu_count(),
        memory=_memory(root / "proc/meminfo"),
        storage=storage,
        batteries=batteries,
        minutes=minutes,
    )


def run(*args, timeout=4):
    try:
        return subprocess.check_output(
            args,
            text=True,
            timeout=timeout,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            env=dict(os.environ, LC_ALL="C"),
        ).strip()
    except (OSError, subprocess.SubprocessError):
        raise Problem(tr("系统服务未响应或权限不足")) from None


def route():
    for family in ("-4", "-6"):
        try:
            items = json.loads(run("ip", "-j", family, "route", "show", "default"))
            for item in items:
                if item.get("dev") and "linkdown" not in item.get("flags", []):
                    return item["dev"]
        except (ValueError, Problem):
            return tr("未知")
    return tr("无默认路由")


def network():
    data = dict(route=route(), wifi=False, interface="", connection="", reason="")
    if not shutil.which("nmcli"):
        data["reason"] = tr("系统未提供 NetworkManager 无线控制接口")
        return data
    try:
        devices = run(
            "nmcli", "-t", "-e", "no", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"
        )
        wifi = [
            r.split(":", 3)
            for r in devices.splitlines()
            if r.split(":")[1:2] == ["wifi"]
        ]
        data["wifi"] = run("nmcli", "radio", "wifi") == "enabled"
        if wifi:
            name, _, state, connection = next(
                (w for w in wifi if w[2] == "connected"), wifi[0]
            )
            data.update(
                interface=name, connection=connection if state == "connected" else ""
            )
        permissions = run(
            "nmcli", "-t", "-f", "PERMISSION,VALUE", "general", "permissions"
        )
        if not wifi:
            data["reason"] = tr("未检测到可管理的 Wi-Fi 设备")
        elif run("nmcli", "-t", "-f", "WIFI-HW", "general", "status") == "disabled":
            data["reason"] = tr("无线设备已被硬件禁用")
        elif (
            "org.freedesktop.NetworkManager.enable-disable-wifi:yes"
            not in permissions.splitlines()
        ):
            data["reason"] = tr("当前用户没有切换无线电的权限")
        data["reconnect"] = (
            "org.freedesktop.NetworkManager.network-control:yes"
            in permissions.splitlines()
        )
        if (
            data["wifi"]
            and data["interface"]
            and not data["connection"]
            and data["reconnect"]
        ):
            data["profiles"] = profiles()
    except Problem as exc:
        data["reason"] = str(exc)
    return data


def profiles():
    # 只列出系统已保存的无线配置，避免按列表顺序自动加入其他网络。
    saved = run("nmcli", "-t", "-e", "no", "-f", "UUID,TYPE,NAME", "connection", "show")
    result = {}
    for row in saved.splitlines():
        fields = row.split(":", 2)
        if len(fields) == 3 and fields[1] in ("802-11-wireless", "wifi"):
            result[fields[0]] = fields[2]
    return result


def wireless(action):
    data = network()
    if isinstance(action, tuple):
        chosen, name = action
        if (
            not data.get("reconnect")
            or not data["wifi"]
            or not data["interface"]
            or data["connection"]
        ):
            raise Problem(tr("当前不能重新连接 Wi-Fi"))
        if profiles().get(chosen) != name:
            raise Problem(tr("网络配置已更改，请刷新"))
        run(
            "nmcli",
            "-w",
            "12",
            "connection",
            "up",
            "uuid",
            chosen,
            "ifname",
            data["interface"],
            timeout=15,
        )
    elif action in ("on", "off") and not data["reason"]:
        run("nmcli", "radio", "wifi", action)
    else:
        raise Problem(data["reason"] or tr("不支持此操作"))
    return network()


def input_name():
    try:
        return microphone(describe=True)[1]
    except Problem:
        raise
    except FileNotFoundError:
        raise Problem(tr("未安装 PipeWire 工具")) from None
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        raise Problem(tr("无法访问 PipeWire，请检查音频服务和录音权限")) from None


def level(stop, callback):
    timer = threading.Timer(5, stop.set)
    timer.start()
    try:

        def sample(chunk):
            samples = array("h", chunk[: len(chunk) // 2 * 2])
            callback(max(map(abs, samples), default=0) / 32768)

        capture(stop, None, meter=sample)
    finally:
        timer.cancel()
    return tr("本地检查已结束，未保存或上传音频")


def check_voice(cfg):
    return asyncio.run(
        recognize(
            bytes(16000),
            cfg["doubao"],
            cfg["resource"],
            test=True,
            partial=(lambda *_: None) if cfg["stream"] else None,
        )
    )
