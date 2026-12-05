"""토스증권 API 오류. 응답 형식: {"error": {"requestId", "code", "message", "data"}}"""

from __future__ import annotations


class TossApiError(Exception):
    def __init__(self, status: int, code: str, message: str = "", request_id: str | None = None, data: dict | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.data = data or {}
        super().__init__(f"[{status} {code}] {message} (requestId={request_id})")

    @property
    def retry_after_seconds(self) -> float | None:
        v = self.data.get("retryAfterSeconds")
        return float(v) if v is not None else None


# 토큰 재발급으로 해결되는 오류 코드
TOKEN_ERROR_CODES = {"expired-token", "token-revoked", "invalid-token"}
