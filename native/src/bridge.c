
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

#define WM_CMO_EXEC (WM_APP + 0x51)

/* ---- Lua 5.4.4 x64 offsets (measured from lua-5.4.4 lstate.h) ---- */
#define LS_TT        8
#define LS_MARKED    9
#define LS_STATUS    10
#define LS_ALLOWHOOK 11
#define LS_NCI       12
#define LS_TOP       16
#define LS_LG        24
#define LS_CI        32
#define LS_STACKLAST 40
#define LS_STACK     48
#define GS_FREALLOC    0
#define GS_MAINTHREAD 264

typedef struct lua_State lua_State;

typedef int (*fn_loadstring)(lua_State*, const char*);
typedef int  (*fn_pcallk)(lua_State*, int, int, int, void*, void*);
typedef const char* (*fn_tolstring)(lua_State*, int, size_t*);
typedef void (*fn_settop)(lua_State*, int);
typedef int  (*fn_gettop)(lua_State*);
typedef int  (*fn_type)(lua_State*, int);
typedef int  (*fn_getglobal)(lua_State*, const char*);
typedef void (*fn_sethook)(lua_State*, void*, int, int);
typedef int  (*fn_error)(lua_State*, const char*, ...);

static fn_loadstring p_luaL_loadstring;
static fn_pcallk     p_lua_pcallk;
static fn_tolstring  p_lua_tolstring;
static fn_settop     p_lua_settop;
static fn_gettop     p_lua_gettop;
static fn_type       p_lua_type;
static fn_getglobal  p_lua_getglobal;
static fn_sethook    p_lua_sethook;
static fn_error      p_luaL_error;

static HMODULE    g_lua;
static uintptr_t  g_lua_lo, g_lua_hi;
static lua_State* g_L;
static HWND       g_hwnd;
static WNDPROC    g_origProc;
static HANDLE     g_evtDone;
static char*      g_script;
static char*      g_res;
static CRITICAL_SECTION g_lock;

static void logf_(const char* fmt, ...) {
    char path[MAX_PATH];
    GetTempPathA(MAX_PATH, path);
    strcat_s(path, MAX_PATH, "cmo_bridge.log");
    FILE* f = fopen(path, "a");
    if (!f) return;
    va_list ap; va_start(ap, fmt);
    vfprintf(f, fmt, ap);
    va_end(ap);
    fprintf(f, "\n");
    fclose(f);
}

static int readable(uintptr_t a) {
    MEMORY_BASIC_INFORMATION m;
    if (!a) return 0;
    if (VirtualQuery((LPCVOID)a, &m, sizeof m) == 0) return 0;
    if (m.State != MEM_COMMIT) return 0;
    if (m.Protect & (PAGE_NOACCESS | PAGE_GUARD)) return 0;
    return 1;
}

static int verify_state(lua_State* L) {
    int base, ok;
    if (!readable((uintptr_t)L)) return 0;
    base = p_lua_gettop(L);
    if (base < 0 || base > 10000) return 0;
    p_lua_getglobal(L, "ScenEdit_GetUnit");
    ok = (p_lua_type(L, -1) != 0);
    p_lua_settop(L, base);
    logf_("verify_state gettop=%d ok=%d", base, ok);
    return ok;
}

static lua_State* find_state(void) {
    SYSTEM_INFO si;
    uintptr_t addr, maxaddr;
    lua_State* found = NULL;
    GetSystemInfo(&si);
    addr = (uintptr_t)si.lpMinimumApplicationAddress;
    maxaddr = (uintptr_t)si.lpMaximumApplicationAddress;
    while (addr < maxaddr && !found) {
        MEMORY_BASIC_INFORMATION m;
        uintptr_t base;
        size_t size;
        uint8_t* p, *end;
        if (!VirtualQuery((LPCVOID)addr, &m, sizeof m)) { addr += 0x10000; continue; }
        base = (uintptr_t)m.BaseAddress;
        size = m.RegionSize;
        if (m.State == MEM_COMMIT && (m.Protect & (PAGE_NOACCESS | PAGE_GUARD)) == 0
            && size > 1500 && size < (size_t)1024 * 1024 * 1024) {
            p = (uint8_t*)base;
            end = p + size - 1500;
            for (; p <= end; p += 8) {
                /* the game may free a page between VirtualQuery and the read: guard it */
                __try {
                    uintptr_t fre = *(uintptr_t*)p;
                    lua_State* L;
                    uint8_t* g;
                    if (fre < g_lua_lo || fre >= g_lua_hi) continue;
                    g = p;
                    L = *(lua_State**)(g + GS_MAINTHREAD);
                    if (!readable((uintptr_t)L)) continue;
                    if (((uint8_t*)L)[LS_TT] != 8) continue;
                    if (*(void**)((uint8_t*)L + LS_LG) != (void*)g) continue;
                    {
                        int hasApi = verify_state(L);
                        logf_("candidate L=%p hasApi=%d", (void*)L, hasApi);
                        if (hasApi) { found = L; break; }
                        if (!found) found = L;
                    }
                } __except (EXCEPTION_EXECUTE_HANDLER) {
                    continue;
                }
            }
        }
        addr = base + size;
    }
    return found;
}

