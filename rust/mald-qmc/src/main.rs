// SPDX-FileCopyrightText: Copyright (C) 2026 ownlight6
// SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
// SPDX-License-Identifier: GPL-3.0-only
// Headless CLI and JSON-Lines worker entrypoint for MALD (Music And Lyric Decoder).

use std::io::{self, BufRead, Write};
use std::path::{Path, PathBuf};

use mald_qmc::{
    decrypt_file_with_creds, default_qqmusic_download_dir, determine_output_path,
    fetch_ekey_with_cached_creds, get_qqmusic_credentials, info_file, FooterInfo, Format,
    QQMusicCredentials,
};
use serde::{Deserialize, Serialize};

#[derive(Serialize)]
struct ApiResponse<T: Serialize> {
    ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    data: Option<T>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<String>,
}

impl<T: Serialize> ApiResponse<T> {
    fn success(data: T) -> Self {
        Self {
            ok: true,
            data: Some(data),
            error: None,
        }
    }
}

fn error_json(msg: impl Into<String>) -> String {
    let resp: ApiResponse<()> = ApiResponse {
        ok: false,
        data: None,
        error: Some(msg.into()),
    };
    serde_json::to_string(&resp).unwrap_or_else(|_| "{\"ok\":false,\"error\":\"serialization error\"}".to_string())
}

