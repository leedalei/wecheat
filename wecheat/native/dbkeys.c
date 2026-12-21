/*
 * dbkeys：只读扫描微信进程内存，零误报提取 WeChat 4.x (SQLCipher 4 / WCDB) 数据库密钥。
 *
 * 校验原理（SQLCipher 4 标准）：
 *   每个 .db 文件第 1 页（4096 字节）布局：
 *     [0..15]     16 字节 salt
 *     [16..4015]  4000 字节密文
 *     [4016..4031] 16 字节 IV
 *     [4032..4095] 64 字节 HMAC-SHA512
 *   mac_salt = salt XOR 0x3a
 *   mac_key  = PBKDF2-HMAC-SHA512(raw_key, mac_salt, iter=2, dklen=32)
 *   HMAC-SHA512(mac_key, page1[16:4032] || le32(1)) == page1[4032:4096]
 *   误报率 2^-512。
 *
 * 双引擎扫描（仅只读扫描目标进程内存，不注入、不暂停、不修改微信）：
 *   Pass 1 (raw_key，极速 <1s)：按各 .db 文件头 salt 匹配内存中的 x'<64hex><32salt>'
 *          以及原始 16 字节 salt 附近窗口内的 32 字节 raw_key。
 *   Pass 2 (passphrase，多核并发)：收集去重后的 64 字符十六进制主口令候选，
 *          经 PBKDF2-HMAC-SHA512(256000) 派生后验证 Page 1 HMAC-SHA512。
 *
 * 用法:
 *   dbkeys <pid> <out-file> [--raw-only] <db1> [db2 ...]
 *   dbkeys --file <mem-file> <out-file> [--raw-only] <db1> [db2 ...]
 */
#include <CommonCrypto/CommonCryptor.h>
#include <CommonCrypto/CommonHMAC.h>
#include <CommonCrypto/CommonKeyDerivation.h>
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define PAGE_SIZE_DB 4096
#define SALT_LEN 16
#define KEY_LEN 32
#define HMAC_LEN 64
#define KDF_ITER 256000
#define HMAC_KDF_ITER 2
#define MAX_REGION ((unsigned long long)512 << 20)
#define MAX_DBS 64
#define HT_SIZE (1u << 18)

typedef struct {
    unsigned char *data;
    size_t len;
} Chunk;

typedef struct {
    unsigned char page1[PAGE_SIZE_DB];
    unsigned char salt[SALT_LEN];
    unsigned char mac_salt[SALT_LEN];
    char salt_hex_lo[33];
    char salt_hex_hi[33];
    int found_raw;
    unsigned char raw_key[KEY_LEN];
} DbTarget;

