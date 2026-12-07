# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only
# Modified for MALD (Music And Lyric Decoder), 2026-12.

"""MALD的主窗口"""

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QCloseEvent, QIcon, QShowEvent
from PySide6.QtWidgets import QMessageBox

from mald.common.models import Direction
from mald.common.translator import language_changed
from mald.gui.components.msg_box import MsgBox
from mald.gui.components.sidebar_window import SidebarWindow
from mald.gui.exit_manager import exit_manager

from .about import AboutWidget
from .batch_convert import BatchConvertWidget
from .decoder_match import DecoderMatchWidget
from .local_match import LocalMatchWidget
from .open_lyrics import OpenLyricsWidget
from .search import SearchWidget
from .setting import SettingWidget


class MainWindow(SidebarWindow):
    def __init__(self) -> None:
        super().__init__()
        exit_manager.windows.append(self)
        self.is_inited = False

    def showEvent(self, event: QShowEvent) -> None:
        # 直到要显示时才初始化
        if not self.is_inited:
            self.init()
        return super().showEvent(event)

    def init(self) -> None:
        """初始化主窗口"""
        self.setWindowTitle("MALD - Music And Lyric Decoder")
        self.resize(1180, 720)
        self.setWindowIcon(QIcon(":/LDDC/img/icon/logo.png"))
        self.set_sidebar_width(116)

        self.decoder_match_widget = DecoderMatchWidget()
        self.search_widget = SearchWidget()
        self.local_match_widget = LocalMatchWidget()
        self.settings_widget = SettingWidget()
        self.about_widget = AboutWidget()
        self.open_lyrics_widget = OpenLyricsWidget()
        self.batch_convert_widget = BatchConvertWidget()

        self.init_widgets()
        self.connect_signals()
        self.is_inited = True

    def init_widgets(self) -> None:
        self.add_widget(self.tr("解码与配词"), self.decoder_match_widget)
        self.add_widget(self.tr("搜索"), self.search_widget)
        self.add_widget(self.tr("本地匹配"), self.local_match_widget)
        self.add_widget(self.tr("打开歌词"), self.open_lyrics_widget)
        self.add_widget(self.tr("批量转换"), self.batch_convert_widget)
        self.add_widget(self.tr("关于"), self.about_widget, Direction.BOTTOM)
        self.add_widget(self.tr("设置"), self.settings_widget, Direction.BOTTOM)

    def closeEvent(self, event: QCloseEvent) -> None:
        decoding_active = not self.decoder_match_widget.taskmanager.is_finished("decode_match")
        matching_active = not self.local_match_widget.taskmanager.is_finished("local_match")
        if decoding_active or matching_active:
            def question_slot(but: QMessageBox.StandardButton) -> None:
                if but == QMessageBox.StandardButton.Yes:
                    if not self.decoder_match_widget.taskmanager.is_finished("decode_match"):
                        self.decoder_match_widget.taskmanager.clear_task("decode_match")
                    if not self.local_match_widget.taskmanager.is_finished("local_match"):
                        self.local_match_widget.taskmanager.clear_task("local_match")
                    if exit_manager.window_close_event(self):
                        self.destroy()
                        self.deleteLater()
                    else:
                        self.hide()

            MsgBox.question(
                self,
                self.tr("提示"),
                self.tr("正在执行解码或配词任务，是否退出？"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
                question_slot,
            )
            event.ignore()
            return

        if exit_manager.window_close_event(self):
            super().closeEvent(event)
        else:
            event.ignore()
            self.hide()

    def connect_signals(self) -> None:
        self.widget_changed.connect(self.settings_widget.update_cache_size)  # 更新缓存大小
        language_changed.connect(self.retranslateUi)

        # 搜索页位于侧边栏索引 1，打开歌词页位于侧边栏索引 3
        self.decoder_match_widget.search_song.connect(self.search_widget.auto_fetch)
        self.decoder_match_widget.search_song.connect(lambda: self.set_current_widget(1))

        self.local_match_widget.search_song.connect(self.search_widget.auto_fetch)
        self.local_match_widget.search_song.connect(lambda: self.set_current_widget(1))

        self.batch_convert_widget.open_lyrics.connect(self.open_lyrics_widget.open_file)
        self.batch_convert_widget.open_lyrics.connect(lambda: self.set_current_widget(3))

    @Slot()
    def retranslateUi(self) -> None:
        self.decoder_match_widget.retranslateUi(self.decoder_match_widget)
        self.search_widget.retranslateUi()
        self.local_match_widget.retranslateUi(self.local_match_widget)
        self.settings_widget.retranslateUi(self.settings_widget)
        self.about_widget.retranslateUi(self.about_widget)
        self.open_lyrics_widget.retranslateUi(self.open_lyrics_widget)
        self.batch_convert_widget.retranslateUi(self.batch_convert_widget)

        # 重新设置侧边栏按钮
        current_widget = self.current_widget
        self.clear_widgets()
        self.init_widgets()
        self.set_current_widget(current_widget)

    @Slot()
    def show_window(self) -> None:
        if self.isMinimized():
            self.showNormal()

        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.show()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
        self.show()

        self.setFocus()


main_window = MainWindow()
