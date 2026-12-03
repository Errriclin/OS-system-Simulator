/*
 * C simulation kernel.  A step executes at most one atomic instruction.
 * Devices occupied at the beginning of the step receive one service unit at
 * its end.  A device allocated by this instruction (or by a completion) does
 * not receive service until the following step.  END and quantum interrupts
 * are consumed at the ending boundary, before any subsequent instruction.
 * Thus !A1 takes one complete unit AFTER its request instruction.  Even idle
 * steps advance devices, arrivals and time.  Python only controls pacing.
 */
#include "os_shared.h"
#include <stdio.h>
#include <string.h>
#include <limits.h>

#define IRQ_END 1
#define IRQ_SLICE 2
#define IRQ_IO 4
#define MAX_PENDING 64
#define MAX_RESULTS 128
#define MAX_PARTITIONS (MAX_PCB * 2 + 2)
#define READY 1
#define RUNNING 2
#define BLOCKED 3
#define WAIT_DEVICE 1
#define DOING_IO 2

typedef struct { int data[MAX_PCB], count; } Queue;
typedef struct {
    int used, pid, state, reason, base, size, pc;
    uint8_t ax, ir, psw;
    int io_type, io_duration, io_device;
    uint64_t blocked_at;
    char path[PATH_CAP];
} PCB;
typedef struct { int active, start, size, pid, next; } Partition;
typedef struct { int type, owner, remaining; char name[3]; } Device;
typedef struct {
    uint32_t id;
    char path[PATH_CAP];
    uint8_t program[MEMORY_SIZE];
    int length;
} Pending;
typedef struct {
    int pid, x;
    uint64_t tick;
    char path[PATH_CAP], reason[40];
} Result;
typedef struct { int pc, remaining; uint8_t ax, ir, psw; } Registers;

static uint8_t user_memory[MEMORY_SIZE];
static PCB pcbs[MAX_PCB];
static Partition partitions[MAX_PARTITIONS];
static Queue free_queue, ready_queue, blocked_queue, device_wait[3];
static Device devices[8];
static Pending pending[MAX_PENDING];
static Result results[MAX_RESULTS];
static Registers cpu;
static int running = -1, partition_head, pending_count, result_count;
static int auto_enabled, next_pid = 1;
static uint32_t configured_seed = 42, random_state = 42, next_request = 1;
static uint64_t next_arrival;
static int completed_devices[8], completed_count;
static uint64_t executed_instructions;

