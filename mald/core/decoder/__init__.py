# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""MALD audio decoder subsystem (Rust QMC1/QMC2 bridge & OS trash helper)."""

from .qmc_engine import (
    QMC_EXTENSIONS,
    QMC_FORMAT_EXT_MAP,
    CredentialsStatus,
    QmcDecryptResult,
    QmcEngine,
    QmcEngineError,
    QmcFileInfo,
    decrypted_extension_for,
    find_mald_qmc_binary,
    is_qmc_file,
    qmc_engine,
)
from .trash import TrashError, move_to_trash

__all__ = [
    "QMC_EXTENSIONS",
    "QMC_FORMAT_EXT_MAP",
    "CredentialsStatus",
    "QmcDecryptResult",
    "QmcEngine",
    "QmcEngineError",
    "QmcFileInfo",
    "TrashError",
    "decrypted_extension_for",
    "find_mald_qmc_binary",
    "is_qmc_file",
    "move_to_trash",
    "qmc_engine",
]
