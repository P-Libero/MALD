# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 ownlight6
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Unified Music Decoding + Optional Unpacking + Lyric Matching pipeline for MALD.

Combines:
1. QMC1 / QMC2 audio decryption (via Rust `mald-qmc` engine), with optional
   output directory mirroring, conflict handling, and safe move-to-trash.
2. Optional post-decode unpacking (via `mald.core.unpacker`):
   audio transcoding (e.g. OGG -> MP3), cover extraction (with OS file-icon
   fallback when no cover is embedded), and metadata/source-info export.
3. Existing-lyric check identical to LDDC's `LocalMatchWorker.check_skip_existing_lyrics`.
4. Direct QQ Music `song_id` lyric lookup (when QMC2 footer supplies `song_id`),
   with seamless fallback to LDDC's multi-source `auto_fetch`.
5. Writing lyrics to embedded audio tags and/or sidecar lyric files.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from mutagen import MutagenError  # type: ignore[reportPrivateImportUsage]

from mald.common.data.config import cfg
from mald.common.exceptions import LDDCError, LyricsNotFoundError
from mald.common.logger import logger
from mald.common.models import FileNameMode, Lyrics, LyricsFormat, SaveMode, SongInfo, Source
from mald.common.path_processor import get_local_match_save_path
from mald.core.api.lyrics import get_lyrics
from mald.core.auto_fetch import auto_fetch
from mald.core.decoder import (
    QmcEngine,
    QmcEngineError,
    TrashError,
    decrypted_extension_for,
    is_qmc_file,
    move_to_trash,
    qmc_engine,
)
from mald.core.song_info import AUDIO_FORMATS, get_audio_file_infos, has_lyrics, write_lyrics
from mald.core.unpacker import (
    FfmpegError,
    UnpackOptions,
    UnpackResult,
    unpack_audio_file,
)
from mald.gui.workers.local_match import LocalMatchSave2TagMode


class ConflictMode(Enum):
    SKIP = "skip"
    OVERWRITE = "overwrite"
    RENAME = "rename"


class DecodeStageStatus(Enum):
    DECODED = "decoded"
    SKIPPED_EXISTING = "skipped_existing"
    ALREADY_DECODED = "already_decoded"
    FAILED = "failed"


class UnpackStageStatus(Enum):
    DISABLED = "disabled"
    UNPACKED = "unpacked"
    FAILED = "failed"
    NOT_RUN = "not_run"


class LyricStageStatus(Enum):
    DISABLED = "disabled"
    MATCHED = "matched"
    SKIPPED_EXISTING = "skipped_existing"
    SKIPPED_INST = "skipped_inst"
    NOT_FOUND = "not_found"
    SAVE_FAILED = "save_failed"
    FAILED = "failed"
    NOT_RUN = "not_run"


@dataclass(slots=True)
class PipelineOptions:
    # Decode options
    output_dir: Path | None = None
    keep_structure: bool = True
    conflict_mode: ConflictMode = ConflictMode.SKIP
    ekey: str | None = None
    fetch_ekey: bool = True
    trash_source: bool = False

    # Optional post-decode unpack options
    enable_unpack: bool = False
    unpack_options: UnpackOptions = field(default_factory=UnpackOptions)

    # Lyric options
    enable_lyrics: bool = True
    skip_existing_lyrics: bool = True
    direct_song_id: bool = True
    save_mode: SaveMode = SaveMode.SONG
    file_name_mode: FileNameMode = FileNameMode.SONG
    save2tag_mode: LocalMatchSave2TagMode = LocalMatchSave2TagMode.BOTH
    lyrics_format: LyricsFormat = LyricsFormat.VERBATIMLRC
    langs: list[str] = field(default_factory=lambda: ["orig", "ts"])
    lyrics_save_root: Path | None = None
    min_score: int = 60
    sources: list[Source] = field(default_factory=lambda: [Source.QM, Source.KG, Source.NE])
    skip_inst_lyrics: bool | None = None
    file_name_format: str | None = None


