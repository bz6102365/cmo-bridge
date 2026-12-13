
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>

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
    int cands = 0, ok = 0;
    hProc = OpenProcess(0x1F0FFF, FALSE, pid);
    if (!hProc) { printf("open failed\n"); return 1; }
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
    printf("lua54 %llx-%llx size=%llx\n", (unsigned long long)luaLo, (unsigned long long)luaHi, (unsigned long long)(luaHi-luaLo));

    MEMORY_BASIC_INFORMATION m;
    uintptr_t addr = 0x10000;
    while (VirtualQueryEx(hProc, (LPCVOID)addr, &m, sizeof m)) {
        uintptr_t base = (uintptr_t)m.BaseAddress;
        size_t size = m.RegionSize;
        int prot_ok = (m.Protect & (PAGE_NOACCESS | PAGE_GUARD)) == 0;
        if (m.State == MEM_COMMIT && prot_ok && size > 1024) {
            unsigned char* buf = (unsigned char*)malloc(size);
            SIZE_T got = 0;
            if (buf && ReadProcessMemory(hProc, (LPCVOID)base, buf, size, &got) && got > 1400) {
                for (size_t i = 0; i + 1400 < got; i += 8) {
                    uintptr_t f = *(uintptr_t*)(buf + i);
                    if (f < luaLo || f >= luaHi) continue;
                    cands++;
                    uintptr_t mt = *(uintptr_t*)(buf + i + 264);
                    unsigned char ls[64];
                    if (!readable(mt) || !rd(mt, ls, sizeof ls)) continue;
                    if (ls[8] != 8) continue;
                    uintptr_t reg = *(uintptr_t*)(buf + i + 64);
                    printf("GLOBALSTATE %llx frealloc=%llx mainthread=%llx tt=%02x top=%llx lg=%llx reg=%llx\n",
                        (unsigned long long)(base+i), (unsigned long long)f, (unsigned long long)mt,
                        ls[8], (unsigned long long)*(uintptr_t*)(ls+16), (unsigned long long)*(uintptr_t*)(ls+24),
                        (unsigned long long)reg);
                    ok++;
                }
            }
            free(buf);
        }
        addr = base + size;
    }
    printf("frealloc candidates=%d global_states=%d\n", cands, ok);
    return 0;
}
