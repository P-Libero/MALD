# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Cross-platform FFmpeg discovery and audio transcoding helpers for MALD.

Discovery order strictly prioritizes user-configured and system FFmpeg first,
falling back to bundled or `imageio-ffmpeg` binaries when no system FFmpeg is found.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from mald.common.data.config import cfg
from mald.common.logger import logger


class FfmpegError(RuntimeError):
    """Raised when FFmpeg is unavailable or audio transcoding fails."""


@dataclass(slots=True)
class FfmpegStatus:
    available: bool
    path: Path | None = None
    source: str = ""  # custom | env | system | bundled | imageio-ffmpeg | ""
    version: str | None = None
    error: str | None = None


def _subprocess_creationflags() -> int:
    if platform.system() == "Windows":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def find_ffmpeg(custom_path: Path | str | None = None) -> tuple[Path | None, str]:
    """Locate an FFmpeg executable, preferring system installation over `imageio-ffmpeg`."""
    exe_name = "ffmpeg.exe" if platform.system() == "Windows" else "ffmpeg"

    # 1. Explicit custom path from settings / UI
    if custom_path:
        custom = Path(str(custom_path)).expanduser()
        if custom.is_file():
            return custom, "custom"

    # 2. Environment variable override
    env_bin = os.environ.get("MALD_FFMPEG_BIN")
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file():
            return p, "env"

    # 3. System FFmpeg (PATH + common macOS Homebrew locations when launched from Finder)
    which_bin = shutil.which(exe_name) or shutil.which("ffmpeg")
    if which_bin:
        return Path(which_bin), "system"

    if platform.system() == "Darwin":
        for brew_path in (Path("/opt/homebrew/bin/ffmpeg"), Path("/usr/local/bin/ffmpeg")):
            if brew_path.is_file():
                return brew_path, "system"

    # 4. Bundled binary placed alongside MALD executable
    exe_dir = Path(sys.executable).resolve().parent
    for candidate in (
        exe_dir / "bin" / exe_name,
        exe_dir / exe_name,
        Path(__file__).resolve().parents[2] / "res" / "bin" / exe_name,
    ):
        if candidate.is_file():
            return candidate, "bundled"

    # 5. Built-in fallback via imageio-ffmpeg
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        fallback_exe = imageio_ffmpeg.get_ffmpeg_exe()
        if fallback_exe and Path(fallback_exe).is_file():
            return Path(fallback_exe), "imageio-ffmpeg"
    except Exception as exc:
        logger.debug("未通过 imageio-ffmpeg 找到内置 FFmpeg: %s", exc)

    return None, ""


def check_ffmpeg(custom_path: Path | str | None = None) -> FfmpegStatus:
    """Check whether FFmpeg can be found and executed, returning version info."""
    ffmpeg_path, source = find_ffmpeg(custom_path)
    if ffmpeg_path is None:
        return FfmpegStatus(
            available=False,
            error="未检测到 FFmpeg（请安装系统 FFmpeg、安装 imageio-ffmpeg，或在下方手动指定 ffmpeg 路径）",
        )

    try:
        res = subprocess.run(
            [str(ffmpeg_path), "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
            creationflags=_subprocess_creationflags(),
        )
    except OSError as exc:
        return FfmpegStatus(available=False, path=ffmpeg_path, source=source, error=f"无法启动 FFmpeg: {exc}")

    if res.returncode != 0:
        err = (res.stderr or res.stdout).strip().splitlines()
        return FfmpegStatus(
            available=False,
            path=ffmpeg_path,
            source=source,
            error=err[0] if err else f"FFmpeg 返回非零退出码 ({res.returncode})",
        )

    first_line = (res.stdout or "").strip().splitlines()[0] if (res.stdout or "").strip() else "ffmpeg"
    return FfmpegStatus(available=True, path=ffmpeg_path, source=source, version=first_line)


def transcode_audio(
    src: Path,
    dst: Path,
    *,
    target_format: str = "mp3",
    mp3_bitrate: str = "320k",
    custom_ffmpeg: Path | str | None = None,
) -> Path:
    """Transcode an audio file to mp3 / flac / wav using FFmpeg atomically."""
    ffmpeg_path, _source = find_ffmpeg(custom_ffmpeg)
    if ffmpeg_path is None:
        msg = "未找到可用的 FFmpeg，无法执行音频转码"
        raise FfmpegError(msg)

    fmt = target_format.lower().removeprefix(".")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_name(f".{dst.stem}.mald_tmp.{fmt}")

    cmd: list[str] = [
        str(ffmpeg_path),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vn",  # Strip video/attached-picture stream; cover is re-embedded accurately via mutagen
        "-map_metadata",
        "0",
    ]

    if fmt == "mp3":
        id3_ver = "3" if str(cfg.get("ID3_version", "v2.3")) == "v2.3" else "4"
        cmd.extend(["-c:a", "libmp3lame"])
        if mp3_bitrate.lower() == "v0":
            cmd.extend(["-q:a", "0"])
        else:
            cmd.extend(["-b:a", mp3_bitrate])
        cmd.extend(["-id3v2_version", id3_ver])
    elif fmt == "flac":
        cmd.extend(["-c:a", "flac"])
    elif fmt == "wav":
        cmd.extend(["-c:a", "pcm_s16le"])
    else:
        msg = f"不支持的转码目标格式: {target_format}"
        raise FfmpegError(msg)

    cmd.append(str(tmp_dst))

    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=_subprocess_creationflags(),
        )
        if res.returncode != 0 or not tmp_dst.is_file() or tmp_dst.stat().st_size == 0:
            err_msg = (res.stderr or res.stdout).strip() or f"FFmpeg 退出码 {res.returncode}"
            msg = f"FFmpeg 转码失败 ({src.name} -> .{fmt}): {err_msg}"
            raise FfmpegError(msg)
        tmp_dst.replace(dst)
    except Exception:
        if tmp_dst.exists():
            try:
                tmp_dst.unlink()
            except OSError as cleanup_exc:
                logger.debug("清理临时转码文件失败 (%s): %s", tmp_dst, cleanup_exc)
        raise

    return dst