@dataclass(slots=True)
class PipelineItemResult:
    input_path: Path
    output_path: Path | None = None
    decode_status: DecodeStageStatus = DecodeStageStatus.FAILED
    decode_message: str = ""
    decrypted_bytes: int = 0
    qmc_format: str | None = None
    footer_type: str | None = None
    song_id: str | None = None
    mid: str | None = None
    footer_filename: str | None = None
    trashed_source: bool = False
    trash_warning: str | None = None

    unpack_status: UnpackStageStatus = UnpackStageStatus.NOT_RUN
    unpack_message: str = ""
    unpack_dir: Path | None = None
    unpacked_audio_path: Path | None = None
    cover_path: Path | None = None
    cover_source: str = "none"
    metadata_paths: list[Path] = field(default_factory=list)

    lyric_status: LyricStageStatus = LyricStageStatus.NOT_RUN
    lyric_message: str = ""
    lyric_save_path: Path | None = None
    lyric_saved_to_tag: bool = False
    lyric_direct_hit: bool = False
    song_info: SongInfo | None = None


def is_plain_audio_file(path: Path | str) -> bool:
    """Return True if path has a standard (non-encrypted) audio extension supported by LDDC."""
    ext = Path(path).suffix.lower().removeprefix(".")
    return ext in AUDIO_FORMATS


def is_supported_pipeline_file(path: Path | str) -> bool:
    """Return True if path is either a QMC encrypted audio file or a standard audio file."""
    return is_qmc_file(path) or is_plain_audio_file(path)


def resolve_decoded_output_path(
    input_path: Path,
    *,
    output_dir: Path | None,
    source_root: Path | None,
    keep_structure: bool,
    conflict_mode: ConflictMode,
) -> tuple[Path, bool]:
    """Compute destination audio path and whether decryption should be skipped due to existing file.

    Returns `(target_path, should_skip_decode)`.
    """
    ext = decrypted_extension_for(input_path)
    if not ext:
        msg = f"不支持的加密音频格式: {input_path.suffix}"
        raise ValueError(msg)

    if output_dir is not None:
        if keep_structure and source_root is not None:
            try:
                rel_parent = input_path.parent.resolve().relative_to(source_root.resolve())
                base_dir = output_dir / rel_parent
            except ValueError:
                base_dir = output_dir
        else:
            base_dir = output_dir
    else:
        base_dir = input_path.parent

    candidate = base_dir / f"{input_path.stem}.{ext}"
    if not candidate.exists():
        return candidate, False

    if conflict_mode == ConflictMode.SKIP:
        return candidate, True
    if conflict_mode == ConflictMode.OVERWRITE:
        return candidate, False

    # ConflictMode.RENAME
    index = 1
    while True:
        renamed = base_dir / f"{input_path.stem} ({index}).{ext}"
        if not renamed.exists():
            return renamed, False
        index += 1


def check_skip_existing_lyrics(
    info: SongInfo,
    song_root_path: Path | None,
    *,
    save_mode: SaveMode,
    file_name_mode: FileNameMode,
    save2tag_mode: LocalMatchSave2TagMode,
    lyrics_format: LyricsFormat,
    file_name_format: str,
    langs: list[str],
    lyrics_save_root: Path | None,
) -> bool:
    """Exact LDDC-compatible check for whether lyrics already exist for a song.

    Matches `LocalMatchWorker.check_skip_existing_lyrics`:
    - ONLY_TAG: skip if embedded lyrics tag exists (`has_lyrics`).
    - ONLY_FILE: skip if computed sidecar lyric file exists.
    - BOTH: skip if either embedded lyrics tag OR sidecar lyric file exists.
    """
    song_file_has_lyrics = has_lyrics(info.path) if info.path else False
    if save2tag_mode == LocalMatchSave2TagMode.ONLY_TAG and song_file_has_lyrics:
        return True

    save_path = get_local_match_save_path(
        save_mode=save_mode,
        file_name_mode=file_name_mode,
        local_info=info,
        lyrics_format=lyrics_format,
        file_name_format=file_name_format,
        langs=langs,
        save_root_path=lyrics_save_root,
        cloud_info=None,
        song_root_path=song_root_path,
    )
    lyrics_file_exists = save_path.is_file() if isinstance(save_path, Path) else False
    if save2tag_mode == LocalMatchSave2TagMode.ONLY_FILE and lyrics_file_exists:
        return True
    return bool(save2tag_mode == LocalMatchSave2TagMode.BOTH and (song_file_has_lyrics or lyrics_file_exists))


