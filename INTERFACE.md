# Internal integration contract

All OS algorithms, command validation, file storage, instruction compilation, scheduling and protection run in C. Python uses the exported cdecl DLL API in include/os_shared.h. Return 0 for success and -1 for failure; os_last_error() supplies UTF-8 text. Exported strings are borrowed and must be copied immediately. Calls are serialized from the Tk main thread; each call does bounded work.

## Commands
os_command(command_utf8, payload_utf8_or_empty):
- create /dir/abc.e : payload is instruction source; other files use UTF-8 text.
- write /dir/abc.e : replace existing file after compiling/validating.
- mkdir /abc
- delete /dir/abc.e
- rmdir /abc (empty only)
- copy /dir/abc.e /dir/def.e
- type /dir/abc.e (UI retrieves contents through os_get_file)
- change /dir/abc.e ro|rw
- run /dir/abc.e
- format (requires no live/pending processes; UI also confirms)
- reset (clears simulation, preserves disk)
- auto on|off
- seed 123
- help

Paths accept / or backslash, are absolute, use 1-3 ASCII alphanumeric/underscore base names, optional single-character extension for files. Names are case-sensitive. Extension e means executable. Directory names have no extension. Root cannot be deleted.

## Instruction format
Bytes 0..99 = x=0..99; 100=x++; 101=x--; 102=end; 103..129 = !A1..9,!B1..9,!C1..9. Reject other bytes. Source one instruction per nonblank line, final instruction must be end and no earlier end. x wraps modulo 256. AX initially 0. I/O operand 1..9. Disk executable length equals instruction count, not textual source length. Ordinary text is UTF-8; logical size is bytes, including literal #.

## Snapshot JSON (whole object)
os_get_snapshot returns {"fs": FS_OBJECT,"sim": SIM_OBJECT,"logs":[{"seq":1,"tick":0,"message":"..."}],"error":"..."}.

FS_OBJECT:
{"blocks":[{"index":0,"kind":"system|root|directory|file|free","owner":"/path or FAT","next":2}],"entries":[{"path":"/bin","attr":8,"start":5,"size":64,"directory":true,"readonly":false}],"free_blocks":200,"total_blocks":256}
blocks has all 256 entries. entries recursively includes every file/directory except root. Root fixed block 2, at most 8 entries. FAT physical blocks 0,1,3,4; FAT values 0 free,1 end,2 reserved,5..255 next block. Root's own FAT entry is reserved. Empty files own one block. Subdirectories can grow across blocks. On-disk entry bytes: name[3],extension[1],attr[1],start[1],little-endian logical length[2]. No raw C-struct persistence/padding. Reads/writes use block I/O; metadata may be cached.

SIM_OBJECT:
{"clock":0,"auto":false,"seed":42,"cpu":{"pid":0,"pc":0,"ax":0,"ir":0,"psw":0,"remaining":0,"instruction":"IDLE"},"processes":[{"pid":1,"path":"/bin/p01.e","state":"ready|running|blocked","reason":"","pc":0,"ax":0,"base":0,"size":10,"wait":0}],"ready":[1],"blocked":[2],"free_pcb":8,"memory":[{"start":0,"size":10,"pid":1},{"start":10,"size":502,"pid":0}],"devices":[{"name":"A1","type":"A","pid":0,"remaining":0,"waiting":[2]}],"pending":[{"id":1,"path":"/bin/p01.e","reason":"memory|pcb"}],"results":[{"pid":1,"path":"/bin/p01.e","x":10,"tick":15,"reason":"completed"}]}

## Semantics
One sim_step is one time unit. CPU checks PSW before fetch. End and slice events raised by previous instruction are serviced before next fetch. Device countdown starts in the unit following request. Completion event releases device/wakes finished owner and starts next waiter (still blocked). Idle consumes no normal PCB or user memory; devices and automatic arrivals continue in idle. Preserve AX/PC/IR/PSW on switch. PC is logical offset checked against base/length each fetch. User memory uint8_t[512], partition linked list, PCB array[10], explicit free/ready/blocked queues. Four process primitives create/destroy/block/awake. First fit, exact instruction bytes, merge free neighbors. Pending requests snapshot compiled bytes when requested, consume no PCB until admission, FIFO retry after releases; max64 pending requests with clear error if full; programs >512 bytes rejected. Seeded PRNG determines both executable choice and random interarrival times. Reset preserves disk. Executing or pending snapshots survive disk edit/delete. No read-only file writes/deletes. Same-type device queue FIFO. CPU I/O blocking supersedes slice expiry; end supersedes expiry. Multiple simultaneous I/O completions must all be handled.

fs_init creates and seeds disk only if path does not exist. Existing invalid disk returns an error without modifying it. fs_format clears and seeds disk. Seed at least 5 directories and 15 files including 10 executable examples. Programs must demonstrate long (>6) execution, IO contention, and >64-byte executable. fs_check and sim_check verify invariants and return -1 with meaningful error. No phantom data in UI.
