"""wecheat：只读微信聊天记录工具（CLI / TUI / Agent Skill）。"""

import sys

__version__ = "0.1.0"


def _ensure_utf8():
    """Windows 控制台默认编码（如 cp1252）无法输出中文，这里统一改成 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_ensure_utf8()
