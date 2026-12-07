# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 ownlight6
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""MALD fused Decoder, Unpacker & Lyrics workbench widget."""

from __future__ import annotations

import platform
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QContextMenuEvent, QDesktopServices, QDragEnterEvent, QDropEvent, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mald.common.data.config import cfg
from mald.common.models import FileNameMode, LyricsFormat, SaveMode, SongInfo, Source
from mald.common.paths import default_save_lyrics_dir
from mald.common.task_manager import TaskManager
from mald.core.decoder import (
    QMC_EXTENSIONS,
    CredentialsStatus,
    QmcFileInfo,
    decrypted_extension_for,
    qmc_engine,
)
from mald.core.pipeline import (
    ConflictMode,
    DecodeStageStatus,
    LyricStageStatus,
    PipelineItemResult,
    PipelineOptions,
    UnpackStageStatus,
    resolve_decoded_output_path,
)
from mald.core.song_info import AUDIO_FORMATS, get_audio_file_infos
from mald.core.unpacker import (
    FfmpegStatus,
    MetadataExportFormat,
    TranscodeMode,
    UnpackLayout,
    UnpackOptions,
    find_ffmpeg,
)
from mald.gui.components.custom_widgets import CheckBoxListWidget, ProportionallyStretchedTableWidget
from mald.gui.components.msg_box import MsgBox
from mald.gui.workers.decoder_match import (
    BatchSummary,
    CredentialsCheckWorker,
    DecoderMatchWorker,
    FfmpegCheckWorker,
    InspectFileWorker,
    QueuedAudioFile,
    ScanPathsWorker,
)
from mald.gui.workers.local_match import LocalMatchSave2TagMode

_COLOR_OK = QColor(34, 139, 34)
_COLOR_SKIP = QColor(30, 120, 210)
_COLOR_ERR = QColor(200, 40, 40)
_COLOR_WORK = QColor(180, 120, 0)

_COL_NAME = 0
_COL_CONV = 1
_COL_SRC = 2
_COL_OUT = 3
_COL_DECODE = 4
_COL_UNPACK = 5
_COL_LYRIC = 6


class FileInfoDialog(QDialog):
    """Dialog showing inspected QMC metadata (format, footer, song_id, mid)."""

    def __init__(self, info: QmcFileInfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("加密文件信息"))
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)

        path_label = QLabel(str(info.path), self)
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(path_label)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        for key, value in info.details:
            val_label = QLabel(value, self)
            val_label.setWordWrap(True)
            val_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(f"{key}:", val_label)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


class DecoderMatchWidget(QWidget):
    """Main fused workbench combining QMC1/QMC2 decoding, optional unpacking, and LDDC lyric matching."""

    search_song = Signal(SongInfo)

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self._queued_paths: set[Path] = set()
        self._lyrics_save_root: Path | None = None
        self._last_picker_dir: str | None = None
        self._custom_ffmpeg_path: str = ""

        self._setup_ui()
        self._load_config()
        self._connect_signals()

        self.taskmanager = TaskManager(
            {
                "check_creds": [],
                "check_ffmpeg": [],
                "scan_paths": [],
                "inspect_file": [],
                "decode_match": [],
            },
            {
                "decode_match": self._on_run_finished_restore,
                "scan_paths": self._on_scan_finished_restore,
            },
        )

        self.check_credentials_async()
        self.check_ffmpeg_async()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------
    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Row 1: Top toolbar + credential status
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.btn_select_files = QPushButton(self)
        self.btn_select_dir = QPushButton(self)
        self.btn_clear = QPushButton(self)
        self.btn_refresh_creds = QPushButton(self)
        self.btn_start_cancel = QPushButton(self)
        self.btn_start_cancel.setMinimumWidth(148)
        self.btn_start_cancel.setStyleSheet("font-weight: bold; padding: 6px 14px;")

        toolbar.addWidget(self.btn_select_files)
        toolbar.addWidget(self.btn_select_dir)
        toolbar.addWidget(self.btn_clear)
        toolbar.addStretch()
        toolbar.addWidget(self.btn_refresh_creds)
        toolbar.addWidget(self.btn_start_cancel)
        root.addLayout(toolbar)

        self.cred_status_label = QLabel(self)
        self.cred_status_label.setWordWrap(True)
        self.cred_status_label.setStyleSheet("font-size: 12px; color: gray;")
        root.addWidget(self.cred_status_label)

        # Row 2: Side-by-side Decode Options + Lyric Options
        panels_row = QHBoxLayout()
        panels_row.setSpacing(10)

        # Left card: Audio Decoding Options
        self.decode_group = QGroupBox(self)
        decode_grid = QGridLayout(self.decode_group)
        decode_grid.setSpacing(6)

        self.lbl_output_dir = QLabel(self.decode_group)
        self.output_dir_edit = QLineEdit(self.decode_group)
        self.output_dir_edit.setClearButtonEnabled(True)
        self.btn_browse_output = QPushButton(self.decode_group)

        decode_grid.addWidget(self.lbl_output_dir, 0, 0)
        decode_grid.addWidget(self.output_dir_edit, 0, 1)
        decode_grid.addWidget(self.btn_browse_output, 0, 2)

        self.lbl_conflict = QLabel(self.decode_group)
        self.conflict_combo = QComboBox(self.decode_group)
        self.conflict_combo.addItem("", ConflictMode.SKIP)
        self.conflict_combo.addItem("", ConflictMode.OVERWRITE)
        self.conflict_combo.addItem("", ConflictMode.RENAME)
        self.keep_structure_check = QCheckBox(self.decode_group)

        conflict_row = QHBoxLayout()
        conflict_row.setContentsMargins(0, 0, 0, 0)
        conflict_row.addWidget(self.conflict_combo)
        conflict_row.addWidget(self.keep_structure_check)
        conflict_row.addStretch()

        decode_grid.addWidget(self.lbl_conflict, 1, 0)
        decode_grid.addLayout(conflict_row, 1, 1, 1, 2)

        self.lbl_ekey = QLabel(self.decode_group)
        self.ekey_edit = QLineEdit(self.decode_group)
        self.ekey_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ekey_edit.setClearButtonEnabled(True)
        self.btn_toggle_ekey = QPushButton(self.decode_group)
        self.btn_toggle_ekey.setCheckable(True)

        decode_grid.addWidget(self.lbl_ekey, 2, 0)
        decode_grid.addWidget(self.ekey_edit, 2, 1)
        decode_grid.addWidget(self.btn_toggle_ekey, 2, 2)

        self.auto_fetch_ekey_check = QCheckBox(self.decode_group)
        self.trash_source_check = QCheckBox(self.decode_group)
        decode_grid.addWidget(self.auto_fetch_ekey_check, 3, 0, 1, 3)
        decode_grid.addWidget(self.trash_source_check, 4, 0, 1, 3)

        panels_row.addWidget(self.decode_group, stretch=10)

        # Right card: Post-Decode Lyric Options (checkable group!)
        self.lyrics_group = QGroupBox(self)
        self.lyrics_group.setCheckable(True)
        self.lyrics_group.setChecked(True)
        lyric_grid = QGridLayout(self.lyrics_group)
        lyric_grid.setSpacing(6)

        self.lbl_save2tag = QLabel(self.lyrics_group)
        self.save2tag_combo = QComboBox(self.lyrics_group)
        self.save2tag_combo.addItems(["", "", ""])

        self.lbl_lyrics_format = QLabel(self.lyrics_group)
        self.lyrics_format_combo = QComboBox(self.lyrics_group)
        self.lyrics_format_combo.addItems(["", "", "", "", ""])

        lyric_grid.addWidget(self.lbl_save2tag, 0, 0)
        lyric_grid.addWidget(self.save2tag_combo, 0, 1)
        lyric_grid.addWidget(self.lbl_lyrics_format, 0, 2)
        lyric_grid.addWidget(self.lyrics_format_combo, 0, 3)

        self.lbl_save_mode = QLabel(self.lyrics_group)
        self.save_mode_combo = QComboBox(self.lyrics_group)
        self.save_mode_combo.addItems(["", "", ""])
        self.btn_lyrics_root = QPushButton(self.lyrics_group)

        lyric_grid.addWidget(self.lbl_save_mode, 1, 0)
        lyric_grid.addWidget(self.save_mode_combo, 1, 1)
        lyric_grid.addWidget(self.btn_lyrics_root, 1, 2, 1, 2)

        self.lbl_filename_mode = QLabel(self.lyrics_group)
        self.filename_mode_combo = QComboBox(self.lyrics_group)
        self.filename_mode_combo.addItems(["", "", ""])

        self.lbl_min_score = QLabel(self.lyrics_group)
        self.min_score_spin = QSpinBox(self.lyrics_group)
        self.min_score_spin.setRange(0, 100)
        self.min_score_spin.setValue(60)

        lyric_grid.addWidget(self.lbl_filename_mode, 2, 0)
        lyric_grid.addWidget(self.filename_mode_combo, 2, 1)
        lyric_grid.addWidget(self.lbl_min_score, 2, 2)
        lyric_grid.addWidget(self.min_score_spin, 2, 3)

        # Languages + toggles + sources
        lang_row = QHBoxLayout()
        lang_row.setContentsMargins(0, 0, 0, 0)
        self.lbl_langs = QLabel(self.lyrics_group)
        self.orig_check = QCheckBox(self.lyrics_group)
        self.ts_check = QCheckBox(self.lyrics_group)
        self.roma_check = QCheckBox(self.lyrics_group)
        lang_row.addWidget(self.lbl_langs)
        lang_row.addWidget(self.orig_check)
        lang_row.addWidget(self.ts_check)
        lang_row.addWidget(self.roma_check)
        lang_row.addStretch()

        self.skip_existing_lyrics_check = QCheckBox(self.lyrics_group)
        self.direct_song_id_check = QCheckBox(self.lyrics_group)

        flags_col = QVBoxLayout()
        flags_col.setContentsMargins(0, 0, 0, 0)
        flags_col.setSpacing(4)
        flags_col.addLayout(lang_row)
        flags_col.addWidget(self.skip_existing_lyrics_check)
        flags_col.addWidget(self.direct_song_id_check)

        self.lbl_sources = QLabel(self.lyrics_group)
        self.source_list = CheckBoxListWidget(self.lyrics_group)
        self.source_list.setMaximumHeight(82)
        self.source_list.setMinimumWidth(115)
        self.source_list.setMaximumWidth(150)

        sources_col = QVBoxLayout()
        sources_col.setContentsMargins(0, 0, 0, 0)
        sources_col.setSpacing(2)
        sources_col.addWidget(self.lbl_sources)
        sources_col.addWidget(self.source_list)

        lyric_grid.addLayout(flags_col, 3, 0, 2, 3)
        lyric_grid.addLayout(sources_col, 3, 3, 2, 1)

        panels_row.addWidget(self.lyrics_group, stretch=13)
        root.addLayout(panels_row)

        # Row 2.5: Collapsible Optional Post-Decode Unpack Panel
        self.unpack_group = QGroupBox(self)
        self.unpack_group.setCheckable(True)
        self.unpack_group.setChecked(False)
        unpack_outer = QVBoxLayout(self.unpack_group)
        unpack_outer.setContentsMargins(8, 6, 8, 6)
        unpack_outer.setSpacing(4)

        self.unpack_content = QWidget(self.unpack_group)
        unpack_grid = QGridLayout(self.unpack_content)
        unpack_grid.setContentsMargins(0, 0, 0, 0)
        unpack_grid.setSpacing(6)

        self.lbl_transcode = QLabel(self.unpack_content)
        self.transcode_combo = QComboBox(self.unpack_content)
        self.transcode_combo.addItem("", TranscodeMode.OGG_TO_MP3)
        self.transcode_combo.addItem("", TranscodeMode.ALL_TO_MP3)
        self.transcode_combo.addItem("", TranscodeMode.NONE)
        self.transcode_combo.addItem("", TranscodeMode.TO_FLAC)
        self.transcode_combo.addItem("", TranscodeMode.TO_WAV)

        self.lbl_mp3_bitrate = QLabel(self.unpack_content)
        self.mp3_bitrate_combo = QComboBox(self.unpack_content)
        self.mp3_bitrate_combo.addItem("320 kbps", "320k")
        self.mp3_bitrate_combo.addItem("256 kbps", "256k")
        self.mp3_bitrate_combo.addItem("192 kbps", "192k")
        self.mp3_bitrate_combo.addItem("VBR V0", "v0")

        self.lbl_unpack_layout = QLabel(self.unpack_content)
        self.unpack_layout_combo = QComboBox(self.unpack_content)
        self.unpack_layout_combo.addItem("", UnpackLayout.SUBFOLDER)
        self.unpack_layout_combo.addItem("", UnpackLayout.FLAT)

        self.lbl_metadata_fmt = QLabel(self.unpack_content)
        self.metadata_fmt_combo = QComboBox(self.unpack_content)
        self.metadata_fmt_combo.addItem("", MetadataExportFormat.JSON)
        self.metadata_fmt_combo.addItem("", MetadataExportFormat.TXT)
        self.metadata_fmt_combo.addItem("", MetadataExportFormat.BOTH)
        self.metadata_fmt_combo.addItem("", MetadataExportFormat.NONE)

        unpack_grid.addWidget(self.lbl_transcode, 0, 0)
        unpack_grid.addWidget(self.transcode_combo, 0, 1)
        unpack_grid.addWidget(self.lbl_mp3_bitrate, 0, 2)
        unpack_grid.addWidget(self.mp3_bitrate_combo, 0, 3)
        unpack_grid.addWidget(self.lbl_unpack_layout, 0, 4)
        unpack_grid.addWidget(self.unpack_layout_combo, 0, 5)
        unpack_grid.addWidget(self.lbl_metadata_fmt, 0, 6)
        unpack_grid.addWidget(self.metadata_fmt_combo, 0, 7)

        unpack_flags_row = QHBoxLayout()
        unpack_flags_row.setContentsMargins(0, 0, 0, 0)
        unpack_flags_row.setSpacing(12)
        self.unpack_export_cover_check = QCheckBox(self.unpack_content)
        self.unpack_fallback_icon_check = QCheckBox(self.unpack_content)
        self.unpack_embed_cover_check = QCheckBox(self.unpack_content)
        self.unpack_keep_original_check = QCheckBox(self.unpack_content)
        unpack_flags_row.addWidget(self.unpack_export_cover_check)
        unpack_flags_row.addWidget(self.unpack_fallback_icon_check)
        unpack_flags_row.addWidget(self.unpack_embed_cover_check)
        unpack_flags_row.addWidget(self.unpack_keep_original_check)
        unpack_flags_row.addStretch()
        unpack_grid.addLayout(unpack_flags_row, 1, 0, 1, 8)

        ffmpeg_row = QHBoxLayout()
        ffmpeg_row.setContentsMargins(0, 0, 0, 0)
        ffmpeg_row.setSpacing(8)
        self.ffmpeg_status_label = QLabel(self.unpack_content)
        self.ffmpeg_status_label.setStyleSheet("font-size: 12px; color: gray;")
        self.btn_pick_ffmpeg = QPushButton(self.unpack_content)
        self.btn_clear_ffmpeg = QPushButton(self.unpack_content)
        ffmpeg_row.addWidget(self.ffmpeg_status_label, stretch=1)
        ffmpeg_row.addWidget(self.btn_pick_ffmpeg)
        ffmpeg_row.addWidget(self.btn_clear_ffmpeg)
        unpack_grid.addLayout(ffmpeg_row, 2, 0, 1, 8)

        unpack_outer.addWidget(self.unpack_content)
        root.addWidget(self.unpack_group)

        # Row 3: Drop hint + file queue table
        self.drop_hint_label = QLabel(self)
        self.drop_hint_label.setStyleSheet("color: gray; font-size: 12px;")
        root.addWidget(self.drop_hint_label)

        self.files_table = ProportionallyStretchedTableWidget(self)
        self.files_table.setColumnCount(7)
        self.files_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.files_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.files_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files_table.setShowGrid(False)
        self.files_table.setAlternatingRowColors(True)
        self.files_table.set_proportions([0.20, 0.10, 0.20, 0.20, 0.10, 0.10, 0.10])
        root.addWidget(self.files_table, stretch=1)

        # Row 4: Status & progress
        self.status_label = QLabel(self)
        root.addWidget(self.status_label)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setFormat("%v/%m %p%")
        self.progress_bar.setMaximum(1)
        self.progress_bar.setValue(0)
        root.addWidget(self.progress_bar)

        self.retranslateUi(self)

    def _select_combo_data(self, combo: QComboBox, target: object) -> None:
        for i in range(combo.count()):
            data = combo.itemData(i)
            val = data.value if hasattr(data, "value") else data
            if val == target:
                combo.setCurrentIndex(i)
                return

    def _load_config(self) -> None:
        self.output_dir_edit.setText(str(cfg["decoder_output_dir"]))
        self.keep_structure_check.setChecked(bool(cfg["decoder_keep_structure"]))
        self._select_combo_data(self.conflict_combo, str(cfg["decoder_conflict_mode"]))

        self.auto_fetch_ekey_check.setChecked(bool(cfg["decoder_auto_fetch_ekey"]))
        self.trash_source_check.setChecked(bool(cfg["decoder_trash_source"]))

        self.lyrics_group.setChecked(bool(cfg["decoder_enable_lyrics"]))
        self.skip_existing_lyrics_check.setChecked(bool(cfg["decoder_skip_existing_lyrics"]))
        self.direct_song_id_check.setChecked(bool(cfg["decoder_direct_song_id"]))

        self.save_mode_combo.setCurrentIndex(int(cfg["decoder_lyrics_save_mode"]))
        self.filename_mode_combo.setCurrentIndex(int(cfg["decoder_lyrics_filename_mode"]))
        self.save2tag_combo.setCurrentIndex(int(cfg["decoder_lyrics_save2tag_mode"]))
        self.lyrics_format_combo.setCurrentIndex(int(cfg["decoder_lyrics_format"]))
        self.min_score_spin.setValue(int(cfg["decoder_lyrics_min_score"]))

        saved_langs = list(cfg["decoder_lyrics_langs"])
        self.orig_check.setChecked("orig" in saved_langs)
        self.ts_check.setChecked("ts" in saved_langs)
        self.roma_check.setChecked("roma" in saved_langs)

        self.source_list.set_soures(list(cfg["decoder_lyrics_sources"]))
        self._update_lyrics_root_button_state()

        # Unpack settings
        unpack_enabled = bool(cfg["decoder_enable_unpack"])
        self.unpack_group.setChecked(unpack_enabled)
        self.unpack_content.setVisible(unpack_enabled)
        self.files_table.setColumnHidden(_COL_UNPACK, not unpack_enabled)

        self._select_combo_data(self.transcode_combo, str(cfg["decoder_unpack_transcode_mode"]))
        self._select_combo_data(self.mp3_bitrate_combo, str(cfg["decoder_unpack_mp3_bitrate"]))
        self._select_combo_data(self.unpack_layout_combo, str(cfg["decoder_unpack_layout"]))
        self._select_combo_data(self.metadata_fmt_combo, str(cfg["decoder_unpack_metadata_format"]))

        self.unpack_export_cover_check.setChecked(bool(cfg["decoder_unpack_export_cover"]))
        self.unpack_fallback_icon_check.setChecked(bool(cfg["decoder_unpack_fallback_icon"]))
        self.unpack_embed_cover_check.setChecked(bool(cfg["decoder_unpack_embed_cover"]))
        self.unpack_keep_original_check.setChecked(bool(cfg["decoder_unpack_keep_original"]))
        self._custom_ffmpeg_path = str(cfg["decoder_ffmpeg_path"]).strip()
        self.btn_clear_ffmpeg.setVisible(bool(self._custom_ffmpeg_path))
        self._update_unpack_control_states()

    def _connect_signals(self) -> None:
        self.btn_select_files.clicked.connect(self.select_files)
        self.btn_select_dir.clicked.connect(self.select_dir)
        self.btn_clear.clicked.connect(self.clear_table)
        self.btn_refresh_creds.clicked.connect(self.check_credentials_async)
        self.btn_start_cancel.clicked.connect(self.start_or_cancel)

        self.btn_browse_output.clicked.connect(self.select_output_dir)
        self.btn_toggle_ekey.toggled.connect(self._toggle_ekey_visibility)
        self.btn_lyrics_root.clicked.connect(self.select_lyrics_save_root)
        self.files_table.itemDoubleClicked.connect(self._on_row_double_clicked)

        # Persist decode settings and refresh output previews
        self.output_dir_edit.textChanged.connect(self._on_decode_option_changed)
        self.keep_structure_check.stateChanged.connect(self._on_decode_option_changed)
        self.conflict_combo.currentIndexChanged.connect(self._on_decode_option_changed)
        self.auto_fetch_ekey_check.stateChanged.connect(
            lambda: cfg.setitem("decoder_auto_fetch_ekey", self.auto_fetch_ekey_check.isChecked()),
        )
        self.trash_source_check.stateChanged.connect(
            lambda: cfg.setitem("decoder_trash_source", self.trash_source_check.isChecked()),
        )

        # Persist lyrics settings
        self.lyrics_group.toggled.connect(
            lambda checked: cfg.setitem("decoder_enable_lyrics", checked),
        )
        self.skip_existing_lyrics_check.stateChanged.connect(
            lambda: cfg.setitem("decoder_skip_existing_lyrics", self.skip_existing_lyrics_check.isChecked()),
        )
        self.direct_song_id_check.stateChanged.connect(
            lambda: cfg.setitem("decoder_direct_song_id", self.direct_song_id_check.isChecked()),
        )
        self.save_mode_combo.currentIndexChanged.connect(self._on_save_mode_changed)
        self.filename_mode_combo.currentIndexChanged.connect(
            lambda idx: cfg.setitem("decoder_lyrics_filename_mode", idx),
        )
        self.save2tag_combo.currentIndexChanged.connect(
            lambda idx: cfg.setitem("decoder_lyrics_save2tag_mode", idx),
        )
        self.lyrics_format_combo.currentIndexChanged.connect(
            lambda idx: cfg.setitem("decoder_lyrics_format", idx),
        )
        self.min_score_spin.valueChanged.connect(
            lambda val: cfg.setitem("decoder_lyrics_min_score", val),
        )
        for chk in (self.orig_check, self.ts_check, self.roma_check):
            chk.stateChanged.connect(lambda: cfg.setitem("decoder_lyrics_langs", self.selected_langs))
        self.source_list.data_changed.connect(
            lambda: cfg.setitem("decoder_lyrics_sources", self.source_list.get_data()),
        )

        # Persist unpack settings
        self.unpack_group.toggled.connect(self._on_unpack_toggled)
        self.transcode_combo.currentIndexChanged.connect(self._on_unpack_option_changed)
        self.mp3_bitrate_combo.currentIndexChanged.connect(self._on_unpack_option_changed)
        self.unpack_layout_combo.currentIndexChanged.connect(self._on_unpack_option_changed)
        self.metadata_fmt_combo.currentIndexChanged.connect(self._on_unpack_option_changed)
        self.unpack_export_cover_check.stateChanged.connect(self._on_unpack_option_changed)
        self.unpack_fallback_icon_check.stateChanged.connect(self._on_unpack_option_changed)
        self.unpack_embed_cover_check.stateChanged.connect(self._on_unpack_option_changed)
        self.unpack_keep_original_check.stateChanged.connect(self._on_unpack_option_changed)
        self.btn_pick_ffmpeg.clicked.connect(self.select_ffmpeg_binary)
        self.btn_clear_ffmpeg.clicked.connect(self.clear_custom_ffmpeg)

    def retranslateUi(self, _widget: QWidget | None = None) -> None:
        self.btn_select_files.setText(self.tr("选择文件"))
        self.btn_select_dir.setText(self.tr("选择文件夹"))
        self.btn_clear.setText(self.tr("清空列表"))
        self.btn_refresh_creds.setText(self.tr("检测 QQ 音乐凭据"))
        if hasattr(self, "taskmanager") and not self.taskmanager.is_finished("decode_match"):
            self.btn_start_cancel.setText(self.tr("取消任务"))
        else:
            self.btn_start_cancel.setText(self.tr("开始处理"))

        self.decode_group.setTitle(self.tr("音频解码设置 (QMC1 / QMC2)"))
        self.lbl_output_dir.setText(self.tr("输出目录:"))
        self.output_dir_edit.setPlaceholderText(self.tr("留空则输出到每个文件的所在目录"))
        self.btn_browse_output.setText(self.tr("浏览…"))
        self.lbl_conflict.setText(self.tr("同名冲突:"))
        self.conflict_combo.setItemText(0, self.tr("跳过已存在"))
        self.conflict_combo.setItemText(1, self.tr("覆盖"))
        self.conflict_combo.setItemText(2, self.tr("自动重命名"))
        self.keep_structure_check.setText(self.tr("批量输出保留原目录层级"))

        self.lbl_ekey.setText(self.tr("手动 EKey:"))
        self.ekey_edit.setPlaceholderText(self.tr("可选，仅 musicex 格式且未自动获取时填写"))
        self.btn_toggle_ekey.setText(self.tr("隐藏") if self.btn_toggle_ekey.isChecked() else self.tr("显示"))
        self.auto_fetch_ekey_check.setText(self.tr("自动从本机 QQ 音乐获取 EKey（支持 macOS / Windows，批次缓存凭据）"))
        self.trash_source_check.setText(self.tr("解码成功后将原加密文件移入回收站（默认关闭）"))
        self.trash_source_check.setToolTip(self.tr("仅在加密音频成功解密且输出文件非空后，将原加密文件安全移入系统回收站/废纸篓"))

        self.lyrics_group.setTitle(self.tr("解码后自动添加歌词"))
        self.lbl_save2tag.setText(self.tr("保存方式:"))
        self.save2tag_combo.setItemText(0, self.tr("只保存到文件"))
        self.save2tag_combo.setItemText(1, self.tr("只保存到歌曲标签"))
        self.save2tag_combo.setItemText(2, self.tr("保存到歌曲标签与文件"))

        self.lbl_lyrics_format.setText(self.tr("歌词格式:"))
        self.lyrics_format_combo.setItemText(0, self.tr("LRC(逐字)"))
        self.lyrics_format_combo.setItemText(1, self.tr("LRC(逐行)"))
        self.lyrics_format_combo.setItemText(2, self.tr("增强型LRC(ESLyric)"))
        self.lyrics_format_combo.setItemText(3, self.tr("SRT"))
        self.lyrics_format_combo.setItemText(4, self.tr("ASS"))

        self.lbl_save_mode.setText(self.tr("歌词路径:"))
        self.save_mode_combo.setItemText(0, self.tr("镜像目录"))
        self.save_mode_combo.setItemText(1, self.tr("歌曲所在目录"))
        self.save_mode_combo.setItemText(2, self.tr("指定歌词目录"))
        self._update_lyrics_root_button_state()

        self.lbl_filename_mode.setText(self.tr("文件名:"))
        self.filename_mode_combo.setItemText(0, self.tr("按歌词信息格式"))
        self.filename_mode_combo.setItemText(1, self.tr("按歌曲信息格式"))
        self.filename_mode_combo.setItemText(2, self.tr("与歌曲文件名相同"))

        self.lbl_min_score.setText(self.tr("最低匹配度:"))
        self.lbl_langs.setText(self.tr("语言:"))
        self.orig_check.setText(self.tr("原文"))
        self.ts_check.setText(self.tr("译文"))
        self.roma_check.setText(self.tr("罗马音"))
        self.skip_existing_lyrics_check.setText(self.tr("跳过已存在歌词（与 LDDC 判定一致）"))
        self.direct_song_id_check.setText(self.tr("优先使用 QMC2 内嵌歌曲 ID 直连 QQ 音乐歌词"))
        self.lbl_sources.setText(self.tr("歌词源 (可拖拽排序):"))

        # Unpack panel translations
        self.unpack_group.setTitle(self.tr("解码后继续解包（音频转码 / 提取封面与文件图标 / 导出源信息）"))
        self.lbl_transcode.setText(self.tr("音频转码:"))
        self.transcode_combo.setItemText(0, self.tr("仅将 OGG 转为 MP3"))
        self.transcode_combo.setItemText(1, self.tr("全部转为 MP3"))
        self.transcode_combo.setItemText(2, self.tr("不转码(仅提资源)"))
        self.transcode_combo.setItemText(3, self.tr("全部转为 FLAC"))
        self.transcode_combo.setItemText(4, self.tr("全部转为 WAV"))

        self.lbl_mp3_bitrate.setText(self.tr("MP3 码率:"))
        self.lbl_unpack_layout.setText(self.tr("目录组织:"))
        self.unpack_layout_combo.setItemText(0, self.tr("按歌曲建独立子文件夹"))
        self.unpack_layout_combo.setItemText(1, self.tr("平铺输出(歌名前缀)"))

        self.lbl_metadata_fmt.setText(self.tr("源信息:"))
        self.metadata_fmt_combo.setItemText(0, self.tr("JSON"))
        self.metadata_fmt_combo.setItemText(1, self.tr("TXT"))
        self.metadata_fmt_combo.setItemText(2, self.tr("JSON + TXT"))
        self.metadata_fmt_combo.setItemText(3, self.tr("不导出"))

        self.unpack_export_cover_check.setText(self.tr("导出封面图片"))
        self.unpack_fallback_icon_check.setText(self.tr("无内嵌封面时提取文件图标"))
        self.unpack_embed_cover_check.setText(self.tr("将封面与标签写入转码后音频"))
        self.unpack_keep_original_check.setText(self.tr("转码后保留原解码音频"))
        self.btn_pick_ffmpeg.setText(self.tr("指定 FFmpeg…"))
        self.btn_clear_ffmpeg.setText(self.tr("恢复默认"))

        self.drop_hint_label.setText(
            self.tr("拖放 QMC1/QMC2 加密音频、普通音频或文件夹到此处（支持 qmc0/qmc2/qmc3/qmcflac/qmcogg/mgg*/mflac*）；双击行查看文件信息，右键可手动搜索歌词或打开解包产物"),
        )
        self.files_table.setHorizontalHeaderLabels(
            [
                self.tr("文件名"),
                self.tr("转换"),
                self.tr("源路径"),
                self.tr("输出路径"),
                self.tr("解码状态"),
                self.tr("解包状态"),
                self.tr("歌词状态"),
            ],
        )

    # ------------------------------------------------------------------
    # Option helpers
    # ------------------------------------------------------------------
    @property
    def selected_langs(self) -> list[str]:
        return [
            lang
            for chk, lang in (
                (self.orig_check, "orig"),
                (self.ts_check, "ts"),
                (self.roma_check, "roma"),
            )
            if chk.isChecked()
        ]

    @property
    def output_dir_path(self) -> Path | None:
        raw = self.output_dir_edit.text().strip()
        return Path(raw).expanduser() if raw else None

    @Slot(bool)
    def _toggle_ekey_visibility(self, checked: bool) -> None:
        self.ekey_edit.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)
        self.btn_toggle_ekey.setText(self.tr("隐藏") if checked else self.tr("显示"))

    @Slot()
    def _on_decode_option_changed(self) -> None:
        cfg.setitem("decoder_output_dir", self.output_dir_edit.text().strip())
        cfg.setitem("decoder_keep_structure", self.keep_structure_check.isChecked())
        mode: ConflictMode = self.conflict_combo.currentData()
        if isinstance(mode, ConflictMode):
            cfg.setitem("decoder_conflict_mode", mode.value)
        self._refresh_output_previews()

    @Slot(int)
    def _on_save_mode_changed(self, idx: int) -> None:
        cfg.setitem("decoder_lyrics_save_mode", idx)
        self._update_lyrics_root_button_state()

    @Slot(bool)
    def _on_unpack_toggled(self, checked: bool) -> None:
        cfg.setitem("decoder_enable_unpack", checked)
        self.unpack_content.setVisible(checked)
        self.files_table.setColumnHidden(_COL_UNPACK, not checked)
        self.files_table.adapt_size()
        self._refresh_output_previews()

    @Slot()
    def _on_unpack_option_changed(self) -> None:
        t_mode: TranscodeMode = self.transcode_combo.currentData() or TranscodeMode.OGG_TO_MP3
        bitrate = str(self.mp3_bitrate_combo.currentData() or "320k")
        layout: UnpackLayout = self.unpack_layout_combo.currentData() or UnpackLayout.SUBFOLDER
        meta_fmt: MetadataExportFormat = self.metadata_fmt_combo.currentData() or MetadataExportFormat.JSON

        cfg.setitem("decoder_unpack_transcode_mode", t_mode.value)
        cfg.setitem("decoder_unpack_mp3_bitrate", bitrate)
        cfg.setitem("decoder_unpack_layout", layout.value)
        cfg.setitem("decoder_unpack_metadata_format", meta_fmt.value)
        cfg.setitem("decoder_unpack_export_cover", self.unpack_export_cover_check.isChecked())
        cfg.setitem("decoder_unpack_fallback_icon", self.unpack_fallback_icon_check.isChecked())
        cfg.setitem("decoder_unpack_embed_cover", self.unpack_embed_cover_check.isChecked())
        cfg.setitem("decoder_unpack_keep_original", self.unpack_keep_original_check.isChecked())

        self._update_unpack_control_states()
        self._refresh_output_previews()

    def _update_unpack_control_states(self) -> None:
        t_mode: TranscodeMode = self.transcode_combo.currentData() or TranscodeMode.OGG_TO_MP3
        is_mp3 = t_mode in (TranscodeMode.OGG_TO_MP3, TranscodeMode.ALL_TO_MP3)
        will_transcode = t_mode != TranscodeMode.NONE
        self.mp3_bitrate_combo.setEnabled(is_mp3)
        self.unpack_embed_cover_check.setEnabled(will_transcode)
        self.unpack_keep_original_check.setEnabled(will_transcode)

    def _update_lyrics_root_button_state(self) -> None:
        mode = SaveMode(self.save_mode_combo.currentIndex())
        needs_root = mode in (SaveMode.MIRROR, SaveMode.SPECIFY)
        self.btn_lyrics_root.setEnabled(needs_root)
        if self._lyrics_save_root:
            self.btn_lyrics_root.setText(self.tr("歌词目录: {name}").format(name=self._lyrics_save_root.name))
            self.btn_lyrics_root.setToolTip(str(self._lyrics_save_root))
        else:
            self.btn_lyrics_root.setText(self.tr("选择歌词目录…"))
            self.btn_lyrics_root.setToolTip("")

    def _set_controls_enabled(self, enabled: bool) -> None:
        for widget in (
            self.btn_select_files,
            self.btn_select_dir,
            self.btn_clear,
            self.btn_refresh_creds,
            self.decode_group,
            self.lyrics_group,
            self.unpack_group,
        ):
            widget.setEnabled(enabled)

    # ------------------------------------------------------------------
    # Credentials & FFmpeg checks
    # ------------------------------------------------------------------
    @Slot()
    def check_credentials_async(self) -> None:
        self.cred_status_label.setStyleSheet("font-size: 12px; color: gray;")
        self.cred_status_label.setText(self.tr("正在检测本机 QQ 音乐登录凭据…"))
        worker = CredentialsCheckWorker()
        worker.finished.connect(self._on_credentials_checked)
        self.taskmanager.run_worker("check_creds", worker)

    @Slot(object, str)
    def _on_credentials_checked(self, status: CredentialsStatus, error_msg: str) -> None:
        if status.found:
            self.cred_status_label.setStyleSheet("font-size: 12px; color: #228b22;")
            self.cred_status_label.setText(
                self.tr("✓ 已检测到本机 QQ 音乐凭据（UIN: {uin}），可直接自动获取 musicex 文件的 EKey").format(
                    uin=status.uin or "未知",
                ),
            )
        else:
            reason = status.reason or error_msg or self.tr("未找到登录信息")
            self.cred_status_label.setStyleSheet("font-size: 12px; color: #b86e00;")
            self.cred_status_label.setText(
                self.tr("⚠ 未检测到 QQ 音乐凭据（{reason}）。QMC1/旧版 QMC2 仍可直接离线解码；新版 musicex 需登录 QQ 音乐或手动填写 EKey。").format(
                    reason=reason,
                ),
            )

    @Slot()
    def check_ffmpeg_async(self) -> None:
        self.ffmpeg_status_label.setStyleSheet("font-size: 12px; color: gray;")
        self.ffmpeg_status_label.setText(self.tr("正在检测 FFmpeg…"))
        worker = FfmpegCheckWorker(self._custom_ffmpeg_path or None)
        worker.finished.connect(self._on_ffmpeg_checked)
        self.taskmanager.run_worker("check_ffmpeg", worker)

    @Slot(object)
    def _on_ffmpeg_checked(self, status: FfmpegStatus) -> None:
        source_map = {
            "custom": self.tr("自定义"),
            "env": self.tr("环境变量"),
            "system": self.tr("系统"),
            "bundled": self.tr("内置"),
            "imageio-ffmpeg": self.tr("内置 imageio-ffmpeg"),
        }
        if status.available:
            src_label = source_map.get(status.source, status.source)
            self.ffmpeg_status_label.setStyleSheet("font-size: 12px; color: #228b22;")
            self.ffmpeg_status_label.setText(
                self.tr("✓ FFmpeg 就绪（来源: {src}）: {path}").format(src=src_label, path=status.path),
            )
            self.ffmpeg_status_label.setToolTip(status.version or str(status.path))
        else:
            self.ffmpeg_status_label.setStyleSheet("font-size: 12px; color: #b86e00;")
            self.ffmpeg_status_label.setText(
                self.tr("⚠ {err}").format(err=status.error or self.tr("未检测到 FFmpeg，音频转码将不可用")),
            )

    @Slot()
    def select_ffmpeg_binary(self) -> None:
        flt = "FFmpeg 可执行文件 (ffmpeg.exe);;所有文件 (*)" if platform.system() == "Windows" else "所有文件 (*)"
        selected, _ = QFileDialog.getOpenFileName(self, self.tr("选择 FFmpeg 可执行文件"), "", flt)
        if selected:
            self._custom_ffmpeg_path = selected
            cfg.setitem("decoder_ffmpeg_path", selected)
            self.btn_clear_ffmpeg.setVisible(True)
            self.check_ffmpeg_async()

    @Slot()
    def clear_custom_ffmpeg(self) -> None:
        self._custom_ffmpeg_path = ""
        cfg.setitem("decoder_ffmpeg_path", "")
        self.btn_clear_ffmpeg.setVisible(False)
        self.check_ffmpeg_async()

    # ------------------------------------------------------------------
    # Adding files & folders (picker + drag-and-drop)
    # ------------------------------------------------------------------
    def _default_picker_dir(self) -> str:
        if self._last_picker_dir and Path(self._last_picker_dir).is_dir():
            return self._last_picker_dir
        try:
            default_dir = qmc_engine.default_download_dir()
            if default_dir and default_dir.is_dir():
                return str(default_dir)
        except Exception:
            return str(Path.home())
        return str(Path.home())

    @Slot()
    def select_files(self) -> None:
        qmc_globs = " ".join(f"*.{ext}" for ext in sorted(QMC_EXTENSIONS))
        audio_globs = " ".join(f"*.{ext}" for ext in sorted(AUDIO_FORMATS))
        filters = ";;".join(
            [
                f"所有支持音频 ({qmc_globs} {audio_globs})",
                f"QMC 加密音频 ({qmc_globs})",
                f"普通音频 ({audio_globs})",
                "所有文件 (*)",
            ],
        )
        files, _ = QFileDialog.getOpenFileNames(
            self,
            self.tr("选择要解码或配词的音频文件"),
            self._default_picker_dir(),
            filters,
        )
        if files:
            self._last_picker_dir = str(Path(files[0]).parent)
            self.add_paths([Path(f) for f in files])

    @Slot()
    def select_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            self.tr("选择要扫描的文件夹"),
            self._default_picker_dir(),
        )
        if folder:
            self._last_picker_dir = folder
            self.add_paths([Path(folder)])

    @Slot()
    def select_output_dir(self) -> None:
        start = str(self.output_dir_path) if self.output_dir_path and self.output_dir_path.is_dir() else self._default_picker_dir()
        folder = QFileDialog.getExistingDirectory(self, self.tr("选择解码输出目录"), start)
        if folder:
            self.output_dir_edit.setText(folder)

    @Slot()
    def select_lyrics_save_root(self) -> None:
        start = str(self._lyrics_save_root) if self._lyrics_save_root else str(default_save_lyrics_dir)
        folder = QFileDialog.getExistingDirectory(self, self.tr("选择歌词保存根目录"), start)
        if folder:
            self._lyrics_save_root = Path(folder).resolve()
            self._update_lyrics_root_button_state()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls() and self.taskmanager.is_finished("decode_match"):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.add_paths(paths)

    def add_paths(self, paths: list[Path]) -> None:
        self.status_label.setText(self.tr("正在扫描文件…"))
        worker = ScanPathsWorker(paths, include_plain_audio=True)
        worker.progress.connect(self.status_label.setText)
        worker.finished.connect(self._on_paths_scanned)
        self.taskmanager.run_worker("scan_paths", worker)

    @Slot(list, list)
    def _on_paths_scanned(self, items: list[QueuedAudioFile], warnings: list[str]) -> None:
        added = 0
        for item in items:
            resolved = item.path.resolve()
            if resolved in self._queued_paths:
                continue
            self._queued_paths.add(resolved)
            self._append_row(item)
            added += 1

        if added:
            self.status_label.setText(self.tr("已添加 {n} 个音频文件，当前共 {total} 项").format(n=added, total=self.files_table.rowCount()))
        elif warnings:
            self.status_label.setText(warnings[0])

        if warnings and added == 0:
            MsgBox.warning(self, self.tr("提示"), "\n".join(warnings[:10]))

    def _on_scan_finished_restore(self) -> None:
        self._refresh_output_previews()

    def _preview_final_ext(self, base_ext: str) -> str:
        if not self.unpack_group.isChecked():
            return base_ext
        t_mode: TranscodeMode = self.transcode_combo.currentData() or TranscodeMode.OGG_TO_MP3
        ext = base_ext.lower().removeprefix(".")
        if t_mode == TranscodeMode.OGG_TO_MP3 and ext in ("ogg", "oga"):
            return "mp3"
        if t_mode == TranscodeMode.ALL_TO_MP3:
            return "mp3"
        if t_mode == TranscodeMode.TO_FLAC:
            return "flac"
        if t_mode == TranscodeMode.TO_WAV:
            return "wav"
        return ext

    def _preview_output_path(self, item: QueuedAudioFile) -> str:
        try:
            if item.is_encrypted:
                mode: ConflictMode = self.conflict_combo.currentData() or ConflictMode.SKIP
                target, _ = resolve_decoded_output_path(
                    item.path,
                    output_dir=self.output_dir_path,
                    source_root=item.source_root,
                    keep_structure=self.keep_structure_check.isChecked(),
                    conflict_mode=mode,
                )
            else:
                target = item.path

            if not self.unpack_group.isChecked():
                return str(target)

            layout: UnpackLayout = self.unpack_layout_combo.currentData() or UnpackLayout.SUBFOLDER
            final_ext = self._preview_final_ext(target.suffix)
            unpack_dir = target.parent / target.stem if layout == UnpackLayout.SUBFOLDER else target.parent
            return str(unpack_dir / f"{target.stem}.{final_ext}")
        except Exception:
            return ""

    def _format_conv_label(self, item: QueuedAudioFile) -> str:
        src_ext = item.path.suffix.lower().removeprefix(".")
        if item.is_encrypted:
            dec_ext = decrypted_extension_for(item.path) or "?"
            final_ext = self._preview_final_ext(dec_ext)
            if self.unpack_group.isChecked() and final_ext != dec_ext:
                return f"{src_ext} → {dec_ext} → {final_ext}"
            return f"{src_ext} → {dec_ext}"
        final_ext = self._preview_final_ext(src_ext)
        if self.unpack_group.isChecked() and final_ext != src_ext:
            return f"{src_ext} → {final_ext}"
        return self.tr("普通音频")

    def _append_row(self, item: QueuedAudioFile) -> None:
        row = self.files_table.rowCount()
        self.files_table.insertRow(row)

        name_item = QTableWidgetItem(item.path.name)
        name_item.setData(Qt.ItemDataRole.UserRole, item)
        name_item.setToolTip(str(item.path))

        dec_status = self.tr("待解码") if item.is_encrypted else self.tr("无需解码")
        unpack_status = self.tr("待解包") if self.unpack_group.isChecked() else self.tr("未启用")
        lyr_status = self.tr("待配词") if self.lyrics_group.isChecked() else self.tr("未启用")

        self.files_table.setItem(row, _COL_NAME, name_item)
        self.files_table.setItem(row, _COL_CONV, QTableWidgetItem(self._format_conv_label(item)))
        self.files_table.setItem(row, _COL_SRC, QTableWidgetItem(str(item.path)))
        self.files_table.setItem(row, _COL_OUT, QTableWidgetItem(self._preview_output_path(item)))
        self.files_table.setItem(row, _COL_DECODE, QTableWidgetItem(dec_status))
        self.files_table.setItem(row, _COL_UNPACK, QTableWidgetItem(unpack_status))
        self.files_table.setItem(row, _COL_LYRIC, QTableWidgetItem(lyr_status))

    def _refresh_output_previews(self) -> None:
        if hasattr(self, "taskmanager") and not self.taskmanager.is_finished("decode_match"):
            return
        for row in range(self.files_table.rowCount()):
            name_item = self.files_table.item(row, _COL_NAME)
            if not name_item:
                continue
            queued: QueuedAudioFile | None = name_item.data(Qt.ItemDataRole.UserRole)
            if queued is not None:
                self.files_table.setItem(row, _COL_CONV, QTableWidgetItem(self._format_conv_label(queued)))
                self.files_table.setItem(row, _COL_OUT, QTableWidgetItem(self._preview_output_path(queued)))

    @Slot()
    def clear_table(self) -> None:
        if not self.taskmanager.is_finished("decode_match"):
            return
        self.files_table.setRowCount(0)
        self._queued_paths.clear()
        self.progress_bar.setMaximum(1)
        self.progress_bar.setValue(0)
        self.status_label.setText("")

    # ------------------------------------------------------------------
    # Run / Cancel pipeline
    # ------------------------------------------------------------------
    def _build_pipeline_options(self) -> PipelineOptions | None:
        enable_lyrics = self.lyrics_group.isChecked()
        enable_unpack = self.unpack_group.isChecked()
        save_mode = SaveMode(self.save_mode_combo.currentIndex())
        file_name_mode = FileNameMode(self.filename_mode_combo.currentIndex())
        save2tag_mode = LocalMatchSave2TagMode(self.save2tag_combo.currentIndex())
        lyrics_format = LyricsFormat(self.lyrics_format_combo.currentIndex())
        skip_existing = self.skip_existing_lyrics_check.isChecked()
        langs = self.selected_langs
        sources = [Source[key] for key in self.source_list.get_data()]

        transcode_mode: TranscodeMode = self.transcode_combo.currentData() or TranscodeMode.OGG_TO_MP3
        mp3_bitrate = str(self.mp3_bitrate_combo.currentData() or "320k")
        unpack_layout: UnpackLayout = self.unpack_layout_combo.currentData() or UnpackLayout.SUBFOLDER
        meta_fmt: MetadataExportFormat = self.metadata_fmt_combo.currentData() or MetadataExportFormat.JSON

        if enable_unpack and transcode_mode != TranscodeMode.NONE:
            ffmpeg_bin, _ = find_ffmpeg(self._custom_ffmpeg_path or None)
            if ffmpeg_bin is None:
                MsgBox.warning(
                    self,
                    self.tr("警告"),
                    self.tr("已开启音频转码，但未检测到可用的 FFmpeg。\n请先安装系统 FFmpeg、安装 imageio-ffmpeg，或在解包面板中手动指定 ffmpeg 路径。"),
                )
                return None

        if enable_lyrics:
            if save2tag_mode in (LocalMatchSave2TagMode.ONLY_TAG, LocalMatchSave2TagMode.BOTH) and lyrics_format not in (
                LyricsFormat.VERBATIMLRC,
                LyricsFormat.LINEBYLINELRC,
                LyricsFormat.ENHANCEDLRC,
            ):
                MsgBox.warning(self, self.tr("警告"), self.tr("歌曲标签中的歌词应为 LRC 格式"))
                return None

            if not langs:
                MsgBox.warning(self, self.tr("警告"), self.tr("请至少选择一种歌词语言（原文/译文/罗马音）"))
                return None

            if not sources:
                MsgBox.warning(self, self.tr("警告"), self.tr("请至少选择一个歌词来源"))
                return None

            if save2tag_mode != LocalMatchSave2TagMode.ONLY_TAG and save_mode in (SaveMode.MIRROR, SaveMode.SPECIFY) and self._lyrics_save_root is None:
                MsgBox.warning(self, self.tr("警告"), self.tr("当前歌词保存模式需要指定歌词保存目录"))
                return None

            # Same validation as LDDC's LocalMatchWidget
            if skip_existing and save2tag_mode != LocalMatchSave2TagMode.ONLY_TAG and file_name_mode == FileNameMode.FORMAT_BY_LYRICS:
                MsgBox.warning(
                    self,
                    self.tr("警告"),
                    self.tr("跳过已存在歌词时，如果不仅保存到标签，歌词文件名模式不能为「按歌词信息格式」"),
                )
                return None

        conflict_mode: ConflictMode = self.conflict_combo.currentData() or ConflictMode.SKIP
        unpack_options = UnpackOptions(
            transcode_mode=transcode_mode,
            mp3_bitrate=mp3_bitrate,
            export_cover=self.unpack_export_cover_check.isChecked(),
            fallback_file_icon=self.unpack_fallback_icon_check.isChecked(),
            embed_cover_to_transcoded=self.unpack_embed_cover_check.isChecked(),
            metadata_format=meta_fmt,
            layout=unpack_layout,
            keep_original_audio=self.unpack_keep_original_check.isChecked(),
            ffmpeg_path=self._custom_ffmpeg_path or None,
        )

        return PipelineOptions(
            output_dir=self.output_dir_path,
            keep_structure=self.keep_structure_check.isChecked(),
            conflict_mode=conflict_mode,
            ekey=self.ekey_edit.text().strip() or None,
            fetch_ekey=self.auto_fetch_ekey_check.isChecked(),
            trash_source=self.trash_source_check.isChecked(),
            enable_unpack=enable_unpack,
            unpack_options=unpack_options,
            enable_lyrics=enable_lyrics,
            skip_existing_lyrics=skip_existing,
            direct_song_id=self.direct_song_id_check.isChecked(),
            save_mode=save_mode,
            file_name_mode=file_name_mode,
            save2tag_mode=save2tag_mode,
            lyrics_format=lyrics_format,
            langs=langs,
            lyrics_save_root=self._lyrics_save_root,
            min_score=self.min_score_spin.value(),
            sources=sources,
        )

    @Slot()
    def start_or_cancel(self) -> None:
        if not self.taskmanager.is_finished("decode_match"):
            self.taskmanager.cancel("decode_match")
            self.btn_start_cancel.setEnabled(False)
            self.btn_start_cancel.setText(self.tr("取消中…"))
            return

        if self.files_table.rowCount() == 0:
            MsgBox.warning(self, self.tr("提示"), self.tr("请先添加要处理的音频文件或文件夹"))
            return

        options = self._build_pipeline_options()
        if options is None:
            return

        queue: list[tuple[int, QueuedAudioFile]] = []
        for row in range(self.files_table.rowCount()):
            name_item = self.files_table.item(row, _COL_NAME)
            if not name_item:
                continue
            queued: QueuedAudioFile | None = name_item.data(Qt.ItemDataRole.UserRole)
            if queued is None:
                continue
            queue.append((row, queued))
            self.files_table.setItem(row, _COL_DECODE, QTableWidgetItem(self.tr("排队中")))
            self.files_table.setItem(row, _COL_UNPACK, QTableWidgetItem(self.tr("排队中") if options.enable_unpack else self.tr("未启用")))
            self.files_table.setItem(row, _COL_LYRIC, QTableWidgetItem(self.tr("排队中") if options.enable_lyrics else self.tr("未启用")))

        self._set_controls_enabled(False)
        self.btn_start_cancel.setText(self.tr("取消任务"))
        self.progress_bar.setMaximum(len(queue))
        self.progress_bar.setValue(0)

        worker = DecoderMatchWorker(queue, options)
        worker.item_started.connect(self._on_item_started)
        worker.item_finished.connect(self._on_item_finished)
        worker.finished.connect(self._on_batch_finished)
        self.taskmanager.run_worker("decode_match", worker)

    @Slot(int, str)
    def _on_item_started(self, row: int, text: str) -> None:
        self.status_label.setText(text)
        dec_item = self.files_table.item(row, _COL_DECODE)
        if dec_item:
            dec_item.setText(self.tr("处理中…"))
            dec_item.setForeground(_COLOR_WORK)

    @Slot(int, object, int, int)
    def _on_item_finished(self, row: int, res: PipelineItemResult, done: int, total: int) -> None:
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(done)

        name_item = self.files_table.item(row, _COL_NAME)
        if name_item:
            name_item.setData(Qt.ItemDataRole.UserRole + 1, res)

        if res.output_path is not None:
            out_item = QTableWidgetItem(str(res.output_path))
            out_item.setToolTip(str(res.output_path))
            self.files_table.setItem(row, _COL_OUT, out_item)

        # Decode status column
        dec_item = QTableWidgetItem()
        match res.decode_status:
            case DecodeStageStatus.DECODED:
                dec_item.setText(self.tr("已解码"))
                dec_item.setForeground(_COLOR_OK)
            case DecodeStageStatus.SKIPPED_EXISTING:
                dec_item.setText(self.tr("跳过(已存在)"))
                dec_item.setForeground(_COLOR_SKIP)
            case DecodeStageStatus.ALREADY_DECODED:
                dec_item.setText(self.tr("无需解码"))
                dec_item.setForeground(_COLOR_SKIP)
            case _:
                dec_item.setText(self.tr("解码失败"))
                dec_item.setForeground(_COLOR_ERR)
        dec_tooltip = res.decode_message
        if res.trash_warning:
            dec_tooltip += f"\n回收站警告: {res.trash_warning}"
        dec_item.setToolTip(dec_tooltip)
        self.files_table.setItem(row, _COL_DECODE, dec_item)

        # Unpack status column
        unpack_item = QTableWidgetItem()
        match res.unpack_status:
            case UnpackStageStatus.UNPACKED:
                unpack_item.setText(self.tr("已解包"))
                unpack_item.setForeground(_COLOR_OK)
            case UnpackStageStatus.FAILED:
                unpack_item.setText(self.tr("解包失败"))
                unpack_item.setForeground(_COLOR_ERR)
            case _:
                unpack_item.setText(self.tr("未执行"))
        unpack_tips = [res.unpack_message] if res.unpack_message else []
        if res.unpack_dir:
            unpack_tips.append(f"目录: {res.unpack_dir}")
        if res.cover_path:
            src_txt = "内嵌封面" if res.cover_source == "embedded" else "文件图标"
            unpack_tips.append(f"封面({src_txt}): {res.cover_path.name}")
        if res.metadata_paths:
            unpack_tips.append("源信息: " + ", ".join(p.name for p in res.metadata_paths))
        unpack_item.setToolTip("\n".join(unpack_tips))
        self.files_table.setItem(row, _COL_UNPACK, unpack_item)

        # Lyric status column
        lyr_item = QTableWidgetItem()
        match res.lyric_status:
            case LyricStageStatus.MATCHED:
                lyr_item.setText(self.tr("配词成功"))
                lyr_item.setForeground(_COLOR_OK)
            case LyricStageStatus.SKIPPED_EXISTING | LyricStageStatus.SKIPPED_INST:
                lyr_item.setText(self.tr("跳过"))
                lyr_item.setForeground(_COLOR_SKIP)
            case LyricStageStatus.DISABLED | LyricStageStatus.NOT_RUN:
                lyr_item.setText(self.tr("未执行"))
            case _:
                lyr_item.setText(self.tr("配词失败"))
                lyr_item.setForeground(_COLOR_ERR)
        lyr_tooltip = res.lyric_message
        if res.lyric_save_path is not None:
            lyr_tooltip += f"\n文件: {res.lyric_save_path}"
        lyr_item.setToolTip(lyr_tooltip)
        self.files_table.setItem(row, _COL_LYRIC, lyr_item)

    @Slot(object)
    def _on_batch_finished(self, summary: BatchSummary) -> None:
        prefix = self.tr("任务已取消 — ") if summary.cancelled else self.tr("处理完成 — ")
        unpack_part = (
            self.tr(" | 解包: 成功 {u_ok} / 失败 {u_fail}").format(u_ok=summary.unpacked_ok, u_fail=summary.unpacked_failed)
            if (summary.unpacked_ok or summary.unpacked_failed)
            else ""
        )
        msg = prefix + self.tr(
            "共 {total} 项 | 解码: 成功 {d_ok} / 跳过 {d_skip} / 失败 {d_fail}{unpack} | 歌词: 成功 {l_ok} / 跳过 {l_skip} / 失败 {l_fail}",
        ).format(
            total=summary.total,
            d_ok=summary.decoded_ok,
            d_skip=summary.decoded_skipped,
            d_fail=summary.decoded_failed,
            unpack=unpack_part,
            l_ok=summary.lyric_ok,
            l_skip=summary.lyric_skipped,
            l_fail=summary.lyric_failed,
        )
        self.status_label.setText(msg)

    def _on_run_finished_restore(self) -> None:
        self._set_controls_enabled(True)
        self.btn_start_cancel.setEnabled(True)
        self.btn_start_cancel.setText(self.tr("开始处理"))

    # ------------------------------------------------------------------
    # Inspect & Context menu interactions
    # ------------------------------------------------------------------
    @Slot(QTableWidgetItem)
    def _on_row_double_clicked(self, item: QTableWidgetItem) -> None:
        self._inspect_row(item.row())

    def _inspect_row(self, row: int) -> None:
        name_item = self.files_table.item(row, _COL_NAME)
        if not name_item:
            return
        queued: QueuedAudioFile | None = name_item.data(Qt.ItemDataRole.UserRole)
        if queued is None:
            return
        if not queued.is_encrypted:
            MsgBox.information(self, self.tr("文件信息"), self.tr("该文件为普通音频，无需 QMC 解码：\n{path}").format(path=queued.path))
            return

        worker = InspectFileWorker(queued.path)
        worker.finished.connect(self._on_file_inspected)
        self.taskmanager.run_worker("inspect_file", worker)

    @Slot(object, str)
    def _on_file_inspected(self, info: QmcFileInfo | None, error: str) -> None:
        if info is None:
            MsgBox.warning(self, self.tr("读取信息失败"), error or self.tr("无法读取文件信息"))
            return
        dlg = FileInfoDialog(info, self)
        dlg.exec()

    def _open_in_search(self, row: int) -> None:
        name_item = self.files_table.item(row, _COL_NAME)
        if not name_item:
            return
        queued: QueuedAudioFile | None = name_item.data(Qt.ItemDataRole.UserRole)
        res: PipelineItemResult | None = name_item.data(Qt.ItemDataRole.UserRole + 1)

        song_info: SongInfo | None = res.song_info if res is not None else None
        if song_info is None:
            target = res.output_path if (res and res.output_path and res.output_path.is_file()) else (queued.path if queued else None)
            if target is not None and not (queued and queued.is_encrypted and target == queued.path):
                try:
                    song_info = get_audio_file_infos(target)[0]
                except Exception:
                    song_info = SongInfo(source=Source.Local, title=target.stem, path=target)
            elif queued is not None:
                song_info = SongInfo(source=Source.Local, title=queued.path.stem, path=queued.path)

        if song_info is not None:
            self.search_song.emit(song_info)

    def _remove_rows(self, rows: list[int]) -> None:
        for row in sorted(rows, reverse=True):
            name_item = self.files_table.item(row, _COL_NAME)
            if name_item:
                queued: QueuedAudioFile | None = name_item.data(Qt.ItemDataRole.UserRole)
                if queued is not None:
                    self._queued_paths.discard(queued.path.resolve())
            self.files_table.removeRow(row)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if not self.files_table.geometry().contains(event.pos()):
            return
        selected = self.files_table.selectionModel().selectedRows()
        if not selected:
            return
        rows = [idx.row() for idx in selected]
        menu = QMenu(self)

        if len(rows) == 1:
            row = rows[0]
            name_item = self.files_table.item(row, _COL_NAME)
            queued: QueuedAudioFile | None = name_item.data(Qt.ItemDataRole.UserRole) if name_item else None
            res: PipelineItemResult | None = name_item.data(Qt.ItemDataRole.UserRole + 1) if name_item else None

            if queued and queued.is_encrypted:
                menu.addAction(self.tr("查看加密文件信息"), lambda r=row: self._inspect_row(r))
            menu.addAction(self.tr("在歌词搜索中手动匹配"), lambda r=row: self._open_in_search(r))
            if res and res.unpack_dir and res.unpack_dir.exists():
                menu.addAction(
                    self.tr("打开解包目录"),
                    lambda p=res.unpack_dir: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))),
                )
            elif res and res.output_path and res.output_path.parent.exists():
                menu.addAction(
                    self.tr("打开输出目录"),
                    lambda p=res.output_path.parent: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))),
                )
            if res and res.cover_path and res.cover_path.is_file():
                menu.addAction(
                    self.tr("查看提取的封面/图标"),
                    lambda p=res.cover_path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))),
                )
            if res and res.metadata_paths and res.metadata_paths[0].is_file():
                menu.addAction(
                    self.tr("查看源信息文件"),
                    lambda p=res.metadata_paths[0]: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))),
                )
            if res and res.lyric_save_path and res.lyric_save_path.is_file():
                menu.addAction(
                    self.tr("打开歌词文件"),
                    lambda p=res.lyric_save_path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))),
                )
            if queued and queued.path.parent.exists():
                menu.addAction(
                    self.tr("打开源文件目录"),
                    lambda p=queued.path.parent: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))),
                )

        if self.taskmanager.is_finished("decode_match"):
            menu.addAction(self.tr("移除选中项"), lambda r=rows: self._remove_rows(r))

        menu.exec(event.globalPos())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.taskmanager.is_finished("decode_match"):
            rows = [idx.row() for idx in self.files_table.selectionModel().selectedRows()]
            if rows:
                self._remove_rows(rows)
                return
        super().keyPressEvent(event)
