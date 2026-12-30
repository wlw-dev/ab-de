"""AB 桌面语言只影响显示。窗口进程按需加载，切换时不修改宿主 locale。"""

import os
from pathlib import Path
import tempfile


def preference():
    root = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(root) / "ab-de" / "language"


def read():
    try:
        with preference().open("rb") as file:
            if file.read(16) in (b"en", b"en\n"):
                return "en"
    except OSError:
        pass
    return "zh"


_language = read()


def current():
    return _language


def save(code):
    global _language
    if code not in ("zh", "en"):
        raise ValueError(code)
    path = preference()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        try:
            file.write((code + "\n").encode("ascii"))
            file.flush()
            os.replace(file.name, path)
        finally:
            Path(file.name).unlink(missing_ok=True)
    _language = code


def tr(text):
    """只传入界面文案。插值、文件名和用户输入保留原文。"""
    if _language == "en":
        from english import MESSAGES

        return MESSAGES.get(text, text)
    return text


def app_title(identifier, title):
    """用户新建应用可以与系统文案同名，不能拿显示名做应用标识。"""
    if identifier in {
        "terminal",
        "monitor",
        "files",
        "editor",
        "vim",
        "settings",
        "compressor",
        "copy",
    }:
        return tr(title)
    return title
