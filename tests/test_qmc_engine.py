# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for the Python <-> Rust `mald-qmc` decryption bridge."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from mald.core.decoder import (
    QmcEngine,
    QmcEngineError,
    decrypted_extension_for,
    find_mald_qmc_binary,
    is_qmc_file,
)


def _build_synthetic_musicex_bytes(song_id: int, media_mid: str, filename: str) -> bytes:
    """Construct a valid musicex footer matching `qmc-decoder`'s parser."""
    footer_size = 0xC0  # 192 bytes
    meta_content_size = footer_size - 16  # 176 bytes

    meta = bytearray()
    meta.extend(struct.pack("<III", song_id, 2, 2))

    mid_buf = bytearray(60)
    mid_utf16 = media_mid.encode("utf-16-le")
    mid_buf[: len(mid_utf16)] = mid_utf16
    meta.extend(mid_buf)

    fname_buf = bytearray(68)
    fname_utf16 = filename.encode("utf-16-le")
    fname_buf[: len(fname_utf16)] = fname_utf16
    meta.extend(fname_buf)

    meta.extend(b"\x00" * (meta_content_size - len(meta)))
    assert len(meta) == meta_content_size

    return b"\xaa" * 64 + bytes(meta) + struct.pack("<II", footer_size, 1) + b"musicex\x00"


def test_format_helpers() -> None:
    assert is_qmc_file("track.mflac")
    assert is_qmc_file("TRACK.QMC0")
    assert not is_qmc_file("track.flac")
    assert decrypted_extension_for("a.qmc0") == "mp3"
    assert decrypted_extension_for("a.mgg1") == "ogg"
    assert decrypted_extension_for("a.mflac0") == "flac"
    assert decrypted_extension_for("a.wav") is None


def test_worker_ping_and_inspect_musicex(tmp_path: Path) -> None:
    engine = QmcEngine(find_mald_qmc_binary())
    try:
        ping = engine.ping()
        assert ping["version"] == "0.1.0"
        assert len(ping["formats"]) == 12

        sample = tmp_path / "demo.mflac"
        sample.write_bytes(_build_synthetic_musicex_bytes(987654321, "003MidExample", "F000003MidExample.mflac"))

        info = engine.inspect_file(sample)
        assert info.format == "mflac"
        assert info.decrypted_ext == "flac"
        assert info.is_qmc1 is False
        assert info.footer_type == "musicex"
        assert info.song_id == "987654321"
        assert info.mid == "003MidExample"
        assert info.footer_filename == "F000003MidExample.mflac"
        assert any(k == "歌曲 ID" and v == "987654321" for k, v in info.details)

        # Credential check should never crash, regardless of whether QQ Music is installed
        creds = engine.check_credentials()
        assert isinstance(creds.found, bool)

        engine.clear_cache()
    finally:
        engine.close()


def test_worker_qmc1_roundtrip_and_error(tmp_path: Path) -> None:
    engine = QmcEngine(find_mald_qmc_binary())
    try:
        plaintext = b"ID3\x03\x00\x00\x00\x00\x00\x00MALD_QMC1_BRIDGE_TEST_DATA"
        raw_qmc = tmp_path / "raw.qmc0"
        enc_qmc = tmp_path / "song.qmc0"
        out_mp3 = tmp_path / "song.mp3"
        raw_qmc.write_bytes(plaintext)

        # QMC1 XOR cipher is symmetric: 1st pass encrypts, 2nd pass decrypts
        engine.decrypt_file(raw_qmc, enc_qmc)
        assert enc_qmc.read_bytes() != plaintext

        res = engine.decrypt_file(enc_qmc, out_mp3)
        assert res.output_path == out_mp3
        assert res.decrypted_ext == "mp3"
        assert res.decrypted_bytes == len(plaintext)
        assert out_mp3.read_bytes() == plaintext

        unsupported = tmp_path / "bad.txt"
        unsupported.write_text("hello", encoding="utf-8")
        with pytest.raises(QmcEngineError):
            engine.inspect_file(unsupported)
    finally:
        engine.close()
