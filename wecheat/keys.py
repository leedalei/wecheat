"""主口令 -> 每库原始密钥（SQLCipher 4：PBKDF2-HMAC-SHA512）与 Page 1 HMAC 零误报校验。"""
from __future__ import annotations

import hashlib
import hmac
import struct

PAGE_SIZE = 4096
KDF_ITER = 256000
HMAC_KDF_ITER = 2
KEY_SIZE = 32
SALT_SIZE = 16
HMAC_SIZE = 64


def read_db_salt(db_path) -> bytes:
    with open(db_path, "rb") as handle:
        salt = handle.read(SALT_SIZE)
    if len(salt) != SALT_SIZE:
        raise ValueError("数据库文件过短：" + str(db_path))
    return salt


def derive_raw_key(passphrase: bytes, db_path) -> bytes:
    salt = read_db_salt(db_path)
    return hashlib.pbkdf2_hmac("sha512", passphrase, salt, KDF_ITER, dklen=KEY_SIZE)


def verify_raw_key(raw_key: bytes, db_path) -> bool:
    """用 SQLCipher 4 Page 1 HMAC-SHA512 校验 32 字节库原始密钥（误报率 2^-512）。"""
    if len(raw_key) != KEY_SIZE:
        return False
    with open(db_path, "rb") as handle:
        page1 = handle.read(PAGE_SIZE)
    if len(page1) != PAGE_SIZE:
        return False
    salt = page1[:SALT_SIZE]
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = hashlib.pbkdf2_hmac("sha512", raw_key, mac_salt, HMAC_KDF_ITER, dklen=KEY_SIZE)
    mac = hmac.new(mac_key, page1[SALT_SIZE : PAGE_SIZE - HMAC_SIZE] + struct.pack("<I", 1), hashlib.sha512).digest()
    return hmac.compare_digest(mac, page1[PAGE_SIZE - HMAC_SIZE :])


def verify_passphrase(passphrase: bytes, db_path) -> bool:
    """校验 32 字节跨库主口令能否解开目标数据库。"""
    if len(passphrase) != KEY_SIZE:
        return False
    return verify_raw_key(derive_raw_key(passphrase, db_path), db_path)
