# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for MALD's fused audio decode + LDDC lyric matching pipeline."""

from __future__ import annotations

from pathlib import Path

from mutagen.id3 import ID3, TIT2, TPE1, USLT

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
from mald.core.decoder import QmcDecryptResult, QmcEngine, find_mald_qmc_binary
from mald.core.pipeline import (
    ConflictMode,
    DecodeStageStatus,
    LyricStageStatus,
    PipelineOptions,
    check_skip_existing_lyrics,
    process_single_file,
    resolve_decoded_output_path,
)
from mald.core.song_info import has_lyrics, read_lyrics
from mald.gui.workers.local_match import LocalMatchSave2TagMode


def _create_minimal_mp3(path: Path, title: str = "晴天", artist: str = "周杰伦", with_lyrics: str | None = None) -> Path:
    """Create a valid minimal MP3 file (ID3v2 + 1 MPEG1 Layer3 silent frame)."""
    # MPEG1 Layer3 128kbps 44.1kHz stereo frame header = FF FB 90 00, frame length = 417 bytes
    mpeg_frame = b"\xff\xfb\x90\x00" + b"\x00" * (417 - 4)
    path.write_bytes(mpeg_frame * 2)

    tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text=artist))
    if with_lyrics is not None:
        tags.add(USLT(encoding=3, text=with_lyrics))
    tags.save(path, v2_version=3)
    return path


def _make_sample_lyrics(title: str = "晴天", source: Source = Source.QM) -> Lyrics:
    song = SongInfo(source=source, id="1024", title=title)
    lyrics = Lyrics(LyricInfo(source=source, songinfo=song))
    lyrics["orig"] = LyricsData(
        [
            LyricsLine(0, 2000, [LyricsWord(0, 1000, "故事的"), LyricsWord(1000, 2000, "小黄花")]),
        ],
    )
    lyrics.types["orig"] = LyricsType.VERBATIM
    return lyrics


def test_resolve_output_path_structure_and_conflicts(tmp_path: Path) -> None:
    src_root = tmp_path / "library"
    nested = src_root / "Jay" / "YehHuiMei"
    nested.mkdir(parents=True)
    src = nested / "qingtian.mflac"
    src.write_bytes(b"dummy")

    out_root = tmp_path / "decoded"

    # Keep directory hierarchy
    target, skip = resolve_decoded_output_path(
        src,
        output_dir=out_root,
        source_root=src_root,
        keep_structure=True,
        conflict_mode=ConflictMode.SKIP,
    )
    assert target == out_root / "Jay" / "YehHuiMei" / "qingtian.flac"
    assert skip is False

    # Flat output
    target_flat, _ = resolve_decoded_output_path(
        src,
        output_dir=out_root,
        source_root=src_root,
        keep_structure=False,
        conflict_mode=ConflictMode.SKIP,
    )
    assert target_flat == out_root / "qingtian.flac"

    # Conflict modes when target exists
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"existing")

    t_skip, skip_flag = resolve_decoded_output_path(
        src,
        output_dir=out_root,
        source_root=src_root,
        keep_structure=True,
        conflict_mode=ConflictMode.SKIP,
    )
    assert t_skip == target
    assert skip_flag is True

    t_over, over_flag = resolve_decoded_output_path(
        src,
        output_dir=out_root,
        source_root=src_root,
        keep_structure=True,
        conflict_mode=ConflictMode.OVERWRITE,
    )
    assert t_over == target
    assert over_flag is False

    t_ren, ren_flag = resolve_decoded_output_path(
        src,
        output_dir=out_root,
        source_root=src_root,
        keep_structure=True,
        conflict_mode=ConflictMode.RENAME,
    )
    assert t_ren == target.parent / "qingtian (1).flac"
    assert ren_flag is False


