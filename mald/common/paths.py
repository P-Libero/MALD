# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only
# Modified for MALD (Music And Lyric Decoder), 2026-12.

import json
import os
import platform
import sys
from pathlib import Path

from .args import running_lddc
from .version import __version__

__all__ = ["auto_save_dir", "cache_dir", "config_dir", "data_dir", "default_save_lyrics_dir", "log_dir"]
csidl = {
    "desktop": 0,
    "documents": 5,
    "roaming_appdata": 26,
    "local_appdata": 28,
}


def get_win_path(csidl: int) -> Path:
    """获取windows系统中的特殊路径(当前路径,非默认)"""
    if platform.system() == "Windows":
        import ctypes.wintypes

        buffer = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
        ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buffer)
        return Path(buffer.value)
    msg = "get_win_path() is only available on Windows"
    raise OSError(msg)


_env_root = os.environ.get("MALD_HOME")
if _env_root:
    _base = Path(_env_root)
    config_dir = _base / "config"
    data_dir = _base / "data"
    cache_dir = _base / "cache"
    log_dir = _base / "logs"
    default_save_lyrics_dir = _base / "lyrics"
else:
    match platform.system():
        case "Linux":
            home = Path.home()
            config_dir = home / ".config" / "MALD"
            data_dir = home / ".local" / "share" / "MALD"
            cache_dir = home / ".cache" / "MALD"
            log_dir = data_dir / "logs"
            default_save_lyrics_dir = home / "Documents" / "Lyrics"
        case "Darwin":  # macOS
            home = Path.home()
            config_dir = home / "Library" / "Preferences" / "MALD"
            data_dir = home / "Library" / "Application Support" / "MALD"
            cache_dir = home / "Library" / "Caches" / "MALD"
            log_dir = home / "Library" / "Logs" / "MALD"
            default_save_lyrics_dir = home / "Documents" / "Lyrics"
        case "Windows":
            config_dir = get_win_path(csidl["roaming_appdata"]) / "MALD"
            data_dir = get_win_path(csidl["local_appdata"]) / "MALD"
            cache_dir = data_dir / "Cache"
            log_dir = data_dir / "Logs"
            default_save_lyrics_dir = get_win_path(csidl["documents"]) / "Lyrics"
        case _:
            msg = f"Unsupported platform: {platform.system()}"
            raise OSError(msg)


auto_save_dir = data_dir / "auto_save"


def create_directories(dirs: list[Path]) -> None:
    for directory in dirs:
        directory.mkdir(parents=True, exist_ok=True)


create_directories([config_dir, data_dir, cache_dir, log_dir, auto_save_dir])

if running_lddc:
    info_path = data_dir / "info.json"
    if "__compiled__" in globals() or hasattr(sys, "_MEIPASS"):
        command_line = sys.argv[0]
    else:
        command_line = f'"{sys.executable}" "{Path(__import__("__main__").__file__).resolve()}"'
else:
    command_line = None


def __update_info() -> None:
    """更新info.json文件"""
    info = {
        "version": __version__,
        "Command Line": command_line,
    }
    with info_path.open("w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False)


if running_lddc:
    __update_info()
