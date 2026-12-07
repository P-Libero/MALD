# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Post-decode audio unpacking: transcoding (e.g. OGG -> MP3), cover/icon extraction, and metadata export."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from mald.common.logger import logger

from .cover import (
    ExtractedCover,
    embed_cover_into_audio,
    extract_embedded_cover,
    extract_file_icon,
    mime_to_extension,
)
from .ffmpeg import FfmpegError, FfmpegStatus, check_ffmpeg, find_ffmpeg, transcode_audio
from .metadata import (
    MetadataExportFormat,
    copy_tags_to_audio,
    export_metadata,
    extract_audio_metadata,
)


class TranscodeMode(Enum):
    NONE = "none"
    OGG_TO_MP3 = "ogg_to_mp3"
    ALL_TO_MP3 = "all_to_mp3"
    TO_FLAC = "to_flac"
    TO_WAV = "to_wav"


class UnpackLayout(Enum):
    SUBFOLDER = "subfolder"
    FLAT = "flat"


@dataclass(slots=True)
class UnpackOptions:
    transcode_mode: TranscodeMode = TranscodeMode.OGG_TO_MP3
    mp3_bitrate: str = "320k"  # 320k | 256k | 192k | v0
    export_cover: bool = True
    fallback_file_icon: bool = True
    embed_cover_to_transcoded: bool = True
    metadata_format: MetadataExportFormat = MetadataExportFormat.JSON
    layout: UnpackLayout = UnpackLayout.SUBFOLDER
    keep_original_audio: bool = True
    ffmpeg_path: str | None = None


@dataclass(slots=True)
class UnpackResult:
    unpack_dir: Path
    audio_path: Path  # Final primary audio path (transcoded file if transcoded, else original/relocated audio)
    transcoded: bool = False
    transcoded_path: Path | None = None
    removed_intermediate_audio: bool = False
    cover_path: Path | None = None
    cover_source: str = "none"  # embedded | file_icon | none
    metadata_paths: list[Path] = field(default_factory=list)
    message: str = ""


def _resolve_target_transcode_format(audio_path: Path, mode: TranscodeMode) -> str | None:
    ext = audio_path.suffix.lower().removeprefix(".")
    match mode:
        case TranscodeMode.NONE:
            return None
        case TranscodeMode.OGG_TO_MP3:
            return "mp3" if ext in ("ogg", "oga") else None
        case TranscodeMode.ALL_TO_MP3:
            return "mp3" if ext != "mp3" else None
        case TranscodeMode.TO_FLAC:
            return "flac" if ext != "flac" else None
        case TranscodeMode.TO_WAV:
            return "wav" if ext != "wav" else None