static inline int hex_val(unsigned char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int decode_hex(const unsigned char *src, unsigned char *dst, size_t nbytes) {
    for (size_t i = 0; i < nbytes; i++) {
        int hi = hex_val(src[i * 2]);
        int lo = hex_val(src[i * 2 + 1]);
        if (hi < 0 || lo < 0) return -1;
        dst[i] = (unsigned char)((hi << 4) | lo);
    }
    return 0;
}

static void encode_hex(const unsigned char *src, char *dst, size_t nbytes, int upper) {
    const char *lut = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    for (size_t i = 0; i < nbytes; i++) {
        dst[i * 2] = lut[(src[i] >> 4) & 0xF];
        dst[i * 2 + 1] = lut[src[i] & 0xF];
    }
    dst[nbytes * 2] = '\0';
}

static int load_db_target(const char *path, DbTarget *t) {
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    size_t n = fread(t->page1, 1, PAGE_SIZE_DB, f);
    fclose(f);
    if (n != PAGE_SIZE_DB) return -1;
    memcpy(t->salt, t->page1, SALT_LEN);
    for (int i = 0; i < SALT_LEN; i++) {
        t->mac_salt[i] = (unsigned char)(t->salt[i] ^ 0x3a);
    }
    encode_hex(t->salt, t->salt_hex_lo, SALT_LEN, 0);
    encode_hex(t->salt, t->salt_hex_hi, SALT_LEN, 1);
    t->found_raw = 0;
    return 0;
}

static int verify_raw_key(const unsigned char raw_key[KEY_LEN], const DbTarget *t) {
    unsigned char mac_key[KEY_LEN];
    if (CCKeyDerivationPBKDF(
            kCCPBKDF2,
            (const char *)raw_key, KEY_LEN,
            t->mac_salt, SALT_LEN,
            kCCPRFHmacAlgSHA512,
            HMAC_KDF_ITER,
            mac_key, KEY_LEN) != kCCSuccess) {
        return 0;
    }
    unsigned char pgno[4] = {1, 0, 0, 0};
    CCHmacContext ctx;
    CCHmacInit(&ctx, kCCHmacAlgSHA512, mac_key, KEY_LEN);
    CCHmacUpdate(&ctx, t->page1 + SALT_LEN, PAGE_SIZE_DB - SALT_LEN - HMAC_LEN);
    CCHmacUpdate(&ctx, pgno, 4);
    unsigned char digest[HMAC_LEN];
    CCHmacFinal(&ctx, digest);
    return memcmp(digest, t->page1 + PAGE_SIZE_DB - HMAC_LEN, HMAC_LEN) == 0;
}

static int verify_passphrase(const unsigned char pass[KEY_LEN], const DbTarget *t) {
    unsigned char raw_key[KEY_LEN];
    if (CCKeyDerivationPBKDF(
            kCCPBKDF2,
            (const char *)pass, KEY_LEN,
            t->salt, SALT_LEN,
            kCCPRFHmacAlgSHA512,
            KDF_ITER,
            raw_key, KEY_LEN) != kCCSuccess) {
        return 0;
    }
    return verify_raw_key(raw_key, t);
}

/* ---------- Pass 1: 极速按 salt 锚点与 x'<96hex>' 扫描每库 raw_key ---------- */
static int scan_raw_keys(const Chunk *chunks, size_t nchunks, DbTarget *dbs, int ndbs) {
    int matched = 0;
    for (size_t c = 0; c < nchunks && matched < ndbs; c++) {
        const unsigned char *buf = chunks[c].data;
        size_t len = chunks[c].len;
        if (len < 64) continue;

        /* 1a) 扫描 x'<64hex><32salt>' 形式 */
        for (size_t i = 0; i + 98 <= len; i++) {
            if (buf[i] != 'x' && buf[i] != 'X') continue;
            if (buf[i + 1] != '\'') continue;
            const unsigned char *hex96 = buf + i + 2;
            const unsigned char *salt_part = hex96 + 64;
            for (int d = 0; d < ndbs; d++) {
                if (dbs[d].found_raw) continue;
                if (memcmp(salt_part, dbs[d].salt_hex_lo, 32) == 0 ||
                    memcmp(salt_part, dbs[d].salt_hex_hi, 32) == 0) {
                    unsigned char cand[KEY_LEN];
                    if (decode_hex(hex96, cand, KEY_LEN) == 0 && verify_raw_key(cand, &dbs[d])) {
                        memcpy(dbs[d].raw_key, cand, KEY_LEN);
                        dbs[d].found_raw = 1;
                        matched++;
                    }
                }
            }
        }

        /* 1b) 扫描裸 32 字符 salt_hex 前紧邻 64 字符 hex，以及原始 16 字节 salt 附近 32 字节 */
        for (int d = 0; d < ndbs; d++) {
            if (dbs[d].found_raw) continue;
            const unsigned char *p = buf;
            size_t rem = len;
            while (rem >= 32 && !dbs[d].found_raw) {
                const unsigned char *hit = (const unsigned char *)memmem(p, rem, dbs[d].salt_hex_lo, 32);
                if (!hit) break;
                size_t off = (size_t)(hit - buf);
                if (off >= 64) {
                    unsigned char cand[KEY_LEN];
                    if (decode_hex(hit - 64, cand, KEY_LEN) == 0 && verify_raw_key(cand, &dbs[d])) {
                        memcpy(dbs[d].raw_key, cand, KEY_LEN);
                        dbs[d].found_raw = 1;
                        matched++;
                        break;
                    }
                }
                p = hit + 32;
                rem = len - (size_t)(p - buf);
            }
            if (dbs[d].found_raw) continue;
            p = buf;
            rem = len;
            while (rem >= SALT_LEN && !dbs[d].found_raw) {
                const unsigned char *hit = (const unsigned char *)memmem(p, rem, dbs[d].salt, SALT_LEN);
                if (!hit) break;
                size_t off = (size_t)(hit - buf);
                /* 检查 salt 之前或之后紧邻的 32 字节 */
                if (off >= KEY_LEN && verify_raw_key(hit - KEY_LEN, &dbs[d])) {
                    memcpy(dbs[d].raw_key, hit - KEY_LEN, KEY_LEN);
                    dbs[d].found_raw = 1;
                    matched++;
                    break;
                }
                if (off + SALT_LEN + KEY_LEN <= len && verify_raw_key(hit + SALT_LEN, &dbs[d])) {
                    memcpy(dbs[d].raw_key, hit + SALT_LEN, KEY_LEN);
                    dbs[d].found_raw = 1;
                    matched++;
                    break;
                }
                p = hit + 1;
                rem = len - (size_t)(p - buf);
            }
        }
    }
    fprintf(stderr, "pass raw_key matched=%d/%d\n", matched, ndbs);
    fflush(stderr);
    return matched;
}

/* ---------- Pass 2: 多核并发扫描 64 位十六进制跨库主口令 passphrase ---------- */
typedef struct {
    unsigned char key[KEY_LEN];
} Cand32;

static uint64_t ht_key[HT_SIZE];
static unsigned char ht_used[HT_SIZE];

static uint64_t fnv1a_32(const unsigned char p[KEY_LEN]) {
    uint64_t h = 1469598103934665603ULL;
    for (int i = 0; i < KEY_LEN; i++) {
        h ^= (uint64_t)p[i];
        h *= 1099511628211ULL;
    }
    return h;
}

static int ht_insert(const unsigned char p[KEY_LEN]) {
    uint64_t h = fnv1a_32(p);
    unsigned int idx = (unsigned int)(h & (HT_SIZE - 1));
    for (int probe = 0; probe < 12; probe++) {
        unsigned int slot = (idx + (unsigned int)probe) & (HT_SIZE - 1);
        if (!ht_used[slot]) {
            ht_key[slot] = h;
            ht_used[slot] = 1;
            return 1;
        }
        if (ht_key[slot] == h) return 0;
    }
    return 1;
}

static int is_high_entropy_32(const unsigned char p[KEY_LEN]) {
    unsigned char seen[256];
    memset(seen, 0, sizeof(seen));
    int uniq = 0;
    for (int i = 0; i < KEY_LEN; i++) {
        if (!seen[p[i]]) {
            seen[p[i]] = 1;
            uniq++;
        }
    }
    return uniq >= 12;
}

typedef struct {
    const Cand32 *cands;
    size_t ncands;
    const DbTarget *target;
    volatile size_t *next_idx;
    volatile int *found_flag;
    unsigned char *found_out;
    pthread_mutex_t *mu;
} WorkerCtx;

static void *passphrase_worker(void *arg) {
    WorkerCtx *w = (WorkerCtx *)arg;
    while (!(*w->found_flag)) {
        size_t i;
        pthread_mutex_lock(w->mu);
        i = (*w->next_idx);
        if (i < w->ncands) (*w->next_idx) = i + 1;
        pthread_mutex_unlock(w->mu);
        if (i >= w->ncands) break;
        if (verify_passphrase(w->cands[i].key, w->target)) {
            pthread_mutex_lock(w->mu);
            if (!(*w->found_flag)) {
                memcpy(w->found_out, w->cands[i].key, KEY_LEN);
                *w->found_flag = 1;
            }
            pthread_mutex_unlock(w->mu);
            break;
        }
    }
    return NULL;
}

static int scan_passphrase(const Chunk *chunks, size_t nchunks,
                           const DbTarget *dbs, int ndbs,
                           unsigned char out_pass[KEY_LEN]) {
    memset(ht_used, 0, sizeof(ht_used));
    size_t cap = 4096, ncands = 0;
    Cand32 *cands = (Cand32 *)malloc(cap * sizeof(Cand32));
    if (!cands) return 0;

    /* 收集独立 64 字符十六进制串（前后非 hex 字符，避免长 hex 串滑动窗口爆炸） */
    for (size_t c = 0; c < nchunks; c++) {
        const unsigned char *buf = chunks[c].data;
        size_t len = chunks[c].len;
        size_t i = 0;
        while (i < len) {
            if (hex_val(buf[i]) < 0) { i++; continue; }
            size_t start = i;
            while (i < len && hex_val(buf[i]) >= 0) i++;
            size_t run = i - start;
            if (run == 64 || run == 96) {
                unsigned char raw[KEY_LEN];
                if (decode_hex(buf + start, raw, KEY_LEN) == 0 &&
                    is_high_entropy_32(raw) && ht_insert(raw)) {
                    if (ncands == cap) {
                        cap *= 2;
                        cands = (Cand32 *)realloc(cands, cap * sizeof(Cand32));
                    }
                    memcpy(cands[ncands++].key, raw, KEY_LEN);
                }
            }
        }
    }

    fprintf(stderr, "pass passphrase candidates=%zu\n", ncands);
    fflush(stderr);
    if (ncands == 0) {
        free(cands);
        return 0;
    }

    long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
    int nthreads = (ncpu > 1 && ncpu <= 16) ? (int)ncpu : 4;
    if ((size_t)nthreads > ncands) nthreads = (int)ncands;

    volatile size_t next_idx = 0;
    volatile int found_flag = 0;
    pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
    WorkerCtx ctx = { cands, ncands, &dbs[0], &next_idx, &found_flag, out_pass, &mu };

    pthread_t threads[16];
    for (int t = 0; t < nthreads; t++) {
        pthread_create(&threads[t], NULL, passphrase_worker, &ctx);
    }
    for (int t = 0; t < nthreads; t++) {
        pthread_join(threads[t], NULL);
    }
    free(cands);

    if (found_flag) {
        /* 若提供了第 2 个库，顺手交叉验证确认确为跨库主口令 */
        int extra_ok = 1;
        if (ndbs > 1 && !verify_passphrase(out_pass, &dbs[1])) {
            extra_ok = 0;
        }
        fprintf(stderr, "pass passphrase FOUND (cross_check=%d)\n", extra_ok);
        fflush(stderr);
        return 1;
    }
    fprintf(stderr, "pass passphrase found=0\n");
    fflush(stderr);
    return 0;
}

static int snapshot_pid(pid_t pid, Chunk **out_chunks, size_t *out_n) {
    mach_port_t task = MACH_PORT_NULL;
    kern_return_t kr = task_for_pid(mach_task_self(), pid, &task);
    if (kr != KERN_SUCCESS) {
        fprintf(stderr, "task_for_pid failed: %s (%d)\n", mach_error_string(kr), (int)kr);
        return -1;
    }
    size_t cap = 2048, nchunks = 0;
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
        if (info.is_submap) {
            depth++;
            addr = region;
            continue;
        }
        int readable = (info.protection & VM_PROT_READ) != 0;
        int writable = (info.protection & VM_PROT_WRITE) != 0;
        int private_ro = readable && !writable &&
                         (info.share_mode == SM_PRIVATE || info.share_mode == SM_COW);
        if (((readable && writable) || private_ro) && size >= 64 && size <= MAX_REGION) {
            unsigned char *buf = (unsigned char *)malloc(size);
            if (buf) {
                vm_size_t got = size;
                kr = vm_read_overwrite(task, region, size, (vm_address_t)buf, &got);
                if (kr == KERN_SUCCESS && got >= 64) {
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
    fprintf(stderr, "snapshot regions=%zu bytes=%lluMB\n", nchunks, total_bytes >> 20);
    fflush(stderr);
    *out_chunks = chunks;
    *out_n = nchunks;
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: dbkeys <pid> <out-file> [--raw-only] <db1> [db2 ...]\n");
        return 2;
    }
    int is_file = (strcmp(argv[1], "--file") == 0);
    int argi = is_file ? 2 : 1;
    if (is_file && argc < 5) return 2;

    const char *src_arg = argv[argi++];
    const char *out_path = argv[argi++];
    int raw_only = 0;
    if (argi < argc && strcmp(argv[argi], "--raw-only") == 0) {
        raw_only = 1;
        argi++;
    }

    DbTarget dbs[MAX_DBS];
    int ndbs = 0;
    for (; argi < argc && ndbs < MAX_DBS; argi++) {
        if (load_db_target(argv[argi], &dbs[ndbs]) == 0) {
            ndbs++;
        }
    }
    if (ndbs == 0) {
        fprintf(stderr, "no valid sqlcipher db targets\n");
        return 2;
    }

    Chunk *chunks = NULL;
    size_t nchunks = 0;
    if (is_file) {
        FILE *f = fopen(src_arg, "rb");
        if (!f) return 2;
        fseek(f, 0, SEEK_END);
        long sz = ftell(f);
        fseek(f, 0, SEEK_SET);
        unsigned char *buf = (unsigned char *)malloc((size_t)sz);
        if (!buf) { fclose(f); return 2; }
        size_t got = fread(buf, 1, (size_t)sz, f);
        fclose(f);
        chunks = (Chunk *)malloc(sizeof(Chunk));
        chunks[0].data = buf;
        chunks[0].len = got;
        nchunks = 1;
    } else {
        if (snapshot_pid((pid_t)atoi(src_arg), &chunks, &nchunks) != 0) return 1;
    }

    int raw_matched = scan_raw_keys(chunks, nchunks, dbs, ndbs);
    unsigned char master_pass[KEY_LEN];
    int pass_found = 0;
    if (!raw_only) {
        pass_found = scan_passphrase(chunks, nchunks, dbs, ndbs, master_pass);
    }

    for (size_t i = 0; i < nchunks; i++) free(chunks[i].data);
    free(chunks);

    if (!pass_found && raw_matched == 0) return 3;

    FILE *out = fopen(out_path, "w");
    if (!out) return 2;
    if (pass_found) {
        char hex[65];
        encode_hex(master_pass, hex, KEY_LEN, 0);
        fprintf(out, "PASS:%s\n", hex);
    }
    for (int d = 0; d < ndbs; d++) {
        if (dbs[d].found_raw) {
            char hex[65];
            encode_hex(dbs[d].raw_key, hex, KEY_LEN, 0);
            fprintf(out, "RAW:%s:%s\n", dbs[d].salt_hex_lo, hex);
        }
    }
    fclose(out);
    return 0;
}
