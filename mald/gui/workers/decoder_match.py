# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 ownlight6
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Background workers for MALD's fused Decoder, Unpacker & Lyrics workbench."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from mald.common.logger import logger
from mald.common.task_manager import TaskSignal, TaskWorker
from mald.core.decoder import (
    CredentialsStatus,
    QmcEngine,
    QmcEngineError,
    QmcFileInfo,
    is_qmc_file,
    qmc_engine,
)
from mald.core.pipeline import (
    DecodeStageStatus,
    LyricStageStatus,
    PipelineItemResult,
    PipelineOptions,
    UnpackStageStatus,
    is_plain_audio_file,
    process_single_file,
)
from mald.core.unpacker import FfmpegStatus, check_ffmpeg


@dataclass(slots=True)
class QueuedAudioFile:
    """Single item queued in the Decoder & Lyrics workbench table."""

    path: Path
    source_root: Path | None
    is_encrypted: bool


class CredentialsCheckWorker(TaskWorker):
    """Checks whether local QQ Music credentials can be read (macOS plist / Windows memory)."""

    finished = TaskSignal[CredentialsStatus, str]()  # status, error_message

    def __init__(self, engine: QmcEngine = qmc_engine) -> None:
        super().__init__()
        self.engine = engine

    def run_task(self) -> None:
        try:
            status = self.engine.check_credentials()
            self.finished.emit(status, "")
        except QmcEngineError as exc:
            self.finished.emit(CredentialsStatus(found=False, reason=str(exc)), str(exc))
        except Exception as exc:
            logger.exception("检查 QQ 音乐凭据失败")
            self.finished.emit(CredentialsStatus(found=False, reason=str(exc)), str(exc))


class FfmpegCheckWorker(TaskWorker):
    """Checks FFmpeg availability (system first, then bundled / imageio-ffmpeg)."""

    finished = TaskSignal[FfmpegStatus]()

    def __init__(self, custom_path: str | None = None) -> None:
        super().__init__()
        self.custom_path = custom_path

    def run_task(self) -> None:
        try:
            status = check_ffmpeg(self.custom_path)
            self.finished.emit(status)
        except Exception as exc:
            self.finished.emit(FfmpegStatus(available=False, error=str(exc)))


class InspectFileWorker(TaskWorker):
    """Inspects QMC metadata (format, footer type, song_id, mid) without decrypting."""

    finished = TaskSignal[QmcFileInfo | None, str]()

    def __init__(self, path: Path, engine: QmcEngine = qmc_engine) -> None:
        super().__init__()
        self.path = path
        self.engine = engine

    def run_task(self) -> None:
        try:
            info = self.engine.inspect_file(self.path)
            self.finished.emit(info, "")
        except Exception as exc:
            self.finished.emit(None, str(exc))


class ScanPathsWorker(TaskWorker):
    """Recursively expands selected or dropped files and directories."""

    progress = TaskSignal[str]()
    finished = TaskSignal[list[QueuedAudioFile], list[str]]()  # items, warnings

    MAX_DEPTH = 10

    def __init__(self, paths: list[Path], include_plain_audio: bool = True) -> None:
        super().__init__()
        self.paths = paths
        self.include_plain_audio = include_plain_audio

    def _collect_dir(self, root: Path, current: Path, depth: int, out: list[QueuedAudioFile]) -> None:
        if self.is_stopped or depth > self.MAX_DEPTH:
            return
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name.lower())
        except OSError:
            return
        for entry in entries:
            if self.is_stopped:
                return
            try:
                if entry.is_dir(follow_symlinks=False):
                    self._collect_dir(root, Path(entry.path), depth + 1, out)
                elif entry.is_file(follow_symlinks=False):
                    p = Path(entry.path)
                    if is_qmc_file(p):
                        out.append(QueuedAudioFile(path=p, source_root=root, is_encrypted=True))
                    elif self.include_plain_audio and is_plain_audio_file(p):
                        out.append(QueuedAudioFile(path=p, source_root=root, is_encrypted=False))
            except OSError:
                continue

    def run_task(self) -> None:
        collected: list[QueuedAudioFile] = []
        warnings: list[str] = []

        for p in self.paths:
            if self.is_stopped:
                return
            if not p.exists():
                warnings.append(f"路径不存在: {p}")
                continue
            if p.is_dir():
                self.progress.emit(f"正在扫描目录: {p} ...")
                before = len(collected)
                self._collect_dir(p, p, 0, collected)
                if len(collected) == before:
                    warnings.append(f"目录中没有找到支持的音频文件: {p}")
            elif p.is_file():
                if is_qmc_file(p):
                    collected.append(QueuedAudioFile(path=p, source_root=None, is_encrypted=True))
                elif self.include_plain_audio and is_plain_audio_file(p):
                    collected.append(QueuedAudioFile(path=p, source_root=None, is_encrypted=False))
                else:
                    warnings.append(f"跳过不支持的文件: {p.name}")

        self.finished.emit(collected, warnings)


