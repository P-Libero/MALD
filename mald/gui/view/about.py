# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 ownlight6
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only
# Modified for MALD (Music And Lyric Decoder), 2026-12.

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from mald.common.version import (
    GITHUB_ISSUES_URL,
    GITHUB_REPO,
    GITHUB_URL,
    __lddc_base_version__,
    __qmc_decoder_base_version__,
    __version__,
)
from mald.gui.view.update import check_update


class AboutWidget(QWidget):
    """MALD 关于页面：包含版本、更新检查、MALD 仓库链接、GPL-3.0 法律声明以及 LDDC 与 qmc-decoder 溯源致谢。"""

    def __init__(self) -> None:
        super().__init__()
        self._setup_ui()
        self._connect_signals()
        self.retranslateUi(self)

    def _setup_ui(self) -> None:
        self.setObjectName("about")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        self.title_label = QLabel(self)
        title_font = QFont()
        title_font.setPointSize(18)
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        layout.addWidget(self.title_label)

        layout.addItem(QSpacerItem(20, 8, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed))

        self.brand_label = QLabel(self)
        self.brand_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.brand_label.setTextFormat(Qt.TextFormat.RichText)
        self.brand_label.setOpenExternalLinks(True)
        layout.addWidget(self.brand_label)

        self.version_label = QLabel(self)
        self.version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.version_label)

        # MALD 主项目操作按钮（仓库 / 检查更新 / 问题反馈）
        mald_btn_row = QHBoxLayout()
        mald_btn_row.addStretch()
        self.github_pushButton = QPushButton(self)
        self.checkupdate_pushButton = QPushButton(self)
        self.githubissues_pushButton = QPushButton(self)
        mald_btn_row.addWidget(self.github_pushButton)
        mald_btn_row.addWidget(self.checkupdate_pushButton)
        mald_btn_row.addWidget(self.githubissues_pushButton)
        mald_btn_row.addStretch()
        layout.addLayout(mald_btn_row)

        # 致谢与溯源卡片
        self.credits_frame = QFrame(self)
        self.credits_frame.setFrameShape(QFrame.Shape.StyledPanel)
        credits_layout = QVBoxLayout(self.credits_frame)
        credits_layout.setContentsMargins(16, 14, 16, 14)
        credits_layout.setSpacing(8)

        self.credits_label = QLabel(self.credits_frame)
        self.credits_label.setWordWrap(True)
        self.credits_label.setTextFormat(Qt.TextFormat.RichText)
        self.credits_label.setOpenExternalLinks(True)
        credits_layout.addWidget(self.credits_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.lddc_btn = QPushButton(self.credits_frame)
        self.qmc_btn = QPushButton(self.credits_frame)
        self.license_btn = QPushButton(self.credits_frame)
        btn_row.addWidget(self.lddc_btn)
        btn_row.addWidget(self.qmc_btn)
        btn_row.addWidget(self.license_btn)
        btn_row.addStretch()
        credits_layout.addLayout(btn_row)

        layout.addWidget(self.credits_frame)

        # GPLv3 Section 5(d) 法律与无担保声明
        self.legal_label = QLabel(self)
        self.legal_label.setWordWrap(True)
        self.legal_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.legal_label.setStyleSheet("color: gray; font-size: 11px;")
        layout.addWidget(self.legal_label)

        layout.addStretch()

    def _connect_signals(self) -> None:
        self.github_pushButton.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_URL)))
        self.githubissues_pushButton.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_ISSUES_URL)))
        self.checkupdate_pushButton.clicked.connect(lambda: check_update(False, self.tr("MALD主程序"), GITHUB_REPO, __version__))

        self.lddc_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://github.com/chenmozhijin/LDDC")))
        self.qmc_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://github.com/ownlight6/qmc-decoder")))
        self.license_btn.clicked.connect(self._open_license)

    def _open_license(self) -> None:
        license_path = Path(__file__).resolve().parents[3] / "LICENSE"
        if license_path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(license_path)))
        else:
            QDesktopServices.openUrl(QUrl("https://www.gnu.org/licenses/gpl-3.0.html"))

    def retranslateUi(self, _about: QWidget | None = None) -> None:
        self.title_label.setText(self.tr("关于"))
        self.brand_label.setText(
            '<html><body>'
            '<p align="center">'
            '<img src=":/LDDC/img/icon/logo.png" width="48" height="48" style="vertical-align: middle;"/> '
            '<span style="font-size:28pt; font-weight:bold;">MALD</span>'
            '</p>'
            '<p align="center"><span style="font-size:12pt;">Music And Lyric Decoder — 音乐解密与精准歌词一站式工具</span></p>'
            '</body></html>',
        )
        self.version_label.setText(
            self.tr(
                "版本：{version}  |  整合基线：LDDC {lddc_ver} + qmc-decoder {qmc_ver}",
            ).format(
                version=__version__,
                lddc_ver=__lddc_base_version__,
                qmc_ver=__qmc_decoder_base_version__,
            ),
        )
        self.github_pushButton.setText(self.tr("MALD GitHub 仓库"))
        self.checkupdate_pushButton.setText(self.tr("检查更新"))
        self.githubissues_pushButton.setText(self.tr("问题反馈"))
        self.credits_label.setText(
            "<h3>致谢与开源溯源</h3>"
            "<p>本项目融合并二次开发自以下两个开源项目，均遵循 <b>GNU General Public License v3.0</b>：</p>"
            "<ul>"
            "<li><b>LDDC</b>（作者：沉默の金 / <code>chenmozhijin</code>，协议：<code>GPL-3.0-only</code>）"
            ' — <a href="https://github.com/chenmozhijin/LDDC">https://github.com/chenmozhijin/LDDC</a></li>'
            "<li><b>qmc-decoder</b>（作者：<code>ownlight6</code>，分支增强：<code>P-Libero</code>，协议：<code>GPL-3.0-or-later</code>）"
            ' — <a href="https://github.com/ownlight6/qmc-decoder">https://github.com/ownlight6/qmc-decoder</a></li>'
            "</ul>",
        )
        self.lddc_btn.setText(self.tr("访问 LDDC 仓库"))
        self.qmc_btn.setText(self.tr("访问 qmc-decoder 仓库"))
        self.license_btn.setText(self.tr("查看 GPL-3.0 许可证"))
        self.legal_label.setText(
            "Copyright (C) 2024-2025 沉默の金; Copyright (C) 2026 ownlight6; Copyright (C) 2026 MALD Contributors.\n"
            "本程序为自由软件，按 GNU 通用公共许可证第 3 版 (GPL-3.0-only) 条款发布，不附带任何明示或默示担保。",
        )
