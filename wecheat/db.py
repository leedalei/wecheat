"""只读打开 SQLCipher 数据库：mode=ro + query_only，绝不写入。"""
from __future__ import annotations

import pathlib

from sqlcipher3 import dbapi2 as sq

from .keys import derive_raw_key


def connect_readonly(db_path, passphrase: bytes):
    path = pathlib.Path(db_path)
    raw = derive_raw_key(passphrase, path)
    con = sq.connect("file:" + str(path) + "?mode=ro", uri=True)
    con.execute('PRAGMA key = "x\'' + raw.hex() + '\'"')
    con.execute("PRAGMA query_only = ON")
    con.row_factory = sq.Row
    return con
