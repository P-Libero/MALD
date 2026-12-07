# MALD — Music And Lyric Decoder

**MALD (Music And Lyric Decoder)** 是一款跨平台（支持 **macOS** 与 **Windows**）的音乐解密与精准歌词一站式桌面工具，将 **QQ 音乐加密音频解密** 与 **多平台高精度逐字歌词匹配** 深度融合在同一工作流中。

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://www.python.org/)
[![Rust 1.70+](https://img.shields.io/badge/Rust-1.70%2B-orange.svg)](https://www.rust-lang.org/)

---

## 核心特性

### 1. 一站式「解码与配词」融合流水线
- **全格式 QMC1 / QMC2 音频本地解密**（Rust 原生引擎高速解密）：
  - **QMC1**：`.qmc0`、`.qmc3`（→ `.mp3`）；`.qmc2`、`.qmcogg`（→ `.ogg`）；`.qmcflac`（→ `.flac`）
  - **QMC2**：`.mgg`、`.mgg0`、`.mgg1`、`.mggl`（→ `.ogg`）；`.mflac`、`.mflac0`、`.mflach`（→ `.flac`）
  - **自动获取 EKey**：支持从本机已登录的 QQ 音乐客户端自动读取凭据（**macOS 非沙盒/沙盒双路径支持**、**Windows 配置/Cookie/进程内存扫描支持**，并内置单批次凭据缓存提升批量速度），也支持手动输入 EKey。
  - **文件信息检测**：无需解密即可查看格式、尾部类型（`V1` / `QTag` / `musicex`）、`song_id`、`media_mid` 等元数据。
- **解码后自动歌词检测与智能配词**：
  - 解码的同时可自由选择是否自动添加歌词，并在勾选「跳过已存在歌词」时采用**与 LDDC 完全一致的判定行为**（仅写标签时检测音频内嵌歌词；仅存文件时检测目标歌词文件；两者同时保存时检测内嵌或外置任一存在即跳过）。
  - **QMC2 `song_id` 精准直连加速**：从 QMC2（`QTag` / `musicex`）尾部直接提取原曲 `song_id`，优先直连 QQ 音乐获取原曲逐字 QRC 歌词（含原文/译文/罗马音），无命中时自动回退至多源智能打分匹配（QQ 音乐 / 酷狗 / 网易云 / Lrclib）。
  - 支持保存为 **逐字 LRC / 逐行 LRC / 增强型 LRC / SRT / ASS**，支持仅写标签、仅存文件或两者兼得。
  - 支持批量输出 **保留原目录层级结构**、同名冲突策略（跳过 / 覆盖 / 重命名）、**解码成功后将原加密文件移入系统回收站**（默认关闭，需手动勾选）。
  - 解码成功但自动配词失败或需更换版本时，右键可一键跳转至「搜索」页手动挑选歌词。
- **解码后可选继续解包（音频转码 + 封面/图标 + 源信息）**：
  - 支持在解码后继续将音频解包，默认 **按歌曲建立独立子文件夹** 并 **仅将 `.ogg` 转为 `.mp3`**（也支持全部转 MP3 / FLAC / WAV 或不转码仅提资源，及平铺输出模式）。
  - **自动提取封面图片**（支持 OGG `METADATA_BLOCK_PICTURE`、FLAC、MP3 `APIC`、M4A `covr` 等），**若音频无内嵌封面则自动获取系统文件图标**导出（macOS Cocoa / Windows Qt 跨平台支持），并可将封面与完整标签回写至转码后的音频。
  - **导出结构化源信息**（`metadata.json` / `metadata.txt`），汇总歌曲标签、比特率/采样率等音频参数及 QMC 加密尾部溯源信息（`song_id` / `media_mid`）。
  - 优先调用本机系统 `ffmpeg`，无系统 `ffmpeg` 时自动兜底使用内置 `imageio-ffmpeg`。

### 2. 完整保留 LDDC 歌词生态工具链
- **多平台歌词搜索**：单曲、专辑、歌单搜索，双击预览逐字歌词，一键写入音频标签或导出文件。
- **本地批量匹配**：为已有的普通音频（`.mp3`、`.flac`、`.ogg`、`.m4a`、`.wav`、`.opus` 等）与 `.cue` 分轨文件批量配词。
- **打开/解密本地歌词**：支持打开和预览本地加密 `.qrc` / `.krc` 及常规歌词文件。
- **批量格式转换**：支持 LRC / SRT / ASS 批量互转。
- **歌词翻译与桌面歌词**：支持 Bing / Google / OpenAI 兼容 API 翻译，以及桌面歌词功能。

---

## 致谢与溯源（Acknowledgements & Provenance）

**MALD** 在以下两个优秀开源项目的基础上进行功能整合、架构融合与二次开发，特此向原项目及作者致以诚挚感谢：

| 原项目名称 | 原作者 | 原仓库链接 | 遵循协议 | 在 MALD 中引用/整合的部分 |
| :--- | :--- | :--- | :--- | :--- |
| **LDDC** | 沉默の金 (`chenmozhijin`) | https://github.com/chenmozhijin/LDDC | `GNU General Public License v3.0 (GPL-3.0-only)` | 多源歌词搜索与自动匹配算法、QRC/KRC/YRC 歌词解密与解析、多格式转换、音频标签歌词读写、歌词翻译、PySide6 桌面框架及全部歌词工具界面 |
| **qmc-decoder** | `ownlight6`（分支增强：`P-Libero`） | https://github.com/ownlight6/qmc-decoder <br>（参考分支：https://github.com/P-Libero/qmc-decoder ） | `GNU General Public License v3.0 or later (GPL-3.0-or-later)` | QMC1 / QMC2（Map & RC4）音频解密核心算法、`V1`/`QTag`/`musicex` 尾部解析、macOS plist 与 Windows 进程内存自动获取 QQ 音乐凭据与 `GetEVkey` API 逻辑 |

### 上游算法参考致谢
同时感谢两个原项目所参考的上游开源研究与加解密实现：
- [WXRIW/QQMusicDecoder](https://github.com/WXRIW/QQMusicDecoder)
- [jixunmoe/qmc-decode](https://github.com/jixunmoe/qmc-decode)
- `jixunmoe/qmc2-rust`
- `presburger/qmc-decoder`
- `bczhc/qmc-decrypt`

更多完整的版权与修改记录请参阅 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)。

---

## 环境要求与快速开始

### 前置依赖
- **Python 3.10 – 3.13**（推荐使用 [uv](https://docs.astral.sh/uv/) 或 Python 3.12）
- **Rust 工具链**（`rustc` / `cargo` 1.70+，用于编译 `rust/mald-qmc` 原生解密引擎）

### 1. 编译 Rust 解密引擎（macOS & Windows 通用）
```bash
cd rust/mald-qmc
cargo build --release
```
编译产物位于 `rust/mald-qmc/target/release/mald-qmc`（Windows 为 `mald-qmc.exe`），MALD 启动时会自动探测该路径或内置 `mald/res/bin/` 目录下的二进制文件。

### 2. 安装 Python 依赖并启动 MALD

**使用 `uv`（推荐，macOS / Windows 通用）：**
```bash
uv venv --python 3.12
uv pip install -r requirements.txt
uv run python -m mald
```

**或使用标准 `venv`：**
```bash
python3 -m venv .venv
# macOS / Linux:
source .venv/bin/activate
# Windows (PowerShell):
# .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
python -m mald
```

### 3. 运行测试
```bash
# Rust 解密核心单元测试
cargo test --manifest-path rust/mald-qmc/Cargo.toml

# Python 融合流水线与歌词测试
uv run pytest
```

---

## 项目结构

```text
MALD/
├── LICENSE                     # GNU GPL v3.0 主许可证
├── README.md                   # 项目说明与致谢溯源
├── THIRD_PARTY_NOTICES.md      # 第三方版权声明与修改记录
├── pyproject.toml              # Python 项目配置
├── requirements.txt            # 运行依赖
├── build_helper.py             # 跨平台打包辅助脚本
├── rust/
│   └── mald-qmc/               # Rust 音频解密引擎（源自 qmc-decoder）
│       ├── Cargo.toml
│       └── src/
│           ├── lib.rs          # 解密核心、格式/尾部检测
│           ├── qmc1.rs         # QMC1 XOR 密码
│           ├── qmc2.rs         # QMC2 Map / RC4 密码与 ekey 派生
│           ├── ekey_fetch.rs   # macOS / Windows 凭据读取与 GetEVkey API
│           └── main.rs         # 轻量 CLI 与 JSON-Lines Worker 入口
├── mald/                       # Python / PySide6 主应用（源自 LDDC 并扩展）
│   ├── __main__.py             # 应用入口
│   ├── common/                 # 跨平台路径(MALD)、配置、日志、任务管理、模型
│   ├── core/
│   │   ├── decoder/            # Rust mald-qmc 桥接与回收站辅助
│   │   ├── pipeline.py         # 解码 + 歌词检测 + song_id 直连/多源配词流水线
│   │   ├── api/                # 多源歌词与翻译 API
│   │   ├── decryptor/          # 歌词解密（QRC/KRC/EAPI）
│   │   ├── parser/             # 歌词与 CUE 解析
│   │   └── converter/          # 歌词格式转换
│   ├── gui/
│   │   ├── view/
│   │   │   ├── decoder_match.py # 「解码与配词」融合工作台
│   │   │   └── main_window.py   # 侧边栏主窗口
│   │   └── workers/
│   │       └── decoder_match.py # 异步扫描与解码配词后台任务
│   └── res/                    # 图标、翻译与内嵌二进制目录
├── tests/                      # 单元测试
└── .github/workflows/build.yml # macOS (arm64/x64) & Windows (x64) 自动构建
```

---

## 开源许可证

由于整合的源项目 `LDDC` 遵循 `GPL-3.0-only`、`qmc-decoder` 遵循 `GPL-3.0-or-later`，根据 GPL 传染性条款，本项目整体遵循 **[GNU General Public License v3.0 (GPL-3.0-only)](./LICENSE)** 协议开源。
