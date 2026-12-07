# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only
# Modified for MALD (Music And Lyric Decoder), 2026-12.
import argparse
import sys


class Args:
    def __init__(self) -> None:
        self.get_service_port = False
        self.show = True

    def parse(self) -> None:
        parser = argparse.ArgumentParser()
        parser.add_argument("--get-service-port", action='store_true', dest='get_service_port')
        parser.add_argument("--not-show", action='store_false', dest='show')
        args = parser.parse_args()
        self.get_service_port = args.get_service_port
        self.show = args.show


args = Args()
main_module = sys.modules["__main__"]
if hasattr(main_module, 'name') and main_module.name in ("MALD", "LDDC"):
    args.parse()
    running_mald = True
else:
    running_mald = False
running_lddc = running_mald
