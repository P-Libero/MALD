# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Cross-platform move-to-trash utility for macOS, Windows, and Linux."""

from __future__ import annotations

import ctypes
import platform
import shutil
import subprocess
from pathlib import Path


class TrashError(OSError):
    """Raised when moving a file to the system trash fails."""


def _trash_macos(target: Path) -> None:
    try:
        from Foundation import NSURL, NSFileManager  # type: ignore[import-not-found]

        url = NSURL.fileURLWithPath_(str(target))
        fm = NSFileManager.defaultManager()
        ok, _resulting_url, err = fm.trashItemAtURL_resultingItemURL_error_(url, None, None)
        if ok:
            return
        msg = f"NSFileManager 移入废纸篓失败: {err}"
        raise TrashError(msg)
    except ImportError:
        pass

    # Fallback via Finder AppleScript without shell interpolation.
    escaped = str(target).replace("\\", "\\\\").replace('"', '\\"')
    script = f'tell application "Finder" to delete POSIX file "{escaped}"'
    res = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        msg = f"osascript 移入废纸篓失败: {res.stderr.strip() or res.stdout.strip()}"
        raise TrashError(msg)


def _trash_windows(target: Path) -> None:
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", wintypes.LPVOID),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    fo_delete = 0x0003
    fof_silent = 0x0004
    fof_noconfirmation = 0x0010
    fof_allowundo = 0x0040
    fof_noerrorui = 0x0400

    # Double-null-terminated string is required by SHFileOperationW.
    from_buf = ctypes.create_unicode_buffer(f"{target}\0\0")
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = fo_delete
    op.pFrom = ctypes.cast(from_buf, wintypes.LPCWSTR)
    op.pTo = None
    op.fFlags = fof_allowundo | fof_noconfirmation | fof_silent | fof_noerrorui
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None

    shell32 = ctypes.windll.shell32
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
    shell32.SHFileOperationW.restype = ctypes.c_int

    result = shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0 or op.fAnyOperationsAborted:
        msg = f"Windows SHFileOperationW 移入回收站失败 (code={result}, aborted={op.fAnyOperationsAborted})"
        raise TrashError(msg)


def _trash_linux(target: Path) -> None:
    gio = shutil.which("gio")
    if gio:
        res = subprocess.run([gio, "trash", str(target)], capture_output=True, text=True, check=False)
        if res.returncode == 0:
            return
        msg = f"gio trash 失败: {res.stderr.strip()}"
        raise TrashError(msg)
    msg = "当前 Linux 环境未找到 gio 命令，无法安全移入回收站"
    raise TrashError(msg)


def move_to_trash(path: Path | str) -> None:
    """Safely move a file to the operating system's Trash / Recycle Bin.

    Never performs a permanent unlink fallback.
    """
    target = Path(path).resolve()
    if not target.exists():
        return

    system = platform.system()
    if system == "Darwin":
        _trash_macos(target)
    elif system == "Windows":
        _trash_windows(target)
    else:
        _trash_linux(target)
