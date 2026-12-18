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


# Kitty Graphics Protocol Unicode Placeholder (U+10EEEE) 官方行列变音符号表（前 48 项足够覆盖 36x16 单元格）
KITTY_PLACEHOLDER = chr(0x10EEEE)
KITTY_DIACRITICS = [
    0x0305, 0x030D, 0x030E, 0x0310, 0x0312, 0x033D, 0x033E, 0x033F,
    0x0346, 0x034A, 0x034B, 0x034C, 0x0350, 0x0351, 0x0352, 0x0357,
    0x035B, 0x0363, 0x0364, 0x0365, 0x0366, 0x0367, 0x0368, 0x0369,
    0x036A, 0x036B, 0x036C, 0x036D, 0x036E, 0x036F, 0x0483, 0x0484,
    0x0485, 0x0486, 0x0487, 0x0592, 0x0593, 0x0594, 0x0595, 0x0597,
    0x0598, 0x0599, 0x059C, 0x059D, 0x059E, 0x059F, 0x05A0, 0x05A1,
    0x05A8, 0x05A9, 0x05AB, 0x05AC, 0x05AF, 0x05C4, 0x0610, 0x0611,
    0x0612, 0x0613, 0x0614, 0x0615, 0x0616, 0x0617, 0x0657, 0x0658,
    0x0659, 0x065A, 0x065B, 0x065D, 0x065E, 0x06D6, 0x06D7, 0x06D8,
    0x06D9, 0x06DA, 0x06DB, 0x06DC, 0x06DF, 0x06E0, 0x06E1, 0x06E2,
    0x06E4, 0x06E7, 0x06E8, 0x06EB, 0x06EC, 0x0730, 0x0732, 0x0733,
    0x0735, 0x0736, 0x073A, 0x073D, 0x073F, 0x0740, 0x0741, 0x0743,
    0x0745, 0x0747, 0x0749, 0x074A, 0x07EB, 0x07EC, 0x07ED, 0x07EE,
    0x07EF, 0x07F0, 0x07F1, 0x07F3, 0x0816, 0x0817, 0x0818, 0x0819,
    0x081B, 0x081C, 0x081D, 0x081E, 0x081F, 0x0820, 0x0821, 0x0822,
    0x0823, 0x0825, 0x0826, 0x0827, 0x0829, 0x082A, 0x082B, 0x082C,
    0x082D, 0x0951, 0x0953, 0x0954, 0x0F82, 0x0F83, 0x0F86, 0x0F87,
    0x135D, 0x135E, 0x135F, 0x17DD, 0x193A, 0x1A17, 0x1A75, 0x1A76,
    0x1A77, 0x1A78, 0x1A79, 0x1A7A, 0x1A7B, 0x1A7C, 0x1B6B, 0x1B6D,
    0x1B6E, 0x1B6F, 0x1B70, 0x1B71, 0x1B72, 0x1B73, 0x1CD0, 0x1CD1,
    0x1CD2, 0x1CDA, 0x1CDB, 0x1CE0, 0x1DC0, 0x1DC1, 0x1DC3, 0x1DC4,
    0x1DC5, 0x1DC6, 0x1DC7, 0x1DC8, 0x1DC9, 0x1DCB, 0x1DCC, 0x1DD1,
    0x1DD2, 0x1DD3, 0x1DD4, 0x1DD5, 0x1DD6, 0x1DD7, 0x1DD8, 0x1DD9,
    0x1DDA, 0x1DDB, 0x1DDC, 0x1DDD, 0x1DDE, 0x1DDF, 0x1DE0, 0x1DE1,
    0x1DE2, 0x1DE3, 0x1DE4, 0x1DE5, 0x1DE6, 0x1DFE, 0x20D0, 0x20D1,
    0x20D4, 0x20D5, 0x20D6, 0x20D7, 0x20DB, 0x20DC, 0x20E1, 0x20E7,
    0x20E9, 0x20F0, 0x2CEF, 0x2CF0, 0x2CF1, 0x2DE0, 0x2DE1, 0x2DE2,
    0x2DE3, 0x2DE4, 0x2DE5, 0x2DE6, 0x2DE7, 0x2DE8, 0x2DE9, 0x2DEA,
    0x2DEB, 0x2DEC, 0x2DED, 0x2DEE, 0x2DEF, 0x2DF0, 0x2DF1, 0x2DF2,
    0x2DF3, 0x2DF4, 0x2DF5, 0x2DF6, 0x2DF7, 0x2DF8, 0x2DF9, 0x2DFA,
    0x2DFB, 0x2DFC, 0x2DFD, 0x2DFE, 0x2DFF, 0xA66F, 0xA67C, 0xA67D,
    0xA6F0, 0xA6F1, 0xA8E0, 0xA8E1, 0xA8E2, 0xA8E3, 0xA8E4, 0xA8E5,
    0xA8E6, 0xA8E7, 0xA8E8, 0xA8E9, 0xA8EA, 0xA8EB, 0xA8EC, 0xA8ED,
    0xA8EE, 0xA8EF, 0xA8F0, 0xA8F1, 0xAAB0, 0xAAB2, 0xAAB3, 0xAAB7,
    0xAAB8, 0xAABE, 0xAABF, 0xAAC1, 0xFE20, 0xFE21, 0xFE22, 0xFE23,
    0xFE24, 0xFE25, 0xFE26, 0x10A0F, 0x10A38, 0x1D185, 0x1D186, 0x1D187,
    0x1D188, 0x1D189, 0x1D1AA, 0x1D1AB, 0x1D1AC, 0x1D1AD, 0x1D242, 0x1D243,
    0x1D244,
]


