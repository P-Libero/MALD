# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Embedded cover extraction, cover re-embedding, and cross-platform file-icon fallback."""

from __future__ import annotations

import base64
import platform
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from mutagen import File  # type: ignore[reportPrivateImportUsage]
from mutagen.apev2 import APEv2
from mutagen.asf import ASFTags
from mutagen.flac import FLAC, Picture, VCommentDict  # type: ignore[reportPrivateImportUsage]
from mutagen.id3 import APIC, ID3  # type: ignore[reportPrivateImportUsage]
from mutagen.mp4 import MP4Cover, MP4Tags

from mald.common.data.config import cfg
from mald.common.logger import logger


@dataclass(slots=True)
class ExtractedCover:
    data: bytes
    mime: str
    source: Literal["embedded", "file_icon"]
    description: str = ""

    @property
    def extension(self) -> str:
        return mime_to_extension(self.mime, self.data)


def sniff_image_mime(data: bytes) -> str:
    """Detect image MIME type from magic header bytes."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"BM"):
        return "image/bmp"
    return "image/png"


def mime_to_extension(mime: str, data: bytes = b"") -> str:
    """Map an image MIME type (or magic bytes) to a clean file extension."""
    normalized = (mime or "").strip().lower()
    mapping = {
        "image/jpeg": "jpg",
        "image/jpg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
        "image/gif": "gif",
        "image/bmp": "bmp",
    }
    if normalized in mapping:
        return mapping[normalized]
    if data:
        return mapping.get(sniff_image_mime(data), "png")
    return "png"


def _parse_asf_picture(raw: bytes) -> ExtractedCover | None:
    """Parse an ASF WM/Picture binary payload."""
    if len(raw) < 9:
        return None
    _pic_type = raw[0]
    _data_len = struct.unpack_from("<I", raw, 1)[0]
    pos = 5

    def _read_utf16le_z(buf: bytes, start: int) -> tuple[str, int]:
        end = start
        while end + 1 < len(buf):
            if buf[end] == 0 and buf[end + 1] == 0:
                return buf[start:end].decode("utf-16-le", errors="ignore"), end + 2
            end += 2
        return "", len(buf)

    mime, pos = _read_utf16le_z(raw, pos)
    desc, pos = _read_utf16le_z(raw, pos)
    img_bytes = raw[pos:]
    if not img_bytes:
        return None
    return ExtractedCover(
        data=img_bytes,
        mime=mime or sniff_image_mime(img_bytes),
        source="embedded",
        description=desc,
    )


def extract_embedded_cover(audio_path: Path) -> ExtractedCover | None:
    """Extract embedded cover art from MP3, FLAC, OGG/Opus, M4A/MP4, APE, or WMA."""
    try:
        audio = File(audio_path, easy=False)
    except Exception as exc:
        logger.debug("加载音频读取封面失败 (%s): %s", audio_path, exc)
        return None

    if audio is None:
        return None

    # 1. Native FLAC pictures block
    if isinstance(audio, FLAC) and audio.pictures:
        chosen = next((p for p in audio.pictures if p.type == 3 and p.data), None) or next((p for p in audio.pictures if p.data), None)
        if chosen is not None:
            return ExtractedCover(
                data=bytes(chosen.data),
                mime=chosen.mime or sniff_image_mime(chosen.data),
                source="embedded",
                description=chosen.desc or "",
            )

    tags = audio.tags
    if tags is None:
        return None

    # 2. ID3 (MP3 / WAV / DSF / etc.)
    if isinstance(tags, ID3):
        apics = [frame for frame in tags.getall("APIC") if getattr(frame, "data", None)]
        if apics:
            chosen = next((f for f in apics if f.type == 3), apics[0])
            return ExtractedCover(
                data=bytes(chosen.data),
                mime=chosen.mime or sniff_image_mime(chosen.data),
                source="embedded",
                description=chosen.desc or "",
            )

    # 3. Vorbis Comment (Ogg Vorbis / Ogg Opus / Ogg FLAC)
    if isinstance(tags, VCommentDict):
        b64_pics = tags.get("metadata_block_picture") or tags.get("METADATA_BLOCK_PICTURE") or []
        parsed_pics: list[Picture] = []
        for entry in b64_pics:
            try:
                raw = base64.b64decode(entry)
                pic = Picture(raw)
                if pic.data:
                    parsed_pics.append(pic)
            except Exception as exc:
                logger.debug("解析 METADATA_BLOCK_PICTURE 失败: %s", exc)
                continue
        if parsed_pics:
            chosen = next((p for p in parsed_pics if p.type == 3), parsed_pics[0])
            return ExtractedCover(
                data=bytes(chosen.data),
                mime=chosen.mime or sniff_image_mime(chosen.data),
                source="embedded",
                description=chosen.desc or "",
            )

        # Legacy Ogg COVERART / COVERARTMIME
        legacy_art = tags.get("coverart") or tags.get("COVERART")
        if legacy_art:
            try:
                raw = base64.b64decode(legacy_art[0])
                if raw:
                    legacy_mime_list = tags.get("coverartmime") or tags.get("COVERARTMIME")
                    mime = legacy_mime_list[0] if legacy_mime_list else sniff_image_mime(raw)
                    return ExtractedCover(data=raw, mime=mime, source="embedded")
            except Exception as exc:
                logger.debug("解析旧式 COVERART 标签失败: %s", exc)

    # 4. MP4 / M4A
    if isinstance(tags, MP4Tags):
        covr = tags.get("covr")
        if covr:
            first = covr[0]
            raw = bytes(first)
            if raw:
                mime = "image/png" if getattr(first, "imageformat", None) == MP4Cover.FORMAT_PNG else sniff_image_mime(raw)
                return ExtractedCover(data=raw, mime=mime, source="embedded")

    # 5. APEv2
    if isinstance(tags, APEv2):
        for key in ("Cover Art (Front)", "Cover Art (Back)"):
            if key in tags:
                raw = bytes(tags[key].value)
                sep = raw.find(b"\x00")
                img_bytes = raw[sep + 1 :] if sep >= 0 else raw
                if img_bytes:
                    return ExtractedCover(data=img_bytes, mime=sniff_image_mime(img_bytes), source="embedded")

    # 6. ASF / WMA
    if isinstance(tags, ASFTags):
        wm_pics = tags.get("WM/Picture")
        if wm_pics:
            for item in wm_pics:
                parsed = _parse_asf_picture(bytes(item.value))
                if parsed is not None:
                    return parsed

    return None


def _extract_macos_file_icon_png(file_path: Path, size: int = 256) -> bytes | None:
    """Use Cocoa NSWorkspace to render the OS file icon as PNG bytes (thread-safe on macOS)."""
    try:
        from AppKit import (  # type: ignore[import-not-found]
            NSBitmapImageRep,
            NSCompositingOperationCopy,
            NSGraphicsContext,
            NSMakeRect,
            NSMakeSize,
            NSPNGFileType,
            NSWorkspace,
        )

        icon = NSWorkspace.sharedWorkspace().iconForFile_(str(file_path))
        if icon is None:
            return None

        rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None,
            size,
            size,
            8,
            4,
            True,
            False,
            "NSCalibratedRGBColorSpace",
            0,
            0,
        )
        if rep is None:
            return None
        rep.setSize_(NSMakeSize(size, size))

        ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        if ctx is None:
            return None

        NSGraphicsContext.saveGraphicsState()
        try:
            NSGraphicsContext.setCurrentContext_(ctx)
            icon.drawInRect_fromRect_operation_fraction_(
                NSMakeRect(0, 0, size, size),
                NSMakeRect(0, 0, 0, 0),
                NSCompositingOperationCopy,
                1.0,
            )
        finally:
            NSGraphicsContext.restoreGraphicsState()

        png_data = rep.representationUsingType_properties_(NSPNGFileType, None)
        return bytes(png_data) if png_data is not None else None
    except Exception as exc:
        logger.debug("macOS Cocoa 获取文件图标失败 (%s): %s", file_path, exc)
        return None


def _extract_qt_file_icon_png(file_path: Path, size: int = 256) -> bytes | None:
    """Render OS file icon via Qt QFileIconProvider safely on the GUI main thread."""
    try:
        from PySide6.QtCore import QBuffer, QFileInfo, QIODevice
        from PySide6.QtWidgets import QApplication, QFileIconProvider

        if QApplication.instance() is None:
            return None

        from mald.common.thread import in_main_thread

        def _render() -> bytes | None:
            provider = QFileIconProvider()
            icon = provider.icon(QFileInfo(str(file_path)))
            pixmap = icon.pixmap(size, size)
            if pixmap.isNull():
                return None
            image = pixmap.toImage()
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            ok = image.save(buf, "PNG")
            buf.close()
            raw = bytes(buf.data().data())
            return raw if ok and raw else None

        return in_main_thread(_render)
    except Exception as exc:
        logger.debug("Qt QFileIconProvider 获取文件图标失败 (%s): %s", file_path, exc)
        return None


def extract_file_icon(file_path: Path, size: int = 256) -> ExtractedCover | None:
    """Get the operating system's file icon for `file_path` as PNG bytes."""
    png_bytes: bytes | None = None

    if platform.system() == "Darwin":
        png_bytes = _extract_macos_file_icon_png(file_path, size=size)

    if not png_bytes:
        png_bytes = _extract_qt_file_icon_png(file_path, size=size)

    # Final fallback: bundled MALD icon PNG for headless/non-GUI environments
    if not png_bytes:
        bundled_logo = Path(__file__).resolve().parents[2] / "res" / "img" / "icon" / "logo.png"
        if bundled_logo.is_file():
            png_bytes = bundled_logo.read_bytes()

    if not png_bytes:
        return None
    return ExtractedCover(data=png_bytes, mime="image/png", source="file_icon", description="File Icon")


