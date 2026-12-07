# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only
# Modified for MALD (Music And Lyric Decoder), 2026-12.

import sys
from importlib.util import find_spec
from pathlib import Path

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

__author__ = "MALD Contributors"
__license__ = "GPL-3.0-only"
__copyright__ = "Copyright (C) 2024-2025 沉默の金; Copyright (C) 2026 ownlight6; Copyright (C) 2026 MALD Contributors"
name = "MALD"  # 程序名称(用于common.args检查运行模式)
if find_spec("mald") is None:
    sys.path.append(str(Path(__file__).resolve().parent.parent))

from mald.common.args import args
from mald.common.translator import load_translation
from mald.gui.exit_manager import exit_manager
from mald.gui.service import LDDCService
from mald.res import resource_rc

resource_rc.qInitResources()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("MALD")
    app.setApplicationDisplayName("MALD - Music And Lyric Decoder")

    if args.get_service_port:
        LDDCService()
        return 0

    # 启动服务线程
    service = LDDCService()
    service_thread = QThread(app)
    exit_manager.threads.append(service_thread)
    service.moveToThread(service_thread)
    service_thread.start()
    service.instance_del.connect(exit_manager.close_event)

    # 加载翻译
    load_translation(False)
    # 显示主窗口(如果需要)
    if args.show:
        from mald.gui.view.main_window import main_window

        main_window.show()

    # 启动时按设置自动检查 MALD GitHub Release 更新
    from mald.common.data.config import cfg

    if cfg["auto_check_update"]:
        from mald.common.version import GITHUB_REPO, __version__
        from mald.gui.view.update import check_update

        check_update(True, QApplication.translate("CheckUpdate", "MALD主程序"), GITHUB_REPO, __version__)

    # 进入事件循环
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