fn ok_json<T: Serialize>(data: T) -> String {
    serde_json::to_string(&ApiResponse::success(data))
        .unwrap_or_else(|_| "{\"ok\":false,\"error\":\"serialization error\"}".to_string())
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct CredentialsPayload {
    found: bool,
    uin: Option<String>,
    reason: Option<String>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct DefaultDirPayload {
    dir: Option<String>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct InfoPayload {
    path: String,
    size: usize,
    format: String,
    decrypted_ext: String,
    is_qmc1: bool,
    footer_type: String,
    song_id: Option<String>,
    mid: Option<String>,
    footer_filename: Option<String>,
    details: Vec<(String, String)>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct DecryptPayload {
    input_path: String,
    output_path: String,
    format: String,
    decrypted_ext: String,
    decrypted_bytes: usize,
    footer_type: String,
    song_id: Option<String>,
    mid: Option<String>,
    footer_filename: Option<String>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct EkeyPayload {
    ekey: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct PingPayload {
    version: &'static str,
    formats: Vec<&'static str>,
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum WorkerRequest {
    Ping,
    CheckCredentials,
    DefaultDir,
    Info {
        path: String,
    },
    Decrypt {
        input: String,
        #[serde(default)]
        output: Option<String>,
        #[serde(default)]
        ekey: Option<String>,
        #[serde(default)]
        fetch_ekey: bool,
    },
    FetchEkey {
        path: String,
    },
    ClearCache,
    Shutdown,
}

fn handle_check_credentials(cached_creds: &mut Option<QQMusicCredentials>) -> String {
    match get_qqmusic_credentials() {
        Ok(creds) => {
            let uin = creds.uin.clone();
            *cached_creds = Some(creds);
            ok_json(CredentialsPayload {
                found: true,
                uin: Some(uin),
                reason: None,
            })
        }
        Err(e) => {
            *cached_creds = None;
            ok_json(CredentialsPayload {
                found: false,
                uin: None,
                reason: Some(e.to_string()),
            })
        }
    }
}

fn handle_default_dir() -> String {
    ok_json(DefaultDirPayload {
        dir: default_qqmusic_download_dir().map(|p| p.display().to_string()),
    })
}

fn handle_info(path_str: &str) -> String {
    let input = Path::new(path_str);
    let ext = input.extension().and_then(|e| e.to_str()).unwrap_or("");
    let Some(format) = Format::from_extension(ext) else {
        return error_json(format!("不支持的文件格式 '{}'", ext));
    };

    match info_file(input, format, false) {
        Ok(info) => {
            let mut details = vec![
                ("文件大小".to_string(), format!("{} 字节", info.file_size)),
                ("加密格式".to_string(), format!("{:?}", info.format)),
                (
                    "输出格式".to_string(),
                    format!(".{}", info.format.decrypted_extension()),
                ),
            ];
            match &info.footer_info {
                FooterInfo::QTag { ekey, song_id } => {
                    details.push(("尾部类型".to_string(), "QTag".to_string()));
                    details.push(("歌曲 ID".to_string(), song_id.clone()));
                    let preview: String = ekey.chars().take(40).collect();
                    details.push((
                        "内嵌 EKey".to_string(),
                        format!("{}…（共 {} 字符）", preview, ekey.chars().count()),
                    ));
                }
                FooterInfo::V1 { key_size } => {
                    details.push(("尾部类型".to_string(), "V1".to_string()));
                    details.push(("密钥长度".to_string(), format!("{} 字节", key_size)));
                }
                FooterInfo::Musicex {
                    song_id,
                    mid,
                    filename,
                } => {
                    details.push(("尾部类型".to_string(), "musicex".to_string()));
                    details.push(("歌曲 ID".to_string(), song_id.to_string()));
                    details.push(("媒体 MID".to_string(), mid.clone()));
                    details.push(("原始文件名".to_string(), filename.clone()));
                }
                FooterInfo::Unknown => {
                    details.push((
                        "尾部类型".to_string(),
                        if info.format.is_qmc1() {
                            "QMC1（固定密钥表）".to_string()
                        } else {
                            "未知（未检测到尾部）".to_string()
                        },
                    ));
                }
            }

            ok_json(InfoPayload {
                path: info.input_path.display().to_string(),
                size: info.file_size,
                format: ext.to_ascii_lowercase(),
                decrypted_ext: info.format.decrypted_extension().to_string(),
                is_qmc1: info.format.is_qmc1(),
                footer_type: info.footer_info.kind_name().to_string(),
                song_id: info.footer_info.song_id_str(),
                mid: info.footer_info.mid_str(),
                footer_filename: info.footer_info.filename_str(),
                details,
            })
        }
        Err(e) => error_json(e),
    }
}

fn handle_decrypt(
    input_str: &str,
    output_opt: Option<&str>,
    ekey_opt: Option<&str>,
    fetch_ekey: bool,
    cached_creds: &mut Option<QQMusicCredentials>,
    rt: &tokio::runtime::Runtime,
) -> String {
    let input = Path::new(input_str);
    let ext = input.extension().and_then(|e| e.to_str()).unwrap_or("");
    let Some(format) = Format::from_extension(ext) else {
        return error_json(format!("不支持的文件格式 '{}'", ext));
    };

    let output_path_buf: PathBuf = match output_opt.filter(|s| !s.trim().is_empty()) {
        Some(out) => determine_output_path(input, Some(Path::new(out)), format),
        None => determine_output_path(input, None, format),
    };

    let clean_ekey = ekey_opt.map(str::trim).filter(|s| !s.is_empty());

    match decrypt_file_with_creds(
        input,
        &output_path_buf,
        format,
        clean_ekey,
        fetch_ekey,
        cached_creds.as_ref(),
        Some(rt),
    ) {
        Ok((res, updated)) => {
            if let Some(creds) = updated {
                *cached_creds = Some(creds);
            }
            ok_json(DecryptPayload {
                input_path: res.input_path.display().to_string(),
                output_path: res.output_path.display().to_string(),
                format: ext.to_ascii_lowercase(),
                decrypted_ext: res.format.decrypted_extension().to_string(),
                decrypted_bytes: res.decrypted_bytes,
                footer_type: res.footer_info.kind_name().to_string(),
                song_id: res.footer_info.song_id_str(),
                mid: res.footer_info.mid_str(),
                footer_filename: res.footer_info.filename_str(),
            })
        }
        Err(e) => error_json(e),
    }
}

fn handle_fetch_ekey(
    path_str: &str,
    cached_creds: &mut Option<QQMusicCredentials>,
    rt: &tokio::runtime::Runtime,
) -> String {
    match rt.block_on(fetch_ekey_with_cached_creds(
        Path::new(path_str),
        cached_creds.as_ref(),
    )) {
        Ok((ekey, creds)) => {
            *cached_creds = Some(creds);
            ok_json(EkeyPayload { ekey })
        }
        Err(e) => error_json(e.to_string()),
    }
}

fn run_worker() -> i32 {
    let rt = match tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    {
        Ok(r) => r,
        Err(e) => {
            println!("{}", error_json(format!("无法初始化异步运行时: {}", e)));
            return 1;
        }
    };

    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());
    let mut cached_creds: Option<QQMusicCredentials> = None;

    for line_res in stdin.lock().lines() {
        let line = match line_res {
            Ok(l) => l,
            Err(e) => {
                let _ = writeln!(out, "{}", error_json(format!("读取 stdin 失败: {}", e)));
                let _ = out.flush();
                return 1;
            }
        };

        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }

        let req: WorkerRequest = match serde_json::from_str(trimmed) {
            Ok(r) => r,
            Err(e) => {
                let _ = writeln!(out, "{}", error_json(format!("请求 JSON 解析失败: {}", e)));
                let _ = out.flush();
                continue;
            }
        };

        let response = match req {
            WorkerRequest::Ping => ok_json(PingPayload {
                version: env!("CARGO_PKG_VERSION"),
                formats: Format::supported_extensions().to_vec(),
            }),
            WorkerRequest::CheckCredentials => handle_check_credentials(&mut cached_creds),
            WorkerRequest::DefaultDir => handle_default_dir(),
            WorkerRequest::Info { path } => handle_info(&path),
            WorkerRequest::Decrypt {
                input,
                output,
                ekey,
                fetch_ekey,
            } => handle_decrypt(
                &input,
                output.as_deref(),
                ekey.as_deref(),
                fetch_ekey,
                &mut cached_creds,
                &rt,
            ),
            WorkerRequest::FetchEkey { path } => handle_fetch_ekey(&path, &mut cached_creds, &rt),
            WorkerRequest::ClearCache => {
                cached_creds = None;
                ok_json(serde_json::json!({ "cleared": true }))
            }
            WorkerRequest::Shutdown => {
                let _ = writeln!(out, "{}", ok_json(serde_json::json!({ "shutdown": true })));
                let _ = out.flush();
                return 0;
            }
        };

        if writeln!(out, "{}", response).is_err() || out.flush().is_err() {
            return 0;
        }
    }

    0
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 2 {
        eprintln!(
            "MALD QMC Engine v{}\nUsage:\n  mald-qmc worker\n  mald-qmc ping\n  mald-qmc check-credentials\n  mald-qmc default-dir\n  mald-qmc info <file>\n  mald-qmc fetch-ekey <file>\n  mald-qmc decrypt <input> [--output <path>] [--ekey <ekey>] [--fetch-ekey]",
            env!("CARGO_PKG_VERSION")
        );
        std::process::exit(2);
    }

    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("Failed to create tokio runtime");
    let mut cached_creds: Option<QQMusicCredentials> = None;

    let exit_code = match args[1].as_str() {
        "worker" => run_worker(),
        "ping" => {
            println!(
                "{}",
                ok_json(PingPayload {
                    version: env!("CARGO_PKG_VERSION"),
                    formats: Format::supported_extensions().to_vec(),
                })
            );
            0
        }
        "check-credentials" => {
            println!("{}", handle_check_credentials(&mut cached_creds));
            0
        }
        "default-dir" => {
            println!("{}", handle_default_dir());
            0
        }
        "info" => {
            if args.len() < 3 {
                println!("{}", error_json("缺少文件路径参数"));
                2
            } else {
                println!("{}", handle_info(&args[2]));
                0
            }
        }
        "fetch-ekey" => {
            if args.len() < 3 {
                println!("{}", error_json("缺少文件路径参数"));
                2
            } else {
                println!("{}", handle_fetch_ekey(&args[2], &mut cached_creds, &rt));
                0
            }
        }
        "decrypt" => {
            if args.len() < 3 {
                println!("{}", error_json("缺少输入文件路径参数"));
                2
            } else {
                let input = &args[2];
                let mut output: Option<String> = None;
                let mut ekey: Option<String> = None;
                let mut fetch_ekey = false;

                let mut i = 3;
                while i < args.len() {
                    match args[i].as_str() {
                        "--output" | "-o" if i + 1 < args.len() => {
                            output = Some(args[i + 1].clone());
                            i += 2;
                        }
                        "--ekey" | "-k" if i + 1 < args.len() => {
                            ekey = Some(args[i + 1].clone());
                            i += 2;
                        }
                        "--fetch-ekey" => {
                            fetch_ekey = true;
                            i += 1;
                        }
                        other => {
                            println!("{}", error_json(format!("未知参数: {}", other)));
                            std::process::exit(2);
                        }
                    }
                }

                println!(
                    "{}",
                    handle_decrypt(
                        input,
                        output.as_deref(),
                        ekey.as_deref(),
                        fetch_ekey,
                        &mut cached_creds,
                        &rt,
                    )
                );
                0
            }
        }
        other => {
            println!("{}", error_json(format!("未知子命令: {}", other)));
            2
        }
    };

    std::process::exit(exit_code);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_ping_json() {
        let json = ok_json(PingPayload {
            version: env!("CARGO_PKG_VERSION"),
            formats: Format::supported_extensions().to_vec(),
        });
        let val: serde_json::Value = serde_json::from_str(&json).unwrap();
        assert_eq!(val["ok"], true);
        assert!(val["data"]["formats"].as_array().unwrap().len() == 12);
    }

    #[test]
    fn test_qmc1_cli_roundtrip_decrypt() {
        let dir = std::env::temp_dir().join(format!("mald_qmc_cli_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();

        // Create a dummy QMC1 file by encrypting known plaintext twice (XOR is symmetric)
        let plain = b"fLaC\x00\x00\x00\x22MALD_QMC1_ROUNDTRIP_PAYLOAD_TEST_DATA";
        let input_path = dir.join("song.qmcflac");
        let output_path = dir.join("song.flac");

        // Encrypt using decrypt_file on plain -> encrypted -> decrypted
        let tmp_plain = dir.join("raw.qmcflac");
        std::fs::write(&tmp_plain, plain).unwrap();
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        let mut creds = None;

        // First XOR pass produces encrypted bytes
        let enc_resp = handle_decrypt(
            tmp_plain.to_str().unwrap(),
            Some(input_path.to_str().unwrap()),
            None,
            false,
            &mut creds,
            &rt,
        );
        let enc_val: serde_json::Value = serde_json::from_str(&enc_resp).unwrap();
        assert_eq!(enc_val["ok"], true);

        // Second XOR pass recovers original plaintext
        let dec_resp = handle_decrypt(
            input_path.to_str().unwrap(),
            Some(output_path.to_str().unwrap()),
            None,
            false,
            &mut creds,
            &rt,
        );
        let dec_val: serde_json::Value = serde_json::from_str(&dec_resp).unwrap();
        assert_eq!(dec_val["ok"], true);
        assert_eq!(dec_val["data"]["decryptedExt"], "flac");
        assert_eq!(std::fs::read(&output_path).unwrap(), plain);

        let _ = std::fs::remove_dir_all(&dir);
    }
}
