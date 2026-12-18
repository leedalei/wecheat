/*
 * memkeys：只读扫描微信进程内存，精确查找 WeChat 4.x V2 图片的 16 字节 AES-128-ECB 密钥。
 *
 * 关键原理：
 *   1) V2 容器偏移 15+aes_len 处是 PKCS7 全 0x10 块的密文，用真密钥 AES-128-ECB 解密必得 16 个 0x10（误报率 2^-128）。
 *   2) WeChat 4.2+ 在内存中将图片密钥用 32 字节静态掩码做 XOR 混淆存放（读取时才临时异或还原）。
 *      传入动态提取的 64 字符十六进制掩码后，先做反混淆扫描（<1秒命中），再回退明文扫描。
 *
 * 仅读取目标进程内存，不注入、不暂停、不修改微信。
 * 用法:
 *   memkeys <pid> <v2-sample.dat> <out-file> [mask-hex-64]
 *   memkeys --file <v2-sample.dat> <mem-file> <out-file> [mask-hex-64]
 */
#include <CommonCrypto/CommonCryptor.h>
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WINDOW 16
#define MAX_REGION ((unsigned long long)512 << 20)
#define HT_SIZE (1u << 21)

static const unsigned char V2_MAGIC[6] = {0x07, 0x08, 0x56, 0x32, 0x08, 0x07};
static const unsigned char PKCS7_FULL[16] = {
    0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x10,
    0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x10
};

static uint64_t ht_key[HT_SIZE];
static unsigned char ht_used[HT_SIZE];

static void ht_clear(void) {
    memset(ht_used, 0, sizeof(ht_used));
}

static uint64_t fnv1a(const unsigned char *p) {
    uint64_t h = 1469598103934665603ULL;
    for (int i = 0; i < WINDOW; i++) {
        h ^= (uint64_t)p[i];
        h *= 1099511628211ULL;
    }
    return h;
}

static int seen_before(const unsigned char *p) {
    uint64_t h = fnv1a(p);
    unsigned int idx = (unsigned int)(h & (HT_SIZE - 1));
    for (int probe = 0; probe < 8; probe++) {
        unsigned int slot = (idx + (unsigned int)probe) & (HT_SIZE - 1);
        if (!ht_used[slot]) {
            ht_key[slot] = h;
            ht_used[slot] = 1;
            return 0;
        }
        if (ht_key[slot] == h) return 1;
    }
    return 0;
}