static void set_result(const char* s, size_t n) {
    free(g_res);
    g_res = (char*)malloc(n + 1);
    if (!g_res) return;
    memcpy(g_res, s, n);
    g_res[n] = 0;
}

static void set_result_str(const char* s) { set_result(s, strlen(s)); }

static void set_result_err(const char* prefix, const char* e) {
    size_t a = strlen(prefix), b = e ? strlen(e) : 4;
    g_res = (char*)malloc(a + b + 1);
    if (!g_res) return;
    memcpy(g_res, prefix, a);
    memcpy(g_res + a, e ? e : "nil", b);
    g_res[a + b] = 0;
}

static volatile DWORD g_deadline;

/* Fires every N VM instructions; aborts the script once the budget is spent so a
   runaway loop can never keep the game UI thread blocked. */
static void watchdog_hook(lua_State* L, void* ar) {
    (void)ar;
    /* wrap-safe: GetTickCount() rolls over every ~49.7 days */
    if (p_luaL_error && (int)(GetTickCount() - g_deadline) > 0) {
        logf_("watchdog abort now=%lu deadline=%lu", (unsigned long)GetTickCount(), (unsigned long)g_deadline);
        p_luaL_error(L, "__CMO_TIMEOUT__");
    }
}

#define CMO_SCRIPT_BUDGET_MS 8000

static void exec_script(void) {
    lua_State* L = g_L;
    int base, st;
    size_t n = 0;
    const char* s;
    if (!L) { g_L = find_state(); L = g_L; }
    if (!L) { set_result_str("__ERR__:no_lua_state"); return; }
    base = p_lua_gettop(L);
    st = p_luaL_loadstring(L, g_script);
    if (st != 0) {
        s = p_lua_tolstring(L, -1, &n);
        set_result_err("__ERR__:compile: ", s);
        p_lua_settop(L, base);
        return;
    }
    g_deadline = GetTickCount() + CMO_SCRIPT_BUDGET_MS;
    logf_("exec deadline=%lu now=%lu hook=%p", (unsigned long)g_deadline, (unsigned long)GetTickCount(), (void*)p_lua_sethook);
    if (p_lua_sethook) p_lua_sethook(L, (void*)watchdog_hook, 8 /*LUA_MASKCOUNT*/, 1000);
    st = p_lua_pcallk(L, 0, 1, 0, NULL, NULL);
    if (p_lua_sethook) p_lua_sethook(L, NULL, 0, 0);
    if (st != 0) {
        s = p_lua_tolstring(L, -1, &n);
        set_result_err("__ERR__:run: ", s);
        p_lua_settop(L, base);
        return;
    }
    s = p_lua_tolstring(L, -1, &n);
    if (s) set_result(s, n); else set_result_str("__ERR__:no_result");
    p_lua_settop(L, base);
}

static LRESULT CALLBACK NewWndProc(HWND h, UINT msg, WPARAM w, LPARAM l) {
    if (msg == WM_CMO_EXEC) {
        exec_script();
        SetEvent(g_evtDone);
        return 0;
    }
    return CallWindowProcW(g_origProc, h, msg, w, l);
}

static int read_all(HANDLE h, void* buf, DWORD n) {
    DWORD got = 0, r;
    while (got < n) {
        if (!ReadFile(h, (char*)buf + got, n - got, &r, NULL) || r == 0) return 0;
        got += r;
    }
    return 1;
}

static int write_all(HANDLE h, const void* buf, DWORD n) {
    DWORD put = 0, w;
    while (put < n) {
        if (!WriteFile(h, (const char*)buf + put, n - put, &w, NULL) || w == 0) return 0;
        put += w;
    }
    return 1;
}

static void serve(HANDLE hp) {
    for (;;) {
        uint32_t len = 0, rlen;
        DWORD waitRes;
        if (!read_all(hp, &len, 4)) return;
        if (len == 0 || len > 8 * 1024 * 1024) return;
        EnterCriticalSection(&g_lock);
        free(g_script);
        g_script = (char*)malloc(len + 1);
        if (!g_script) { LeaveCriticalSection(&g_lock); return; }
        if (!read_all(hp, g_script, len)) { LeaveCriticalSection(&g_lock); return; }
        g_script[len] = 0;
        free(g_res); g_res = NULL;
        ResetEvent(g_evtDone);
        if (!PostMessageW(g_hwnd, WM_CMO_EXEC, 0, 0)) {
            set_result_str("__ERR__:post_failed");
        } else {
            waitRes = WaitForSingleObject(g_evtDone, 30000);
            if (waitRes != WAIT_OBJECT_0) set_result_str("__ERR__:timeout");
        }
        rlen = g_res ? (uint32_t)strlen(g_res) : 0;
        write_all(hp, &rlen, 4);
        if (rlen) write_all(hp, g_res, rlen);
        LeaveCriticalSection(&g_lock);
    }
}

