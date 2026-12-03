#ifndef OS_SHARED_H
#define OS_SHARED_H
#include <stdint.h>
#include <stddef.h>
#include <wchar.h>
#define DISK_BLOCKS 256
#define BLOCK_SIZE 64
#define DISK_SIZE (DISK_BLOCKS*BLOCK_SIZE)
#define MEMORY_SIZE 512
#define MAX_PCB 10
#define QUANTUM 6
#define ATTR_READONLY 1
#define ATTR_SYSTEM 2
#define ATTR_NORMAL 4
#define ATTR_DIR 8
#define FAT_FREE 0
#define FAT_END 1
#define FAT_RESERVED 2
#define PATH_CAP 256
typedef struct { char *data; size_t cap, len; int overflow; } Json;
void json_raw(Json *j, const char *s);
void json_fmt(Json *j, const char *fmt, ...);
void json_string(Json *j, const char *s);
int core_fail(const char *fmt, ...);
void core_log(const char *fmt, ...);
extern uint64_t os_clock;
typedef struct { char path[PATH_CAP]; uint8_t attr, start; uint16_t size; } FsInfo;
int fs_init(const wchar_t *path);
void fs_close(void);
int fs_format(void);
int fs_info(const char *path, FsInfo *out);
int fs_read(const char *path, uint8_t *data, size_t cap, size_t *length);
int fs_write(const char *path, const uint8_t *data, size_t length, int create);
int fs_mkdir(const char *path);
int fs_delete(const char *path, int directory);
int fs_copy(const char *source, const char *destination);
int fs_attribute(const char *path, int readonly);
int fs_list(FsInfo *out, int capacity);
int fs_check(void);
void fs_snapshot(Json *j);
int fs_executable(const char *path);
int vm_compile(const char *source, uint8_t *out, size_t cap, size_t *length);
int vm_decode(const uint8_t *data, size_t length, char *out, size_t cap);
void vm_instruction(uint8_t byte, char *out, size_t cap);
void sim_reset(uint32_t seed);
int sim_request(const char *path);
int sim_step(void);
void CPU(void);
void sim_auto(int enabled, uint32_t seed);
int sim_has_work(void);
int sim_check(void);
void sim_snapshot(Json *j);
#ifdef _WIN32
#define OS_API __declspec(dllexport)
#else
#define OS_API
#endif
OS_API int os_init(const wchar_t *path);
OS_API void os_close(void);
OS_API int os_command(const char *command, const char *payload);
OS_API int os_step(void);
OS_API int os_reset(uint32_t seed);
OS_API int os_auto(int enabled, uint32_t seed);
OS_API const char *os_get_snapshot(void);
OS_API const char *os_get_file(const char *path);
OS_API const char *os_last_error(void);
OS_API int os_check(void);
#endif
