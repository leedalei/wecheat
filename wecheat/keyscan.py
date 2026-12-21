"""图片密钥获取：动态提取 WeChat 内存混淆掩码 + 只读扫描（V2 PKCS7 零误报）+ 离线推算 XOR 密钥。"""
from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import platform
import sys
try:
    import pwd
except ImportError:
    pwd = None
import struct
import subprocess
import tempfile

from .config import DEFAULT_IMAGE_KEY_FILE, HOME
from .media import V2_MAGIC, attach_root, decode_dat, detect_xor_key

NATIVE_DIR = pathlib.Path(__file__).with_name("native")
HELPER = NATIVE_DIR / "memkeys"
HELPER_SRC = NATIVE_DIR / "memkeys.c"
CACHE_BIN_DIR = HOME / ".cache" / "wecheat" / "bin"
WECHAT_DYLIB = pathlib.Path("/Applications/WeChat.app/Contents/Resources/wechat.dylib")


def find_wechat_pid():
    """跨平台匹配微信主进程（macOS 按可执行路径，Windows 查 Weixin.exe / WeChat.exe）。"""
    if platform.system() == "Windows":
        from .winscan import find_wechat_pid_windows

        return find_wechat_pid_windows()
    proc = subprocess.run(["ps", "-Ao", "pid,comm"], capture_output=True, text=True)
    for line in proc.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        pid, comm = parts[0], parts[1].strip()
        if pid.isdigit() and comm.endswith("MacOS/WeChat"):
            return int(pid)
    return None


