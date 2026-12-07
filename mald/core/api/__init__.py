# SPDX-FileCopyrightText: Copyright (C) 2024-2025 沉默の金 <cmzj@cmzj.org>
# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only
# Modified for MALD (Music And Lyric Decoder), 2026-12.

import re

from mald.common.version import __version__


class NoReleaseError(LookupError):
    """Raised when the target GitHub repository has not published any release yet."""


def get_last_release(repo: str) -> tuple[str, str]:
    """获取指定GitHub仓库的最新发布版本

    Args:
        repo (str): GitHub仓库地址 (如 "P-Libero/MALD")

    Returns:
        tuple[str, str]: (版本号, release body)

    """
    import httpx

    repo = repo.removeprefix("https://github.com/").removesuffix(".git").strip("/")
    if repo.count("/") != 1 or not re.fullmatch(r"^[A-Za-z_0-9.\-]+$", repo.replace("/", "")):
        msg = "仓库地址不合法"
        raise ValueError(msg)

    response = httpx.get(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"MALD/{__version__}",
        },
        timeout=10.0,
        follow_redirects=True,
    )
    if response.status_code == 404:
        msg = f"仓库 {repo} 暂未发布任何 Release 版本"
        raise NoReleaseError(msg)
    response.raise_for_status()

    latest_release = response.json()
    if isinstance(latest_release, dict) and "tag_name" in latest_release:
        latest_version = str(latest_release["tag_name"])
        body = str(latest_release.get("body") or "")
        return latest_version, body
    msg = "获取最新版本失败"
    raise ValueError(msg)
