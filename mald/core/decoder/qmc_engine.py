# SPDX-FileCopyrightText: Copyright (C) 2026 ownlight6
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Python bridge to the Rust `mald-qmc` audio decryption engine."""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

QMC_FORMAT_EXT_MAP: dict[str, str] = {
    "qmc0": "mp3",
    "qmc3": "mp3",
    "qmc2": "ogg",
    "qmcogg": "ogg",
    "qmcflac": "flac",
    "mgg": "ogg",
    "mgg0": "ogg",
    "mgg1": "ogg",
    "mggl": "ogg",
    "mflac": "flac",
    "mflac0": "flac",
    "mflach": "flac",
}

QMC_EXTENSIONS: frozenset[str] = frozenset(QMC_FORMAT_EXT_MAP.keys())


def is_qmc_file(path: Path | str) -> bool:
    """Return True if the file extension is a supported QMC1/QMC2 format."""
    ext = Path(path).suffix.lower().removeprefix(".")
    return ext in QMC_EXTENSIONS


def decrypted_extension_for(path: Path | str) -> str | None:
    """Return the decrypted output extension (mp3/ogg/flac) for a QMC file."""
    ext = Path(path).suffix.lower().removeprefix(".")
    return QMC_FORMAT_EXT_MAP.get(ext)


class QmcEngineError(RuntimeError):
    """Error raised when communicating with or running the Rust `mald-qmc` engine."""


@dataclass(slots=True)
class CredentialsStatus:
    found: bool
    uin: str | None = None
    reason: str | None = None


@dataclass(slots=True)
class QmcFileInfo:
    path: Path
    size: int
    format: str
    decrypted_ext: str
    is_qmc1: bool
    footer_type: str
    song_id: str | None = None
    mid: str | None = None
    footer_filename: str | None = None
    details: list[tuple[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class QmcDecryptResult:
    input_path: Path
    output_path: Path
    format: str
    decrypted_ext: str
    decrypted_bytes: int
    footer_type: str
    song_id: str | None = None
    mid: str | None = None
    footer_filename: str | None = None


def find_mald_qmc_binary() -> Path:
    """Locate the compiled `mald-qmc` native binary across dev and packaged layouts."""
    exe_name = "mald-qmc.exe" if platform.system() == "Windows" else "mald-qmc"

    env_override = os.environ.get("MALD_QMC_BIN")
    if env_override:
        p = Path(env_override)
        if p.is_file():
            return p

    candidates: list[Path] = []

    # PyInstaller / Nuitka bundled layouts
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "bin" / exe_name)
        candidates.append(Path(meipass) / "mald" / "res" / "bin" / exe_name)
        candidates.append(Path(meipass) / exe_name)

    exe_dir = Path(sys.executable).resolve().parent
    candidates.append(exe_dir / "bin" / exe_name)
    candidates.append(exe_dir / exe_name)
    candidates.append(exe_dir / "mald" / "res" / "bin" / exe_name)

    # Package-relative staged binary (standard dev & wheel/standalone layout)
    pkg_root = Path(__file__).resolve().parents[2]  # .../mald
    repo_root = pkg_root.parent
    candidates.extend(
        [
            pkg_root / "res" / "bin" / exe_name,
            repo_root / "rust" / "mald-qmc" / "target" / "release" / exe_name,
            repo_root / "rust" / "mald-qmc" / "target" / "debug" / exe_name,
        ],
    )

    for candidate in candidates:
        if candidate.is_file():
            return candidate

    which_path = shutil.which(exe_name)
    if which_path:
        return Path(which_path)

    msg = (
        f"未找到 Rust 解密引擎 '{exe_name}'。\n"
        f"请在项目根目录执行: cargo build --release --manifest-path rust/mald-qmc/Cargo.toml"
    )
    raise QmcEngineError(msg)


def _subprocess_creationflags() -> int:
    if platform.system() == "Windows":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


class QmcEngine:
    """Thread-safe client managing a persistent `mald-qmc worker` subprocess."""

    def __init__(self, binary_path: Path | None = None) -> None:
        self._binary_path = binary_path
        self._proc: subprocess.Popen[str] | None = None
        self._lock = Lock()
        atexit.register(self.close)

    @property
    def binary_path(self) -> Path:
        if self._binary_path is None:
            self._binary_path = find_mald_qmc_binary()
        return self._binary_path

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc

        bin_path = self.binary_path
        if platform.system() != "Windows" and not os.access(bin_path, os.X_OK):
            with contextlib.suppress(OSError):
                bin_path.chmod(bin_path.stat().st_mode | 0o755)
        self._proc = subprocess.Popen(
            [str(bin_path), "worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=_subprocess_creationflags(),
        )
        return self._proc

    def _send(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            last_err: Exception | None = None
            for attempt in range(2):
                try:
                    proc = self._ensure_started()
                    if proc.stdin is None or proc.stdout is None:
                        msg = "mald-qmc worker 管道不可用"
                        raise QmcEngineError(msg)

                    line = json.dumps(payload, ensure_ascii=False)
                    proc.stdin.write(line + "\n")
                    proc.stdin.flush()

                    resp_line = proc.stdout.readline()
                    if not resp_line:
                        stderr_text = proc.stderr.read().strip() if proc.stderr else ""
                        self._kill_locked()
                        msg = f"mald-qmc worker 意外退出{': ' + stderr_text if stderr_text else ''}"
                        raise QmcEngineError(msg)

                    resp = json.loads(resp_line)
                    if not isinstance(resp, dict):
                        msg = f"mald-qmc 返回了无效的 JSON 对象: {resp_line[:200]}"
                        raise QmcEngineError(msg)

                    if not resp.get("ok"):
                        raise QmcEngineError(str(resp.get("error") or "未知解密引擎错误"))

                    data = resp.get("data")
                    return data if isinstance(data, dict) else {}
                except (BrokenPipeError, OSError) as exc:
                    last_err = exc
                    self._kill_locked()
                    if attempt == 0:
                        continue
                    msg = f"调用 mald-qmc 引擎通信失败: {exc}"
                    raise QmcEngineError(msg) from exc
                except json.JSONDecodeError as exc:
                    self._kill_locked()
                    msg = f"解析 mald-qmc 响应 JSON 失败: {exc}"
                    raise QmcEngineError(msg) from exc

            msg = f"调用 mald-qmc 引擎失败: {last_err}"
            raise QmcEngineError(msg)

    def _kill_locked(self) -> None:
        if self._proc is None:
            return
        try:
            self._proc.terminate()
            self._proc.wait(timeout=1.5)
        except Exception:
            try:
                self._proc.kill()
            except OSError:
                return
        finally:
            self._proc = None

    def close(self) -> None:
        with self._lock:
            if self._proc is None:
                return
            try:
                if self._proc.poll() is None and self._proc.stdin is not None:
                    self._proc.stdin.write('{"op":"shutdown"}\n')
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=1.5)
            except Exception:
                self._kill_locked()
            finally:
                self._proc = None

    def ping(self) -> dict[str, Any]:
        return self._send({"op": "ping"})

    def clear_cache(self) -> None:
        self._send({"op": "clear_cache"})

    def check_credentials(self) -> CredentialsStatus:
        data = self._send({"op": "check_credentials"})
        return CredentialsStatus(
            found=bool(data.get("found")),
            uin=data.get("uin"),
            reason=data.get("reason"),
        )

    def default_download_dir(self) -> Path | None:
        data = self._send({"op": "default_dir"})
        raw = data.get("dir")
        return Path(raw) if raw else None

    def inspect_file(self, path: Path | str) -> QmcFileInfo:
        data = self._send({"op": "info", "path": str(path)})
        details_raw = data.get("details") or []
        details = [(str(k), str(v)) for k, v in details_raw if isinstance(k, str)]
        return QmcFileInfo(
            path=Path(str(data["path"])),
            size=int(data["size"]),
            format=str(data["format"]),
            decrypted_ext=str(data["decryptedExt"]),
            is_qmc1=bool(data["isQmc1"]),
            footer_type=str(data["footerType"]),
            song_id=data.get("songId"),
            mid=data.get("mid"),
            footer_filename=data.get("footerFilename"),
            details=details,
        )

    def fetch_ekey(self, path: Path | str) -> str:
        data = self._send({"op": "fetch_ekey", "path": str(path)})
        return str(data["ekey"])

    def decrypt_file(
        self,
        input_path: Path | str,
        output_path: Path | str | None = None,
        *,
        ekey: str | None = None,
        fetch_ekey: bool = False,
    ) -> QmcDecryptResult:
        payload: dict[str, Any] = {
            "op": "decrypt",
            "input": str(input_path),
            "fetch_ekey": bool(fetch_ekey),
        }
        if output_path is not None:
            payload["output"] = str(output_path)
        if ekey:
            payload["ekey"] = ekey

        data = self._send(payload)
        return QmcDecryptResult(
            input_path=Path(str(data["inputPath"])),
            output_path=Path(str(data["outputPath"])),
            format=str(data["format"]),
            decrypted_ext=str(data["decryptedExt"]),
            decrypted_bytes=int(data["decryptedBytes"]),
            footer_type=str(data["footerType"]),
            song_id=data.get("songId"),
            mid=data.get("mid"),
            footer_filename=data.get("footerFilename"),
        )


qmc_engine = QmcEngine()
