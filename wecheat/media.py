"""媒体定位、WeChat 4.x V1/V2 .dat 解密与终端半块字符渲染（只读）。"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import io
import json
import os
import pathlib
import struct

from .config import DEFAULT_IMAGE_KEY_FILE, IMAGE_KEY_FILE_ENV

V1_MAGIC = bytes([0x07, 0x08, 0x56, 0x31, 0x08, 0x07])
V2_MAGIC = bytes([0x07, 0x08, 0x56, 0x32, 0x08, 0x07])
V1_KEY = b"cfcd208495d565ef"

THUMB_VARIANTS = ["_t_M", "_t", "_M", "", "_h_M", "_h"]
HD_VARIANTS = ["_h_M", "_h", "_M", "", "_t_M", "_t"]

MAGIC = (
    (bytes([0xFF, 0xD8, 0xFF]), ".jpg"),
    (bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]), ".png"),
    (bytes([0x47, 0x49, 0x46, 0x38]), ".gif"),
    (bytes([0x52, 0x49, 0x46, 0x46]), ".webp"),
)


def attach_root(db_root) -> pathlib.Path:
    return pathlib.Path(db_root).parent / "msg" / "attach"


def load_image_keys(path=None):
    """返回 (aes_key_bytes | None, xor_byte_int | None)。"""
    target = pathlib.Path(path or os.environ.get(IMAGE_KEY_FILE_ENV, str(DEFAULT_IMAGE_KEY_FILE))).expanduser()
    if not target.is_file():
        return None, None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return None, None
    aes_bytes = None
    if data.get("image_aes_hex"):
        try:
            b = bytes.fromhex(str(data["image_aes_hex"]).strip())
            if len(b) == 16:
                aes_bytes = b
        except ValueError:
            pass
    elif data.get("image_aes"):
        b = str(data["image_aes"]).encode("ascii", "ignore")
        if len(b) == 16:
            aes_bytes = b
    xor_byte = None
    raw_xor = data.get("image_xor")
    if isinstance(raw_xor, int) and 0 <= raw_xor <= 255:
        xor_byte = raw_xor
    elif isinstance(raw_xor, str):
        try:
            val = int(raw_xor.strip(), 0)
            if 0 <= val <= 255:
                xor_byte = val
        except ValueError:
            pass
    return aes_bytes, xor_byte


def detect_xor_key(db_root, max_scan=400):
    """离线从 V2 _t.dat 缩略图的 JPEG 结束标记 (FF D9) 自动推算 XOR 密钥字节。"""
    root = attach_root(db_root)
    if not root.is_dir():
        return None
    votes = collections.Counter()
    seen = 0
    for path in root.rglob("*_t.dat"):
        seen += 1
        if seen > max_scan:
            break
        try:
            with open(path, "rb") as fh:
                head = fh.read(15)
                if len(head) < 15 or head[:6] not in (V1_MAGIC, V2_MAGIC):
                    continue
                fh.seek(-2, os.SEEK_END)
                tail = fh.read(2)
        except OSError:
            continue
        if len(tail) == 2:
            x1 = tail[0] ^ 0xFF
            x2 = tail[1] ^ 0xD9
            if x1 == x2:
                votes[x1] += 1
                if votes[x1] >= 5:
                    return x1
    return votes.most_common(1)[0][0] if votes else None


def guess_extension_bytes(data: bytes) -> str:
    for magic, ext in MAGIC:
        if data.startswith(magic):
            return ext
    return ".bin"


def guess_extension(path) -> str:
    try:
        with open(path, "rb") as handle:
            return guess_extension_bytes(handle.read(16))
    except OSError:
        return ".bin"


def _xor_bytes(data: bytes, key: int) -> bytes:
    if key == 0:
        return data
    table = bytes(i ^ key for i in range(256))
    return data.translate(table)


def _decode_v1_v2(raw: bytes, aes_key: bytes, xor_key: int) -> bytes:
    from Crypto.Cipher import AES

    if len(raw) < 15:
        raise ValueError("容器过短")
    aes_len, xor_len = struct.unpack("<II", raw[6:14])
    aes_pad = aes_len + (16 - aes_len % 16) if aes_len > 0 else 0
    if 15 + aes_pad > len(raw):
        raise ValueError("容器头部长度非法")

    part1 = b""
    if aes_pad > 0:
        decrypted = AES.new(aes_key, AES.MODE_ECB).decrypt(raw[15:15 + aes_pad])
        pad = decrypted[-1]
        if pad < 1 or pad > 16 or any(b != pad for b in decrypted[-pad:]):
            raise ValueError("PKCS7 校验失败（图片密钥不匹配）")
        part1 = decrypted[:-pad]

    tail_start = max(15 + aes_pad, len(raw) - xor_len)
    part2 = raw[15 + aes_pad:tail_start]
    part3 = _xor_bytes(raw[tail_start:], xor_key) if tail_start < len(raw) else b""
    return part1 + part2 + part3


def decode_dat(path, image_aes=None, image_xor=None) -> bytes:
    """解码单张 .dat 图片文件（明文 / V1 / V2 / 单字节 XOR），返回明文图片字节。"""
    raw = pathlib.Path(path).read_bytes()
    if len(raw) < 8:
        raise ValueError("文件过短")
    if guess_extension_bytes(raw[:16]) != ".bin":
        return raw
    if raw[:6] == V1_MAGIC:
        if image_xor is None:
            raise ValueError("缺少 image_xor 字节")
        return _decode_v1_v2(raw, V1_KEY, image_xor)
    if raw[:6] == V2_MAGIC:
        if not image_aes:
            raise ValueError("缺少图片 AES 密钥（运行 wecheat image-key 获取）")
        if image_xor is None:
            raise ValueError("缺少 image_xor 字节")
        return _decode_v1_v2(raw, image_aes, image_xor)
    # 兼容旧版单字节全文件 XOR
    for magic, _ in MAGIC:
        if len(magic) >= 3:
            k = raw[0] ^ magic[0]
            if all((raw[i] ^ k) == magic[i] for i in range(len(magic))):
                return _xor_bytes(raw, k)
    raise ValueError("未知的图片文件格式")


def image_candidates(root, chat_username, image_md5, create_time, prefer_thumb=False):
    """按 md5 + 消息月份定位图片文件。"""
    if not image_md5:
        return []
    chat_dir = pathlib.Path(root) / hashlib.md5(chat_username.encode("utf-8")).hexdigest()
    if not chat_dir.is_dir():
        return []
    month = dt.datetime.fromtimestamp(int(create_time)).strftime("%Y-%m")
    dirs = []
    preferred = chat_dir / month
    if preferred.is_dir():
        dirs.append(preferred)
    for item in sorted(chat_dir.iterdir()):
        if item.is_dir() and item not in dirs:
            dirs.append(item)
    variants = THUMB_VARIANTS if prefer_thumb else HD_VARIANTS
    found = []
    for directory in dirs:
        img = directory / "Img"
        if not img.is_dir():
            continue
        for variant in variants:
            path = img / (image_md5 + variant + ".dat")
            if path.is_file():
                found.append(path)
        if found:
            break
    return found


def render_halfblock_bytes(data: bytes, width=32, height=12):
    """把图片字节渲染成固定尺寸的半块字符（每格上下两个像素），返回 rich.text.Text。"""
    from PIL import Image
    from rich.style import Style
    from rich.text import Text

    upper = chr(0x2580)
    newline = chr(10)
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((width, height * 2), Image.LANCZOS)
        canvas = Image.new("RGB", (width, height * 2), (28, 28, 32))
        canvas.paste(im, ((width - im.width) // 2, (height * 2 - im.height) // 2))
    text = Text()
    for y in range(0, height * 2, 2):
        for x in range(width):
            top = canvas.getpixel((x, y))
            bottom = canvas.getpixel((x, y + 1))
            text.append(
                upper,
                style=Style(color="#" + "%02x%02x%02x" % top, bgcolor="#" + "%02x%02x%02x" % bottom),
            )
        if y + 2 < height * 2:
            text.append(newline)
    return text


def render_halfblock(path, width=32, height=12, image_aes=None, image_xor=None):
    return render_halfblock_bytes(decode_dat(path, image_aes=image_aes, image_xor=image_xor), width=width, height=height)