static DWORD WINAPI ClientThread(LPVOID param) {
    HANDLE hp = (HANDLE)param;
    logf_("client connected");
    serve(hp);
    logf_("client disconnected");
    DisconnectNamedPipe(hp);
    CloseHandle(hp);
    return 0;
}

static DWORD WINAPI PipeThread(LPVOID unused) {
    char name[128];
    (void)unused;
    sprintf_s(name, sizeof name, "\\\\.\\pipe\\cmo_bridge_%lu", GetCurrentProcessId());
    for (;;) {
        HANDLE hp = CreateNamedPipeA(name, PIPE_ACCESS_DUPLEX,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT, PIPE_UNLIMITED_INSTANCES,
            1 << 20, 1 << 20, 0, NULL);
        if (hp == INVALID_HANDLE_VALUE) { Sleep(1000); continue; }
        if (ConnectNamedPipe(hp, NULL) || GetLastError() == ERROR_PIPE_CONNECTED) {
            CreateThread(NULL, 0, ClientThread, hp, 0, NULL);
        } else {
            CloseHandle(hp);
        }
    }
    return 0;
}

static DWORD WINAPI InitThread(LPVOID unused) {
    int i;
    wchar_t buf[512];
    buf[0] = 0;
    (void)unused;
    logf_("init start pid=%lu", GetCurrentProcessId());
    for (i = 0; i < 60; i++) {
        {
            HWND h = NULL;
            for (;;) {
                h = FindWindowExW(NULL, h, NULL, NULL);
                if (!h) break;
                {
                    DWORD pid = 0;
                    GetWindowThreadProcessId(h, &pid);
                    if (pid != GetCurrentProcessId()) continue;
                    GetWindowTextW(h, buf, 512);
                    if (wcsstr(buf, L"Command: Modern Operations") || wcsstr(buf, L"Command - Modern")) {
                        g_hwnd = h;
                        break;
                    }
                }
            }
        }
        if (g_hwnd) break;
        Sleep(500);
    }
    logf_("hwnd=%p title=%ls", g_hwnd, buf);
    g_lua = LoadLibraryA("lua54.dll");
    if (!g_lua) { logf_("lua54 load failed"); return 1; }
    p_luaL_loadstring = (fn_loadstring)GetProcAddress(g_lua, "luaL_loadstring");
    p_lua_pcallk      = (fn_pcallk)GetProcAddress(g_lua, "lua_pcallk");
    p_lua_tolstring   = (fn_tolstring)GetProcAddress(g_lua, "lua_tolstring");
    p_lua_settop      = (fn_settop)GetProcAddress(g_lua, "lua_settop");
    p_lua_gettop      = (fn_gettop)GetProcAddress(g_lua, "lua_gettop");
    p_lua_type        = (fn_type)GetProcAddress(g_lua, "lua_type");
    p_lua_getglobal   = (fn_getglobal)GetProcAddress(g_lua, "lua_getglobal");
    p_lua_sethook     = (fn_sethook)GetProcAddress(g_lua, "lua_sethook");
    p_luaL_error      = (fn_error)GetProcAddress(g_lua, "luaL_error");
    {
        IMAGE_DOS_HEADER* dos = (IMAGE_DOS_HEADER*)g_lua;
        IMAGE_NT_HEADERS* nt = (IMAGE_NT_HEADERS*)((char*)g_lua + dos->e_lfanew);
        g_lua_lo = (uintptr_t)g_lua;
        g_lua_hi = g_lua_lo + nt->OptionalHeader.SizeOfImage;
    }
    if (g_hwnd) {
        g_origProc = (WNDPROC)SetWindowLongPtrW(g_hwnd, GWLP_WNDPROC, (LONG_PTR)NewWndProc);
        logf_("subclassed orig=%p", g_origProc);
    }
    /* Defer the memory scan: the Lua state is looked up on the first request,
       when the game is past startup and the UI thread is idle. */
    logf_("lua scan deferred until first request");
    CreateThread(NULL, 0, PipeThread, NULL, 0, NULL);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved) {
    (void)reserved; (void)inst;
    if (reason == DLL_PROCESS_ATTACH) {
        InitializeCriticalSection(&g_lock);
        g_evtDone = CreateEventW(NULL, TRUE, FALSE, NULL);
        logf_("DLL attached");
        DisableThreadLibraryCalls(inst);
        CreateThread(NULL, 0, InitThread, NULL, 0, NULL);
    }
    return TRUE;
}