def try_fetch_lyrics_by_qm_song_id(
    song_id: str,
    local_info: SongInfo,
    *,
    mid: str | None = None,
    lyrics_getter: Callable[..., Lyrics] = get_lyrics,
) -> Lyrics | None:
    """Try fetching verbatim QRC lyrics directly from QQ Music using the QMC2 footer song_id."""
    clean_id = song_id.strip()
    if not clean_id or not clean_id.isdigit() or clean_id == "0":
        return None

    qm_info = SongInfo(
        source=Source.QM,
        id=clean_id,
        mid=mid,
        title=local_info.title or (local_info.path.stem if local_info.path else ""),
        artist=local_info.artist,
        album=local_info.album or "",
        duration=local_info.duration if local_info.duration is not None else 0,
    )
    try:
        lyrics = lyrics_getter(qm_info)
    except (LyricsNotFoundError, LDDCError, Exception) as exc:
        logger.debug("通过 QMC2 song_id=%s 直连 QQ 音乐歌词未命中，将回退至多源搜索: %s", clean_id, exc)
        return None
    else:
        return lyrics if lyrics else None


def _compute_effective_song_root(
    audio_path: Path,
    source_root: Path | None,
    options: PipelineOptions,
) -> Path | None:
    """Resolve the effective song root directory for SaveMode.MIRROR after decoding/unpacking."""
    if (
        options.output_dir is not None
        and options.keep_structure
        and source_root is not None
        and audio_path.resolve().is_relative_to(options.output_dir.resolve())
    ):
        return options.output_dir.resolve()
    if source_root is not None and audio_path.resolve().is_relative_to(source_root.resolve()):
        return source_root.resolve()
    return audio_path.parent