def embed_cover_into_audio(audio_path: Path, cover: ExtractedCover) -> bool:
    """Embed cover image bytes into MP3, FLAC, OGG/Opus, or M4A/MP4 audio files."""
    if not cover.data:
        return False

    try:
        audio = File(audio_path, easy=False)
        if audio is None:
            return False

        if audio.tags is None:
            audio.add_tags()

        mime = cover.mime or sniff_image_mime(cover.data)

        if isinstance(audio, FLAC):
            pic = Picture()
            pic.type = 3
            pic.mime = mime
            pic.desc = cover.description or "Cover"
            pic.data = cover.data
            audio.clear_pictures()
            audio.add_picture(pic)
            audio.save()
            return True

        if isinstance(audio.tags, ID3):
            audio.tags.delall("APIC")
            audio.tags.add(
                APIC(
                    encoding=3,
                    mime=mime,
                    type=3,
                    desc=cover.description or "Cover",
                    data=cover.data,
                ),
            )
            audio.save(v2_version=3 if str(cfg.get("ID3_version", "v2.3")) == "v2.3" else 4)
            return True

        if isinstance(audio.tags, VCommentDict):
            pic = Picture()
            pic.type = 3
            pic.mime = mime
            pic.desc = cover.description or "Cover"
            pic.data = cover.data
            encoded = base64.b64encode(pic.write()).decode("ascii")
            audio.tags["metadata_block_picture"] = [encoded]
            audio.save()
            return True

        if isinstance(audio.tags, MP4Tags):
            fmt = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
            audio.tags["covr"] = [MP4Cover(cover.data, imageformat=fmt)]
            audio.save()
            return True
    except Exception as exc:
        logger.warning("写入封面到音频失败 (%s): %s", audio_path, exc)
        return False

    return False