def extract_xor_mask(dylib_path=WECHAT_DYLIB):
    """动态从 WeChat 4.x wechat.dylib 的 arm64 切片中提取 32 字节图片密钥内存混淆掩码。"""
    path = pathlib.Path(dylib_path)
    if not path.is_file():
        return None
    data = path.read_bytes()
    if data[:4] == bytes([0xCA, 0xFE, 0xBA, 0xBE]):
        _, nfat = struct.unpack(">II", data[:8])
        arm_off = arm_sz = 0
        for i in range(nfat):
            cpu, _, off, sz, _ = struct.unpack(">IIIII", data[8 + i * 20:28 + i * 20])
            if cpu == 0x0100000C:
                arm_off, arm_sz = off, sz
                break
        if arm_sz == 0:
            return None
        arm = data[arm_off:arm_off + arm_sz]
    else:
        arm = data

    cf_off = arm.find(b"cfcd208495d565ef66e7dff9f98764da")
    if cf_off < 0:
        return None

    ncmds = struct.unpack("<I", arm[16:20])[0]
    pos = 32
    segs = []
    text_off = text_sz = text_vm = 0
    cf_vm = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack("<II", arm[pos:pos + 8])
        if cmd == 0x19:
            vmaddr, _, fileoff, filesize = struct.unpack("<QQQQ", arm[pos + 24:pos + 56])
            segs.append((vmaddr, filesize, fileoff))
            if fileoff <= cf_off < fileoff + filesize:
                cf_vm = vmaddr + (cf_off - fileoff)
            nsects = struct.unpack("<I", arm[pos + 64:pos + 68])[0]
            spos = pos + 72
            for _ in range(nsects):
                sname = arm[spos:spos + 16].rstrip(bytes([0])).decode("ascii", "replace")
                svm, ssz, soff = struct.unpack("<QQI", arm[spos + 32:spos + 52])
                if sname == "__text":
                    text_vm, text_sz, text_off = svm, ssz, soff
                spos += 80
        pos += cmdsize
    if cf_vm is None or text_sz == 0:
        return None

    def vm_to_file(vm):
        for svm, fsz, foff in segs:
            if svm <= vm < svm + fsz:
                return foff + (vm - svm)
        return None

    words = memoryview(arm[text_off:text_off + text_sz]).cast("I")
    cf_page = cf_vm & ~0xFFF
    ref_idx = None
    for idx in range(len(words) - 6):
        w = words[idx]
        if (w & 0x9F000000) != 0x90000000:
            continue
        pc = text_vm + idx * 4
        imm = ((((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 0x3)) << 12
        if imm & (1 << 32):
            imm -= (1 << 33)
        if (pc & ~0xFFF) + imm != cf_page:
            continue
        rd = w & 0x1F
        for j in range(1, 6):
            w2 = words[idx + j]
            if (w2 & 0xFFC00000) == 0x91000000 and ((w2 >> 5) & 0x1F) == rd:
                if cf_page + ((w2 >> 10) & 0xFFF) == cf_vm:
                    ref_idx = idx
                    break
        if ref_idx is not None:
            break
    if ref_idx is None:
        return None

    def find_mask_in_func(func_vm):
        fidx = (func_vm - text_vm) // 4
        if fidx < 0 or fidx + 80 >= len(words):
            return None
        for k in range(fidx, fidx + 80):
            w = words[k]
            if (w & 0x9F000000) != 0x90000000:
                continue
            pc = text_vm + k * 4
            imm = ((((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 0x3)) << 12
            if imm & (1 << 32):
                imm -= (1 << 33)
            page = (pc & ~0xFFF) + imm
            rd = w & 0x1F
            q0_off = q1_off = None
            for m in range(1, 5):
                wm = words[k + m]
                if (wm & 0xFFC00000) == 0x3DC00000 and ((wm >> 5) & 0x1F) == rd:
                    rt = wm & 0x1F
                    off12 = ((wm >> 10) & 0xFFF) * 16
                    if rt == 0:
                        q0_off = off12
                    elif rt == 1:
                        q1_off = off12
            if q0_off is not None and q1_off == q0_off + 16:
                foff = vm_to_file(page + q0_off)
                if foff is not None:
                    return arm[foff:foff + 32]
        return None

    for k in range(max(0, ref_idx - 256), ref_idx):
        w = words[k]
        if (w & 0xFC000000) == 0x94000000:
            imm26 = w & 0x3FFFFFF
            if imm26 & (1 << 25):
                imm26 -= (1 << 26)
            target = (text_vm + k * 4) + imm26 * 4
            mask = find_mask_in_func(target)
            if mask:
                return mask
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
    """运行 V2 零误报扫描工具（兼容 macOS 预编译二进制与 Windows 原生内存扫描）。"""
    if platform.system() == "Windows":
        from .winscan import scan_image_key_windows

        return scan_image_key_windows(pid, sample)

    meipass = getattr(sys, "_MEIPASS", None)
    ndir = (pathlib.Path(meipass) / "wecheat" / "native") if meipass and (pathlib.Path(meipass) / "wecheat" / "native").is_dir() else NATIVE_DIR
    prebuilt = ndir / "memkeys"
    src = ndir / "memkeys.c"
    if prebuilt.is_file() and (not src.is_file() or prebuilt.stat().st_mtime >= src.stat().st_mtime):
        helper_path = prebuilt
    elif src.is_file():
        src_hash = hashlib.sha256(src.read_bytes()).hexdigest()[:10]
        CACHE_BIN_DIR.mkdir(parents=True, exist_ok=True)
        cached = CACHE_BIN_DIR / ("memkeys-" + src_hash)
        if not cached.is_file():
            subprocess.run(["clang", "-O3", "-o", str(cached), str(src)], check=True)
            os.chmod(str(cached), 0o755)
            sudo_user = os.environ.get("SUDO_USER", "").strip()
            if sudo_user and pwd is not None and hasattr(os, "geteuid") and os.geteuid() == 0:
                try:
                    pw = pwd.getpwnam(sudo_user)
                    os.chown(str(CACHE_BIN_DIR), pw.pw_uid, pw.pw_gid)
                    os.chown(str(cached), pw.pw_uid, pw.pw_gid)
                except Exception:
                    pass
        helper_path = cached
    elif prebuilt.is_file():
        helper_path = prebuilt
    else:
        raise RuntimeError("缺少图片扫描组件：" + str(src))

    mask = extract_xor_mask()
    mask_hex = mask.hex() if mask else ""
    if mask_hex:
        print("已从 wechat.dylib 动态提取 32 字节内存混淆掩码")

    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp) / "key.bin"
        argv = [str(helper_path), str(pid), str(sample), str(out)]
        if mask_hex:
            argv.append(mask_hex)
        if os.geteuid() == 0:
            proc = subprocess.run(argv, capture_output=True, text=True)
            if proc.stderr:
                for line in proc.stderr.strip().splitlines()[-5:]:
                    print("  [memkeys] " + line)
            if proc.returncode != 0 or not out.is_file():
                raise RuntimeError("扫描未找到密钥（code=" + str(proc.returncode) + "）")
        else:
            command = " ".join('"' + a + '"' for a in argv)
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
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and pwd is not None and hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            pw = pwd.getpwnam(sudo_user)
            os.chown(str(path.parent), pw.pw_uid, pw.pw_gid)
            os.chown(str(path), pw.pw_uid, pw.pw_gid)
        except Exception:
            pass
    return path
