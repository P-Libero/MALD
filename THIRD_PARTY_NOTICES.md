# Third-Party Notices and Attribution

**MALD (Music And Lyric Decoder)** integrates and adapts source code from the following open-source projects, both licensed under the GNU General Public License v3.0. In accordance with Sections 4 and 5 of the GNU General Public License v3.0, all original copyright notices are preserved in the source tree and listed below.

---

## 1. LDDC

- **Repository**: https://github.com/chenmozhijin/LDDC
- **Original Author**: 沉默の金 (`chenmozhijin`, `<cmzj@cmzj.org>`)
- **Copyright**: `Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>`
- **License**: GNU General Public License v3.0 (`GPL-3.0-only`)
- **Integrated Scope**:
  - Multi-source lyric search and automatic matching engine (`QM`, `KG`, `NE`, `Lrclib`)
  - Encrypted lyric decryption (`QRC`, `KRC`, `EAPI`) and format parsers (`LRC`, `QRC`, `KRC`, `YRC`, `ASS`, `SRT`, `CUE`)
  - Lyric format converters (`Verbatim LRC`, `Line-by-Line LRC`, `Enhanced LRC`, `SRT`, `ASS`)
  - Audio metadata and embedded lyric tag reading/writing (`mutagen`)
  - Lyric translation (`Bing`, `Google`, `OpenAI`-compatible API)
  - PySide6 desktop GUI framework, search/local-match/open-lyrics/batch-convert/desktop-lyrics/settings modules
- **Modifications in MALD**:
  - Migrated package namespace and application data directories from `LDDC` to `mald` / `MALD` (2026-12)
  - Enhanced `auto_fetch` to optionally prioritize direct QQ Music `song_id` lookup when available from QMC2 footers (2026-12)
  - Added the integrated `Decoder & Lyrics` workbench page, Rust decoder bridge, unified decode-and-lyric pipeline, and updated About/legal notices (2026-12)

### Upstream References Credited by LDDC
- [WXRIW/QQMusicDecoder](https://github.com/WXRIW/QQMusicDecoder) — lyric decryption reference
- [jixunmoe/qmc-decode](https://github.com/jixunmoe/qmc-decode) — QMC1 decryption reference

---

## 2. qmc-decoder

- **Original Repository**: https://github.com/ownlight6/qmc-decoder
- **Original Author**: `ownlight6`
- **Copyright**: `Copyright (C) 2026 ownlight6`
- **Reference Fork**: https://github.com/P-Libero/qmc-decoder (macOS non-sandboxed `AutoLoginUserInfo` plist detection enhancement by `P-Libero`)
- **License**: GNU General Public License v3.0 or later (`GPL-3.0-or-later`)
- **Integrated Scope**:
  - Core QMC1 XOR cipher and QMC2 Map / RC4 cipher implementation (`rust/mald-qmc/src/qmc1.rs`, `qmc2.rs`)
  - Footer detection and metadata extraction (`V1`, `QTag`, `musicex`) (`rust/mald-qmc/src/lib.rs`)
  - Cross-platform QQ Music credential extraction (macOS sandboxed/non-sandboxed plist `NSKeyedArchiver` parsing; Windows config/cookie/process-memory scanning) and `GetEVkey` API client (`rust/mald-qmc/src/ekey_fetch.rs`)
- **Modifications in MALD**:
  - Packaged core decryption library into headless CLI/JSON-Lines worker `mald-qmc` for integration with the Python/PySide6 host (2026-12)
  - Added batch credential caching to avoid repeatedly scanning QQ Music credentials/process memory during batch decryption (2026-12)
  - Exposed structured JSON output including extracted `song_id` and `media_mid` for direct lyric lookup (2026-12)

### Upstream References Credited by qmc-decoder
- `presburger/qmc-decoder` — QMC1 algorithm reference
- `jixunmoe/qmc2-rust` — QMC2 algorithm reference
- `bczhc/qmc-decrypt` — QMC1/QMC2 algorithm reference

---

## Combined Project License

Because `LDDC` is licensed under `GPL-3.0-only` and `qmc-decoder` is licensed under `GPL-3.0-or-later`, the combined work **MALD (Music And Lyric Decoder)** is distributed as a whole under the **GNU General Public License v3.0 (`GPL-3.0-only`)**. See the root [LICENSE](./LICENSE) file for the complete license text.
