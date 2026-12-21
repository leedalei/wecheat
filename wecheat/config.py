"""路径与密钥发现。本模块不写任何文件。"""
from __future__ import annotations

import json
import os
import pathlib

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


def load_passphrase() -> bytes:
    raw = os.environ.get(KEY_ENV, "").strip()
    if not raw:
        path = pathlib.Path(os.environ.get(KEY_FILE_ENV, str(DEFAULT_KEY_FILE))).expanduser()
        if not path.is_file():
            raise ConfigError(
                "未找到数据库密钥：请运行 sudo wecheat db-key 获取，或设置环境变量 "
                + KEY_ENV
                + " / 创建 "
                + str(path)
            )
        raw = path.read_text(encoding="utf-8").strip()
    if not _is_hex(raw, 64):
        raise ConfigError("密钥必须是 64 位十六进制（32 字节主口令）")
    return bytes.fromhex(raw)


def load_db_keys() -> dict:
    """加载按库 salt 索引的原始密钥表（由 sudo wecheat db-key 生成）。"""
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
        raise ConfigError(
            "未找到数据库密钥：请运行 sudo wecheat db-key 获取（macOS 需先关闭 SIP：csrutil disable），"
            "或设置环境变量 " + KEY_ENV
        )
    return {"passphrase": passphrase, "raw_keys": raw_keys}


def find_db_root() -> pathlib.Path:
    env = os.environ.get(DB_ROOT_ENV, "").strip()
    if env:
        path = pathlib.Path(env).expanduser()
        if (path / "session" / "session.db").is_file():
            return path
        raise ConfigError("WECHEAT_DB_ROOT 无效：" + str(path))
    if not XWECHAT_FILES.is_dir():
        raise ConfigError("未找到微信数据目录：" + str(XWECHAT_FILES))
    candidates = []
    for account in XWECHAT_FILES.iterdir():
        db = account / "db_storage"
        marker = db / "session" / "session.db"
        if marker.is_file():
            try:
                mtime = marker.stat().st_mtime
            except OSError:
                mtime = 0.0
            candidates.append((mtime, db))
    if not candidates:
        raise ConfigError("未找到任何账号的 db_storage")
    candidates.sort(reverse=True)
    return candidates[0][1]
