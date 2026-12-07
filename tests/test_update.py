# SPDX-FileCopyrightText: Copyright (C) 2026 MALD Contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Tests for GitHub release update checking against P-Libero/MALD."""

from __future__ import annotations

import httpx
import pytest

from mald.common.version import GITHUB_RELEASES_URL, GITHUB_REPO, GITHUB_URL
from mald.core.api import NoReleaseError, get_last_release


class _DummyResponse:
    def __init__(self, status_code: int, payload: dict | None = None) -> None:
        self.status_code = status_code
        self._payload = payload or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            req = httpx.Request("GET", "https://api.github.com/repos/P-Libero/MALD/releases/latest")
            resp = httpx.Response(self.status_code, request=req)
            raise httpx.HTTPStatusError("HTTP error", request=req, response=resp)

    def json(self) -> dict:
        return self._payload


def test_github_repo_constants() -> None:
    assert GITHUB_REPO == "P-Libero/MALD"
    assert GITHUB_URL == "https://github.com/P-Libero/MALD"
    assert GITHUB_RELEASES_URL == "https://github.com/P-Libero/MALD/releases"


def test_get_last_release_success_and_null_body(monkeypatch: pytest.MonkeyPatch) -> None:
    called_urls: list[str] = []

    def _fake_get(url: str, **_kwargs: object) -> _DummyResponse:
        called_urls.append(url)
        return _DummyResponse(200, {"tag_name": "v0.2.0", "body": None})

    monkeypatch.setattr(httpx, "get", _fake_get)
    ver, body = get_last_release(GITHUB_REPO)
    assert called_urls == ["https://api.github.com/repos/P-Libero/MALD/releases/latest"]
    assert ver == "v0.2.0"
    assert body == ""


def test_get_last_release_404_raises_no_release_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", lambda *_a, **_kw: _DummyResponse(404, {"message": "Not Found"}))
    with pytest.raises(NoReleaseError):
        get_last_release("https://github.com/P-Libero/MALD.git")


def test_get_last_release_rejects_invalid_repo() -> None:
    with pytest.raises(ValueError, match="仓库地址不合法"):
        get_last_release("invalid-repo-without-slash")
