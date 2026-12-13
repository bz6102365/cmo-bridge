
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>

#define LS_TT 8
#define LS_STATUS 10
#define LS_ALLOWHOOK 11
#define LS_NCI 12
#define LS_TOP 16
#define LS_LG 24
#define LS_CI 32
#define LS_STACKLAST 40
#define LS_STACK 48
#define GS_FREALLOC 0
#define GS_MAINTHREAD 264

static HANDLE hProc;
static uintptr_t luaLo, luaHi;

static int rd(uintptr_t a, void* buf, size_t n) {
    SIZE_T got = 0;
    return ReadProcessMemory(hProc, (LPCVOID)a, buf, n, &got) && got == n;
}

static int readable(uintptr_t a) {
    MEMORY_BASIC_INFORMATION m;
    if (!a) return 0;
    if (!VirtualQueryEx(hProc, (LPCVOID)a, &m, sizeof m)) return 0;
    return m.State == MEM_COMMIT && !(m.Protect & (PAGE_NOACCESS | PAGE_GUARD));
}

int main(int argc, char** argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    DWORD pid = (DWORD)atoi(argv[1]);
    int regions = 0, tt = 0, hdr = 0, gre = 0, fre = 0, mt = 0, stk = 0, ci = 0;
    hProc = OpenProcess(0x1F0FFF, FALSE, pid);
    if (!hProc) { printf("open failed %lu\n", GetLastError()); return 1; }
    {
        HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, pid);
        MODULEENTRY32W me; me.dwSize = sizeof me;
        if (Module32FirstW(snap, &me)) do {
            if (_wcsicmp(me.szModule, L"lua54.dll") == 0) {
                luaLo = (uintptr_t)me.modBaseAddr;
                luaHi = luaLo + me.modBaseSize;
            }
        } while (Module32NextW(snap, &me));
        CloseHandle(snap);
    }
    printf("lua54 %llx-%llx\n", (unsigned long long)luaLo, (unsigned long long)luaHi);

    MEMORY_BASIC_INFORMATION m;
    uintptr_t addr = 0x10000;
    while (VirtualQueryEx(hProc, (LPCVOID)addr, &m, sizeof m)) {
        uintptr_t base = (uintptr_t)m.BaseAddress;
        size_t size = m.RegionSize;
        if (m.State == MEM_COMMIT && (m.Protect == PAGE_READWRITE || m.Protect == PAGE_EXECUTE_READWRITE) && size > 512) {
            unsigned char* buf = (unsigned char*)malloc(size);
            SIZE_T got = 0;
            if (buf && ReadProcessMemory(hProc, (LPCVOID)base, buf, size, &got) && got > 260) {
                regions++;
                for (size_t i = 0; i + 260 < got; i += 8) {
                    unsigned char* p = buf + i;
                    if (p[LS_TT] != 8) continue;
                    tt++;
                    if (p[LS_STATUS] != 0 || p[LS_ALLOWHOOK] != 1 || p[LS_NCI] != 0 || p[LS_NCI+1] != 0) continue;
                    hdr++;
                    uintptr_t g = *(uintptr_t*)(p + LS_LG);
                    unsigned char gbuf[1416];
                    if (g < 0x10000 || !readable(g)) continue;
                    if (!rd(g, gbuf, sizeof gbuf)) continue;
                    gre++;
                    if (gre <= 12) {
                        printf("G base=%llx next=%llx tt=%02x mk=%02x st=%02x ah=%02x top=%llx g=%llx ci=%llx\n",
                            (unsigned long long)(base+i), (unsigned long long)*(uintptr_t*)p, p[8], p[9], p[10], p[11],
                            (unsigned long long)*(uintptr_t*)(p+16), (unsigned long long)g, (unsigned long long)*(uintptr_t*)(p+32));
                        printf("   g.frealloc=%llx g.mainthread=%llx\n",
                            (unsigned long long)*(uintptr_t*)(gbuf+GS_FREALLOC),
                            (unsigned long long)*(uintptr_t*)(gbuf+GS_MAINTHREAD));
                    }
                    uintptr_t f = *(uintptr_t*)(gbuf + GS_FREALLOC);
                    if (f < luaLo || f >= luaHi) continue;
                    fre++;
                    uintptr_t t2 = *(uintptr_t*)(gbuf + GS_MAINTHREAD);
                    if (t2 != base + i) continue;
                    mt++;
                    printf("CAND base=%llx g=%llx\n", (unsigned long long)(base+i), (unsigned long long)g);
                    uintptr_t top = *(uintptr_t*)(p + LS_TOP);
                    uintptr_t cip = *(uintptr_t*)(p + LS_CI);
                    uintptr_t sl = *(uintptr_t*)(p + LS_STACKLAST);
                    uintptr_t st = *(uintptr_t*)(p + LS_STACK);
                    printf("   top=%llx ci=%llx sl=%llx st=%llx\n", (unsigned long long)top, (unsigned long long)cip, (unsigned long long)sl, (unsigned long long)st);
                    if (!st || !sl || sl <= st) continue;
                    if ((sl - st) % 16) continue;
                    if (top < st || top > sl) continue;
                    stk++;
                    if (!cip || !readable(cip)) continue;
                    ci++;
                }
            }
            free(buf);
        }
        addr = base + size;
    }
    printf("regions=%d tt=%d hdr=%d g=%d frealloc=%d mainthread=%d stack=%d ci=%d\n", regions, tt, hdr, gre, fre, mt, stk, ci);
    return 0;
}