def test_lddc_identical_skip_existing_lyrics_rules(tmp_path: Path) -> None:
    """Verify check_skip_existing_lyrics matches LDDC's LocalMatchWorker rules exactly."""
    # Case 1: Only embedded tag exists (no .lrc file)
    mp3_tag_only = _create_minimal_mp3(tmp_path / "tag_only.mp3", with_lyrics="[00:00.00]Hello")
    info_tag = SongInfo(source=Source.Local, title="TagOnly", path=mp3_tag_only)

    common_kwargs = {
        "save_mode": SaveMode.SONG,
        "file_name_mode": FileNameMode.SONG,
        "lyrics_format": LyricsFormat.LINEBYLINELRC,
        "file_name_format": "%<artist> - %<title>",
        "langs": ["orig"],
        "lyrics_save_root": None,
    }
    assert check_skip_existing_lyrics(info_tag, None, save2tag_mode=LocalMatchSave2TagMode.ONLY_TAG, **common_kwargs) is True
    assert check_skip_existing_lyrics(info_tag, None, save2tag_mode=LocalMatchSave2TagMode.ONLY_FILE, **common_kwargs) is False
    # LDDC BOTH rule: skip if tag OR file exists
    assert check_skip_existing_lyrics(info_tag, None, save2tag_mode=LocalMatchSave2TagMode.BOTH, **common_kwargs) is True

    # Case 2: Only .lrc sidecar exists (no embedded tag)
    mp3_file_only = _create_minimal_mp3(tmp_path / "file_only.mp3", with_lyrics=None)
    (tmp_path / "file_only.lrc").write_text("[00:00.00]Sidecar", encoding="utf-8")
    info_file = SongInfo(source=Source.Local, title="FileOnly", path=mp3_file_only)

    assert check_skip_existing_lyrics(info_file, None, save2tag_mode=LocalMatchSave2TagMode.ONLY_TAG, **common_kwargs) is False
    assert check_skip_existing_lyrics(info_file, None, save2tag_mode=LocalMatchSave2TagMode.ONLY_FILE, **common_kwargs) is True
    assert check_skip_existing_lyrics(info_file, None, save2tag_mode=LocalMatchSave2TagMode.BOTH, **common_kwargs) is True

    # Case 3: Neither exists
    mp3_none = _create_minimal_mp3(tmp_path / "none.mp3", with_lyrics=None)
    info_none = SongInfo(source=Source.Local, title="None", path=mp3_none)
    for mode in (LocalMatchSave2TagMode.ONLY_TAG, LocalMatchSave2TagMode.ONLY_FILE, LocalMatchSave2TagMode.BOTH):
        assert check_skip_existing_lyrics(info_none, None, save2tag_mode=mode, **common_kwargs) is False


def test_end_to_end_qmc1_decode_and_lyrics_and_trash(tmp_path: Path) -> None:
    """Real Rust QMC1 decryption of a valid MP3 + mocked lyric fetch + tag/file write + trash."""
    engine = QmcEngine(find_mald_qmc_binary())
    try:
        # Prepare a real valid MP3 without lyrics, then QMC1-encrypt it via symmetric XOR
        plain_mp3 = _create_minimal_mp3(tmp_path / "plain.mp3", title="晴天", artist="周杰伦", with_lyrics=None)
        raw_qmc = tmp_path / "raw.qmc0"
        raw_qmc.write_bytes(plain_mp3.read_bytes())

        src_root = tmp_path / "qq_downloads"
        album_dir = src_root / "周杰伦"
        album_dir.mkdir(parents=True)
        encrypted_qmc = album_dir / "晴天.qmc0"
        engine.decrypt_file(raw_qmc, encrypted_qmc)

        out_dir = tmp_path / "output"
        trashed_files: list[Path] = []

        options = PipelineOptions(
            output_dir=out_dir,
            keep_structure=True,
            conflict_mode=ConflictMode.SKIP,
            trash_source=True,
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
            source_root=src_root,
            engine=engine,
            auto_fetcher=lambda **_kw: _make_sample_lyrics("晴天"),
            trash_fn=lambda p: trashed_files.append(p),
        )

        expected_mp3 = out_dir / "周杰伦" / "晴天.mp3"
        expected_lrc = out_dir / "周杰伦" / "晴天.lrc"

        assert res.decode_status == DecodeStageStatus.DECODED
        assert res.output_path == expected_mp3
        assert expected_mp3.is_file()
        assert res.trashed_source is True
        assert trashed_files == [encrypted_qmc]

        assert res.lyric_status == LyricStageStatus.MATCHED
        assert res.lyric_saved_to_tag is True
        assert res.lyric_save_path == expected_lrc
        assert expected_lrc.is_file()
        assert "故事的小黄花" in expected_lrc.read_text(encoding="utf-8")
        assert has_lyrics(expected_mp3) is True
        assert "故事的小黄花" in read_lyrics(expected_mp3)

        # Re-running with SKIP conflict + skip_existing_lyrics should skip both decode and lyrics
        called_auto_fetch = False

        def _should_not_fetch(**_kw: object) -> Lyrics:
            nonlocal called_auto_fetch
            called_auto_fetch = True
            return _make_sample_lyrics()

        res2 = process_single_file(
            encrypted_qmc,
            options,
            source_root=src_root,
            engine=engine,
            auto_fetcher=_should_not_fetch,
            trash_fn=lambda p: trashed_files.append(p),
        )
        assert res2.decode_status == DecodeStageStatus.SKIPPED_EXISTING
        assert res2.lyric_status == LyricStageStatus.SKIPPED_EXISTING
        assert called_auto_fetch is False
        # Trash must NOT be called again when skipped
        assert len(trashed_files) == 1
    finally:
        engine.close()


