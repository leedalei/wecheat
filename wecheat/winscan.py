"""Windows 平台原生只读微信内存扫描（纯 ctypes 调用 kernel32，无需任何外部编译器）。"""
from __future__ import annotations

import concurrent.futures
import ctypes
import hashlib
import hmac
import os
import pathlib
import re
import struct
import subprocess

from .keys import HMAC_KDF_ITER, HMAC_SIZE, KDF_ITER, KEY_SIZE, PAGE_SIZE, SALT_SIZE

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE_PROTECTS = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}
MAX_REGION = 128 << 20


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", ctypes.c_uint32),
        ("PartitionId", ctypes.c_uint16),
        ("RegionSize", ctypes.c_size_t),
        ("State", ctypes.c_uint32),
        ("Protect", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
    ]


def find_wechat_pid_windows():
    """查找 Windows 微信 4.x 主进程（Weixin.exe 或 WeChat.exe，选内存占用最大者）。"""
    best_pid = None
    best_mem = -1
    for image in ("Weixin.exe", "WeChat.exe"):
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq " + image, "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5,
            )
        except Exception:
            continue
        for line in proc.stdout.splitlines():
            parts = [p.strip().strip('"') for p in line.split('","')]
            if len(parts) >= 5 and parts[0].lower() == image.lower() and parts[1].isdigit():
                pid = int(parts[1])
                mem_digits = "".join(ch for ch in parts[4] if ch.isdigit())
                mem_kb = int(mem_digits) if mem_digits else 0
                if mem_kb > best_mem:
                    best_mem = mem_kb
                    best_pid = pid
    return best_pid


