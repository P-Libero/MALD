# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Audio metadata extraction, cross-format tag migration, and JSON/TXT export."""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Any

from mutagen import File  # type: ignore[reportPrivateImportUsage]
from mutagen.id3 import ID3  # type: ignore[reportPrivateImportUsage]

from mald.common.data.config import cfg
from mald.common.logger import logger
from mald.core.song_info import has_lyrics, read_lyrics, write_lyrics


class MetadataExportFormat(Enum):
    NONE = "none"
    JSON = "json"
    TXT = "txt"
    BOTH = "both"


_CANONICAL_TAG_KEYS: tuple[str, ...] = (
    "title",
    "artist",
    "album",
    "albumartist",
    "tracknumber",
    "discnumber",
    "date",
    "genre",
    "composer",
    "organization",
    "copyright",
)

_BINARY_TAG_PREFIXES: tuple[str, ...] = (
    "apic",
    "metadata_block_picture",
    "coverart",
    "covr",
    "wm/picture",
    "cover art",
    "geob",
    "priv",
)


def _format_duration_ms(duration_ms: int | None) -> str:
    if not duration_ms or duration_ms <= 0:
        return ""
    total_sec = duration_ms // 1000
    minutes, seconds = divmod(total_sec, 60)
    return f"{minutes:02d}:{seconds:02d}"


def _sanitize_raw_tag_value(key: str, value: Any) -> Any:
    lower_key = key.lower()
    if any(lower_key.startswith(prefix) for prefix in _BINARY_TAG_PREFIXES):
        if isinstance(value, list):
            return f"<binary/image tag: {len(value)} item(s) omitted>"
        return "<binary/image tag omitted>"

    if isinstance(value, bytes | bytearray):
        return f"<bytes len={len(value)}>"

    if isinstance(value, list):
        items = []
        for item in value:
            if isinstance(item, bytes | bytearray):
                items.append(f"<bytes len={len(item)}>")
            else:
                text = str(item)
                items.append(text if len(text) <= 2000 else text[:2000] + "…")
        return items

    text = str(value)
    return text if len(text) <= 2000 else text[:2000] + "…"


def extract_audio_metadata(
    audio_path: Path,
    *,
    source_encrypted_path: Path | None = None,
    qmc_format: str | None = None,
    footer_type: str | None = None,
    song_id: str | None = None,
    mid: str | None = None,
    footer_filename: str | None = None,
    cover_source: str | None = None,
    transcoded_from: Path | None = None,
) -> dict[str, Any]:
    """Collect normalized song metadata, technical audio stats, raw tags, and QMC provenance."""
    easy_audio = None
    raw_audio = None
    try:
        easy_audio = File(audio_path, easy=True)
    except Exception as exc:
        logger.debug("Easy mutagen 读取失败 (%s): %s", audio_path, exc)
    try:
        raw_audio = File(audio_path, easy=False)
    except Exception as exc:
        logger.debug("Raw mutagen 读取失败 (%s): %s", audio_path, exc)

    tags_summary: dict[str, Any] = {}
    if easy_audio is not None and easy_audio.tags:
        for key in _CANONICAL_TAG_KEYS:
            val = easy_audio.tags.get(key)
            if val:
                cleaned = [str(v).strip() for v in val if str(v).strip()]
                if cleaned:
                    tags_summary[key] = cleaned[0] if len(cleaned) == 1 else cleaned

    audio_info: dict[str, Any] = {
        "file_name": audio_path.name,
        "format": audio_path.suffix.lower().removeprefix("."),
        "file_size_bytes": audio_path.stat().st_size if audio_path.is_file() else 0,
    }

    info_obj = getattr(raw_audio, "info", None) or getattr(easy_audio, "info", None)
    if raw_audio is not None:
        audio_info["mutagen_type"] = type(raw_audio).__name__
    if info_obj is not None:
        length = getattr(info_obj, "length", None)
        if isinstance(length, int | float) and length > 0:
            dur_ms = round(length * 1000)
            audio_info["duration_ms"] = dur_ms
            audio_info["duration_text"] = _format_duration_ms(dur_ms)
        for attr in ("bitrate", "sample_rate", "channels", "bits_per_sample", "codec", "codec_description"):
            val = getattr(info_obj, attr, None)
            if val is not None and val != "":
                audio_info[attr] = val

    raw_tags: dict[str, Any] = {}
    if raw_audio is not None and raw_audio.tags is not None:
        try:
            for k, v in raw_audio.tags.items():
                key_str = str(k)
                raw_tags[key_str] = _sanitize_raw_tag_value(key_str, v)
        except Exception as exc:
            logger.debug("遍历原始标签失败 (%s): %s", audio_path, exc)

    result: dict[str, Any] = {
        "tags": tags_summary,
        "audio": audio_info,
        "cover_source": cover_source or "none",
        "has_embedded_lyrics": has_lyrics(audio_path),
    }

    if transcoded_from is not None:
        result["transcoded_from"] = {
            "file_name": transcoded_from.name,
            "format": transcoded_from.suffix.lower().removeprefix("."),
        }

    if source_encrypted_path is not None or qmc_format or footer_type or song_id or mid:
        result["qmc_source"] = {
            "source_file": source_encrypted_path.name if source_encrypted_path else None,
            "qmc_format": qmc_format,
            "footer_type": footer_type,
            "qq_song_id": song_id,
            "qq_media_mid": mid,
            "footer_filename": footer_filename,
        }

    if raw_tags:
        result["raw_tags"] = raw_tags

    return result


