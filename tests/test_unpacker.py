# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for post-decode audio unpacking (OGG -> MP3, cover/file icon extraction, metadata export)."""

from __future__ import annotations

import base64
import json
import struct
import subprocess
import zlib
from pathlib import Path

import pytest
from mutagen import File  # type: ignore[reportPrivateImportUsage]
from mutagen.flac import Picture
from mutagen.oggvorbis import OggVorbis

from mald.common.models import (
    FileNameMode,
    LyricInfo,
    Lyrics,
    LyricsData,
    LyricsFormat,
    LyricsLine,
    LyricsType,
    LyricsWord,
    SaveMode,
    SongInfo,
    Source,
)
from mald.core.decoder import QmcEngine, find_mald_qmc_binary
from mald.core.pipeline import (
    DecodeStageStatus,
    LyricStageStatus,
    PipelineOptions,
    UnpackStageStatus,
    process_single_file,
)
from mald.core.song_info import has_lyrics, read_lyrics
from mald.core.unpacker import (
    MetadataExportFormat,
    TranscodeMode,
    UnpackLayout,
    UnpackOptions,
    check_ffmpeg,
    extract_embedded_cover,
    find_ffmpeg,
    unpack_audio_file,
)
from mald.gui.workers.local_match import LocalMatchSave2TagMode


