"""自测：表名规则、密钥派生确定性、只读保护。用法：python tests/test_basic.py"""
import hashlib
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from wecheat.keys import KEY_SIZE, derive_raw_key
from wecheat.store import msg_table_name


def test_table_name():
    assert msg_table_name("wxid_abc") == "Msg_" + hashlib.md5(b"wxid_abc").hexdigest()


def test_derive_deterministic():
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "fake.db"
        path.write_bytes(b"0123456789abcdef" + b"x" * 128)
        first = derive_raw_key(b"a" * 32, path)
        second = derive_raw_key(b"a" * 32, path)
        assert first == second
        assert len(first) == KEY_SIZE


def test_readonly_guard():
    from wecheat.config import ConfigError, find_db_root, load_passphrase
    from wecheat.db import connect_readonly
    try:
        passphrase = load_passphrase()
        db = find_db_root() / "session" / "session.db"
    except ConfigError as exc:
        print("跳过只读保护测试（无真实环境）：" + str(exc))
        return
    con = connect_readonly(db, passphrase)
    blocked = False
    try:
        con.execute("create table wecheat_probe(x int)")
    except Exception:
        blocked = True
    finally:
        con.close()
    assert blocked, "只读连接竟然允许写入"


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print("通过: " + name)
    print("全部自测通过")


if __name__ == "__main__":
    main()
