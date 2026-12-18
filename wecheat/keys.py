"""主口令 -> 每库原始密钥（SQLCipher 4：PBKDF2-HMAC-SHA512）。"""
from __future__ import annotations

import hashlib

KDF_ITER = 256000
KEY_SIZE = 32
SALT_SIZE = 16


def derive_raw_key(passphrase: bytes, db_path) -> bytes:
    with open(db_path, "rb") as handle:
        salt = handle.read(SALT_SIZE)
    if len(salt) != SALT_SIZE:
        raise ValueError("数据库文件过短：" + str(db_path))
    return hashlib.pbkdf2_hmac("sha512", passphrase, salt, KDF_ITER, dklen=KEY_SIZE)
