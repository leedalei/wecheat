"""图片密钥获取：只读扫描微信进程内存（零误报 V2 PKCS7 校验）+ 离线推算 XOR 密钥。"""
from __future__ import annotations

import io
import json
import os
import pathlib
import pwd
import struct
import subprocess
import tempfile

from .config import DEFAULT_IMAGE_KEY_FILE
from .media import V2_MAGIC, attach_root, decode_dat, detect_xor_key

HELPER = pathlib.Path(__file__).with_name("native") / "memkeys"


def find_wechat_pid():
    """按可执行路径精确匹配微信主进程（避免误伤 crashpad 等辅助进程）。"""
    proc = subprocess.run(["ps", "-Ao", "pid,comm"], capture_output=True, text=True)
    for line in proc.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        pid, comm = parts[0], parts[1].strip()
        if pid.isdigit() and comm.endswith("MacOS/WeChat"):
            return int(pid)
    return None


def pick_sample(db_root):
    """挑一个 V2 缩略图样本（aes_len=1024 且 JPEG，便于 Pillow 完整验证）。"""
    root = attach_root(db_root)
    fallback = None
    count = 0
    for path in root.rglob("*_t.dat"):
        count += 1
        if count > 4000:
            break
        try:
            with open(path, "rb") as fh:
                hdr = fh.read(15)
            size = path.stat().st_size
        except OSError:
            continue
        if len(hdr) < 15 or hdr[:6] != V2_MAGIC or size < 1200:
            continue
        aes_len, _ = struct.unpack("<II", hdr[6:14])
        if aes_len > 0 and aes_len % 16 == 0:
            return path
        if fallback is None:
            fallback = path
    return fallback


def _applescript_quote(text):
    backslash = chr(92)
    return '"' + text.replace(backslash, backslash * 2).replace('"', backslash + '"') + '"'


def scan(pid, sample):
    """运行 V2 零误报扫描工具。若当前已是 root 直接执行，否则通过 macOS 系统授权弹窗。"""
    if not HELPER.is_file():
        src = HELPER.with_suffix(".c")
        if src.is_file():
            subprocess.run(["clang", "-O3", "-o", str(HELPER), str(src)], check=True)
        else:
            raise RuntimeError("缺少扫描源码：" + str(src))
    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp) / "key.bin"
        if os.geteuid() == 0:
            proc = subprocess.run([str(HELPER), str(pid), str(sample), str(out)], capture_output=True, text=True)
            if proc.stderr:
                for line in proc.stderr.strip().splitlines()[-4:]:
                    print("  [memkeys] " + line)
            if proc.returncode != 0 or not out.is_file():
                raise RuntimeError("扫描未找到密钥（code=" + str(proc.returncode) + "）")
        else:
            command = '"' + str(HELPER) + '" ' + str(pid) + ' "' + str(sample) + '" "' + str(out) + '"'
            script = "do shell script " + _applescript_quote(command) + " with administrator privileges"
            proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
            if proc.returncode != 0 or not out.is_file():
                raise RuntimeError("扫描未产出结果：" + ((proc.stderr or proc.stdout or "").strip()[:240]))
        data = out.read_bytes()
    if len(data) != 16:
        raise RuntimeError("扫描返回字节长度异常：" + str(len(data)))
    return data


def verify_key(aes_key: bytes, sample, xor_key: int) -> bool:
    """完整解密 V2 样本并用 Pillow 校验是合法可显示的图片。"""
    from PIL import Image

    plain = decode_dat(sample, image_aes=aes_key, image_xor=xor_key)
    with Image.open(io.BytesIO(plain)) as im:
        im.verify()
    return True


def save_key(aes_key: bytes, xor_key: int, target=None):
    path = pathlib.Path(target or DEFAULT_IMAGE_KEY_FILE).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"image_xor": "0x%02x" % xor_key, "source": "memory-scan-v2"}
    if all(0x21 <= b <= 0x7E for b in aes_key):
        payload["image_aes"] = aes_key.decode("ascii")
    else:
        payload["image_aes_hex"] = aes_key.hex()
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    os.chmod(str(path), 0o600)
    # 若通过 sudo 运行，把文件属主交还真实用户
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and os.geteuid() == 0:
        try:
            pw = pwd.getpwnam(sudo_user)
            os.chown(str(path.parent), pw.pw_uid, pw.pw_gid)
            os.chown(str(path), pw.pw_uid, pw.pw_gid)
        except Exception:
            pass
    return path