static void q_push(Queue *q, int index) { if (q->count < MAX_PCB) q->data[q->count++] = index; }
static int q_pop(Queue *q) {
    int first, i;
    if (!q->count) return -1;
    first = q->data[0];
    for (i = 1; i < q->count; ++i) q->data[i - 1] = q->data[i];
    --q->count;
    return first;
}
static void q_remove(Queue *q, int value) {
    int i;
    for (i = 0; i < q->count; ++i) if (q->data[i] == value) {
        memmove(&q->data[i], &q->data[i + 1], (size_t)(q->count - i - 1) * sizeof(int));
        --q->count;
        return;
    }
}
static uint32_t random_next(void) {
    uint32_t x = random_state;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    random_state = x;
    return x;
}
static int node_alloc(void) {
    int i;
    for (i = 0; i < MAX_PARTITIONS; ++i) if (!partitions[i].active) {
        memset(&partitions[i], 0, sizeof(Partition));
        partitions[i].active = 1; partitions[i].next = -1;
        return i;
    }
    return -1;
}
static int memory_fit(int size) {
    int n;
    for (n = partition_head; n != -1; n = partitions[n].next)
        if (!partitions[n].pid && partitions[n].size >= size) return n;
    return -1;
}
static int memory_allocate(int pid, int size) {
    int n = memory_fit(size), tail;
    Partition *p;
    if (n < 0) return -1;
    p = &partitions[n];
    if (p->size > size) {
        tail = node_alloc();
        if (tail < 0) return -1;
        partitions[tail].start = p->start + size;
        partitions[tail].size = p->size - size;
        partitions[tail].next = p->next;
        p->next = tail; p->size = size;
    }
    p->pid = pid;
    return p->start;
}
static void memory_release(int pid) {
    int n, next;
    for (n = partition_head; n != -1; n = partitions[n].next) if (partitions[n].pid == pid) {
        memset(user_memory + partitions[n].start, 0, (size_t)partitions[n].size);
        partitions[n].pid = 0;
    }
    n = partition_head;
    while (n != -1) {
        next = partitions[n].next;
        if (next != -1 && !partitions[n].pid && !partitions[next].pid) {
            partitions[n].size += partitions[next].size;
            partitions[n].next = partitions[next].next;
            partitions[next].active = 0;
        } else n = next;
    }
}
static void save_context(int index) {
    PCB *p = &pcbs[index];
    p->pc = cpu.pc; p->ax = cpu.ax; p->ir = cpu.ir; p->psw = cpu.psw;
}
static void idle_cpu(void) {
    cpu.pc = 0; cpu.ax = 0; cpu.ir = 0; cpu.remaining = 0;
    /* Pending global interrupt bits must survive losing the running process. */
}
static void dispatch(void) {
    int index;
    if (running >= 0) return;
    index = q_pop(&ready_queue);
    if (index < 0) { idle_cpu(); return; }
    running = index; pcbs[index].state = RUNNING;
    cpu.pc = pcbs[index].pc; cpu.ax = pcbs[index].ax;
    cpu.ir = pcbs[index].ir; cpu.psw |= pcbs[index].psw;
    cpu.remaining = QUANTUM;
    core_log("DISPATCH PID %d, PC=%d, AX=%u, quantum=%d", pcbs[index].pid, cpu.pc, cpu.ax, QUANTUM);
}

