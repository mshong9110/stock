"""액세스 토큰 단일 관리.

토스증권은 클라이언트당 유효 토큰이 1개뿐이고, 새로 발급하면 이전 토큰이 즉시 무효화됩니다.
그래서 토큰을 파일에 캐시하고 잠금 파일로 발급을 직렬화해, 대시보드·자동매매·MCP·CLI 가
서로의 토큰을 끊지 않도록 합니다.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

EXPIRY_MARGIN_SEC = 60  # 만료 60초 전부터는 새 토큰 발급


@dataclass
class Token:
    access_token: str
    expires_at: float  # epoch seconds

    def valid(self, now: float | None = None) -> bool:
        return (now or time.time()) < self.expires_at - EXPIRY_MARGIN_SEC


class _FileLock:
    """O_EXCL 잠금 파일. OS 무관하게 동작하며, 오래된 잠금(30초)은 정리합니다."""

    def __init__(self, path: Path, stale_after: float = 30.0):
        self.path = path
        self.stale_after = stale_after

    async def __aenter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > self.stale_after:
                        self.path.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue
                await asyncio.sleep(0.1)

    async def __aexit__(self, *exc):
        self.path.unlink(missing_ok=True)


class TokenManager:
    def __init__(self, cache_path: Path, issue: Callable[[], Awaitable[tuple[str, int]]]):
        """issue: 새 토큰을 발급해 (access_token, expires_in) 을 돌려주는 코루틴."""
        self.cache_path = cache_path
        self._issue = issue
        self._token: Token | None = None
        self._lock = asyncio.Lock()

    def _read_cache(self) -> Token | None:
        try:
            d = json.loads(self.cache_path.read_text())
            return Token(d["access_token"], float(d["expires_at"]))
        except (FileNotFoundError, KeyError, ValueError):
            return None

    def _write_cache(self, tok: Token) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"access_token": tok.access_token, "expires_at": tok.expires_at}, f)
        os.replace(tmp, self.cache_path)

    async def get(self) -> str:
        async with self._lock:
            if self._token and self._token.valid():
                return self._token.access_token
            cached = self._read_cache()
            if cached and cached.valid():
                self._token = cached
                return cached.access_token
            return await self._refresh_locked(stale=None)

    async def invalidate_and_refresh(self, stale: str) -> str:
        """401(expired/revoked) 를 받았을 때 호출. 다른 프로세스가 이미 새로 발급했다면 그것을 씁니다."""
        async with self._lock:
            return await self._refresh_locked(stale=stale)

    async def _refresh_locked(self, stale: str | None) -> str:
        async with _FileLock(self.cache_path.with_suffix(".lock")):
            cached = self._read_cache()
            if cached and cached.valid() and cached.access_token != stale:
                self._token = cached
                return cached.access_token
            access_token, expires_in = await self._issue()
            tok = Token(access_token, time.time() + int(expires_in))
            self._write_cache(tok)
            self._token = tok
            return access_token
