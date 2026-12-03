#define _CRT_SECURE_NO_WARNINGS
#include "os_shared.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <errno.h>
#include <ctype.h>
#include <share.h>

/* All directory entries and file contents are read in 64-byte blocks.
 * Only the FAT is cached. A transaction retains before-images of changed blocks
 * so validation/allocation failures never leave partially modified files. */
static FILE *disk;
static uint8_t fat[DISK_BLOCKS];
static const int fat_blocks[4] = {0, 1, 3, 4};
typedef struct { int block, slot; uint8_t raw[8]; } Location;
typedef struct { int block; uint8_t before[BLOCK_SIZE]; } Before;
static struct { int active, count; Before saved[DISK_BLOCKS]; uint8_t fat_before[DISK_BLOCKS]; } tx;

static int read_block(int block, uint8_t *out) {
    if (!disk || block < 0 || block >= DISK_BLOCKS) return core_fail("Invalid disk block %d.", block);
    if (fseek(disk, block * BLOCK_SIZE, SEEK_SET) || fread(out, 1, BLOCK_SIZE, disk) != BLOCK_SIZE)
        return core_fail("Cannot read disk block %d.", block);
    return 0;
}
static int write_raw(int block, const uint8_t *data) {
    if (fseek(disk, block * BLOCK_SIZE, SEEK_SET) || fwrite(data, 1, BLOCK_SIZE, disk) != BLOCK_SIZE)
        return core_fail("Cannot write disk block %d.", block);
    return 0;
}
static int write_block(int block, const uint8_t *data) {
    int i;
    if (tx.active) {
        for (i = 0; i < tx.count && tx.saved[i].block != block; ++i) {}
        if (i == tx.count) {
            tx.saved[i].block = block;
            if (read_block(block, tx.saved[i].before)) return -1;
            ++tx.count;
        }
    }
    return write_raw(block, data);
}
static void begin_tx(void) {
    if (tx.active) { ++tx.active; return; }
    tx.active = 1; tx.count = 0; memcpy(tx.fat_before, fat, sizeof(fat));
}
static int abort_tx(void) {
    int i, failed = 0;
    clearerr(disk);
    for (i = tx.count - 1; i >= 0; --i) if (write_raw(tx.saved[i].block, tx.saved[i].before)) failed = 1;
    memcpy(fat, tx.fat_before, sizeof(fat));
    if (fflush(disk)) failed = 1;
    tx.active = 0; tx.count = 0;
    if (failed) core_fail("Disk I/O failed and rollback could not be completed. Close the disk.");
    return -1;
}
static int commit_tx(void) {
    int i;
    if (tx.active > 1) { --tx.active; return 0; }
    for (i = 0; i < 4; ++i) if (write_block(fat_blocks[i], fat + i * BLOCK_SIZE)) return abort_tx();
    if (fflush(disk)) { core_fail("Cannot flush disk changes."); return abort_tx(); }
    tx.active = 0; tx.count = 0;
    return 0;
}
static unsigned entry_size(const uint8_t *e) { return (unsigned)e[6] | ((unsigned)e[7] << 8); }
static void set_size(uint8_t *e, unsigned size) { e[6] = (uint8_t)size; e[7] = (uint8_t)(size >> 8); }
static int ascii_name(int c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'; }
static int encode_name(const char *name, uint8_t key[4], int directory) {
    const char *dot = strchr(name, '.');
    size_t n = dot ? (size_t)(dot - name) : strlen(name), i;
    memset(key, 0, 4);
    if (n < 1 || n > 3) return core_fail("Names must contain 1 to 3 ASCII letters, digits or underscores.");
    for (i = 0; i < n; ++i) {
        if (!ascii_name((unsigned char)name[i])) return core_fail("Invalid name '%s'.", name);
        key[i] = (uint8_t)name[i];
    }
    if (dot) {
        if (directory || !dot[1] || dot[2] || !ascii_name((unsigned char)dot[1]))
            return core_fail("Files allow one extension character; directories have no extension.");
        key[3] = (uint8_t)dot[1];
    }
    return 0;
}
static void decode_name(const uint8_t *e, char out[8]) {
    int i, n = 0;
    for (i = 0; i < 3 && e[i]; ++i) out[n++] = (char)e[i];
    if (e[3]) { out[n++] = '.'; out[n++] = (char)e[3]; }
    out[n] = 0;
}
static int canonical(const char *path, char out[PATH_CAP]) {
    size_t n, i, used = 0;
    if (!path || (path[0] != '/' && path[0] != '\\')) return core_fail("An absolute path is required.");
    n = strlen(path);
    if (n >= PATH_CAP) return core_fail("Path is too long.");
    out[used++] = '/';
    for (i = 1; i < n; ++i) {
        int c = (unsigned char)path[i];
        if (c == '\\') c = '/';
        if (c == '/' && out[used - 1] == '/') continue;
        out[used++] = (char)c;
    }
    if (used > 1 && out[used - 1] == '/') --used;
    out[used] = 0;
    return 0;
}
static int chain(int start, int blocks[DISK_BLOCKS]) {
    uint8_t seen[DISK_BLOCKS] = {0};
    int count = 0, b = start;
    if (start == 2) { blocks[0] = 2; return 1; }
    for (;;) {
        int next;
        if (b < 5 || b >= DISK_BLOCKS || seen[b]) return core_fail("Invalid or cyclic FAT chain at block %d.", b);
        seen[b] = 1; blocks[count++] = b; next = fat[b];
        if (next == FAT_END) return count;
        if (next < 5) return core_fail("Broken FAT chain at block %d.", b);
        b = next;
    }
}
/* 0 found, 1 absent, -1 I/O/corruption. */
static int find_entry(int directory, const uint8_t key[4], Location *loc) {
    int blocks[DISK_BLOCKS], n = chain(directory, blocks), i, k;
    uint8_t buf[BLOCK_SIZE];
    if (n < 0) return -1;
    for (i = 0; i < n; ++i) {
        if (read_block(blocks[i], buf)) return -1;
        for (k = 0; k < 8; ++k) if (buf[k * 8] && !memcmp(buf + k * 8, key, 4)) {
            loc->block = blocks[i]; loc->slot = k; memcpy(loc->raw, buf + k * 8, 8); return 0;
        }
    }
    return 1;
}
static int lookup(const char *path, Location *loc, char normalized[PATH_CAP]) {
    char full[PATH_CAP], segment[PATH_CAP];
    const char *p;
    int current = 2;
    if (canonical(path, full)) return -1;
    if (normalized) strcpy(normalized, full);
    if (!strcmp(full, "/")) {
        memset(loc, 0, sizeof(*loc)); loc->block = -1; loc->raw[4] = ATTR_DIR; loc->raw[5] = 2; set_size(loc->raw, BLOCK_SIZE); return 0;
    }
    p = full + 1;
    while (*p) {
        const char *slash = strchr(p, '/');
        size_t n = slash ? (size_t)(slash - p) : strlen(p);
        uint8_t key[4];
        int found;
        memcpy(segment, p, n); segment[n] = 0;
        if (encode_name(segment, key, slash != NULL)) return -1;
        found = find_entry(current, key, loc);
        if (found < 0) return -1;
        if (found) return core_fail("Path does not exist: %s", full);
        if (!slash) return 0;
        if (!(loc->raw[4] & ATTR_DIR)) return core_fail("A path component is not a directory.");
        current = loc->raw[5]; p = slash + 1;
    }
    return core_fail("Invalid path.");
}
static int parent_for(const char *path, int directory, Location *parent, uint8_t key[4], char normalized[PATH_CAP]) {
    char parent_path[PATH_CAP], *slash;
    if (canonical(path, normalized)) return -1;
    if (!strcmp(normalized, "/")) return core_fail("The root directory cannot be changed this way.");
    strcpy(parent_path, normalized);
    slash = strrchr(parent_path, '/');
    if (encode_name(slash + 1, key, directory)) return -1;
    if (slash == parent_path) slash[1] = 0; else *slash = 0;
    if (lookup(parent_path, parent, NULL)) return -1;
    if (!(parent->raw[4] & ATTR_DIR)) return core_fail("Parent is not a directory.");
    return 0;
}
static int save_entry(const Location *loc, const uint8_t raw[8]) {
    uint8_t buf[BLOCK_SIZE];
    if (loc->block < 0) return core_fail("Cannot overwrite the root directory entry.");
    if (read_block(loc->block, buf)) return -1;
    memcpy(buf + loc->slot * 8, raw, 8);
    return write_block(loc->block, buf);
}
static int allocate_block(void) {
    int b;
    uint8_t zero[BLOCK_SIZE] = {0};
    for (b = 5; b < DISK_BLOCKS; ++b) if (fat[b] == FAT_FREE) {
        fat[b] = FAT_END;
        if (write_block(b, zero)) return -1;
        return b;
    }
    return core_fail("Disk is full.");
}
static int empty_slot(Location *parent, Location *slot) {
    int blocks[DISK_BLOCKS], n = chain(parent->raw[5], blocks), i, k, b;
    uint8_t buf[BLOCK_SIZE];
    if (n < 0) return -1;
    for (i = 0; i < n; ++i) {
        if (read_block(blocks[i], buf)) return -1;
        for (k = 0; k < 8; ++k) if (!buf[k * 8]) {
            slot->block = blocks[i]; slot->slot = k; memset(slot->raw, 0, 8); return 0;
        }
    }
    if (parent->raw[5] == 2) return core_fail("Root directory is full (8 entries).");
    b = allocate_block(); if (b < 0) return -1;
    fat[blocks[n - 1]] = (uint8_t)b;
    set_size(parent->raw, (unsigned)(n + 1) * BLOCK_SIZE);
    if (save_entry(parent, parent->raw)) return -1;
    slot->block = b; slot->slot = 0; memset(slot->raw, 0, 8); return 0;
}

int fs_executable(const char *path) {
    size_t n = path ? strlen(path) : 0;
    while (n > 1 && (path[n - 1] == '/' || path[n - 1] == '\\')) --n;
    return n >= 2 && path[n - 2] == '.' && path[n - 1] == 'e';
}
int fs_info(const char *path, FsInfo *out) {
    Location loc;
    char full[PATH_CAP];
    if (!disk) return core_fail("No disk is open.");
    if (!out || lookup(path, &loc, full)) return -1;
    strcpy(out->path, full); out->attr = loc.raw[4]; out->start = loc.raw[5]; out->size = (uint16_t)entry_size(loc.raw);
    return 0;
}
int fs_read(const char *path, uint8_t *data, size_t cap, size_t *length) {
    Location loc;
    int blocks[DISK_BLOCKS], n, i;
    size_t size, used = 0;
    uint8_t buf[BLOCK_SIZE];
    if (!disk) return core_fail("No disk is open.");
    if (lookup(path, &loc, NULL)) return -1;
    if (loc.raw[4] & ATTR_DIR) return core_fail("Cannot read a directory as a file.");
    size = entry_size(loc.raw);
    if (!length || cap < size || (!data && size)) return core_fail("Read buffer is too small.");
    n = chain(loc.raw[5], blocks); if (n < 0) return -1;
    if ((size ? (size + 63) / 64 : 1) != (size_t)n) return core_fail("File length does not match its FAT chain.");
    for (i = 0; i < n && used < size; ++i) {
        size_t take = size - used < BLOCK_SIZE ? size - used : BLOCK_SIZE;
        if (read_block(blocks[i], buf)) return -1;
        memcpy(data + used, buf, take); used += take;
    }
    *length = size; return 0;
}
int fs_write(const char *path, const uint8_t *data, size_t length, int create) {
    Location loc, parent;
    uint8_t key[4], raw[8], buf[BLOCK_SIZE];
    char full[PATH_CAP];
    int blocks[DISK_BLOCKS], n = 0, needed, found, i;
    if (!disk) return core_fail("No disk is open.");
    if (length > (DISK_BLOCKS - 5) * BLOCK_SIZE || (length && !data)) return core_fail("File is too large.");
    if (parent_for(path, 0, &parent, key, full)) return -1;
    found = find_entry(parent.raw[5], key, &loc);
    if (found < 0) return -1;
    if (create && !found) return core_fail("File or directory already exists.");
    if (!create && found) return core_fail("File does not exist.");
    if (!found && (loc.raw[4] & ATTR_DIR)) return core_fail("Cannot overwrite a directory.");
    if (!found && (loc.raw[4] & ATTR_READONLY)) return core_fail("File is read-only.");
    if (!found) { n = chain(loc.raw[5], blocks); if (n < 0) return -1; }
    needed = length ? (int)((length + BLOCK_SIZE - 1) / BLOCK_SIZE) : 1;
    begin_tx();
    if (create && empty_slot(&parent, &loc)) return abort_tx();
    for (i = n; i < needed; ++i) {
        int b = allocate_block(); if (b < 0) return abort_tx();
        blocks[i] = b;
    }
    for (i = needed; i < n; ++i) fat[blocks[i]] = FAT_FREE;
    for (i = 0; i < needed; ++i) {
        size_t offset = (size_t)i * BLOCK_SIZE;
        size_t take = offset < length ? length - offset : 0;
        if (take > BLOCK_SIZE) take = BLOCK_SIZE;
        memset(buf, 0, sizeof(buf)); if (take) memcpy(buf, data + offset, take);
        if (write_block(blocks[i], buf)) return abort_tx();
        fat[blocks[i]] = i + 1 < needed ? (uint8_t)blocks[i + 1] : FAT_END;
    }
    memset(raw, 0, 8); memcpy(raw, key, 4); raw[4] = create ? ATTR_NORMAL : loc.raw[4]; raw[5] = (uint8_t)blocks[0]; set_size(raw, (unsigned)length);
    if (save_entry(&loc, raw)) return abort_tx();
    if (commit_tx()) return -1;
    core_log("%s %s (%zu bytes)", create ? "Created" : "Saved", full, length);
    return 0;
}
int fs_mkdir(const char *path) {
    Location parent, loc;
    uint8_t key[4], raw[8] = {0};
    char full[PATH_CAP];
    int found, b;
    if (!disk) return core_fail("No disk is open.");
    if (parent_for(path, 1, &parent, key, full)) return -1;
    found = find_entry(parent.raw[5], key, &loc);
    if (found < 0) return -1;
    if (!found) return core_fail("File or directory already exists.");
    begin_tx();
    if (empty_slot(&parent, &loc)) return abort_tx();
    b = allocate_block(); if (b < 0) return abort_tx();
    memcpy(raw, key, 4); raw[4] = ATTR_DIR; raw[5] = (uint8_t)b; set_size(raw, BLOCK_SIZE);
    if (save_entry(&loc, raw)) return abort_tx();
    if (commit_tx()) return -1;
    core_log("Created directory %s", full); return 0;
}
int fs_delete(const char *path, int directory) {
    Location loc;
    char full[PATH_CAP];
    int blocks[DISK_BLOCKS], n, i, k;
    uint8_t buf[BLOCK_SIZE], empty[8] = {0};
    if (!disk) return core_fail("No disk is open.");
    if (lookup(path, &loc, full)) return -1;
    if (loc.block < 0) return core_fail("The root directory cannot be deleted.");
    if (!!(loc.raw[4] & ATTR_DIR) != !!directory) return core_fail(directory ? "Path is not a directory." : "Use rmdir to delete an empty directory.");
    if (loc.raw[4] & ATTR_READONLY) return core_fail("File is read-only.");
    n = chain(loc.raw[5], blocks); if (n < 0) return -1;
    if (directory) for (i = 0; i < n; ++i) {
        if (read_block(blocks[i], buf)) return -1;
        for (k = 0; k < 8; ++k) if (buf[k * 8]) return core_fail("Directory is not empty.");
    }
    begin_tx();
    for (i = 0; i < n; ++i) fat[blocks[i]] = FAT_FREE;
    if (save_entry(&loc, empty)) return abort_tx();
    if (commit_tx()) return -1;
    core_log("Deleted %s", full); return 0;
}
int fs_copy(const char *source, const char *destination) {
    uint8_t data[DISK_SIZE]; size_t length;
    if (fs_executable(source) != fs_executable(destination)) return core_fail("Copy must preserve executable versus text file type.");
    if (fs_read(source, data, sizeof(data), &length)) return -1;
    return fs_write(destination, data, length, 1);
}
int fs_attribute(const char *path, int readonly) {
    Location loc;
    if (!disk) return core_fail("No disk is open.");
    if (lookup(path, &loc, NULL)) return -1;
    if (loc.raw[4] & ATTR_DIR) return core_fail("Read-only attribute applies to files.");
    if (readonly) loc.raw[4] |= ATTR_READONLY; else loc.raw[4] &= (uint8_t)~ATTR_READONLY;
    begin_tx();
    if (save_entry(&loc, loc.raw)) return abort_tx();
    if (commit_tx()) return -1;
    core_log("Attribute %s: %s", path, readonly ? "read-only" : "read-write"); return 0;
}

static int list_dir(int start, const char *parent, FsInfo *out, int capacity, int *used, int depth, uint8_t visited[DISK_BLOCKS]) {
    int blocks[DISK_BLOCKS], n, i, k;
    uint8_t buf[BLOCK_SIZE];
    if (depth > 127 || visited[start]) return core_fail("Directory graph is cyclic or too deep.");
    visited[start] = 1;
    n = chain(start, blocks); if (n < 0) return -1;
    for (i = 0; i < n; ++i) {
        if (read_block(blocks[i], buf)) return -1;
        for (k = 0; k < 8; ++k) {
            const uint8_t *e = buf + k * 8;
            char name[8], full[PATH_CAP];
            if (!e[0]) continue;
            decode_name(e, name);
            if (snprintf(full, sizeof(full), "%s%s%s", parent, !strcmp(parent, "/") ? "" : "/", name) >= (int)sizeof(full)) return core_fail("Stored path is too long.");
            if (*used >= capacity) return core_fail("Directory listing buffer is too small.");
            strcpy(out[*used].path, full); out[*used].attr = e[4]; out[*used].start = e[5]; out[*used].size = (uint16_t)entry_size(e); ++*used;
            if ((e[4] & ATTR_DIR) && list_dir(e[5], full, out, capacity, used, depth + 1, visited)) return -1;
        }
    }
    return 0;
}
int fs_list(FsInfo *out, int capacity) {
    int used = 0; uint8_t visited[DISK_BLOCKS] = {0};
    if (!disk) return core_fail("No disk is open.");
    if (!out || capacity < 1) return core_fail("Invalid listing buffer.");
    if (list_dir(2, "/", out, capacity, &used, 0, visited)) return -1;
    return used;
}

/* Traversal validates names, allocation ownership, directory lengths and bytecode.
 * Every allocated data block must have exactly one reachable owner. */
static int validate_dir(int start, uint16_t length, uint8_t owners[DISK_BLOCKS], int depth, const char *parent) {
    int blocks[DISK_BLOCKS], n, i, k, name_count = 0;
    uint8_t buf[BLOCK_SIZE], names[DISK_BLOCKS][4];
    if (depth > 127) return core_fail("Directory nesting exceeds supported path length.");
    n = chain(start, blocks); if (n < 0) return -1;
    if (length != n * BLOCK_SIZE) return core_fail("Directory capacity does not match FAT chain.");
    if (start != 2) for (i = 0; i < n; ++i) {
        if (owners[blocks[i]]) return core_fail("Block %d has multiple owners.", blocks[i]);
        owners[blocks[i]] = 1;
    }
    for (i = 0; i < n; ++i) {
        if (read_block(blocks[i], buf)) return -1;
        for (k = 0; k < 8; ++k) {
            uint8_t *e = buf + k * 8;
            int z, j, child[DISK_BLOCKS], count;
            char name[8], path[PATH_CAP]; uint8_t key[4];
            if (!e[0]) {
                for (z = 1; z < 8; ++z) if (e[z]) return core_fail("Unused directory entry is not empty.");
                continue;
            }
            decode_name(e, name);
            if (encode_name(name, key, !!(e[4] & ATTR_DIR)) || memcmp(key, e, 4)) return core_fail("Invalid stored name.");
            if (e[4] & ~(ATTR_READONLY | ATTR_SYSTEM | ATTR_NORMAL | ATTR_DIR)) return core_fail("Unknown file attribute bits.");
            if ((e[4] & ATTR_DIR) ? e[4] != ATTR_DIR : !(e[4] & ATTR_NORMAL)) return core_fail("Invalid file/directory attributes.");
            for (z = 0; z < name_count; ++z) if (!memcmp(names[z], e, 4)) return core_fail("Duplicate directory entry.");
            if (name_count == DISK_BLOCKS) return core_fail("Directory has more entries than available disk blocks.");
            memcpy(names[name_count++], e, 4);
            if (snprintf(path, sizeof(path), "%s%s%s", parent, !strcmp(parent, "/") ? "" : "/", name) >= (int)sizeof(path)) return core_fail("Stored path exceeds maximum length.");
            if (e[5] < 5) return core_fail("File references a system block.");
            if (e[4] & ATTR_DIR) {
                if (validate_dir(e[5], (uint16_t)entry_size(e), owners, depth + 1, path)) return -1;
            } else {
                size_t logical = entry_size(e), pos = 0;
                count = chain(e[5], child); if (count < 0) return -1;
                if ((logical ? (logical + 63) / 64 : 1) != (size_t)count) return core_fail("File length does not match allocated blocks.");
                for (j = 0; j < count; ++j) {
                    uint8_t bytes[BLOCK_SIZE]; size_t a, take;
                    if (owners[child[j]]) return core_fail("Block %d has multiple owners.", child[j]);
                    owners[child[j]] = 1;
                    if (!fs_executable(path)) continue;
                    if (read_block(child[j], bytes)) return -1;
                    take = logical - pos < BLOCK_SIZE ? logical - pos : BLOCK_SIZE;
                    for (a = 0; a < take; ++a, ++pos) if (bytes[a] > 129 || (bytes[a] == 102) != (pos + 1 == logical)) return core_fail("Invalid executable: %s", path);
                }
                if (fs_executable(path) && !logical) return core_fail("Executable is empty.");
            }
        }
    }
    return 0;
}
int fs_check(void) {
    uint8_t owners[DISK_BLOCKS] = {0}, buf[BLOCK_SIZE]; int i;
    if (!disk) return core_fail("No disk is open.");
    if (fseek(disk, 0, SEEK_END) || ftell(disk) != DISK_SIZE) return core_fail("Disk must be exactly 16384 bytes.");
    for (i = 0; i < 4; ++i) {
        if (read_block(fat_blocks[i], buf)) return -1;
        if (memcmp(buf, fat + i * BLOCK_SIZE, BLOCK_SIZE)) return core_fail("Disk FAT differs from cached metadata.");
    }
    for (i = 0; i < 5; ++i) {
        if (fat[i] != FAT_RESERVED) return core_fail("System block %d is not reserved.", i);
        owners[i] = 1;
    }
    if (validate_dir(2, BLOCK_SIZE, owners, 0, "/")) return -1;
    for (i = 5; i < DISK_BLOCKS; ++i) if (!!owners[i] != (fat[i] != FAT_FREE)) return core_fail("Orphaned or unallocated block %d.", i);
    return 0;
}

void fs_snapshot(Json *j) {
    FsInfo entries[DISK_BLOCKS]; int count, i, b, free_count = 0;
    char owners[DISK_BLOCKS][PATH_CAP]; const char *kinds[DISK_BLOCKS];
    memset(owners, 0, sizeof(owners));
    for (b = 0; b < DISK_BLOCKS; ++b) {
        kinds[b] = b < 5 ? "system" : "free";
        if (b < 5) strcpy(owners[b], "FAT");
        if (fat[b] == FAT_FREE) ++free_count;
    }
    kinds[2] = "root"; strcpy(owners[2], "/");
    count = disk ? fs_list(entries, DISK_BLOCKS) : -1;
    if (count < 0) count = 0;
    for (i = 0; i < count; ++i) {
        int blocks[DISK_BLOCKS], n = chain(entries[i].start, blocks), z;
        for (z = 0; z < n; ++z) {
            kinds[blocks[z]] = entries[i].attr & ATTR_DIR ? "directory" : "file";
            strcpy(owners[blocks[z]], entries[i].path);
        }
    }
    json_fmt(j, "{\"free_blocks\":%d,\"total_blocks\":256,\"entries\":[", free_count);
    for (i = 0; i < count; ++i) {
        if (i) json_raw(j, ","); json_raw(j, "{\"path\":"); json_string(j, entries[i].path);
        json_fmt(j, ",\"attr\":%u,\"start\":%u,\"size\":%u,\"directory\":%s,\"readonly\":%s}", entries[i].attr, entries[i].start, entries[i].size,
                 entries[i].attr & ATTR_DIR ? "true" : "false", entries[i].attr & ATTR_READONLY ? "true" : "false");
    }
    json_raw(j, "],\"blocks\":[");
    for (b = 0; b < DISK_BLOCKS; ++b) {
        if (b) json_raw(j, ","); json_fmt(j, "{\"index\":%d,\"kind\":", b); json_string(j, kinds[b]);
        json_raw(j, ",\"owner\":"); json_string(j, owners[b]); json_fmt(j, ",\"next\":%u}", fat[b]);
    }
    json_raw(j, "]}");
}

static int seed_disk(void) {
    static const char *dirs[] = {"/bin", "/doc", "/usr", "/tmp", "/lab"};
    static const char *programs[] = {
        "x=10\nx++\nx++\nx--\nend\n",
        "x=20\nx++\nx++\nx++\nx++\nx++\nx++\nx++\nx++\nend\n",
        "x=1\n!A9\nx++\nend\n", "x=2\n!A9\nx++\nend\n", "x=3\n!A9\nx++\nend\n",
        "x=30\n!B4\nx--\n!C3\nx++\nend\n", "x=0\nx--\nx++\nend\n",
        "x=70\n!C7\nx++\n!A2\nend\n",
        "x=90\nx++\nx++\nx++\nx++\nx++\nend\n"
    };
    uint8_t bytes[512]; size_t len; int i;
    for (i = 0; i < 5; ++i) if (fs_mkdir(dirs[i])) return -1;
    for (i = 0; i < 9; ++i) {
        char path[32]; snprintf(path, sizeof(path), "/bin/p%02d.e", i + 1);
        if (vm_compile(programs[i], bytes, sizeof(bytes), &len) || fs_write(path, bytes, len, 1)) return -1;
    }
    bytes[0] = 5; for (i = 1; i < 79; ++i) bytes[i] = 100; bytes[79] = 102;
    if (fs_write("/bin/p10.e", bytes, 80, 1)) return -1;
    {
        static const char *paths[] = {"/doc/hlp.t", "/doc/fmt.t", "/usr/msg.t", "/lab/tst.t", "/tmp/log.t"};
        static const char *texts[] = {
            "Commands: create, write, type, copy, delete, mkdir, rmdir, run, change.\nUse absolute paths; base names have at most 3 ASCII characters.\n",
            "Disk: 256 blocks of 64 bytes. FAT: 0,1,3,4. Root: 2. Data: 5..255.\n",
            "Welcome to the simulated OS. Text preserves # and UTF-8 characters.\n",
            "p02 tests round-robin; p03/p04/p05 test device A contention; p10 spans two disk blocks.\n",
            "This file can be edited or deleted during simulation.\n"
        };
        for (i = 0; i < 5; ++i) if (fs_write(paths[i], (const uint8_t *)texts[i], strlen(texts[i]), 1)) return -1;
    }
    return 0;
}
int fs_format(void) {
    uint8_t zero[BLOCK_SIZE] = {0}; int b, i;
    if (!disk) return core_fail("No disk is open.");
    begin_tx();
    memset(fat, 0, sizeof(fat)); for (i = 0; i < 5; ++i) fat[i] = FAT_RESERVED;
    for (b = 0; b < DISK_BLOCKS; ++b) if (write_block(b, zero)) return abort_tx();
    if (seed_disk()) { if (tx.active) return abort_tx(); return -1; }
    if (commit_tx()) return -1;
    core_log("Disk initialized with 5 directories and 15 files.");
    return fs_check();
}
void fs_close(void) {
    if (disk) { fflush(disk); fclose(disk); disk = NULL; }
    tx.active = 0; tx.count = 0; memset(fat, 0, sizeof(fat));
}
int fs_init(const wchar_t *path) {
    int i, new_disk = 0;
    uint8_t zero[BLOCK_SIZE] = {0};
    fs_close();
    if (!path || !*path) return core_fail("A disk path is required.");
    errno = 0; disk = _wfsopen(path, L"r+b", _SH_DENYWR);
    if (!disk) {
        if (errno != ENOENT) return core_fail("Cannot open disk: it may already be in use or access is denied (error %d).", errno);
        disk = _wfsopen(path, L"w+b", _SH_DENYWR);
        if (!disk) return core_fail("Cannot create the disk file (error %d).", errno);
        new_disk = 1;
    }
    if (new_disk) {
        for (i = 0; i < DISK_BLOCKS; ++i) if (write_raw(i, zero)) { fs_close(); return -1; }
        if (fflush(disk) || fs_format()) { fs_close(); return -1; }
        return 0;
    }
    if (fseek(disk, 0, SEEK_END) || ftell(disk) != DISK_SIZE) { fs_close(); return core_fail("Existing disk is invalid: expected exactly 16384 bytes. It was not modified."); }
    for (i = 0; i < 4; ++i) if (read_block(fat_blocks[i], fat + i * BLOCK_SIZE)) { fs_close(); return -1; }
    if (fs_check()) { fs_close(); return -1; }
    core_log("Opened existing simulated disk."); return 0;
}