/* The four process primitives operate exclusively on C state. */
static int process_create(const Pending *job) {
    int index, base;
    PCB *p;
    if (!free_queue.count || memory_fit(job->length) < 0) return -1;
    if (next_pid == INT_MAX) return core_fail("PID space exhausted; reset the simulation");
    index = q_pop(&free_queue);
    base = memory_allocate(next_pid, job->length);
    if (base < 0) { q_push(&free_queue, index); return -1; }
    p = &pcbs[index]; memset(p, 0, sizeof(*p));
    p->used = 1; p->pid = next_pid++; p->state = READY;
    p->base = base; p->size = job->length; p->io_device = -1;
    memcpy(p->path, job->path, sizeof(p->path));
    memcpy(user_memory + base, job->program, (size_t)job->length);
    q_push(&ready_queue, index);
    core_log("CREATE PID %d from %s, memory [%d,%d)", p->pid, p->path, base, base + p->size);
    return index;
}
static void process_destroy(int index, const char *reason) {
    PCB *p = &pcbs[index];
    Result *r;
    if (index == running) save_context(index);
    if (result_count == MAX_RESULTS) {
        memmove(results, results + 1, sizeof(Result) * (MAX_RESULTS - 1));
        --result_count;
    }
    r = &results[result_count++]; memset(r, 0, sizeof(*r));
    r->pid = p->pid; r->x = p->ax; r->tick = os_clock;
    memcpy(r->path, p->path, sizeof(r->path));
    snprintf(r->reason, sizeof(r->reason), "%s", reason);
    core_log("DESTROY PID %d, x=%u, %s", p->pid, p->ax, reason);
    memory_release(p->pid);
    q_remove(&ready_queue, index); q_remove(&blocked_queue, index);
    p->used = 0; p->state = 0;
    q_push(&free_queue, index);
    if (running == index) { running = -1; idle_cpu(); }
}
static void process_block(int index, int reason) {
    save_context(index);
    pcbs[index].state = BLOCKED; pcbs[index].reason = reason;
    pcbs[index].blocked_at = os_clock;
    q_push(&blocked_queue, index);
    running = -1; idle_cpu();
    core_log("BLOCK PID %d (%s)", pcbs[index].pid, reason == WAIT_DEVICE ? "waiting device" : "I/O in progress");
}
static void process_awake(int index) {
    PCB *p = &pcbs[index];
    q_remove(&blocked_queue, index);
    p->state = READY; p->reason = 0; p->io_device = -1;
    q_push(&ready_queue, index);
    core_log("AWAKE PID %d -> ready", p->pid);
}
static void admit_pending(void) {
    while (pending_count && free_queue.count && memory_fit(pending[0].length) >= 0) {
        if (process_create(&pending[0]) < 0) break;
        memmove(pending, pending + 1, (size_t)(pending_count - 1) * sizeof(Pending));
        --pending_count;
    }
}
static void device_assign(int device, int index) {
    Device *d = &devices[device]; PCB *p = &pcbs[index];
    d->owner = index; d->remaining = p->io_duration;
    p->io_device = device; p->reason = DOING_IO;
    core_log("DEVICE %s allocated to PID %d for %d units", d->name, p->pid, d->remaining);
}
static void device_request(int type, int duration) {
    int i, index = running, free_device = -1;
    PCB *p = &pcbs[index];
    p->io_type = type; p->io_duration = duration; p->io_device = -1;
    for (i = 0; i < 8; ++i) if (devices[i].type == type && devices[i].owner < 0) { free_device = i; break; }
    if (free_device >= 0) {
        device_assign(free_device, index);
        process_block(index, DOING_IO);
    } else {
        q_push(&device_wait[type], index);
        process_block(index, WAIT_DEVICE);
    }
}
static void service_interrupts(void) {
    int i, index, waiter, previous;
    if (cpu.psw & IRQ_END) {
        core_log("INTERRUPT END (PSW=%u)", cpu.psw);
        cpu.psw &= (uint8_t)~(IRQ_END | IRQ_SLICE);
        if (running >= 0) process_destroy(running, "completed");
    }
    if (cpu.psw & IRQ_IO) {
        core_log("INTERRUPT I/O (PSW=%u), %d completions", cpu.psw, completed_count);
        /* A list supplements the single PSW I/O bit, so simultaneous events
           cannot overwrite one another.  Newly assigned devices are not aged. */
        for (i = 0; i < completed_count; ++i) {
            index = completed_devices[i];
            previous = devices[index].owner;
            devices[index].owner = -1; devices[index].remaining = 0;
            if (previous >= 0) {
                core_log("DEVICE %s complete for PID %d", devices[index].name, pcbs[previous].pid);
                process_awake(previous);
            }
            waiter = q_pop(&device_wait[devices[index].type]);
            if (waiter >= 0) device_assign(index, waiter);
        }
        completed_count = 0;
        cpu.psw &= (uint8_t)~IRQ_IO;
    }
    if (cpu.psw & IRQ_SLICE) {
        core_log("INTERRUPT TIME SLICE (PSW=%u)", cpu.psw);
        cpu.psw &= (uint8_t)~IRQ_SLICE;
        if (running >= 0) {
            index = running; save_context(index);
            pcbs[index].state = READY; q_push(&ready_queue, index);
            running = -1; idle_cpu();
        }
    }
}

