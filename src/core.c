#define _CRT_SECURE_NO_WARNINGS
#include "os_shared.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <ctype.h>
#include <errno.h>
#include <limits.h>

uint64_t os_clock = 0;
static char last_error[1024];
static int initialized;
static uint32_t configured_seed = 42;
typedef struct { uint64_t seq, tick; char message[768]; } Event;
static Event events[256];
static unsigned event_head, event_count;
static uint64_t event_sequence;

int core_fail(const char *fmt, ...) {
    va_list a; va_start(a, fmt);
    vsnprintf(last_error, sizeof last_error, fmt, a); va_end(a);
    return -1;
}
void core_log(const char *fmt, ...) {
    Event *e = &events[event_head]; va_list a;
    e->seq = ++event_sequence; e->tick = os_clock;
    va_start(a, fmt); vsnprintf(e->message, sizeof e->message, fmt, a); va_end(a);
    event_head = (event_head + 1) % 256;
    if (event_count < 256) ++event_count;
}
void json_raw(Json *j, const char *s) {
    size_t n = strlen(s);
    if (j->overflow || j->len + n + 1 > j->cap) { j->overflow = 1; return; }
    memcpy(j->data + j->len, s, n + 1); j->len += n;
}
void json_fmt(Json *j, const char *fmt, ...) {
    int n; va_list a;
    if (j->overflow || j->len >= j->cap) { j->overflow = 1; return; }
    va_start(a, fmt); n = vsnprintf(j->data+j->len,j->cap-j->len,fmt,a); va_end(a);
    if (n < 0 || (size_t)n >= j->cap-j->len) { j->overflow = 1; return; }
    j->len += (size_t)n;
}
void json_string(Json *j, const char *s) {
    const unsigned char *p=(const unsigned char *)(s?s:"");
    json_raw(j,"\"");
    for (; *p; ++p) {
        if (*p == '"') json_raw(j,"\\\"");
        else if (*p == '\\') json_raw(j,"\\\\");
        else if (*p < 32) json_fmt(j,"\\u%04x",*p);
        else { char v[2]={(char)*p,0}; json_raw(j,v); }
    }
    json_raw(j,"\"");
}
static void logs_reset(void) { event_head=event_count=0; event_sequence=0; }
OS_API const char *os_last_error(void) { return last_error; }
OS_API void os_close(void) { fs_close(); initialized=0; }
OS_API int os_init(const wchar_t *path) {
    os_close(); last_error[0]=0; logs_reset(); configured_seed=42;
    sim_reset(configured_seed);
    if (!path || !*path) return core_fail("Disk path is empty.");
    if (fs_init(path)<0) return -1;
    initialized=1; core_log("System initialized. Disk mounted; simulation paused.");
    return 0;
}
OS_API int os_reset(uint32_t seed) {
    last_error[0]=0;
    if (!initialized) return core_fail("System is not initialized.");
    configured_seed=seed; logs_reset(); sim_reset(seed);
    core_log("Simulation reset; disk preserved. Seed=%u.",seed); return 0;
}
OS_API int os_auto(int enabled,uint32_t seed) {
    last_error[0]=0;
    if (!initialized) return core_fail("System is not initialized.");
    configured_seed=seed; sim_auto(enabled!=0,seed); return 0;
}
OS_API int os_step(void) {
    int r; last_error[0]=0;
    if (!initialized) return core_fail("System is not initialized.");
    r=sim_step(); if(r<0) core_log("ERROR: %s",last_error); return r;
}
OS_API const char *os_get_file(const char *path) {
    static char text[131072]; uint8_t data[DISK_SIZE]; size_t n=0;
    last_error[0]=0;
    if (!initialized) { core_fail("System is not initialized."); return NULL; }
    if (fs_read(path,data,sizeof data,&n)<0) return NULL;
    if (fs_executable(path)) {
        if(vm_decode(data,n,text,sizeof text)<0) return NULL;
    } else { memcpy(text,data,n); text[n]=0; }
    return text;
}
static int save_file(const char *path,const char *payload,int create) {
    uint8_t bytes[DISK_SIZE]; size_t n;
    if(!payload) payload="";
    if(fs_executable(path)) {
        if(vm_compile(payload,bytes,sizeof bytes,&n)<0) return -1;
        return fs_write(path,bytes,n,create);
    }
    n=strlen(payload);
    if(n>DISK_SIZE) return core_fail("Text exceeds simulated disk capacity.");
    return fs_write(path,(const uint8_t *)payload,n,create);
}
static int tokens(const char *command,char words[4][PATH_CAP]) {
    int count=0;
    if(!command) return core_fail("Command is empty.");
    while(*command) {
        size_t n=0;
        while(isspace((unsigned char)*command)) ++command;
        if(!*command) break;
        if(count==4) return core_fail("Too many command arguments.");
        while(*command&&!isspace((unsigned char)*command)) {
            if(n+1>=PATH_CAP) return core_fail("Command argument is too long.");
            words[count][n++]=*command++;
        }
        words[count++][n]=0;
    }
    return count;
}
OS_API int os_command(const char *command,const char *payload) {
    char w[4][PATH_CAP]; int n,r=-1; unsigned k;
    last_error[0]=0;
    if(!initialized) return core_fail("System is not initialized.");
    n=tokens(command,w); if(n<0) return -1;
    if(n==0) return core_fail("Command is empty.");
    for(k=0;w[0][k];++k) w[0][k]=(char)tolower((unsigned char)w[0][k]);
    if(n==2&&!strcmp(w[0],"create")) r=save_file(w[1],payload,1);
    else if(n==2&&!strcmp(w[0],"write")) r=save_file(w[1],payload,0);
    else if(n==2&&!strcmp(w[0],"mkdir")) r=fs_mkdir(w[1]);
    else if(n==2&&!strcmp(w[0],"delete")) r=fs_delete(w[1],0);
    else if(n==2&&!strcmp(w[0],"rmdir")) r=fs_delete(w[1],1);
    else if(n==3&&!strcmp(w[0],"copy")) r=fs_copy(w[1],w[2]);
    else if(n==2&&!strcmp(w[0],"run")) r=sim_request(w[1]);
    else if(n==2&&!strcmp(w[0],"type")) r=os_get_file(w[1])?0:-1;
    else if(n==3&&!strcmp(w[0],"change")&&(!strcmp(w[2],"ro")||!strcmp(w[2],"rw"))) r=fs_attribute(w[1],!strcmp(w[2],"ro"));
    else if(n==1&&!strcmp(w[0],"reset")) return os_reset(configured_seed);
    else if(n==1&&!strcmp(w[0],"format")) {
        if(sim_has_work()) r=core_fail("Reset simulation before formatting: live or pending processes exist.");
        else if((r=fs_format())==0) { sim_reset(configured_seed); core_log("Disk initialized with demonstration files."); }
    }
    else if(n==2&&!strcmp(w[0],"auto")&&(!strcmp(w[1],"on")||!strcmp(w[1],"off"))) return os_auto(!strcmp(w[1],"on"),configured_seed);
    else if(n==2&&!strcmp(w[0],"seed")) {
        char *end; unsigned long v; errno=0;
        v=strtoul(w[1],&end,10);
        if(errno||*end||!isdigit((unsigned char)w[1][0])||v>UINT32_MAX) r=core_fail("Seed must be an integer from 0 to 4294967295.");
        else { configured_seed=(uint32_t)v; sim_auto(0,configured_seed); core_log("Seed=%u. Automatic arrival disabled; enable to apply.",configured_seed); r=0; }
    }
    else if(n==1&&!strcmp(w[0],"help")) {
        core_log("Commands: create/write/type/delete PATH; copy SRC DST; mkdir/rmdir PATH; change PATH ro|rw; run PATH; auto on|off; seed N; reset; format. Edit file contents in the editor."); r=0;
    }
    else r=core_fail("Unknown command or invalid arguments. Type help.");
    if(r<0) core_log("ERROR: %s",last_error);
    else core_log("Command: %s",command);
    return r;
}
OS_API const char *os_get_snapshot(void) {
    /* Bounded by 256 blocks, 256 log entries, 128 results and 64 pending
     * requests. Long legal paths can exceed 256 KiB when these coexist. */
    static char output[1024 * 1024]; Json j={output,sizeof output,0,0}; unsigned i;
    output[0]=0;
    if(!initialized) return "{\"fs\":{},\"sim\":{},\"logs\":[],\"error\":\"System is not initialized\"}";
    json_raw(&j,"{\"fs\":"); fs_snapshot(&j);
    json_raw(&j,",\"sim\":"); sim_snapshot(&j);
    json_raw(&j,",\"logs\":[");
    for(i=0;i<event_count;++i) {
        Event *e=&events[(event_head+256-event_count+i)%256];
        if(i) json_raw(&j,",");
        json_fmt(&j,"{\"seq\":%llu,\"tick\":%llu,\"message\":",(unsigned long long)e->seq,(unsigned long long)e->tick);
        json_string(&j,e->message); json_raw(&j,"}");
    }
    json_raw(&j,"],\"error\":"); json_string(&j,last_error); json_raw(&j,"}");
    if(j.overflow) { core_fail("Snapshot exceeded buffer."); return "{\"error\":\"Snapshot overflow\"}"; }
    return output;
}
OS_API int os_check(void) {
    last_error[0]=0;
    if(!initialized) return core_fail("System is not initialized.");
    if(fs_check()<0) return -1;
    return sim_check();
}