static inline int is_alnum_ascii(unsigned char c) {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

static inline int is_printable_ascii(unsigned char c) {
    return c >= 0x21 && c <= 0x7E;
}

static inline int hex_val(unsigned char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int parse_hex(const char *s, unsigned char *out, size_t nbytes) {
    if (strlen(s) < nbytes * 2) return -1;
    for (size_t i = 0; i < nbytes; i++) {
        int hi = hex_val((unsigned char)s[i * 2]);
        int lo = hex_val((unsigned char)s[i * 2 + 1]);
        if (hi < 0 || lo < 0) return -1;
        out[i] = (unsigned char)((hi << 4) | lo);
    }
    return 0;
}

static int check_key(const unsigned char *key, const unsigned char *pad_cipher) {
    unsigned char out[WINDOW];
    size_t moved = 0;
    CCCryptorStatus st = CCCrypt(
        kCCDecrypt, kCCAlgorithmAES, kCCOptionECBMode,
        key, WINDOW, NULL,
        pad_cipher, WINDOW,
        out, WINDOW, &moved
    );
    return (st == kCCSuccess && moved == WINDOW && memcmp(out, PKCS7_FULL, WINDOW) == 0);
}

static int try_candidate(const unsigned char *cand, const unsigned char *pad_cipher,
                         unsigned long long *tested, unsigned char found_key[WINDOW]) {
    if (seen_before(cand)) return 0;
    (*tested)++;
    if (check_key(cand, pad_cipher)) {
        memcpy(found_key, cand, WINDOW);
        return 1;
    }
    return 0;
}

static int load_pad_cipher(const char *path, unsigned char pad_cipher[WINDOW]) {
    FILE *f = fopen(path, "rb");
    if (!f) {
        fprintf(stderr, "cannot open sample: %s\n", path);
        return -1;
    }
    unsigned char hdr[15];
    if (fread(hdr, 1, 15, f) != 15) {
        fclose(f);
        fprintf(stderr, "sample too short\n");
        return -1;
    }
    if (memcmp(hdr, V2_MAGIC, 6) != 0) {
        fclose(f);
        fprintf(stderr, "sample is not WeChat V2 image container\n");
        return -1;
    }
    uint32_t aes_len = (uint32_t)hdr[6] | ((uint32_t)hdr[7] << 8)
                     | ((uint32_t)hdr[8] << 16) | ((uint32_t)hdr[9] << 24);
    if (aes_len == 0 || (aes_len % 16) != 0) {
        fclose(f);
        fprintf(stderr, "unsupported aes_len=%u\n", aes_len);
        return -1;
    }
    if (fseek(f, (long)(15 + aes_len), SEEK_SET) != 0 || fread(pad_cipher, 1, WINDOW, f) != WINDOW) {
        fclose(f);
        fprintf(stderr, "cannot read padding block\n");
        return -1;
    }
    fclose(f);
    return 0;
}

typedef struct {
    unsigned char *data;
    size_t len;
} Chunk;

static int scan_masked(const Chunk *chunks, size_t nchunks,
                       const unsigned char *pad_cipher, const unsigned char mask[32],
                       int printable_only, unsigned char found_key[WINDOW]) {
    ht_clear();
    unsigned long long tested = 0;
    unsigned char unm[32];

    for (size_t c = 0; c < nchunks; c++) {
        const unsigned char *buf = chunks[c].data;
        size_t len = chunks[c].len;
        if (len < WINDOW) continue;

        if (printable_only) {
            /* 逐字节找 buf[i+k]^mask[k] 全部为可打印 ASCII 的位置（极速剪枝） */
            for (size_t i = 0; i + WINDOW <= len; i++) {
                if (!is_printable_ascii((unsigned char)(buf[i] ^ mask[0]))) continue;
                if (!is_printable_ascii((unsigned char)(buf[i + 1] ^ mask[1]))) continue;
                if (!is_printable_ascii((unsigned char)(buf[i + 2] ^ mask[2]))) continue;
                if (!is_printable_ascii((unsigned char)(buf[i + 3] ^ mask[3]))) continue;
                int ok = 1;
                for (int k = 0; k < WINDOW; k++) {
                    unm[k] = (unsigned char)(buf[i + k] ^ mask[k]);
                    if (!is_printable_ascii(unm[k])) { ok = 0; break; }
                }
                if (!ok) continue;
                if (try_candidate(unm, pad_cipher, &tested, found_key)) {
                    fprintf(stderr, "match masked(ascii) tested=%llu\n", tested);
                    return 1;
                }
                /* 若后续 16 字节也是 hex，则也尝试 32 字符 hex 解码为 16 字节原始密钥 */
                if (i + 32 <= len) {
                    int all_hex = 1;
                    for (int k = 0; k < 16; k++) {
                        if (hex_val(unm[k]) < 0) { all_hex = 0; break; }
                    }
                    if (all_hex) {
                        for (int k = 16; k < 32; k++) {
                            unm[k] = (unsigned char)(buf[i + k] ^ mask[k]);
                            if (hex_val(unm[k]) < 0) { all_hex = 0; break; }
                        }
                    }
                    if (all_hex) {
                        unsigned char raw[WINDOW];
                        for (int k = 0; k < WINDOW; k++) {
                            raw[k] = (unsigned char)((hex_val(unm[k * 2]) << 4) | hex_val(unm[k * 2 + 1]));
                        }
                        if (try_candidate(raw, pad_cipher, &tested, found_key)) {
                            fprintf(stderr, "match masked(hex32) tested=%llu\n", tested);
                            return 1;
                        }
                    }
                }
            }
        } else {
            /* 4 字节对齐的原始异或反混淆（兜底非可打印 16 字节密钥） */
            for (size_t i = 0; i + WINDOW <= len; i += 4) {
                for (int k = 0; k < WINDOW; k++) unm[k] = (unsigned char)(buf[i + k] ^ mask[k]);
                if (try_candidate(unm, pad_cipher, &tested, found_key)) {
                    fprintf(stderr, "match masked(raw4) tested=%llu\n", tested);
                    return 1;
                }
            }
        }
    }
    fprintf(stderr, "pass masked(printable=%d) tested=%llu found=0\n", printable_only, tested);
    fflush(stderr);
    return 0;
}

static int scan_plain(const Chunk *chunks, size_t nchunks,
                      const unsigned char *pad_cipher, int mode,
                      unsigned char found_key[WINDOW]) {
    ht_clear();
    unsigned long long tested = 0;

    for (size_t c = 0; c < nchunks; c++) {
        const unsigned char *buf = chunks[c].data;
        size_t len = chunks[c].len;
        if (len < WINDOW) continue;

        if (mode == 0 || mode == 2) {
            size_t run = 0;
            for (size_t i = 0; i < len; i++) {
                int ok = (mode == 0) ? is_alnum_ascii(buf[i]) : is_printable_ascii(buf[i]);
                if (ok) {
                    run++;
                    if (run >= WINDOW) {
                        if (try_candidate(buf + i + 1 - WINDOW, pad_cipher, &tested, found_key)) {
                            fprintf(stderr, "match plain mode=%d tested=%llu\n", mode, tested);
                            return 1;
                        }
                    }
                } else {
                    run = 0;
                }
            }
        } else if (mode == 1) {
            size_t run = 0;
            for (size_t i = 0; i < len; i++) {
                if (hex_val(buf[i]) >= 0) {
                    run++;
                    if (run >= 32) {
                        const unsigned char *h = buf + i + 1 - 32;
                        unsigned char raw[WINDOW];
                        for (int k = 0; k < WINDOW; k++) {
                            raw[k] = (unsigned char)((hex_val(h[k * 2]) << 4) | hex_val(h[k * 2 + 1]));
                        }
                        if (try_candidate(raw, pad_cipher, &tested, found_key)) {
                            fprintf(stderr, "match plain mode=1(hex32) tested=%llu\n", tested);
                            return 1;
                        }
                    }
                } else {
                    run = 0;
                }
            }
        }
    }
    fprintf(stderr, "pass plain mode=%d tested=%llu found=0\n", mode, tested);
    fflush(stderr);
    return 0;
}

static int run_all_passes(const Chunk *chunks, size_t nchunks,
                          const unsigned char *pad_cipher,
                          int has_mask, const unsigned char mask[32],
                          unsigned char found_key[WINDOW]) {
    if (has_mask) {
        if (scan_masked(chunks, nchunks, pad_cipher, mask, 1, found_key)) return 1;
    }
    for (int mode = 0; mode <= 2; mode++) {
        if (scan_plain(chunks, nchunks, pad_cipher, mode, found_key)) return 1;
    }
    if (has_mask) {
        if (scan_masked(chunks, nchunks, pad_cipher, mask, 0, found_key)) return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: memkeys <pid> <v2-sample.dat> <out-file> [mask-hex-64]\n");
        return 2;
    }

    unsigned char pad_cipher[WINDOW];
    if (load_pad_cipher(argv[2], pad_cipher) != 0) return 2;

    if (strcmp(argv[1], "--file") == 0) {
        if (argc < 5) return 2;
        unsigned char mask[32];
        int has_mask = (argc > 5 && parse_hex(argv[5], mask, 32) == 0);
        FILE *f = fopen(argv[3], "rb");
        if (!f) return 2;
        fseek(f, 0, SEEK_END);
        long sz = ftell(f);
        fseek(f, 0, SEEK_SET);
        unsigned char *buf = (unsigned char *)malloc((size_t)sz);
        if (!buf) { fclose(f); return 2; }
        size_t got = fread(buf, 1, (size_t)sz, f);
        fclose(f);
        Chunk ch = { buf, got };
        unsigned char key[WINDOW];
        int ok = run_all_passes(&ch, 1, pad_cipher, has_mask, mask, key);
        free(buf);
        if (!ok) return 3;
        FILE *out = fopen(argv[4], "wb");
        if (!out) return 2;
        fwrite(key, 1, WINDOW, out);
        fclose(out);
        return 0;
    }

    unsigned char mask[32];
    int has_mask = (argc > 4 && parse_hex(argv[4], mask, 32) == 0);

    pid_t pid = (pid_t)atoi(argv[1]);
    FILE *out = fopen(argv[3], "wb");
    if (!out) {
        fprintf(stderr, "cannot open out\n");
        return 2;
    }

    mach_port_t task = MACH_PORT_NULL;
    kern_return_t kr = task_for_pid(mach_task_self(), pid, &task);
    if (kr != KERN_SUCCESS) {
        fprintf(stderr, "task_for_pid failed: %s (%d)\n", mach_error_string(kr), (int)kr);
        fclose(out);
        return 1;
    }

    size_t cap = 2048, nchunks = 0;
    Chunk *chunks = (Chunk *)malloc(cap * sizeof(Chunk));
    vm_address_t addr = 0;
    natural_t depth = 0;
    unsigned long long total_bytes = 0;
    unsigned long long submaps = 0;

    while (1) {
        vm_address_t region = addr;
        vm_size_t size = 0;
        vm_region_submap_info_data_64_t info;
        mach_msg_type_number_t count = VM_REGION_SUBMAP_INFO_COUNT_64;
        kr = vm_region_recurse_64(task, &region, &size, &depth,
                                  (vm_region_info_t)&info, &count);
        if (kr != KERN_SUCCESS) break;

        if (info.is_submap) {
            depth++;
            submaps++;
            addr = region;
            continue;
        }

        int readable = (info.protection & VM_PROT_READ) != 0;
        int writable = (info.protection & VM_PROT_WRITE) != 0;
        int private_ro = readable && !writable && (info.share_mode == SM_PRIVATE || info.share_mode == SM_COW);
        if (((readable && writable) || private_ro) && size >= WINDOW && size <= MAX_REGION) {
            unsigned char *buf = (unsigned char *)malloc(size);
            if (buf) {
                vm_size_t got = size;
                kr = vm_read_overwrite(task, region, size, (vm_address_t)buf, &got);
                if (kr == KERN_SUCCESS && got >= WINDOW) {
                    if (nchunks == cap) {
                        cap *= 2;
                        chunks = (Chunk *)realloc(chunks, cap * sizeof(Chunk));
                    }
                    chunks[nchunks].data = buf;
                    chunks[nchunks].len = (size_t)got;
                    nchunks++;
                    total_bytes += got;
                } else {
                    free(buf);
                }
            }
        }
        if (region + size < addr) break;
        addr = region + size;
        if (addr == 0) break;
    }
    fprintf(stderr, "snapshot regions=%zu submaps=%llu bytes=%lluMB mask=%d\n",
            nchunks, submaps, total_bytes >> 20, has_mask);
    fflush(stderr);

    unsigned char found_key[WINDOW];
    int ok = run_all_passes(chunks, nchunks, pad_cipher, has_mask, mask, found_key);

    for (size_t i = 0; i < nchunks; i++) free(chunks[i].data);
    free(chunks);

    if (ok) {
        fwrite(found_key, 1, WINDOW, out);
        fflush(out);
    }
    fclose(out);
    return ok ? 0 : 3;
}