void CPU(void) {
    PCB *p;
    uint8_t instruction;
    char description[32];
    int index;
    service_interrupts();
    admit_pending();
    dispatch();
    if (running < 0) return; /* Dedicated idle path, outside the 10-PCB pool. */
    index = running; p = &pcbs[index];
    if (cpu.pc < 0 || cpu.pc >= p->size || p->base < 0 || p->base + p->size > MEMORY_SIZE) {
        core_log("PROTECTION FAULT PID %d: PC=%d, base=%d, length=%d", p->pid, cpu.pc, p->base, p->size);
        process_destroy(index, "memory protection fault");
        return;
    }
    instruction = user_memory[p->base + cpu.pc];
    cpu.ir = instruction; ++cpu.pc; --cpu.remaining; ++executed_instructions;
    vm_instruction(instruction, description, sizeof(description));
    core_log("EXEC PID %d PC=%d %s", p->pid, cpu.pc - 1, description);
    if (instruction <= 99) cpu.ax = instruction;
    else if (instruction == 100) cpu.ax = (uint8_t)(cpu.ax + 1);
    else if (instruction == 101) cpu.ax = (uint8_t)(cpu.ax - 1);
    else if (instruction == 102) cpu.psw |= IRQ_END;
    else if (instruction <= 129) device_request((instruction - 103) / 9, (instruction - 103) % 9 + 1);
    else {
        process_destroy(index, "illegal instruction");
        return;
    }
    /* Blocking removes the process from the CPU; no stale quantum interrupt
       may reinsert it.  An END on the sixth instruction likewise dominates. */
    if (running >= 0) {
        if (cpu.remaining == 0 && !(cpu.psw & IRQ_END)) cpu.psw |= IRQ_SLICE;
        save_context(running);
    }
}

void sim_reset(uint32_t seed) {
    int i, n = 0;
    memset(user_memory, 0, sizeof(user_memory)); memset(pcbs, 0, sizeof(pcbs));
    memset(partitions, 0, sizeof(partitions)); memset(&cpu, 0, sizeof(cpu));
    memset(&free_queue, 0, sizeof(free_queue)); memset(&ready_queue, 0, sizeof(ready_queue));
    memset(&blocked_queue, 0, sizeof(blocked_queue)); memset(device_wait, 0, sizeof(device_wait));
    memset(pending, 0, sizeof(pending)); memset(results, 0, sizeof(results));
    running = -1; pending_count = 0; result_count = 0; completed_count = 0;
    auto_enabled = 0; next_pid = 1; next_request = 1; executed_instructions = 0;
    configured_seed = seed; random_state = seed ? seed : UINT32_C(0x6d2b79f5);
    os_clock = 0; next_arrival = 0;
    partition_head = 0; partitions[0].active = 1; partitions[0].size = MEMORY_SIZE; partitions[0].next = -1;
    for (i = 0; i < MAX_PCB; ++i) q_push(&free_queue, i);
    for (i = 0; i < 8; ++i) {
        devices[i].type = i < 2 ? 0 : i < 5 ? 1 : 2;
        if (i == 0 || i == 2 || i == 5) n = 1; else ++n;
        devices[i].name[0] = (char)('A' + devices[i].type);
        devices[i].name[1] = (char)('0' + n); devices[i].name[2] = 0;
        devices[i].owner = -1; devices[i].remaining = 0;
    }
    core_log("SIMULATION RESET seed=%u, memory=512, PCB=10, quantum=6", seed);
}
int sim_request(const char *path) {
    FsInfo info;
    Pending job;
    size_t length, i;
    if (!path || !fs_executable(path)) return core_fail("Only .e executable files can run");
    if (fs_info(path, &info) < 0) return -1;
    if (info.attr & ATTR_DIR) return core_fail("Cannot run a directory");
    if (!info.size || info.size > MEMORY_SIZE) return core_fail("Program length must be 1..512 bytes");
    if (pending_count >= MAX_PENDING) return core_fail("Admission queue is full (64 requests)");
    memset(&job, 0, sizeof(job));
    if (fs_read(path, job.program, sizeof(job.program), &length) < 0) return -1;
    if (length != info.size || !length || job.program[length - 1] != 102)
        return core_fail("Executable must end with end");
    for (i = 0; i < length; ++i) if (job.program[i] > 129 || (job.program[i] == 102 && i + 1 != length))
        return core_fail("Invalid executable byte at instruction %u", (unsigned)(i + 1));
    job.id = next_request++; job.length = (int)length;
    snprintf(job.path, sizeof(job.path), "%s", info.path);
    pending[pending_count++] = job;
    core_log("REQUEST %u: %s (%u bytes)", job.id, job.path, (unsigned)length);
    admit_pending();
    if (pending_count) core_log("ADMISSION WAIT: %d requests (%s)", pending_count, !free_queue.count ? "PCB" : "memory");
    return 0;
}
void sim_auto(int enabled, uint32_t seed) {
    auto_enabled = enabled != 0;
    configured_seed = seed; random_state = seed ? seed : UINT32_C(0x6d2b79f5);
    next_arrival = os_clock;
    core_log("AUTO %s, seed=%u", auto_enabled ? "ON" : "OFF", seed);
}
static void automatic_arrival(void) {
    FsInfo files[256]; int choices[256], count, eligible = 0, i;
    if (!auto_enabled || os_clock < next_arrival) return;
    count = fs_list(files, 256);
    if (count >= 0) {
        for (i = 0; i < count; ++i)
            if (!(files[i].attr & ATTR_DIR) && files[i].size && files[i].size <= MEMORY_SIZE && fs_executable(files[i].path))
                choices[eligible++] = i;
        if (eligible && pending_count < MAX_PENDING)
            (void)sim_request(files[choices[random_next() % (uint32_t)eligible]].path);
        else if (!eligible) core_log("AUTO: no runnable executable files");
        else core_log("AUTO: admission queue full, arrival deferred");
    }
    next_arrival = os_clock + 1 + random_next() % 4;
}
int sim_step(void) {
    int i, start_owners[8];
    if (os_clock == UINT64_MAX) return core_fail("Simulation clock exhausted; reset required");
    for (i = 0; i < 8; ++i) start_owners[i] = devices[i].owner;
    automatic_arrival();
    CPU();
    ++os_clock;
    for (i = 0; i < 8; ++i) if (start_owners[i] >= 0 && devices[i].owner == start_owners[i]) {
        if (devices[i].remaining > 0) --devices[i].remaining;
        if (devices[i].remaining == 0) completed_devices[completed_count++] = i;
    }
    if (completed_count) cpu.psw |= IRQ_IO;
    service_interrupts();
    admit_pending();
    dispatch();
    return 0;
}
int sim_has_work(void) { return pending_count || free_queue.count != MAX_PCB; }

