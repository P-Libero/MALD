# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Offscreen PySide6 GUI smoke tests for MALD."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication


def test_main_window_and_decoder_widget_smoke(qapp: QApplication) -> None:
    assert qapp is not None
    from mald.gui.view.about import AboutWidget
    from mald.gui.view.decoder_match import DecoderMatchWidget
    from mald.gui.view.main_window import MainWindow

    win = MainWindow()
    win.init()
    assert win.windowTitle() == "MALD - Music And Lyric Decoder"
    # Default tab (index 0) must be DecoderMatchWidget
    assert isinstance(win.Widgets.widget(0), DecoderMatchWidget)
    assert isinstance(win.about_widget, AboutWidget)

    # Verify retranslateUi works without raising
    win.retranslateUi()
    assert win.Widgets.count() == 7

    # Verify AboutWidget contains both upstream attributions, MALD update button, and GPL-3.0 notice
    about_html = win.about_widget.credits_label.text()
    assert "LDDC" in about_html
    assert "chenmozhijin" in about_html
    assert "qmc-decoder" in about_html
    assert "ownlight6" in about_html
    assert "GPL-3.0" in win.about_widget.legal_label.text()
    assert win.about_widget.checkupdate_pushButton.text() == "检查更新"
    assert "P-Libero/MALD" in win.settings_widget.auto_check_update_checkBox.toolTip()

    # Cancel any background checks and clean up
    win.decoder_match_widget.taskmanager.clear_task("check_creds")
    win.decoder_match_widget.taskmanager.clear_task("check_ffmpeg")
    win.close()


def test_decoder_widget_options_and_lddc_validation(qapp: QApplication, monkeypatch) -> None:
    assert qapp is not None
    from mald.common.models import FileNameMode
    from mald.core.unpacker import MetadataExportFormat, TranscodeMode, UnpackLayout
    from mald.gui.components.msg_box import MsgBox
    from mald.gui.view.decoder_match import DecoderMatchWidget

    warnings: list[str] = []
    monkeypatch.setattr(MsgBox, "warning", lambda _parent, _title, text: warnings.append(text))

    widget = DecoderMatchWidget()
    try:
        # Default options should build cleanly
        opts = widget._build_pipeline_options()
        assert opts is not None
        assert opts.enable_lyrics is True
        assert opts.skip_existing_lyrics is True
        assert opts.keep_structure is True
        assert opts.trash_source is False
        assert opts.enable_unpack is False
        assert widget.unpack_content.isHidden() is True
        assert widget.files_table.isColumnHidden(5) is True

        # Enabling unpack reveals options & unpack status column with confirmed defaults
        widget.unpack_group.setChecked(True)
        assert widget.unpack_content.isHidden() is False
        assert widget.files_table.isColumnHidden(5) is False
        opts_unpack = widget._build_pipeline_options()
        assert opts_unpack is not None
        assert opts_unpack.enable_unpack is True
        assert opts_unpack.unpack_options.transcode_mode == TranscodeMode.OGG_TO_MP3
        assert opts_unpack.unpack_options.layout == UnpackLayout.SUBFOLDER
        assert opts_unpack.unpack_options.metadata_format == MetadataExportFormat.JSON
        assert opts_unpack.unpack_options.export_cover is True
        assert opts_unpack.unpack_options.fallback_file_icon is True

        # Reset unpack toggle back to default
        widget.unpack_group.setChecked(False)

        # LDDC-identical guard: skip_existing + non-ONLY_TAG + FORMAT_BY_LYRICS must warn and reject
        widget.skip_existing_lyrics_check.setChecked(True)
        widget.save2tag_combo.setCurrentIndex(2)  # BOTH
        widget.filename_mode_combo.setCurrentIndex(FileNameMode.FORMAT_BY_LYRICS.value)
        assert widget._build_pipeline_options() is None
        assert len(warnings) == 1
    finally:
        widget.taskmanager.clear_task("check_creds")
        widget.taskmanager.clear_task("check_ffmpeg")
        widget.close()
