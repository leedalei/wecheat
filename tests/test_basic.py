"""自测：表名规则、密钥派生、只读保护、V2 图片解密与 memkeys 零误报扫描。"""
import hashlib
import io
import os
import pathlib
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import hmac
import struct as _struct

from wecheat.keys import KEY_SIZE, PAGE_SIZE, derive_raw_key, verify_passphrase, verify_raw_key
from wecheat.media import V2_MAGIC, decode_dat, render_halfblock_bytes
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


def test_v2_dat_roundtrip_and_render():
    from Crypto.Cipher import AES
    from PIL import Image

    buf = io.BytesIO()
    im = Image.new("RGB", (128, 96))
    im.putdata([((x * 17 + y * 31) % 256, (x * 7 + y * 13) % 256, (x * 23 + y * 5) % 256)
                for y in range(96) for x in range(128)])
    im.save(buf, format="JPEG", quality=95)
    orig = buf.getvalue()
    assert len(orig) > 1024

    aes_key = b"a1b2c3d4e5f60708"
    xor_key = 0xE5
    part1_ct = AES.new(aes_key, AES.MODE_ECB).encrypt(orig[:1024] + bytes([16]) * 16)
    rest = orig[1024:]
    mid = rest[:100]
    tail = bytes(b ^ xor_key for b in rest[100:])
    v2 = V2_MAGIC + struct.pack("<II", 1024, len(tail)) + bytes([1]) + part1_ct + mid + tail

    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "test_t.dat"
        p.write_bytes(v2)
        decoded = decode_dat(p, image_aes=aes_key, image_xor=xor_key)
        assert decoded == orig
        rendered = render_halfblock_bytes(decoded, width=20, height=8)
        lines = str(rendered).splitlines()
        assert len(lines) == 8 and len(lines[0]) == 20

        # 若已编译本机 memkeys，也验一遍 --file 精确找回密钥
        helper = pathlib.Path(__file__).resolve().parents[1] / "wecheat" / "native" / "memkeys"
        if helper.is_file():
            mem = pathlib.Path(tmp) / "mem.bin"
            out = pathlib.Path(tmp) / "out.bin"
            mem.write_bytes(b"junk" * 4096 + aes_key + b"tail" * 4096)
            r = subprocess.run([str(helper), "--file", str(p), str(mem), str(out)], capture_output=True)
            assert r.returncode == 0 and out.read_bytes() == aes_key


def test_sqlcipher4_hmac_and_dbkeys_scan():
    salt = bytes.fromhex("00112233445566778899aabbccddeeff")
    passphrase = hashlib.sha256(b"wecheat-sqlcipher4-test-passphrase").digest()
    raw_key = hashlib.pbkdf2_hmac("sha512", passphrase, salt, 256000, dklen=32)
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = hashlib.pbkdf2_hmac("sha512", raw_key, mac_salt, 2, dklen=32)
    body = b"\xAB" * (PAGE_SIZE - 16 - 64)
    mac = hmac.new(mac_key, body + _struct.pack("<I", 1), hashlib.sha512).digest()
    page1 = salt + body + mac

    with tempfile.TemporaryDirectory() as tmp:
        db_file = pathlib.Path(tmp) / "fake_sqlcipher4.db"
        db_file.write_bytes(page1)
        assert verify_raw_key(raw_key, db_file)
        assert not verify_raw_key(b"\x00" * 32, db_file)
        assert verify_passphrase(passphrase, db_file)
        assert not verify_passphrase(b"\xFF" * 32, db_file)

        helper = pathlib.Path(__file__).resolve().parents[1] / "wecheat" / "native" / "dbkeys"
        if helper.is_file():
            mem = pathlib.Path(tmp) / "mem.bin"
            out = pathlib.Path(tmp) / "out.txt"
            blob = (
                b"noise" * 1024
                + b"x'" + raw_key.hex().encode() + salt.hex().encode() + b"'"
                + b"gap" * 512
                + b"key=" + passphrase.hex().encode() + b"\x00"
                + b"tail" * 512
            )
            mem.write_bytes(blob)
            r = subprocess.run([str(helper), "--file", str(mem), str(out), str(db_file)], capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
            lines = out.read_text(encoding="utf-8").splitlines()
            assert "PASS:" + passphrase.hex() in lines, lines
            assert "RAW:" + salt.hex() + ":" + raw_key.hex() in lines, lines


def test_bundled_skill_and_diagnose():
    from wecheat.setup import BUNDLED_SKILL, REPO_SKILL, diagnose_environment

    assert BUNDLED_SKILL.is_file(), "缺少随包发布的 wecheat/assets/SKILL.md"
    assert BUNDLED_SKILL.read_text(encoding="utf-8") == REPO_SKILL.read_text(encoding="utf-8"), "SKILL.md 未同步"
    diag = diagnose_environment()
    for key in ("os", "arch", "python", "sip", "db_key_ready", "image_key_ready", "skills_installed", "ready", "next_steps"):
        assert key in diag, "缺少诊断字段: " + key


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
