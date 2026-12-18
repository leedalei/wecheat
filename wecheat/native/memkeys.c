/*
 * memkeys：只读扫描微信进程内存，精确查找 WeChat 4.x V2 图片的 16 字节 AES-128-ECB 密钥。
 *
 * 校验原理（零误报）：
 *   V2 容器头部为 15 字节：6 字节魔数 07 08 56 32 08 07 + 4 字节 aes_len(<I) + 4 字节 xor_len(<I) + 1 字节标志。
 *   当 aes_len 为 16 的整数倍（通常为 1024）时，PKCS7 会追加整块 16 个 0x10。
 *   密文偏移 15 + aes_len 处的 16 字节块，用真密钥 AES-128-ECB 解密必得 16 个 0x10（误报率 2^-128）。
 *
 * 仅读取目标进程内存，不注入、不暂停、不修改微信。
 * 用法: memkeys <pid> <v2-sample.dat> [out-file]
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
        fprintf(stderr, "unsupported aes_len=%u (need multiple of 16)\n", aes_len);
        return -1;
    }
    if (fseek(f, (long)(15 + aes_len), SEEK_SET) != 0 || fread(pad_cipher, 1, WINDOW, f) != WINDOW) {
        fclose(f);
        fprintf(stderr, "cannot read padding block at offset %u\n", 15 + aes_len);
        return -1;
    }
    fclose(f);
    return 0;
}

typedef struct {
    unsigned char *data;
    size_t len;
} Chunk;

static int scan_chunks(const Chunk *chunks, size_t nchunks,
                       const unsigned char *pad_cipher, int mode,
                       unsigned char found_key[WINDOW]) {
    /* mode 0: [0-9a-zA-Z]{16}  mode 1: printable ASCII 0x21..0x7E  mode 2: 8-byte aligned raw */
    ht_clear();
    unsigned long long tested = 0;
    for (size_t c = 0; c < nchunks; c++) {
        const unsigned char *buf = chunks[c].data;
        size_t len = chunks[c].len;
        if (len < WINDOW) continue;
        if (mode == 0 || mode == 1) {
            size_t run = 0;
            for (size_t i = 0; i < len; i++) {
                int ok = (mode == 0) ? is_alnum_ascii(buf[i]) : is_printable_ascii(buf[i]);
                if (ok) {
                    run++;
                    if (run >= WINDOW) {
                        const unsigned char *cand = buf + i + 1 - WINDOW;
                        if (!seen_before(cand)) {
                            tested++;
                            if (check_key(cand, pad_cipher)) {
                                memcpy(found_key, cand, WINDOW);
                                fprintf(stderr, "match mode=%d tested=%llu\n", mode, tested);
                                return 1;
                            }
                        }
                    }
                } else {
                    run = 0;
                }
            }
        } else {
            for (size_t i = 0; i + WINDOW <= len; i += 8) {
                const unsigned char *cand = buf + i;
                if (!seen_before(cand)) {
                    tested++;
                    if (check_key(cand, pad_cipher)) {
                        memcpy(found_key, cand, WINDOW);
                        fprintf(stderr, "match mode=%d tested=%llu\n", mode, tested);
                        return 1;
                    }
                }
            }
        }
    }
    fprintf(stderr, "pass mode=%d tested=%llu found=0\n", mode, tested);
    fflush(stderr);
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "usage: memkeys <pid> <v2-sample.dat> [out-file]\n");
        return 2;
    }

    unsigned char pad_cipher[WINDOW];
    if (load_pad_cipher(argv[2], pad_cipher) != 0) return 2;

    /* --self-test <file-to-scan> mode for unit testing without root */
    if (strcmp(argv[1], "--file") == 0) {
        if (argc < 4) return 2;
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
        int ok = 0;
        for (int mode = 0; mode < 3 && !ok; mode++) {
            ok = scan_chunks(&ch, 1, pad_cipher, mode, key);
        }
        free(buf);
        if (!ok) return 3;
        FILE *out = (argc > 4) ? fopen(argv[4], "wb") : stdout;
        if (!out) return 2;
        fwrite(key, 1, WINDOW, out);
        if (out != stdout) fclose(out);
        return 0;
    }

    pid_t pid = (pid_t)atoi(argv[1]);
    FILE *out = (argc > 3) ? fopen(argv[3], "wb") : stdout;
    if (!out) {
        fprintf(stderr, "cannot open out\n");
        return 2;
    }

    mach_port_t task = MACH_PORT_NULL;
    kern_return_t kr = task_for_pid(mach_task_self(), pid, &task);
    if (kr != KERN_SUCCESS) {
        fprintf(stderr, "task_for_pid failed: %s (%d)\n", mach_error_string(kr), (int)kr);
        if (out != stdout) fclose(out);
        return 1;
    }

    /* 一次性快照所有可读可写区域（约几百 MB），之后在内存中极速多轮匹配 */
    size_t cap = 1024, nchunks = 0;
    Chunk *chunks = (Chunk *)malloc(cap * sizeof(Chunk));
    vm_address_t addr = 0;
    natural_t depth = 0;
    unsigned long long total_bytes = 0;

    while (1) {
        vm_address_t region = addr;
        vm_size_t size = 0;
        vm_region_submap_info_data_64_t info;
        mach_msg_type_number_t count = VM_REGION_SUBMAP_INFO_COUNT_64;
        kr = vm_region_recurse_64(task, &region, &size, &depth,
                                  (vm_region_info_t)&info, &count);
        if (kr != KERN_SUCCESS) break;

        int readable = (info.protection & VM_PROT_READ) != 0;
        int writable = (info.protection & VM_PROT_WRITE) != 0;
        if (readable && writable && size >= WINDOW && size <= MAX_REGION) {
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
        addr = region + size;
        if (addr == 0) break;
    }
    fprintf(stderr, "snapshot regions=%zu bytes=%lluMB\n", nchunks, total_bytes >> 20);
    fflush(stderr);

    unsigned char found_key[WINDOW];
    int ok = 0;
    for (int mode = 0; mode < 3 && !ok; mode++) {
        ok = scan_chunks(chunks, nchunks, pad_cipher, mode, found_key);
    }

    for (size_t i = 0; i < nchunks; i++) free(chunks[i].data);
    free(chunks);

    if (ok) {
        fwrite(found_key, 1, WINDOW, out);
        fflush(out);
    }
    if (out != stdout) fclose(out);
    return ok ? 0 : 3;
}
