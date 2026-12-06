"""Windowed PyInstaller entry.

No arguments: `avidbackup app` (UI + browser + tray, no console).
With arguments: behaves like the `avidbackup` CLI (used for UI-started
backups and the Windows scheduled task, e.g. `avidbackup.exe run`).
"""

from __future__ import annotations

import os
import sys


def _ancestor_pids() -> list[int]:
    """Parent, grandparent, ... of this process (Windows).

    A one-file PyInstaller exe is started by its own small bootloader, which has no
    console, so the terminal the user typed the command in is one level further up.
    """
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    TH32CS_SNAPPROCESS = 0x2
    snapshot = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    parent_of: dict[int, int] = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
    while ok:
        parent_of[entry.th32ProcessID] = entry.th32ParentProcessID
        ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
    k32.CloseHandle(snapshot)

    pids: list[int] = []
    pid = os.getpid()
    while pid in parent_of and len(pids) < 8:
        pid = parent_of[pid]
        if pid in pids or pid == 0:
            break
        pids.append(pid)
    return pids


def _attach_parent_console() -> bool:
    """
    Show output in the terminal this program was started from (Windows).

    The installed app is a windowed program, so it has no console of its own and
    `avidbackup.exe token` would otherwise print nothing. When it is started from
    cmd, PowerShell or Windows Terminal without redirecting output, attach to that
    terminal (walking up past the PyInstaller bootloader) and send stdout/stderr there.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        attach = ctypes.windll.kernel32.AttachConsole
        ATTACH_PARENT_PROCESS = 0xFFFFFFFF
        candidates = [ATTACH_PARENT_PROCESS, *_ancestor_pids()]
        if not any(attach(pid) for pid in candidates):
            return False  # started from Explorer or a service: there is no terminal
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
        return True
    except Exception:  # noqa: BLE001
        return False


def _ensure_std_streams(*, interactive_cli: bool = False) -> None:
    # A windowed exe has no console: sys.stdout/stderr are None.
    missing = any(getattr(sys, name) is None for name in ("stdout", "stderr"))
    if missing and interactive_cli and _attach_parent_console():
        return
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115


def main() -> None:
    # Only attach to a terminal for command-line use; the UI launcher stays windowless.
    _ensure_std_streams(interactive_cli=len(sys.argv) > 1)
    if len(sys.argv) > 1:
        from avidbackup.main import run

        raise SystemExit(run(sys.argv[1:]))
    from avidbackup.desktop_app import run_app

    raise SystemExit(run_app(open_browser=True, no_tray=False))


if __name__ == "__main__":
    main()
