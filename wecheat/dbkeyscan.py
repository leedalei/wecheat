"""数据库密钥独立获取（兼容 macOS 与 Windows）：只读扫描微信进程内存 + SQLCipher 4 HMAC-SHA512 零误报校验。"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import platform
import subprocess
import sys
import tempfile

try:
    import pwd
except ImportError:
    pwd = None

from .config import DEFAULT_DB_KEYS_FILE, DEFAULT_KEY_FILE, HOME
from .db import connect_readonly
from .keyscan import _applescript_quote, find_wechat_pid

CACHE_BIN_DIR = HOME / ".cache" / "wecheat" / "bin"


def _native_dir() -> pathlib.Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = pathlib.Path(meipass) / "wecheat" / "native"
        if p.is_dir():
            return p
    return pathlib.Path(__file__).with_name("native")


def has_prebuilt_dbkeys() -> bool:
    return (_native_dir() / "dbkeys").is_file()


def _chown_for_sudo_user(path: pathlib.Path):
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and pwd is not None and hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            pw = pwd.getpwnam(sudo_user)
            for p in (path.parent, path):
                if p.exists():
                    os.chown(str(p), pw.pw_uid, pw.pw_gid)
        except Exception:
            pass


def collect_target_dbs(db_root) -> list:
    """收集用于扫描与交叉校验的核心微信 SQLCipher 数据库列表。"""
    root = pathlib.Path(db_root)
    ordered = []
    for rel in (
        "session/session.db",
        "contact/contact.db",
        "head_image/head_image.db",
    ):
        p = root / rel
        if p.is_file():
            ordered.append(p)
    msg_dir = root / "message"
    if msg_dir.is_dir():
        for p in sorted(msg_dir.glob("message_*.db")):
            if p.is_file() and p not in ordered:
                ordered.append(p)
    for p in sorted(root.rglob("*.db")):
        if p.is_file() and p not in ordered and len(ordered) < 64:
            ordered.append(p)
    return ordered


def ensure_helper() -> pathlib.Path:
    """优先使用随独立包预编译好的二进制（零 clang 依赖）；开发或 wheel 场景按源码哈希缓存编译。"""
    ndir = _native_dir()
    prebuilt = ndir / "dbkeys"
    src = ndir / "dbkeys.c"
    if prebuilt.is_file():
        if not src.is_file() or prebuilt.stat().st_mtime >= src.stat().st_mtime:
            return prebuilt
    if not src.is_file():
        if prebuilt.is_file():
            return prebuilt
        raise RuntimeError("缺少数据库扫描组件：" + str(src))
    src_hash = hashlib.sha256(src.read_bytes()).hexdigest()[:10]
    CACHE_BIN_DIR.mkdir(parents=True, exist_ok=True)
    cached = CACHE_BIN_DIR / ("dbkeys-" + src_hash)
    if cached.is_file():
        return cached
    subprocess.run(
        ["clang", "-O3", "-lpthread", "-o", str(cached), str(src)],
        check=True,
    )
    os.chmod(str(cached), 0o755)
    _chown_for_sudo_user(cached)
    return cached


def _parse_scan_output(text: str):
    passphrase = None
    raw_keys = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("PASS:") and len(line) == 69:
            passphrase = bytes.fromhex(line[5:])
        elif line.startswith("RAW:"):
            parts = line.split(":")
            if len(parts) == 3 and len(parts[1]) == 32 and len(parts[2]) == 64:
                raw_keys[parts[1].lower()] = bytes.fromhex(parts[2])
    return passphrase, raw_keys


def scan_db_keys(pid: int, dbs: list, raw_only: bool = False):
    """只读扫描微信进程内存，返回 (passphrase_bytes_or_None, {salt_hex: raw_key_bytes})。"""
    if platform.system() == "Windows":
        from .winscan import scan_db_keys_windows

        return scan_db_keys_windows(pid, dbs, raw_only=raw_only)

    helper = ensure_helper()
    if not dbs:
        raise RuntimeError("未找到可用的微信数据库文件")
    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp) / "dbkeys.out"
        argv = [str(helper), str(pid), str(out)]
        if raw_only:
            argv.append("--raw-only")
        argv.extend(str(p) for p in dbs[:64])

        if hasattr(os, "geteuid") and os.geteuid() == 0:
            proc = subprocess.run(argv, capture_output=True, text=True)
            if proc.stderr:
                for line in proc.stderr.strip().splitlines()[-6:]:
                    print("  [dbkeys] " + line)
            if proc.returncode != 0 or not out.is_file():
                hint = ""
                if proc.returncode == 1:
                    hint = "（请先确认 macOS 已关闭 SIP：csrutil status 需为 disabled）"
                raise RuntimeError("扫描未找到数据库密钥（code=" + str(proc.returncode) + "）" + hint)
        else:
            command = " ".join('"' + a + '"' for a in argv)
            script = "do shell script " + _applescript_quote(command) + " with administrator privileges"
            proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
            if proc.returncode != 0 or not out.is_file():
                raise RuntimeError(
                    "扫描未产出结果："
                    + ((proc.stderr or proc.stdout or "").strip()[:240])
                    + "（请先确认 macOS 已关闭 SIP：csrutil disable）"
                )
        text = out.read_text(encoding="utf-8")
    return _parse_scan_output(text)


def verify_with_sqlcipher(db_root, passphrase=None, raw_keys=None) -> int:
    """用 sqlcipher3 真实只读打开 session.db 复核可用性，返回对象数。"""
    session_db = pathlib.Path(db_root) / "session" / "session.db"
    km = {"passphrase": passphrase, "raw_keys": raw_keys or {}}
    con = connect_readonly(session_db, km)
    try:
        row = con.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return int(row[0]) if row else 0
    finally:
        con.close()


def save_passphrase(passphrase: bytes, target=None) -> pathlib.Path:
    path = pathlib.Path(target or DEFAULT_KEY_FILE).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(passphrase.hex())
    try:
        os.chmod(str(path), 0o600)
    except OSError:
        pass
    _chown_for_sudo_user(path)
    return path


def save_raw_keys(raw_keys: dict, target=None) -> pathlib.Path:
    path = pathlib.Path(target or DEFAULT_DB_KEYS_FILE).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = {}
    if path.is_file():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            old_map = old.get("raw_keys", old) if isinstance(old, dict) else {}
            if isinstance(old_map, dict):
                merged.update(old_map)
        except Exception:
            pass
    for salt_hex, key_bytes in raw_keys.items():
        merged[salt_hex.lower()] = key_bytes.hex()
    payload = {"source": "memory-scan-sqlcipher4", "raw_keys": merged}
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    try:
        os.chmod(str(path), 0o600)
    except OSError:
        pass
    _chown_for_sudo_user(path)
    return path