@dataclass(slots=True)
class BatchSummary:
    total: int = 0
    decoded_ok: int = 0
    decoded_skipped: int = 0
    decoded_failed: int = 0
    unpacked_ok: int = 0
    unpacked_failed: int = 0
    lyric_ok: int = 0
    lyric_skipped: int = 0
    lyric_failed: int = 0
    cancelled: bool = False


class DecoderMatchWorker(TaskWorker):
    """Runs the fused decode + optional unpack + lyric matching pipeline sequentially over queued items."""

    item_started = TaskSignal[int, str]()  # row_index, status_text
    item_finished = TaskSignal[int, PipelineItemResult, int, int]()  # row_index, result, done_count, total
    finished = TaskSignal[BatchSummary]()

    def __init__(
        self,
        items: list[tuple[int, QueuedAudioFile]],
        options: PipelineOptions,
        engine: QmcEngine = qmc_engine,
    ) -> None:
        super().__init__()
        self.items = items
        self.options = options
        self.engine = engine

    def run_task(self) -> None:
        total = len(self.items)
        summary = BatchSummary(total=total)

        for done_idx, (row_index, queued) in enumerate(self.items, start=1):
            if self.is_stopped:
                summary.cancelled = True
                break

            stages: list[str] = []
            if queued.is_encrypted:
                stages.append("解码")
            if self.options.enable_unpack:
                stages.append("解包")
            if self.options.enable_lyrics:
                stages.append("配词")
            action_label = "与".join(stages) if stages else "处理"
            self.item_started.emit(row_index, f"正在{action_label}: {queued.path.name} ({done_idx}/{total})")

            res = process_single_file(
                queued.path,
                self.options,
                source_root=queued.source_root,
                engine=self.engine,
            )

            if res.decode_status == DecodeStageStatus.DECODED:
                summary.decoded_ok += 1
            elif res.decode_status in (DecodeStageStatus.SKIPPED_EXISTING, DecodeStageStatus.ALREADY_DECODED):
                summary.decoded_skipped += 1
            else:
                summary.decoded_failed += 1

            if res.unpack_status == UnpackStageStatus.UNPACKED:
                summary.unpacked_ok += 1
            elif res.unpack_status == UnpackStageStatus.FAILED:
                summary.unpacked_failed += 1

            if res.lyric_status == LyricStageStatus.MATCHED:
                summary.lyric_ok += 1
            elif res.lyric_status in (LyricStageStatus.SKIPPED_EXISTING, LyricStageStatus.SKIPPED_INST):
                summary.lyric_skipped += 1
            elif res.lyric_status in (LyricStageStatus.NOT_FOUND, LyricStageStatus.SAVE_FAILED, LyricStageStatus.FAILED):
                summary.lyric_failed += 1

            self.item_finished.emit(row_index, res, done_idx, total)

        self.finished.emit(summary)