def test_direct_qm_song_id_lookup_priority(tmp_path: Path) -> None:
    """When QMC2 decryption supplies a song_id, direct QQ lookup should run before auto_fetch."""
    mp3_path = _create_minimal_mp3(tmp_path / "song.mp3", title="晴天", artist="周杰伦")
    fake_mflac = tmp_path / "song.mflac"
    fake_mflac.write_bytes(b"fake_qmc2")

    class _FakeQmcEngine:
        def decrypt_file(self, input_path: Path, output_path: Path, **_kw: object) -> QmcDecryptResult:
            output_path.write_bytes(mp3_path.read_bytes())
            return QmcDecryptResult(
                input_path=input_path,
                output_path=output_path,
                format="mflac",
                decrypted_ext="mp3",
                decrypted_bytes=mp3_path.stat().st_size,
                footer_type="musicex",
                song_id="449205",
                mid="0039MnYb0qxYhV",
            )

    direct_calls: list[SongInfo] = []
    auto_calls = 0

    def _fake_direct(info: SongInfo) -> Lyrics:
        direct_calls.append(info)
        return _make_sample_lyrics("晴天")

    def _fake_auto(**_kw: object) -> Lyrics:
        nonlocal auto_calls
        auto_calls += 1
        return _make_sample_lyrics("晴天")

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    # Patch decrypted_extension_for via plain .qmc0 so target is .mp3 for mutagen
    fake_qmc0 = tmp_path / "song.qmc0"
    fake_qmc0.write_bytes(b"fake")

    options = PipelineOptions(
        output_dir=out_dir,
        keep_structure=False,
        enable_lyrics=True,
        direct_song_id=True,
        save2tag_mode=LocalMatchSave2TagMode.ONLY_FILE,
        save_mode=SaveMode.SONG,
        file_name_mode=FileNameMode.SONG,
        lyrics_format=LyricsFormat.LINEBYLINELRC,
        langs=["orig"],
        sources=[Source.QM, Source.NE],
    )

    res = process_single_file(
        fake_qmc0,
        options,
        engine=_FakeQmcEngine(),  # type: ignore[arg-type]
        auto_fetcher=_fake_auto,
        direct_lyrics_getter=_fake_direct,
    )

    assert res.decode_status == DecodeStageStatus.DECODED
    assert res.lyric_status == LyricStageStatus.MATCHED
    assert res.lyric_direct_hit is True
    assert len(direct_calls) == 1
    assert direct_calls[0].id == "449205"
    assert auto_calls == 0


def test_decode_only_when_lyrics_disabled(tmp_path: Path) -> None:
    mp3 = _create_minimal_mp3(tmp_path / "plain.mp3")
    options = PipelineOptions(enable_lyrics=False)
    res = process_single_file(mp3, options)
    assert res.decode_status == DecodeStageStatus.ALREADY_DECODED
    assert res.lyric_status == LyricStageStatus.DISABLED
