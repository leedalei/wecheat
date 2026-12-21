"""路径与密钥发现（兼容 macOS 与 Windows）。本模块不写任何文件。"""
from __future__ import annotations

import json
import os
import pathlib
import platform

try:
    import pwd
except ImportError:
    pwd = None


def real_home() -> pathlib.Path:
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and pwd is not None and hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            return pathlib.Path(pwd.getpwnam(sudo_user).pw_dir)
        except KeyError:
            pass
    return pathlib.Path.home()


HOME = real_home()
KEY_ENV = "WECHEAT_KEY"
KEY_FILE_ENV = "WECHEAT_KEY_FILE"
DB_KEYS_FILE_ENV = "WECHEAT_DB_KEYS_FILE"
IMAGE_KEY_FILE_ENV = "WECHEAT_IMAGE_KEY_FILE"
DB_ROOT_ENV = "WECHEAT_DB_ROOT"
DEFAULT_KEY_FILE = HOME / ".config" / "wecheat" / "key"
DEFAULT_DB_KEYS_FILE = HOME / ".config" / "wecheat" / "db-keys.json"
DEFAULT_IMAGE_KEY_FILE = HOME / ".config" / "wecheat" / "image-key.json"
XWECHAT_FILES = HOME / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"


class ConfigError(RuntimeError):
    pass


def _is_hex(text: str, length: int) -> bool:
    return len(text) == length and all(c in "0123456789abcdefABCDEF" for c in text)


def _candidate_xwechat_roots() -> list:
    roots = []
    if platform.system() == "Windows":
        # 读取注册表中微信自定义文件目录
        try:
            import winreg

            for subkey in (r"Software\Tencent\Weixin", r"Software\Tencent\WeChat"):
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, "FileSavePath")
                        if isinstance(val, str) and val.strip() and val.strip().lower() != "mydocument:":
                            base = pathlib.Path(val.strip())
                            roots.append(base / "xwechat_files")
                            roots.append(base)
                except OSError:
                    continue
        except ImportError:
            pass
        docs = HOME / "Documents"
        roots.extend([
            docs / "xwechat_files",
            docs / "WeChat Files" / "xwechat_files",
            pathlib.Path("D:/xwechat_files"),
            pathlib.Path("D:/WeChat Files/xwechat_files"),
        ])
    else:
        roots.append(XWECHAT_FILES)
    seen = []
    for r in roots:
        if r not in seen:
            seen.append(r)
    return seen


def load_passphrase() -> bytes:
    raw = os.environ.get(KEY_ENV, "").strip()
    if not raw:
        path = pathlib.Path(os.environ.get(KEY_FILE_ENV, str(DEFAULT_KEY_FILE))).expanduser()
        if not path.is_file():
            hint = "wecheat init" if platform.system() == "Windows" else "sudo wecheat init"
            raise ConfigError(
                "未找到数据库密钥：请运行 "
                + hint
                + " 初始化，或设置环境变量 "
                + KEY_ENV
                + " / 创建 "
                + str(path)
            )
        raw = path.read_text(encoding="utf-8").strip()
    if not _is_hex(raw, 64):
        raise ConfigError("密钥必须是 64 位十六进制（32 字节主口令）")
    return bytes.fromhex(raw)


def load_db_keys() -> dict:
    """加载按库 salt 索引的原始密钥表。"""
    path = pathlib.Path(os.environ.get(DB_KEYS_FILE_ENV, str(DEFAULT_DB_KEYS_FILE))).expanduser()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    result = {}
    mapping = data.get("raw_keys", data) if isinstance(data, dict) else {}
    if isinstance(mapping, dict):
        for salt_hex, raw_hex in mapping.items():
            if isinstance(salt_hex, str) and isinstance(raw_hex, str) and _is_hex(salt_hex, 32) and _is_hex(raw_hex, 64):
                result[salt_hex.lower()] = bytes.fromhex(raw_hex)
    return result


def load_key_material():
    """加载可用数据库密钥材料：支持 64 位跨库主口令，也支持按库 salt 的 raw_key 映射表。"""
    passphrase = None
    try:
        passphrase = load_passphrase()
    except ConfigError:
        pass
    raw_keys = load_db_keys()
    if passphrase is None and not raw_keys:
        hint = "wecheat init" if platform.system() == "Windows" else "sudo wecheat init（macOS 需先关闭 SIP：csrutil disable）"
        raise ConfigError("未找到数据库密钥：请运行 " + hint + "，或设置环境变量 " + KEY_ENV)
    return {"passphrase": passphrase, "raw_keys": raw_keys}


def find_db_root() -> pathlib.Path:
    env = os.environ.get(DB_ROOT_ENV, "").strip()
    if env:
        path = pathlib.Path(env).expanduser()
        if (path / "session" / "session.db").is_file():
            return path
        raise ConfigError("WECHEAT_DB_ROOT 无效：" + str(path))

    candidates = []
    searched = []
    for root in _candidate_xwechat_roots():
        searched.append(str(root))
        if not root.is_dir():
            continue
        # 兼容直接指向账号目录或指向 xwechat_files 父目录
        for account in [root] + list(root.iterdir()):
            if not account.is_dir():
                continue
            db = account / "db_storage"
            marker = db / "session" / "session.db"
            if marker.is_file():
                try:
                    mtime = marker.stat().st_mtime
                except OSError:
                    mtime = 0.0
                candidates.append((mtime, db))
    if not candidates:
        raise ConfigError("未找到任何账号的微信 4.x db_storage（已检查：" + ", ".join(searched) + "；也可设置 WECHEAT_DB_ROOT）")
    candidates.sort(reverse=True)
    return candidates[0][1]