def _make_1x1_png(rgba: tuple[int, int, int, int] = (220, 40, 80, 255)) -> bytes:
    """Create a valid minimal 1x1 RGBA PNG image without external image libraries."""

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    raw_scanline = b"\x00" + bytes(rgba)
    idat = zlib.compress(raw_scanline)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _create_real_ogg(
    path: Path,
    *,
    title: str = "七里香",
    artist: str = "周杰伦",
    album: str = "七里香",
    cover_png: bytes | None = None,
) -> Path:
    """Generate a real short Ogg Vorbis file via FFmpeg and populate Vorbis tags + optional cover."""
    ffmpeg_bin, _ = find_ffmpeg()
    if ffmpeg_bin is None:
        pytest.skip("FFmpeg unavailable in test environment")

    res = subprocess.run(
        [
            str(ffmpeg_bin),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "0.4",
            "-c:a",
            "vorbis",
            "-strict",
            "-2",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Failed generating test ogg: {res.stderr}"

    ogg = OggVorbis(path)
    ogg["title"] = [title]
    ogg["artist"] = [artist]
    ogg["album"] = [album]
    if cover_png is not None:
        pic = Picture()
        pic.type = 3
        pic.mime = "image/png"
        pic.desc = "Front Cover"
        pic.data = cover_png
        ogg["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
    ogg.save()
    return path


def _make_sample_lyrics(title: str = "晴天") -> Lyrics:
    song = SongInfo(source=Source.QM, id="2048", title=title)
    lyrics = Lyrics(LyricInfo(source=Source.QM, songinfo=song))
    lyrics["orig"] = LyricsData(
        [
            LyricsLine(0, 2000, [LyricsWord(0, 1000, "雨下整夜"), LyricsWord(1000, 2000, "我的爱溢出就像雨水")]),
        ],
    )
    lyrics.types["orig"] = LyricsType.VERBATIM
    return lyrics


def test_ffmpeg_discovery_prefers_system() -> None:
    status = check_ffmpeg()
    assert status.available is True
    assert status.path is not None
    # On environments with system ffmpeg installed, system must win over imageio-ffmpeg fallback
    assert status.source in ("system", "custom", "env", "bundled", "imageio-ffmpeg")


def test_ffmpeg_falls_back_to_imageio_when_system_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil
    import sys
    import types

    fake_fallback = tmp_path / "ffmpeg-fallback"
    fake_fallback.write_bytes(b"fake")

    monkeypatch.delenv("MALD_FFMPEG_BIN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr("mald.core.unpacker.ffmpeg.platform.system", lambda: "Linux")

    fake_mod = types.ModuleType("imageio_ffmpeg")
    fake_mod.get_ffmpeg_exe = lambda: str(fake_fallback)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", fake_mod)

    found, source = find_ffmpeg()
    assert found == fake_fallback
    assert source == "imageio-ffmpeg"


def test_unpack_ogg_with_embedded_cover_to_mp3_subfolder(tmp_path: Path) -> None:
    cover_bytes = _make_1x1_png((10, 150, 240, 255))
    ogg_path = _create_real_ogg(tmp_path / "七里香.ogg", title="七里香", artist="周杰伦", album="七里香", cover_png=cover_bytes)

    opts = UnpackOptions(
        transcode_mode=TranscodeMode.OGG_TO_MP3,
        mp3_bitrate="192k",
        export_cover=True,
        fallback_file_icon=True,
        embed_cover_to_transcoded=True,
        metadata_format=MetadataExportFormat.JSON,
        layout=UnpackLayout.SUBFOLDER,
        keep_original_audio=True,
    )
    res = unpack_audio_file(ogg_path, opts, decoded_by_mald=True)

    expected_dir = tmp_path / "七里香"
    expected_mp3 = expected_dir / "七里香.mp3"
    expected_cover = expected_dir / "cover.png"
    expected_meta = expected_dir / "metadata.json"

    assert res.unpack_dir == expected_dir
    assert res.transcoded is True
    assert res.audio_path == expected_mp3
    assert expected_mp3.is_file()
    assert ogg_path.is_file()  # keep_original_audio=True

    # Verify exported embedded cover matches exact bytes
    assert res.cover_source == "embedded"
    assert res.cover_path == expected_cover
    assert expected_cover.read_bytes() == cover_bytes

    # Verify transcoded MP3 carries migrated Chinese tags AND embedded APIC cover
    mp3_easy = File(expected_mp3, easy=True)
    assert mp3_easy is not None
    assert mp3_easy["title"] == ["七里香"]
    assert mp3_easy["artist"] == ["周杰伦"]
    assert mp3_easy["album"] == ["七里香"]

    re_extracted = extract_embedded_cover(expected_mp3)
    assert re_extracted is not None
    assert re_extracted.data == cover_bytes

    # Verify exported metadata.json structure & binary omission
    assert res.metadata_paths == [expected_meta]
    meta = json.loads(expected_meta.read_text(encoding="utf-8"))
    assert meta["tags"]["title"] == "七里香"
    assert meta["tags"]["artist"] == "周杰伦"
    assert meta["cover_source"] == "embedded"
    assert meta["transcoded_to"]["format"] == "mp3"
    assert "omitted" in str(meta["raw_tags"].get("metadata_block_picture", ""))


def test_unpack_no_cover_falls_back_to_file_icon_flat(tmp_path: Path) -> None:
    ogg_path = _create_real_ogg(tmp_path / "no_cover.ogg", title="纯音乐", artist="无封面", cover_png=None)

    opts = UnpackOptions(
        transcode_mode=TranscodeMode.NONE,
        export_cover=True,
        fallback_file_icon=True,
        metadata_format=MetadataExportFormat.BOTH,
        layout=UnpackLayout.FLAT,
    )
    res = unpack_audio_file(ogg_path, opts, decoded_by_mald=False)

    assert res.transcoded is False
    assert res.cover_source == "file_icon"
    assert res.cover_path == tmp_path / "no_cover.png"
    assert res.cover_path.is_file()
    assert res.cover_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    assert (tmp_path / "no_cover.info.json").is_file()
    assert (tmp_path / "no_cover.info.txt").is_file()
    txt = (tmp_path / "no_cover.info.txt").read_text(encoding="utf-8")
    assert "cover_source: file_icon" in txt


def test_end_to_end_qmcogg_decode_unpack_and_match_lyrics(tmp_path: Path) -> None:
    """Full 3-stage pipeline: QMC1 .qmcogg -> Rust decode (.ogg) -> Unpack (.mp3 + cover + json) -> Lyrics (tag + .lrc)."""
    engine = QmcEngine(find_mald_qmc_binary())
    try:
        cover_bytes = _make_1x1_png((20, 200, 120, 255))
        plain_ogg = _create_real_ogg(tmp_path / "src_plain.ogg", title="晴天", artist="周杰伦", album="叶惠美", cover_png=cover_bytes)

        # Encrypt plain_ogg -> 晴天.qmcogg using symmetric QMC1 XOR
        raw_qmc = tmp_path / "raw.qmcogg"
        raw_qmc.write_bytes(plain_ogg.read_bytes())
        encrypted_qmc = tmp_path / "晴天.qmcogg"
        engine.decrypt_file(raw_qmc, encrypted_qmc)

        out_dir = tmp_path / "out"
        options = PipelineOptions(
            output_dir=out_dir,
            keep_structure=False,
            enable_unpack=True,
            unpack_options=UnpackOptions(
                transcode_mode=TranscodeMode.OGG_TO_MP3,
                mp3_bitrate="192k",
                export_cover=True,
                fallback_file_icon=True,
                embed_cover_to_transcoded=True,
                metadata_format=MetadataExportFormat.JSON,
                layout=UnpackLayout.SUBFOLDER,
                keep_original_audio=False,
            ),
            enable_lyrics=True,
            skip_existing_lyrics=True,
            save_mode=SaveMode.SONG,
            file_name_mode=FileNameMode.SONG,
            save2tag_mode=LocalMatchSave2TagMode.BOTH,
            lyrics_format=LyricsFormat.LINEBYLINELRC,
            langs=["orig"],
            sources=[Source.QM],
            skip_inst_lyrics=True,
        )

        res = process_single_file(
            encrypted_qmc,
            options,
            engine=engine,
            auto_fetcher=lambda **_kw: _make_sample_lyrics("晴天"),
        )

        song_dir = out_dir / "晴天"
        expected_mp3 = song_dir / "晴天.mp3"
        expected_lrc = song_dir / "晴天.lrc"
        expected_cover = song_dir / "cover.png"
        expected_meta = song_dir / "metadata.json"

        assert res.decode_status == DecodeStageStatus.DECODED
        assert res.unpack_status == UnpackStageStatus.UNPACKED
        assert res.lyric_status == LyricStageStatus.MATCHED

        assert res.output_path == expected_mp3
        assert expected_mp3.is_file()
        assert not (out_dir / "晴天.ogg").exists()  # Intermediate .ogg cleaned up
        assert expected_cover.read_bytes() == cover_bytes
        assert expected_lrc.is_file()
        assert "雨下整夜" in expected_lrc.read_text(encoding="utf-8")
        assert has_lyrics(expected_mp3) is True
        assert "雨下整夜" in read_lyrics(expected_mp3)

        meta = json.loads(expected_meta.read_text(encoding="utf-8"))
        assert meta["qmc_source"]["qmc_format"] == "qmcogg"
        assert meta["qmc_source"]["source_file"] == "晴天.qmcogg"
        assert meta["transcoded_to"]["format"] == "mp3"
    finally:
        engine.close()