static int check_queue(const Queue *q, int *seen, int expected_state, const char *name) {
    int i, index;
    if (q->count < 0 || q->count > MAX_PCB) return core_fail("%s queue count invalid", name);
    for (i = 0; i < q->count; ++i) {
        index = q->data[i];
        if (index < 0 || index >= MAX_PCB || seen[index]++) return core_fail("%s queue duplicate/invalid PCB", name);
        if (expected_state == 0) {
            if (pcbs[index].used) return core_fail("Allocated PCB in free queue");
        } else if (!pcbs[index].used || pcbs[index].state != expected_state)
            return core_fail("PCB state disagrees with %s queue", name);
    }
    return 0;
}
int sim_check(void) {
    int i, n, address = 0, count = 0, prev_free = 0, owner, j;
    int seen[MAX_PCB] = {0}, owner_seen[MAX_PCB] = {0}, node_seen[MAX_PARTITIONS] = {0};
    int service_seen[MAX_PCB] = {0}, waiting_seen[MAX_PCB] = {0};
    if (check_queue(&free_queue, seen, 0, "free") < 0 ||
        check_queue(&ready_queue, seen, READY, "ready") < 0 ||
        check_queue(&blocked_queue, seen, BLOCKED, "blocked") < 0) return -1;
    if (running >= 0) {
        if (running >= MAX_PCB || seen[running]++ || !pcbs[running].used || pcbs[running].state != RUNNING)
            return core_fail("Invalid running PCB");
        if (cpu.pc < 0 || cpu.pc > pcbs[running].size || cpu.remaining < 1 || cpu.remaining > QUANTUM)
            return core_fail("Invalid CPU registers");
        if (pcbs[running].pc != cpu.pc || pcbs[running].ax != cpu.ax || pcbs[running].ir != cpu.ir)
            return core_fail("Running PCB context differs from CPU");
    }
    for (i = 0; i < MAX_PCB; ++i) if (seen[i] != 1) return core_fail("PCB missing from all queues/CPU");
    n = partition_head;
    while (n != -1) {
        if (n < 0 || n >= MAX_PARTITIONS || node_seen[n]++ || ++count > MAX_PARTITIONS)
            return core_fail("Invalid partition linked list");
        if (!partitions[n].active || partitions[n].start != address || partitions[n].size <= 0 || address + partitions[n].size > MEMORY_SIZE)
            return core_fail("Partition gap, overlap or bounds error");
        if (!partitions[n].pid && prev_free) return core_fail("Adjacent free partitions were not merged");
        prev_free = !partitions[n].pid;
        if (partitions[n].pid) {
            owner = -1;
            for (i = 0; i < MAX_PCB; ++i) if (pcbs[i].used && pcbs[i].pid == partitions[n].pid) owner = i;
            if (owner < 0 || owner_seen[owner]++ || pcbs[owner].base != address || pcbs[owner].size != partitions[n].size)
                return core_fail("Partition ownership disagrees with PCB");
        }
        address += partitions[n].size; n = partitions[n].next;
    }
    if (address != MEMORY_SIZE) return core_fail("Partition total is not 512 bytes");
    for (i = 0; i < MAX_PARTITIONS; ++i) if (partitions[i].active != (node_seen[i] != 0)) return core_fail("Orphan partition node");
    for (i = 0; i < MAX_PCB; ++i) if (pcbs[i].used && owner_seen[i] != 1) return core_fail("Live process lacks memory");
    for (i = 0; i < 8; ++i) {
        owner = devices[i].owner;
        if (owner < 0) { if (devices[i].remaining) return core_fail("Free device has a countdown"); continue; }
        if (owner >= MAX_PCB || service_seen[owner]++ || !pcbs[owner].used || pcbs[owner].state != BLOCKED ||
            pcbs[owner].reason != DOING_IO || pcbs[owner].io_device != i || pcbs[owner].io_type != devices[i].type ||
            devices[i].remaining < 1 || devices[i].remaining > 9)
            return core_fail("Invalid device ownership/countdown");
    }
    for (i = 0; i < 3; ++i) {
        if (device_wait[i].count < 0 || device_wait[i].count > MAX_PCB) return core_fail("Invalid device wait queue");
        for (j = 0; j < device_wait[i].count; ++j) {
            owner = device_wait[i].data[j];
            if (owner < 0 || owner >= MAX_PCB || waiting_seen[owner]++ || !pcbs[owner].used ||
                pcbs[owner].state != BLOCKED || pcbs[owner].reason != WAIT_DEVICE || pcbs[owner].io_type != i)
                return core_fail("Invalid device waiter");
        }
    }
    for (i = 0; i < MAX_PCB; ++i) if (pcbs[i].used) {
        if (pcbs[i].pc < 0 || pcbs[i].pc > pcbs[i].size) return core_fail("PCB program counter outside partition");
        if (pcbs[i].state == BLOCKED) {
            if (service_seen[i] + waiting_seen[i] != 1) return core_fail("Blocked process has no unique device reason");
        } else if (service_seen[i] || waiting_seen[i]) return core_fail("Nonblocked process owns/waits for device");
    }
    if (pending_count < 0 || pending_count > MAX_PENDING) return core_fail("Invalid admission queue size");
    for (i = 0; i < pending_count; ++i) if (pending[i].length < 1 || pending[i].length > MEMORY_SIZE)
        return core_fail("Invalid pending snapshot");
    if (completed_count != 0 || cpu.psw != 0) return core_fail("Unconsumed interrupt at step boundary");
    return 0;
}
static void queue_json(Json *j, const Queue *q) {
    int i; json_raw(j, "[");
    for (i = 0; i < q->count; ++i) json_fmt(j, "%s%d", i ? "," : "", pcbs[q->data[i]].pid);
    json_raw(j, "]");
}
void sim_snapshot(Json *j) {
    int i, n, first = 1;
    char instruction[32], reason[80];
    PCB *p;
    if (running < 0) snprintf(instruction, sizeof(instruction), "IDLE");
    else if (cpu.pc < pcbs[running].size) vm_instruction(user_memory[pcbs[running].base + cpu.pc], instruction, sizeof(instruction));
    else snprintf(instruction, sizeof(instruction), "end");
    json_fmt(j, "{\"clock\":%llu,\"auto\":%s,\"seed\":%u,\"executed\":%llu,\"cpu\":{\"pid\":%d,\"pc\":%d,\"ax\":%u,\"ir\":%u,\"psw\":%u,\"remaining\":%d,\"instruction\":",
        (unsigned long long)os_clock, auto_enabled ? "true" : "false", configured_seed,
        (unsigned long long)executed_instructions, running < 0 ? 0 : pcbs[running].pid, cpu.pc, cpu.ax, cpu.ir, cpu.psw, cpu.remaining);
    json_string(j, instruction); json_raw(j, "},\"processes\":[");
    for (i = 0; i < MAX_PCB; ++i) if (pcbs[i].used) {
        p = &pcbs[i];
        if (!first) json_raw(j, ","); first = 0;
        json_fmt(j, "{\"pid\":%d,\"path\":", p->pid); json_string(j, p->path);
        json_raw(j, ",\"state\":"); json_string(j, p->state == READY ? "ready" : p->state == RUNNING ? "running" : "blocked");
        reason[0] = 0;
        if (p->reason == WAIT_DEVICE) snprintf(reason, sizeof(reason), "waiting %c", 'A' + p->io_type);
        else if (p->reason == DOING_IO && p->io_device >= 0) snprintf(reason, sizeof(reason), "I/O %s", devices[p->io_device].name);
        json_raw(j, ",\"reason\":"); json_string(j, reason);
        json_fmt(j, ",\"pc\":%d,\"ax\":%u,\"base\":%d,\"size\":%d,\"wait\":%llu}",
            p->pc, p->ax, p->base, p->size, (unsigned long long)(p->state == BLOCKED ? os_clock - p->blocked_at : 0));
    }
    json_raw(j, "],\"ready\":"); queue_json(j, &ready_queue);
    json_raw(j, ",\"blocked\":"); queue_json(j, &blocked_queue);
    json_fmt(j, ",\"free_pcb\":%d,\"memory\":[", free_queue.count); first = 1;
    for (n = partition_head; n >= 0; n = partitions[n].next) {
        if (!first) json_raw(j, ","); first = 0;
        json_fmt(j, "{\"start\":%d,\"size\":%d,\"pid\":%d}", partitions[n].start, partitions[n].size, partitions[n].pid);
    }
    json_raw(j, "],\"devices\":[");
    for (i = 0; i < 8; ++i) {
        if (i) json_raw(j, ",");
        json_fmt(j, "{\"name\":\"%s\",\"type\":\"%c\",\"pid\":%d,\"remaining\":%d,\"waiting\":",
            devices[i].name, 'A' + devices[i].type, devices[i].owner < 0 ? 0 : pcbs[devices[i].owner].pid, devices[i].remaining);
        queue_json(j, &device_wait[devices[i].type]); json_raw(j, "}");
    }
    json_raw(j, "],\"pending\":[");
    for (i = 0; i < pending_count; ++i) {
        if (i) json_raw(j, ",");
        json_fmt(j, "{\"id\":%u,\"path\":", pending[i].id); json_string(j, pending[i].path);
        json_fmt(j, ",\"reason\":\"%s\",\"size\":%d}", !free_queue.count ? "pcb" : "memory", pending[i].length);
    }
    json_raw(j, "],\"results\":[");
    for (i = 0; i < result_count; ++i) {
        if (i) json_raw(j, ",");
        json_fmt(j, "{\"pid\":%d,\"path\":", results[i].pid); json_string(j, results[i].path);
        json_fmt(j, ",\"x\":%d,\"tick\":%llu,\"reason\":", results[i].x, (unsigned long long)results[i].tick);
        json_string(j, results[i].reason); json_raw(j, "}");
    }
    json_raw(j, "]}");
}
