
"""Inject cmo_bridge.dll into Command.exe and talk to it over the named pipe."""
import ctypes
import ctypes.wintypes as wt
import os
import struct
import subprocess
import sys
import time

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
k32.OpenProcess.restype = wt.HANDLE
k32.VirtualAllocEx.argtypes = (wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD)
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.WriteProcessMemory.argtypes = (wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
k32.CreateRemoteThread.argtypes = (wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                   ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD))
k32.CreateRemoteThread.restype = wt.HANDLE
k32.GetModuleHandleW.argtypes = (wt.LPCWSTR,)
k32.GetModuleHandleW.restype = wt.HMODULE
k32.GetProcAddress.argtypes = (wt.HMODULE, ctypes.c_char_p)
k32.GetProcAddress.restype = ctypes.c_void_p
k32.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
k32.GetExitCodeThread.argtypes = (wt.HANDLE, ctypes.POINTER(wt.DWORD))

PROCESS_ALL = 0x1F0FFF
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("th32ModuleID", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("GlblcntUsage", wt.DWORD), ("ProccntUsage", wt.DWORD),
                ("modBaseAddr", ctypes.c_void_p), ("modBaseSize", wt.DWORD),
                ("hModule", wt.HMODULE), ("szModule", wt.WCHAR * 256),
                ("szExePath", wt.WCHAR * 260)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260)]


def find_pids():
    """Enumerate Command.exe PIDs via Toolhelp (no child processes, no hangs)."""
    k32.CreateToolhelp32Snapshot.argtypes = (wt.DWORD, wt.DWORD)
    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    out = []
    try:
        me = PROCESSENTRY32W()
        me.dwSize = ctypes.sizeof(me)
        ok = k32.Process32FirstW(snap, ctypes.byref(me))
        while ok:
            if me.szExeFile.lower() == "command.exe":
                out.append(int(me.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(me))
    finally:
        k32.CloseHandle(snap)
    return out


def module_base(pid, name):
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    try:
        me = MODULEENTRY32W()
        me.dwSize = ctypes.sizeof(me)
        ok = k32.Module32FirstW(snap, ctypes.byref(me))
        while ok:
            if me.szModule.lower() == name.lower():
                return me.modBaseAddr, me.modBaseSize
            ok = k32.Module32NextW(snap, ctypes.byref(me))
    finally:
        k32.CloseHandle(snap)
    return None, None


def inject(pid, dll_path, timeout=15):
    proc = k32.OpenProcess(PROCESS_ALL, False, pid)
    if not proc:
        raise OSError("OpenProcess failed: %d" % ctypes.get_last_error())
    try:
        local_k32 = k32.GetModuleHandleW("kernel32.dll")
        load_lib = k32.GetProcAddress(local_k32, b"LoadLibraryW")
        tgt_k32, _ = module_base(pid, "kernel32.dll")
        if not tgt_k32:
            raise OSError("cannot locate kernel32 in target")
        remote_load = ctypes.c_void_p(tgt_k32 + (load_lib - local_k32))
        path = os.path.abspath(dll_path)
        data = ctypes.create_unicode_buffer(path)
        n = len(data) * ctypes.sizeof(ctypes.c_wchar)
        addr = k32.VirtualAllocEx(proc, None, n, 0x3000, 0x04)
        written = ctypes.c_size_t()
        k32.WriteProcessMemory(proc, addr, ctypes.cast(data, ctypes.c_void_p), n, ctypes.byref(written))
        tid = wt.DWORD()
        th = k32.CreateRemoteThread(proc, None, 0, remote_load, addr, 0, ctypes.byref(tid))
        if not th:
            raise OSError("CreateRemoteThread failed: %d" % ctypes.get_last_error())
        k32.WaitForSingleObject(th, timeout * 1000)
        code = wt.DWORD()
        k32.GetExitCodeThread(th, ctypes.byref(code))
        k32.CloseHandle(th)
        return code.value
    finally:
        k32.CloseHandle(proc)


k32.CreateFileW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE)
k32.CreateFileW.restype = wt.HANDLE
k32.WaitNamedPipeW.argtypes = (wt.LPCWSTR, wt.DWORD)
k32.WriteFile.argtypes = (wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p)
k32.ReadFile.argtypes = (wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p)

ERROR_PIPE_BUSY = 231
INVALID_HANDLE = ctypes.c_void_p(-1).value


class Bridge:
    def __init__(self, pid, timeout=10):
        self.pid = pid
        self.path = r"\\.\pipe\cmo_bridge_%d" % pid
        self.h = None
        self.connect(timeout)

    def connect(self, timeout=10):
        t0 = time.time()
        while time.time() - t0 < timeout:
            h = k32.CreateFileW(self.path, 0xC0000000, 0, None, 3, 0, None)
            if h and h != INVALID_HANDLE:
                self.h = h
                return self
            err = ctypes.get_last_error()
            if err == ERROR_PIPE_BUSY:
                k32.WaitNamedPipeW(self.path, 200)
            else:
                time.sleep(0.1)
        raise OSError("cannot connect to %s" % self.path)

    def call(self, script, timeout=35):
        data = script.encode("utf-8")
        n = struct.pack("<I", len(data))
        k32.WriteFile(self.h, n, 4, None, None)
        k32.WriteFile(self.h, data, len(data), None, None)
        buf = ctypes.create_string_buffer(4)
        got = wt.DWORD()
        k32.ReadFile(self.h, buf, 4, ctypes.byref(got), None)
        ln = struct.unpack("<I", buf.raw)[0]
        out = ctypes.create_string_buffer(ln)
        k32.ReadFile(self.h, out, ln, ctypes.byref(got), None)
        return out.raw[:ln].decode("utf-8", "replace")

    def close(self):
        if self.h:
            k32.CloseHandle(self.h)
            self.h = None


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "status"
    if mode == "inject":
        pid = int(sys.argv[2]) if len(sys.argv) > 2 else find_pids()[-1]
        dll = sys.argv[3] if len(sys.argv) > 3 else os.path.join(os.path.dirname(__file__), "..", "build", "cmo_bridge.dll")
        rc = inject(pid, dll)
        print("inject rc=0x%x path=%s" % (rc, dll))
    elif mode == "ping":
        pid = int(sys.argv[2]) if len(sys.argv) > 2 else find_pids()[-1]
        b = Bridge(pid)
        print(repr(b.call('return "pong"')))
        print(repr(b.call('return tostring(ScenEdit_CurrentTime())')))

# ---------------------------------------------------------------- window helpers

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
user32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)


def pid_of(hwnd):
    p = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    return p.value


def win_text(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 2)
    user32.GetWindowTextW(hwnd, buf, n + 2)
    return buf.value


def enum_windows():
    out = []
    CB = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(h, lp):
        out.append(h)
        return True

    user32.EnumWindows(CB(cb), 0)
    return out


k32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD))


def exe_path(pid):
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
    finally:
        k32.CloseHandle(h)
    return None


def main_window(pid):
    """Largest visible top-level window of the process (the game window)."""
    user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
    best, best_area = None, 0
    for h in enum_windows():
        if pid_of(h) != pid:
            continue
        if not user32.IsWindowVisible(h):
            continue
        r = wt.RECT()
        user32.GetWindowRect(h, ctypes.byref(r))
        area = (r.right - r.left) * (r.bottom - r.top)
        if area > best_area:
            best, best_area = h, area
    return best
