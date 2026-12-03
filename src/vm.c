#include "os_shared.h"
#include <stdio.h>
#include <string.h>
#include <ctype.h>

void vm_instruction(uint8_t b, char *out, size_t cap) {
    if (b <= 99) snprintf(out, cap, "x=%u", (unsigned)b);
    else if (b == 100) snprintf(out, cap, "x++");
    else if (b == 101) snprintf(out, cap, "x--");
    else if (b == 102) snprintf(out, cap, "end");
    else if (b <= 129) snprintf(out, cap, "!%c%u", 'A' + (b - 103) / 9, (b - 103) % 9 + 1);
    else snprintf(out, cap, "INVALID(%u)", (unsigned)b);
}

int vm_compile(const char *source, uint8_t *out, size_t cap, size_t *length) {
    const char *p = source ? source : "";
    size_t used = 0;
    unsigned line_no = 0;
    int ended = 0;
    if (!out || !length) return core_fail("Invalid compiler buffer.");
    while (*p) {
        const char *start = p, *end;
        size_t n;
        char line[64];
        int code = -1;
        ++line_no;
        while (*p && *p != '\n') ++p;
        end = p;
        if (*p) ++p;
        while (start < end && isspace((unsigned char)*start)) ++start;
        while (end > start && isspace((unsigned char)end[-1])) --end;
        n = (size_t)(end - start);
        if (!n) continue;
        if (ended) return core_fail("Line %u: instructions after end are not allowed.", line_no);
        if (n >= sizeof(line)) return core_fail("Line %u: instruction is too long.", line_no);
        memcpy(line, start, n); line[n] = 0;
        if (!strcmp(line, "x++")) code = 100;
        else if (!strcmp(line, "x--")) code = 101;
        else if (!strcmp(line, "end")) { code = 102; ended = 1; }
        else if (n >= 3 && n <= 4 && line[0] == 'x' && line[1] == '=' &&
                 line[2] >= '0' && line[2] <= '9' && (n == 3 || (line[3] >= '0' && line[3] <= '9'))) {
            code = line[2] - '0';
            if (n == 4) code = code * 10 + line[3] - '0';
        } else if (n == 3 && line[0] == '!' && line[1] >= 'A' && line[1] <= 'C' && line[2] >= '1' && line[2] <= '9')
            code = 103 + (line[1] - 'A') * 9 + line[2] - '1';
        if (code < 0) return core_fail("Line %u: invalid instruction '%s'.", line_no, line);
        if (used == cap) return core_fail("Program is too large for the compilation buffer.");
        out[used++] = (uint8_t)code;
    }
    if (!ended) return core_fail("Program must end with an end instruction.");
    *length = used;
    return 0;
}

int vm_decode(const uint8_t *data, size_t length, char *out, size_t cap) {
    size_t used = 0, i;
    if (!out || !cap || !data || !length) return core_fail("Invalid or empty executable.");
    out[0] = 0;
    for (i = 0; i < length; ++i) {
        char line[24];
        size_t n;
        if (data[i] > 129 || (data[i] == 102 && i + 1 != length))
            return core_fail("Invalid executable byte at offset %zu.", i);
        vm_instruction(data[i], line, sizeof(line));
        n = strlen(line);
        if (used + n + 2 > cap) return core_fail("Decoded source exceeds output capacity.");
        memcpy(out + used, line, n); used += n; out[used++] = '\n'; out[used] = 0;
    }
    if (data[length - 1] != 102) return core_fail("Executable has no final end instruction.");
    return 0;
}
