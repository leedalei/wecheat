"""环境自检、一键初始化（wecheat init）与内置 Agent Skill 安装（兼容 macOS / Windows 独立二进制与源码）。"""
from __future__ import annotations

import os
import pathlib
import platform
import shutil
import subprocess
import sys

try:
    import pwd
except ImportError:
    pwd = None

from .config import (
    DEFAULT_DB_KEYS_FILE,
    DEFAULT_IMAGE_KEY_FILE,
    DEFAULT_KEY_FILE,
    HOME,
    ConfigError,
    find_db_root,
    load_key_material,
)
from .dbkeyscan import has_prebuilt_dbkeys
from .keyscan import find_wechat_pid


def _bundled_skill_path() -> pathlib.Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = pathlib.Path(meipass) / "wecheat" / "assets" / "SKILL.md"
        if p.is_file():
            return p
    return pathlib.Path(__file__).with_name("assets") / "SKILL.md"


BUNDLED_SKILL = _bundled_skill_path()
REPO_SKILL = pathlib.Path(__file__).resolve().parents[1] / "skills" / "wecheat" / "SKILL.md"

AGENT_SKILL_TARGETS = {
    "minimax": HOME / ".minimax" / "skills" / "wecheat" / "SKILL.md",
    "claude": HOME / ".claude" / "skills" / "wecheat" / "SKILL.md",
    "codex": HOME / ".codex" / "skills" / "wecheat" / "SKILL.md",
}


def _chown_user(path: pathlib.Path):
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and pwd is not None and hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            pw = pwd.getpwnam(sudo_user)
            for p in (path.parent.parent, path.parent, path):
                if p.exists():
                    os.chown(str(p), pw.pw_uid, pw.pw_gid)
        except Exception:
            pass


def check_sip_status() -> dict:
    if platform.system() != "Darwin":
        return {"supported": False, "disabled": None, "raw": "not-required"}
    exe = shutil.which("csrutil") or "/usr/bin/csrutil"
    if not pathlib.Path(exe).exists():
        return {"supported": True, "disabled": None, "raw": "csrutil not found"}
    try:
        proc = subprocess.run([exe, "status"], capture_output=True, text=True, timeout=5)
        raw = (proc.stdout or proc.stderr or "").strip()
        lower = raw.lower()
        if "disabled" in lower:
            return {"supported": True, "disabled": True, "raw": raw}
        if "enabled" in lower:
            return {"supported": True, "disabled": False, "raw": raw}
        return {"supported": True, "disabled": None, "raw": raw}
    except Exception as exc:
        return {"supported": True, "disabled": None, "raw": str(exc)[:120]}


def read_bundled_skill() -> str:
    for p in (_bundled_skill_path(), REPO_SKILL):
        if p.is_file():
            return p.read_text(encoding="utf-8")
    raise RuntimeError("未找到内置 SKILL.md 资源文件")


def detect_installed_skills() -> dict:
    return {name: path.is_file() for name, path in AGENT_SKILL_TARGETS.items()}


def install_skills(target: str = "auto") -> list:
    """将内置 SKILL.md 安装到本机 Agent 技能目录（无需源码仓库）。"""
    content = read_bundled_skill()
    if target == "all":
        chosen = list(AGENT_SKILL_TARGETS.keys())
    elif target == "auto":
        chosen = [k for k, p in AGENT_SKILL_TARGETS.items() if p.parents[2].is_dir()]
        if not chosen:
            chosen = ["minimax", "claude", "codex"]
    elif target in AGENT_SKILL_TARGETS:
        chosen = [target]
    else:
        raise ValueError("未知目标：" + target + "（可选 auto / all / minimax / claude / codex）")

    installed = []
    for name in chosen:
        dest = AGENT_SKILL_TARGETS[name]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink():
            dest.unlink()
        dest.write_text(content, encoding="utf-8")
        _chown_user(dest)
        installed.append({"agent": name, "path": str(dest)})
    return installed


def diagnose_environment() -> dict:
    """只读体检：供 wecheat --json init --check 与 Agent 自动判断下一步使用。"""
    os_name = platform.system()
    sip = check_sip_status()
    pid = find_wechat_pid() if os_name in ("Darwin", "Windows") else None
    try:
        db_root = str(find_db_root())
    except ConfigError:
        db_root = ""

    db_key_ready = False
    db_key_source = ""
    try:
        km = load_key_material()
        if km.get("passphrase"):
            db_key_ready = True
            db_key_source = "passphrase"
        elif km.get("raw_keys"):
            db_key_ready = True
            db_key_source = "db-keys(" + str(len(km["raw_keys"])) + ")"
    except ConfigError:
        pass

    image_key_ready = DEFAULT_IMAGE_KEY_FILE.is_file()
    prebuilt = has_prebuilt_dbkeys() if os_name == "Darwin" else True
    clang_path = shutil.which("clang") or ""
    need_clang = (os_name == "Darwin") and (not prebuilt) and (not db_key_ready)
    skills = detect_installed_skills()

    init_cmd = "wecheat init" if os_name == "Windows" else "sudo wecheat init"
    img_cmd = "wecheat image-key" if os_name == "Windows" else "sudo wecheat image-key"

    next_steps = []
    if sip.get("supported") and sip.get("disabled") is False:
        next_steps.append("在 macOS 恢复模式终端执行 csrutil disable 并重启电脑（前置条件）")
    if not db_root:
        next_steps.append("启动电脑版微信 4.x 并登录同步本地聊天记录")
    elif not pid and not db_key_ready:
        next_steps.append("启动并登录电脑版微信 4.x（初始化需要微信处于运行状态）")
    if need_clang and not clang_path:
        next_steps.append("安装 Xcode Command Line Tools：xcode-select --install")
    if not db_key_ready:
        next_steps.append("在本机终端运行 " + init_cmd + " 完成初始化")
    if not image_key_ready:
        next_steps.append("（可选）运行 " + img_cmd + " 启用图片浏览与导出")
    if not any(skills.values()):
        next_steps.append("（可选）运行 wecheat install-skill 安装 AI Agent Skill")

    ready = bool(db_root and db_key_ready)
    return {
        "os": os_name,
        "arch": platform.machine(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "python": sys.version.split()[0],
        "prebuilt_scanner": prebuilt,
        "clang": clang_path,
        "sip": sip,
        "wechat_pid": pid,
        "db_root": db_root,
        "db_key_ready": db_key_ready,
        "db_key_source": db_key_source,
        "key_files": {
            "passphrase": DEFAULT_KEY_FILE.is_file(),
            "db_keys": DEFAULT_DB_KEYS_FILE.is_file(),
            "image_key": image_key_ready,
        },
        "image_key_ready": image_key_ready,
        "skills_installed": skills,
        "ready": ready,
        "next_steps": next_steps,
    }