def process_single_file(
    input_path: Path,
    options: PipelineOptions,
    *,
    source_root: Path | None = None,
    engine: QmcEngine = qmc_engine,
    unpack_fn: Callable[..., UnpackResult] = unpack_audio_file,
    auto_fetcher: Callable[..., Lyrics] = auto_fetch,
    direct_lyrics_getter: Callable[..., Lyrics] = get_lyrics,
    trash_fn: Callable[[Path], None] = move_to_trash,
) -> PipelineItemResult:
    """Execute the full decode -> optional unpack -> match lyrics -> save pipeline for one file."""
    result = PipelineItemResult(input_path=input_path)
    encrypted_input = is_qmc_file(input_path)

    # ------------------------------------------------------------------
    # Stage 1: Audio decryption (or pass-through for already-decrypted audio)
    # ------------------------------------------------------------------
    if encrypted_input:
        try:
            target_path, should_skip = resolve_decoded_output_path(
                input_path,
                output_dir=options.output_dir,
                source_root=source_root,
                keep_structure=options.keep_structure,
                conflict_mode=options.conflict_mode,
            )
        except Exception as exc:
            result.decode_status = DecodeStageStatus.FAILED
            result.decode_message = str(exc)
            return result

        if should_skip:
            result.output_path = target_path
            result.decode_status = DecodeStageStatus.SKIPPED_EXISTING
            result.decode_message = f"目标文件已存在，跳过解码: {target_path.name}"
            result.qmc_format = input_path.suffix.lower().removeprefix(".")
            try:
                info = engine.inspect_file(input_path)
                result.footer_type = info.footer_type
                result.song_id = info.song_id
                result.mid = info.mid
                result.footer_filename = info.footer_filename
            except Exception as exc:
                logger.debug("跳过解码时读取 QMC 元数据失败 (%s): %s", input_path, exc)
        else:
            try:
                dec = engine.decrypt_file(
                    input_path,
                    target_path,
                    ekey=options.ekey,
                    fetch_ekey=options.fetch_ekey,
                )
            except QmcEngineError as exc:
                result.decode_status = DecodeStageStatus.FAILED
                result.decode_message = str(exc)
                return result
            except Exception as exc:
                result.decode_status = DecodeStageStatus.FAILED
                result.decode_message = f"解码失败: {exc}"
                return result

            result.output_path = dec.output_path
            result.decrypted_bytes = dec.decrypted_bytes
            result.qmc_format = dec.format
            result.footer_type = dec.footer_type
            result.song_id = dec.song_id
            result.mid = dec.mid
            result.footer_filename = dec.footer_filename
            result.decode_status = DecodeStageStatus.DECODED
            result.decode_message = f"已解码 ({dec.decrypted_bytes / (1024 * 1024):.2f} MB)"
    elif is_plain_audio_file(input_path):
        result.output_path = input_path
        result.decode_status = DecodeStageStatus.ALREADY_DECODED
        result.decode_message = "普通音频（无需解码）"
    else:
        result.decode_status = DecodeStageStatus.FAILED
        result.decode_message = f"不支持的文件格式: {input_path.suffix}"
        return result

    # ------------------------------------------------------------------
    # Stage 2: Optional post-decode unpacking (transcode + cover/icon + metadata)
    # ------------------------------------------------------------------
    if not options.enable_unpack:
        result.unpack_status = UnpackStageStatus.DISABLED
        result.unpack_message = "未启用解包"
    elif result.output_path is not None and result.output_path.is_file():
        try:
            unpack_res = unpack_fn(
                result.output_path,
                options.unpack_options,
                decoded_by_mald=(result.decode_status == DecodeStageStatus.DECODED),
                source_encrypted_path=input_path if encrypted_input else None,
                qmc_format=result.qmc_format,
                footer_type=result.footer_type,
                song_id=result.song_id,
                mid=result.mid,
                footer_filename=result.footer_filename,
            )
            result.unpack_status = UnpackStageStatus.UNPACKED
            result.unpack_message = unpack_res.message
            result.unpack_dir = unpack_res.unpack_dir
            result.unpacked_audio_path = unpack_res.audio_path
            result.cover_path = unpack_res.cover_path
            result.cover_source = unpack_res.cover_source
            result.metadata_paths = unpack_res.metadata_paths
            # Direct subsequent lyric matching & tagging to the primary unpacked audio
            result.output_path = unpack_res.audio_path
        except (FfmpegError, OSError, Exception) as exc:
            logger.warning("解包失败 (%s): %s", result.output_path, exc)
            result.unpack_status = UnpackStageStatus.FAILED
            result.unpack_message = str(exc)

    # Safe move-to-trash for encrypted source (only after decoding and any unpack produced a valid audio file)
    if (
        encrypted_input
        and options.trash_source
        and result.decode_status == DecodeStageStatus.DECODED
        and result.output_path is not None
        and result.output_path.is_file()
        and result.output_path.stat().st_size > 0
        and result.output_path.resolve() != input_path.resolve()
    ):
        try:
            trash_fn(input_path)
            result.trashed_source = True
            result.decode_message += "，源文件已移入回收站"
        except (TrashError, OSError) as exc:
            result.trash_warning = str(exc)
            logger.warning("将原加密文件移入回收站失败 (%s): %s", input_path, exc)

    # ------------------------------------------------------------------
    # Stage 3: Lyric detection & matching (if enabled)
    # ------------------------------------------------------------------
    if not options.enable_lyrics:
        result.lyric_status = LyricStageStatus.DISABLED
        result.lyric_message = "未启用配词"
        return result

    audio_path = result.output_path
    if audio_path is None or not audio_path.is_file():
        result.lyric_status = LyricStageStatus.FAILED
        result.lyric_message = "未找到解码后的音频文件"
        return result

    try:
        song_infos = get_audio_file_infos(audio_path)
        song_info = song_infos[0]
    except Exception as exc:
        logger.warning("读取音频元数据失败，回退为文件名匹配 (%s): %s", audio_path, exc)
        song_info = SongInfo(source=Source.Local, path=audio_path)

    result.song_info = song_info

    skip_inst = cfg["skip_inst_lyrics"] if options.skip_inst_lyrics is None else options.skip_inst_lyrics
    file_name_format = cfg["lyrics_file_name_fmt"] if options.file_name_format is None else options.file_name_format
    effective_root = _compute_effective_song_root(audio_path, source_root, options)

    # LDDC-identical skip-existing check
    if options.skip_existing_lyrics and check_skip_existing_lyrics(
        song_info,
        effective_root,
        save_mode=options.save_mode,
        file_name_mode=options.file_name_mode,
        save2tag_mode=options.save2tag_mode,
        lyrics_format=options.lyrics_format,
        file_name_format=file_name_format,
        langs=options.langs,
        lyrics_save_root=options.lyrics_save_root,
    ):
        result.lyric_status = LyricStageStatus.SKIPPED_EXISTING
        result.lyric_message = "跳过已存在的歌词"
        return result

    # Fetch lyrics: try direct QMC2 song_id first (when enabled & QM selected), then multi-source auto_fetch
    lyrics: Lyrics | None = None
    if options.direct_song_id and result.song_id and Source.QM in options.sources:
        lyrics = try_fetch_lyrics_by_qm_song_id(
            result.song_id,
            song_info,
            mid=result.mid,
            lyrics_getter=direct_lyrics_getter,
        )
        if lyrics is not None:
            result.lyric_direct_hit = True

    if lyrics is None:
        try:
            lyrics = auto_fetcher(
                info=song_info,
                min_score=options.min_score,
                sources=options.sources,
            )
        except TimeoutError:
            result.lyric_status = LyricStageStatus.NOT_FOUND
            result.lyric_message = "匹配歌词超时"
            return result
        except LyricsNotFoundError:
            result.lyric_status = LyricStageStatus.NOT_FOUND
            result.lyric_message = "没有匹配到歌词"
            return result
        except Exception as exc:
            logger.exception("配词失败: %s", audio_path)
            result.lyric_status = LyricStageStatus.FAILED
            result.lyric_message = f"配词出错: {exc}"
            return result

    if skip_inst and lyrics.is_inst():
        result.lyric_status = LyricStageStatus.SKIPPED_INST
        result.lyric_message = "跳过纯音乐"
        return result

    try:
        lyrics_text = lyrics.to(lyrics_format=options.lyrics_format, langs=options.langs)
    except Exception as exc:
        result.lyric_status = LyricStageStatus.SAVE_FAILED
        result.lyric_message = f"歌词格式转换失败: {exc}"
        return result

    save_path: Path | None = None
    if options.save2tag_mode != LocalMatchSave2TagMode.ONLY_TAG:
        computed = get_local_match_save_path(
            save_mode=options.save_mode,
            file_name_mode=options.file_name_mode,
            local_info=song_info,
            lyrics_format=options.lyrics_format,
            file_name_format=file_name_format,
            langs=options.langs,
            save_root_path=options.lyrics_save_root,
            cloud_info=lyrics.info.songinfo,
            song_root_path=effective_root,
        )
        if isinstance(computed, int):
            result.lyric_status = LyricStageStatus.SAVE_FAILED
            result.lyric_message = f"计算歌词保存路径失败 (错误码: {computed})"
            return result
        try:
            computed.parent.mkdir(parents=True, exist_ok=True)
            with computed.open("w", encoding="utf-8") as fh:
                fh.write(lyrics_text)
            save_path = computed
        except OSError as exc:
            result.lyric_status = LyricStageStatus.SAVE_FAILED
            result.lyric_message = f"保存歌词文件失败: {exc}"
            return result

    if options.save2tag_mode in (LocalMatchSave2TagMode.ONLY_TAG, LocalMatchSave2TagMode.BOTH):
        try:
            write_lyrics(audio_path, lyrics_text, lyrics)
            result.lyric_saved_to_tag = True
        except (MutagenError, Exception) as exc:
            result.lyric_status = LyricStageStatus.SAVE_FAILED
            result.lyric_message = f"写入歌曲标签失败: {exc}"
            result.lyric_save_path = save_path
            return result

    result.lyric_status = LyricStageStatus.MATCHED
    result.lyric_save_path = save_path
    hit_note = "（QQ ID 直连）" if result.lyric_direct_hit else ""
    if result.lyric_saved_to_tag and save_path is not None:
        result.lyric_message = f"已写入标签与文件{hit_note}"
    elif result.lyric_saved_to_tag:
        result.lyric_message = f"已写入标签{hit_note}"
    elif save_path is not None:
        result.lyric_message = f"已保存文件{hit_note}"
    else:
        result.lyric_message = f"配词成功{hit_note}"
    return result
