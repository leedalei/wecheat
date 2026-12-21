"""只读打开 SQLCipher 数据库：mode=ro + query_only，绝不写入。"""
from __future__ import annotations

import pathlib

from sqlcipher3 import dbapi2 as sq

from .config import ConfigError
from .keys import derive_raw_key, read_db_salt


def resolve_raw_key(db_path, key_material) -> bytes:
    if isinstance(key_material, (bytes, bytearray)):
        return derive_raw_key(bytes(key_material), db_path)
    if isinstance(key_material, dict):
        raw_keys = key_material.get("raw_keys") or {}
        if raw_keys:
            salt_hex = read_db_salt(db_path).hex()
            hit = raw_keys.get(salt_hex)
            if hit:
                return hit
        passphrase = key_material.get("passphrase")
        if passphrase:
            return derive_raw_key(passphrase, db_path)
    raise ConfigError("缺少可打开该数据库的密钥：" + str(db_path) + "（请运行 sudo wecheat db-key）")


def connect_readonly(db_path, key_material):
    path = pathlib.Path(db_path)
    raw = resolve_raw_key(path, key_material)
    con = sq.connect("file:" + str(path) + "?mode=ro", uri=True)
    con.execute('PRAGMA key = "x\'' + raw.hex() + '\'"')
    con.execute("PRAGMA query_only = ON")
    con.row_factory = sq.Row
    return con
