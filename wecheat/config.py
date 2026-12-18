"""路径与密钥发现。本模块不写任何文件。"""
from __future__ import annotations

import os
import pathlib
import pwd


def real_home() -> pathlib.Path:
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and os.geteuid() == 0:
        try:
            return pathlib.Path(pwd.getpwnam(sudo_user).pw_dir)
        except KeyError:
            pass
    return pathlib.Path.home()


HOME = real_home()
KEY_ENV = "WECHEAT_KEY"
KEY_FILE_ENV = "WECHEAT_KEY_FILE"
IMAGE_KEY_FILE_ENV = "WECHEAT_IMAGE_KEY_FILE"
DB_ROOT_ENV = "WECHEAT_DB_ROOT"
DEFAULT_KEY_FILE = HOME / ".config" / "wecheat" / "key"
DEFAULT_IMAGE_KEY_FILE = HOME / ".config" / "wecheat" / "image-key.json"
XWECHAT_FILES = HOME / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files"


class ConfigError(RuntimeError):
    pass


def load_passphrase() -> bytes:
    raw = os.environ.get(KEY_ENV, "").strip()
    if not raw:
        path = pathlib.Path(os.environ.get(KEY_FILE_ENV, str(DEFAULT_KEY_FILE))).expanduser()
        if not path.is_file():
            raise ConfigError("未找到密钥：设置环境变量 " + KEY_ENV + "，或创建 " + str(path))
        raw = path.read_text(encoding="utf-8").strip()
    if len(raw) != 64 or any(c not in "0123456789abcdefABCDEF" for c in raw):
        raise ConfigError("密钥必须是 64 位十六进制（32 字节主口令）")
    return bytes.fromhex(raw)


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