def copy_tags_to_audio(src_audio: Path, dst_audio: Path) -> None:
    """Copy standard metadata tags (and any existing embedded lyrics) from `src_audio` to `dst_audio`."""
    try:
        src = File(src_audio, easy=True)
        dst = File(dst_audio, easy=True)
    except Exception as exc:
        logger.warning("迁移音频标签时加载文件失败 (%s -> %s): %s", src_audio, dst_audio, exc)
        return

    if src is not None and dst is not None and src.tags:
        if dst.tags is None:
            dst.add_tags()
        for key in _CANONICAL_TAG_KEYS:
            values = src.tags.get(key)
            if not values:
                continue
            try:
                dst[key] = [str(v) for v in values if str(v).strip()]
            except Exception as exc:
                logger.debug("跳过目标格式不支持的标签键 %s: %s", key, exc)
                continue
        try:
            if isinstance(dst.tags, ID3):
                dst.save(v2_version=3 if str(cfg.get("ID3_version", "v2.3")) == "v2.3" else 4)
            else:
                dst.save()
        except Exception as exc:
            logger.warning("保存迁移后的音频标签失败 (%s): %s", dst_audio, exc)

    # Preserve embedded lyrics if source already had them and destination doesn't yet
    try:
        if has_lyrics(src_audio) and not has_lyrics(dst_audio):
            lyrics_text = read_lyrics(src_audio)
            if lyrics_text:
                write_lyrics(dst_audio, lyrics_text)
    except Exception as exc:
        logger.debug("迁移内嵌歌词跳过 (%s -> %s): %s", src_audio, dst_audio, exc)


def format_metadata_txt(meta: dict[str, Any]) -> str:
    """Render metadata dictionary as a clean human-readable UTF-8 text document."""
    lines: list[str] = ["=== MALD Audio Metadata ==="]
    tags = meta.get("tags") or {}
    if tags:
        lines.append("\n[基本信息 / Tags]")
        for k, v in tags.items():
            val = ", ".join(v) if isinstance(v, list) else str(v)
            lines.append(f"{k}: {val}")

    audio = meta.get("audio") or {}
    if audio:
        lines.append("\n[音频参数 / Audio]")
        for k, v in audio.items():
            lines.append(f"{k}: {v}")

    lines.append(f"\ncover_source: {meta.get('cover_source', 'none')}")
    lines.append(f"has_embedded_lyrics: {meta.get('has_embedded_lyrics', False)}")

    if transcoded := meta.get("transcoded_from"):
        lines.append("\n[转码来源 / Transcoded From]")
        for k, v in transcoded.items():
            lines.append(f"{k}: {v}")

    if qmc := meta.get("qmc_source"):
        lines.append("\n[QMC 加密溯源 / QMC Source]")
        for k, v in qmc.items():
            if v is not None:
                lines.append(f"{k}: {v}")

    return "\n".join(lines) + "\n"


def export_metadata(
    meta: dict[str, Any],
    target_dir: Path,
    stem: str,
    *,
    mode: MetadataExportFormat,
    flat: bool,
) -> list[Path]:
    """Export metadata as JSON and/or TXT to `target_dir`."""
    if mode == MetadataExportFormat.NONE:
        return []

    target_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    if mode in (MetadataExportFormat.JSON, MetadataExportFormat.BOTH):
        json_path = target_dir / (f"{stem}.info.json" if flat else "metadata.json")
        json_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(json_path)

    if mode in (MetadataExportFormat.TXT, MetadataExportFormat.BOTH):
        txt_path = target_dir / (f"{stem}.info.txt" if flat else "metadata.txt")
        txt_path.write_text(format_metadata_txt(meta), encoding="utf-8")
        written.append(txt_path)

    return written