def unpack_audio_file(
    audio_path: Path,
    options: UnpackOptions,
    *,
    decoded_by_mald: bool = False,
    source_encrypted_path: Path | None = None,
    qmc_format: str | None = None,
    footer_type: str | None = None,
    song_id: str | None = None,
    mid: str | None = None,
    footer_filename: str | None = None,
    transcode_fn: Callable[..., Path] = transcode_audio,
    icon_extractor: Callable[[Path], ExtractedCover | None] = extract_file_icon,
) -> UnpackResult:
    """Unpack a decoded or plain audio file into target audio, cover image (or OS file icon), and metadata."""
    stem = audio_path.stem
    flat = options.layout == UnpackLayout.FLAT
    unpack_dir = audio_path.parent if flat else (audio_path.parent / stem)
    unpack_dir.mkdir(parents=True, exist_ok=True)

    # 1. Extract embedded cover art, falling back to OS file icon if requested
    cover: ExtractedCover | None = extract_embedded_cover(audio_path)
    if cover is None and options.fallback_file_icon:
        cover = icon_extractor(audio_path)

    cover_source = cover.source if cover is not None else "none"

    # 2. Extract complete metadata BEFORE transcoding / moving so original audio stats are captured accurately
    target_fmt = _resolve_target_transcode_format(audio_path, options.transcode_mode)
    meta = extract_audio_metadata(
        audio_path,
        source_encrypted_path=source_encrypted_path,
        qmc_format=qmc_format,
        footer_type=footer_type,
        song_id=song_id,
        mid=mid,
        footer_filename=footer_filename,
        cover_source=cover_source,
    )

    result = UnpackResult(
        unpack_dir=unpack_dir,
        audio_path=audio_path,
        cover_source=cover_source,
    )
    parts: list[str] = []

    # 3. Transcode audio if applicable (e.g. OGG -> MP3)
    if target_fmt is not None:
        dst_audio = unpack_dir / f"{stem}.{target_fmt}"
        transcoded = transcode_fn(
            audio_path,
            dst_audio,
            target_format=target_fmt,
            mp3_bitrate=options.mp3_bitrate,
            custom_ffmpeg=options.ffmpeg_path,
        )
        copy_tags_to_audio(audio_path, transcoded)
        if options.embed_cover_to_transcoded and cover is not None:
            embed_cover_into_audio(transcoded, cover)

        result.transcoded = True
        result.transcoded_path = transcoded
        result.audio_path = transcoded
        parts.append(f"转码 .{target_fmt}")

        # Update metadata to include final transcoded audio info while keeping original provenance
        meta["transcoded_to"] = {
            "file_name": transcoded.name,
            "format": target_fmt,
            "mp3_bitrate": options.mp3_bitrate if target_fmt == "mp3" else None,
            "file_size_bytes": transcoded.stat().st_size if transcoded.is_file() else 0,
        }

        # Clean up intermediate decoded file ONLY when freshly decoded by MALD and user unchecked keep_original_audio
        if (
            decoded_by_mald
            and not options.keep_original_audio
            and transcoded.is_file()
            and transcoded.stat().st_size > 0
            and transcoded.resolve() != audio_path.resolve()
        ):
            try:
                audio_path.unlink()
                result.removed_intermediate_audio = True
            except OSError as exc:
                logger.warning("清理中间解码音频失败 (%s): %s", audio_path, exc)
    elif not flat and decoded_by_mald and audio_path.parent.resolve() != unpack_dir.resolve():
        # Freshly decoded non-transcoded audio (e.g. .flac): place cleanly inside its subfolder without duplicating
        moved_audio = unpack_dir / audio_path.name
        if not moved_audio.exists():
            shutil.move(str(audio_path), str(moved_audio))
            result.audio_path = moved_audio

    # 4. Export cover image (embedded cover or OS file icon)
    if options.export_cover and cover is not None:
        ext = cover.extension
        cover_name = f"{stem}.{ext}" if flat else f"cover.{ext}"
        cover_path = unpack_dir / cover_name
        cover_path.write_bytes(cover.data)
        result.cover_path = cover_path
        parts.append("封面" if cover.source == "embedded" else "文件图标")

    # 5. Export metadata JSON / TXT
    meta_paths = export_metadata(
        meta,
        unpack_dir,
        stem,
        mode=options.metadata_format,
        flat=flat,
    )
    if meta_paths:
        result.metadata_paths = meta_paths
        parts.append("源信息")

    result.message = "已解包（" + " + ".join(parts) + "）" if parts else "解包完成（无额外产物）"
    return result


__all__ = [
    "ExtractedCover",
    "FfmpegError",
    "FfmpegStatus",
    "MetadataExportFormat",
    "TranscodeMode",
    "UnpackLayout",
    "UnpackOptions",
    "UnpackResult",
    "check_ffmpeg",
    "copy_tags_to_audio",
    "embed_cover_into_audio",
    "export_metadata",
    "extract_audio_metadata",
    "extract_embedded_cover",
    "extract_file_icon",
    "find_ffmpeg",
    "mime_to_extension",
    "transcode_audio",
    "unpack_audio_file",
]