def supports_kitty_graphics() -> bool:
    """检测当前终端是否支持 Kitty Graphics Protocol（如 Rex/Ghostty/Kitty/WezTerm）。"""
    override = os.environ.get("WECHEAT_IMAGE_MODE", "").strip().lower()
    if override == "kitty":
        return True
    if override == "halfblock":
        return False
    prog = os.environ.get("TERM_PROGRAM", "").strip().lower()
    term = os.environ.get("TERM", "").strip().lower()
    if os.environ.get("KITTY_WINDOW_ID"):
        return True
    return prog in ("rex", "ghostty", "wezterm", "kitty") or ("kitty" in term) or ("ghostty" in term)


def fit_image_cells(img_w: int, img_h: int, max_cols: int = 34, max_rows: int = 14):
    """按终端单元格约 1:2 宽高比计算不拉伸、无黑边的显示尺寸 (cols, rows)。"""
    if img_w <= 0 or img_h <= 0:
        return max_cols, max_rows
    # 在像素等价空间中（1 col ≈ 1 宽，1 row ≈ 2 高），目标纵横比 = img_w / img_h
    ratio = img_w / float(img_h)
    # 尝试按最大高度定宽
    rows = max_rows
    cols = max(4, min(max_cols, round(rows * 2.0 * ratio)))
    # 若宽度触顶，反算高度
    if cols >= max_cols:
        cols = max_cols
        rows = max(3, min(max_rows, round(cols / (2.0 * ratio))))
    return int(cols), int(rows)


def kitty_delete_sequence(image_id: int) -> str:
    esc = chr(27)
    return esc + f"_Ga=d,d=i,i={image_id},q=2" + esc + chr(92)


def prepare_kitty_image(data: bytes, image_id: int, max_cols: int = 34, max_rows: int = 14, px_per_col: int = 24):
    """把图片转为适合终端显示的 PNG，返回 (escape_seq_str, cols, rows, orig_w, orig_h)。"""
    import base64
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        orig_w, orig_h = im.size
        cols, rows = fit_image_cells(orig_w, orig_h, max_cols=max_cols, max_rows=max_rows)
        # 限制传输分辨率在 Retina 清晰范围（约 24px/col），既清晰又秒传
        im = im.convert("RGB")
        im.thumbnail((cols * px_per_col, rows * px_per_col * 2), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        png_bytes = buf.getvalue()

    b64 = base64.b64encode(png_bytes).decode("ascii")
    esc = chr(27)
    chunks = []
    step = 4096
    for i in range(0, len(b64), step):
        part = b64[i:i + step]
        more = 1 if (i + step < len(b64)) else 0
        if i == 0:
            header = f"a=T,f=100,U=1,q=2,i={image_id},c={cols},r={rows},m={more}"
        else:
            header = f"m={more}"
        chunks.append(esc + "_G" + header + ";" + part + esc + chr(92))
    return "".join(chunks), cols, rows, orig_w, orig_h


def build_kitty_placeholder(image_id: int, cols: int, rows: int, left_pad: int = 0):
    """构造 Kitty Unicode Placeholder 网格（U+10EEEE + 行列变音符 + 前景色编码 image_id）。"""
    from rich.style import Style
    from rich.text import Text

    r = (image_id >> 16) & 0xFF
    g = (image_id >> 8) & 0xFF
    b = image_id & 0xFF
    style = Style(color="#%02x%02x%02x" % (r, g, b))
    pad = " " * max(0, left_pad)
    newline = chr(10)
    out = Text()
    for row in range(min(rows, len(KITTY_DIACRITICS))):
        if pad:
            out.append(pad)
        r_mark = chr(KITTY_DIACRITICS[row])
        for col in range(min(cols, len(KITTY_DIACRITICS))):
            out.append(KITTY_PLACEHOLDER + r_mark + chr(KITTY_DIACRITICS[col]), style=style)
        if row + 1 < rows:
            out.append(newline)
    return out


def render_halfblock_bytes(data: bytes, width=34, height=14):
    """无黑边等比半块字符渲染（作为不支持 Kitty 协议终端的兜底）。"""
    from PIL import Image
    from rich.style import Style
    from rich.text import Text

    upper = chr(0x2580)
    newline = chr(10)
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        cols, rows = fit_image_cells(im.width, im.height, max_cols=width, max_rows=height)
        im = im.resize((cols, rows * 2), Image.LANCZOS)
    text = Text()
    for y in range(0, rows * 2, 2):
        for x in range(cols):
            top = im.getpixel((x, y))
            bottom = im.getpixel((x, y + 1))
            text.append(
                upper,
                style=Style(color="#" + "%02x%02x%02x" % top, bgcolor="#" + "%02x%02x%02x" % bottom),
            )
        if y + 2 < rows * 2:
            text.append(newline)
    return text


def render_halfblock(path, width=34, height=14, image_aes=None, image_xor=None):
    return render_halfblock_bytes(decode_dat(path, image_aes=image_aes, image_xor=image_xor), width=width, height=height)
