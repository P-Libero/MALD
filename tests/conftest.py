# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Isolate MALD config/cache/log directories during tests so user data is never touched.
_TEST_HOME = Path(tempfile.mkdtemp(prefix="mald_test_home_"))
os.environ.setdefault("MALD_HOME", str(_TEST_HOME))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
