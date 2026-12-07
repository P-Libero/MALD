# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only
# Modified for MALD (Music And Lyric Decoder), 2026-12.

import argparse
import platform
import shutil
import subprocess
import time
from pathlib import Path

from mald.common.version import __version__, parse_version

ROOT_DIR = Path(__file__).resolve().parent
RUST_MANIFEST = ROOT_DIR / "rust" / "mald-qmc" / "Cargo.toml"
BIN_DIR = ROOT_DIR / "mald" / "res" / "bin"


def build_rust_engine(target: str | None = None) -> Path:
    """Build rust/mald-qmc in release mode and stage the binary under mald/res/bin."""
    cmd = ["cargo", "build", "--release", "--manifest-path", str(RUST_MANIFEST)]
    if target:
        cmd.extend(["--target", target])
    subprocess.run(cmd, check=True)

    exe_name = "mald-qmc.exe" if platform.system() == "Windows" else "mald-qmc"
    if target:
        built_path = ROOT_DIR / "rust" / "mald-qmc" / "target" / target / "release" / exe_name
    else:
        built_path = ROOT_DIR / "rust" / "mald-qmc" / "target" / "release" / exe_name

    if not built_path.is_file():
        msg = f"Expected Rust binary not found at {built_path}"
        raise FileNotFoundError(msg)

    BIN_DIR.mkdir(parents=True, exist_ok=True)
    staged_path = BIN_DIR / exe_name
    shutil.copy2(built_path, staged_path)
    return staged_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--task",
        choices=[
            "get_version",
            "get_year",
            "get_num_version",
            "get_qt_translations_path",
            "log_dir",
            "build_rust",
            "rust_bin_path",
            "ffmpeg_bin_path",
        ],
        required=True,
    )
    parser.add_argument("--rust-target", default=None, help="Optional Rust target triple (e.g. x86_64-apple-darwin)")
    arg = parser.parse_args()

    num_version = ".".join(str(i) for i in parse_version(__version__)[:3])

    year = time.strftime("%Y")
    if year != "2026":
        year = "2026-" + year

    match arg.task:
        case "get_version":
            print(__version__.lstrip("v"))
        case "get_num_version":
            print(num_version)
        case "get_year":
            print(year)
        case "get_qt_translations_path":
            from PySide6.QtCore import QLibraryInfo

            print(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
        case "log_dir":
            from mald.common.paths import log_dir

            print(log_dir)
        case "build_rust":
            staged = build_rust_engine(arg.rust_target)
            print(staged)
        case "rust_bin_path":
            exe_name = "mald-qmc.exe" if platform.system() == "Windows" else "mald-qmc"
            print(BIN_DIR / exe_name)
        case "ffmpeg_bin_path":
            import imageio_ffmpeg  # type: ignore[import-not-found]

            print(imageio_ffmpeg.get_ffmpeg_exe())


if __name__ == "__main__":
    main()