def _iter_process_chunks(pid: int):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.VirtualQueryEx.restype = ctypes.c_size_t
    kernel32.VirtualQueryEx.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t
    ]
    kernel32.ReadProcessMemory.restype = ctypes.c_int
    kernel32.ReadProcessMemory.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
    ]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    handle = kernel32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        raise RuntimeError("OpenProcess 失败（code=" + str(err) + "），请尝试以管理员身份运行终端")

    try:
        addr = 0
        max_addr = 0x7FFFFFFFFFFF
        mbi = MEMORY_BASIC_INFORMATION()
        while addr < max_addr:
            res = kernel32.VirtualQueryEx(handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
            if not res:
                break
            size = int(mbi.RegionSize or 0)
            if size <= 0:
                break
            prot = int(mbi.Protect or 0)
            if (
                mbi.State == MEM_COMMIT
                and (prot & 0xFF) in READABLE_PROTECTS
                and not (prot & (PAGE_GUARD | PAGE_NOACCESS))
                and 64 <= size <= MAX_REGION
            ):
                buf = ctypes.create_string_buffer(size)
                got = ctypes.c_size_t(0)
                if kernel32.ReadProcessMemory(handle, ctypes.c_void_p(addr), buf, size, ctypes.byref(got)) and got.value >= 64:
                    yield buf.raw[: got.value]
            nxt = addr + size
            if nxt <= addr:
                break
            addr = nxt
    finally:
        kernel32.CloseHandle(handle)


def _verify_raw_page1(raw_key: bytes, page1: bytes) -> bool:
    salt = page1[:SALT_SIZE]
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = hashlib.pbkdf2_hmac("sha512", raw_key, mac_salt, HMAC_KDF_ITER, dklen=KEY_SIZE)
    digest = hmac.new(mac_key, page1[SALT_SIZE : PAGE_SIZE - HMAC_SIZE] + struct.pack("<I", 1), hashlib.sha512).digest()
    return hmac.compare_digest(digest, page1[PAGE_SIZE - HMAC_SIZE :])


def scan_db_keys_windows(pid: int, dbs: list, raw_only: bool = False):
    """Windows 只读内存扫描 SQLCipher 4 数据库密钥，返回 (passphrase | None, {salt_hex: raw_key})。"""
    targets = []
    for p in dbs[:64]:
        try:
            page1 = pathlib.Path(p).read_bytes()[:PAGE_SIZE]
        except OSError:
            continue
        if len(page1) != PAGE_SIZE:
            continue
        salt = page1[:SALT_SIZE]
        targets.append({
            "page1": page1,
            "salt": salt,
            "salt_hex_lo": salt.hex().encode("ascii"),
            "salt_hex_hi": salt.hex().upper().encode("ascii"),
            "found": None,
        })
    if not targets:
        raise RuntimeError("未找到有效的微信数据库文件")

    hex_re = re.compile(rb"(?<![0-9a-fA-F])([0-9a-fA-F]{64}|[0-9a-fA-F]{96})(?![0-9a-fA-F])")
    pass_cands = set()
    raw_keys = {}

    for chunk in _iter_process_chunks(pid):
        # Pass 1: salt 锚点与 x'<64hex><32salt>'
        for t in targets:
            if t["found"] is not None:
                continue
            for shex in (t["salt_hex_lo"], t["salt_hex_hi"]):
                pos = 0
                while True:
                    idx = chunk.find(shex, pos)
                    if idx < 0:
                        break
                    if idx >= 64:
                        h64 = chunk[idx - 64 : idx]
                        try:
                            cand = bytes.fromhex(h64.decode("ascii"))
                            if _verify_raw_page1(cand, t["page1"]):
                                t["found"] = cand
                                raw_keys[t["salt"].hex()] = cand
                                break
                        except ValueError:
                            pass
                    pos = idx + 32
                if t["found"] is not None:
                    break
            if t["found"] is not None:
                continue
            pos = 0
            while True:
                idx = chunk.find(t["salt"], pos)
                if idx < 0:
                    break
                if idx >= KEY_SIZE and _verify_raw_page1(chunk[idx - KEY_SIZE : idx], t["page1"]):
                    cand = chunk[idx - KEY_SIZE : idx]
                    t["found"] = cand
                    raw_keys[t["salt"].hex()] = cand
                    break
                if idx + SALT_SIZE + KEY_SIZE <= len(chunk) and _verify_raw_page1(chunk[idx + SALT_SIZE : idx + SALT_SIZE + KEY_SIZE], t["page1"]):
                    cand = chunk[idx + SALT_SIZE : idx + SALT_SIZE + KEY_SIZE]
                    t["found"] = cand
                    raw_keys[t["salt"].hex()] = cand
                    break
                pos = idx + 1

        if not raw_only:
            for m in hex_re.finditer(chunk):
                raw = bytes.fromhex(m.group(1)[:64].decode("ascii"))
                if len(set(raw)) >= 12:
                    pass_cands.add(raw)

    passphrase = None
    if not raw_only and pass_cands:
        t0 = targets[0]
        salt0 = t0["salt"]
        page0 = t0["page1"]

        def _check(cand: bytes):
            rk = hashlib.pbkdf2_hmac("sha512", cand, salt0, KDF_ITER, dklen=KEY_SIZE)
            return cand if _verify_raw_page1(rk, page0) else None

        workers = min(max(os.cpu_count() or 4, 2), 16)
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            for res in ex.map(_check, pass_cands):
                if res is not None:
                    passphrase = res
                    break

    if passphrase is None and not raw_keys:
        raise RuntimeError("扫描未找到数据库密钥（请确认微信 4.x 已登录且以管理员身份运行终端）")
    return passphrase, raw_keys


def scan_image_key_windows(pid: int, sample_path) -> bytes:
    """Windows 只读内存扫描 V2 图片 16 字节 AES-128-ECB 密钥（PKCS7 零误报）。"""
    from Crypto.Cipher import AES

    from .media import V2_MAGIC

    data = pathlib.Path(sample_path).read_bytes()
    if len(data) < 31 or data[:6] != V2_MAGIC:
        raise RuntimeError("样本不是合法的 V2 图片容器")
    aes_len = struct.unpack("<I", data[6:10])[0]
    pad_cipher = data[15 + aes_len : 15 + aes_len + 16]
    if len(pad_cipher) != 16:
        raise RuntimeError("样本加密区长度不足")
    pkcs7_full = bytes([16]) * 16

    seen = set()
    ascii_re = re.compile(rb"[0-9A-Za-z]{16,32}")
    for chunk in _iter_process_chunks(pid):
        for m in ascii_re.finditer(chunk):
            seq = m.group(0)
            cands = [seq[:16]]
            if len(seq) == 32:
                try:
                    cands.append(bytes.fromhex(seq.decode("ascii")))
                except ValueError:
                    pass
            for cand in cands:
                if cand in seen or len(cand) != 16:
                    continue
                seen.add(cand)
                if AES.new(cand, AES.MODE_ECB).decrypt(pad_cipher) == pkcs7_full:
                    return cand
    raise RuntimeError("未能从 Windows 微信内存中扫描到 V2 图片密钥")
