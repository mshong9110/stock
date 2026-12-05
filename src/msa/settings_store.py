"""웹 UI 에서 입력한 연동 설정을 로컬 파일(var/settings.json, 권한 600)에 저장합니다.

- 화면에는 비밀 값을 돌려주지 않고 '저장됨' 여부와 끝 4자리만 보여줍니다.
- 파일 값이 .env 값보다 우선합니다.
- 실주문 스위치(MSA_TRADING_ENABLED)는 안전을 위해 화면에서 바꿀 수 없고 .env 에서만 켭니다.
"""

from __future__ import annotations

import json
import re
import os
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr

from msa.config import Settings

SECRET_FIELDS = {"toss_client_secret", "upbit_secret_key", "ecos_api_key", "molit_service_key", "anthropic_api_key"}
FIELDS = ["toss_client_id", "toss_client_secret", "toss_account_seq", "upbit_access_key", "upbit_secret_key",
          "usd_krw_fallback", "mock", "ecos_api_key", "briefing_watchlist", "molit_service_key",
          "anthropic_api_key", "anthropic_model"]


class SettingsUpdate(BaseModel):
    """None = 그대로 두기, "" = 지우기."""

    toss_client_id: str | None = Field(default=None, max_length=200)
    toss_client_secret: str | None = Field(default=None, max_length=500)
    toss_account_seq: str | None = Field(default=None, max_length=30)
    upbit_access_key: str | None = Field(default=None, max_length=200)
    upbit_secret_key: str | None = Field(default=None, max_length=500)
    usd_krw_fallback: str | None = Field(default=None, max_length=30)
    mock: bool | None = None
    ecos_api_key: str | None = Field(default=None, max_length=200)
    briefing_watchlist: str | None = Field(default=None, max_length=300)
    molit_service_key: str | None = Field(default=None, max_length=500)
    anthropic_api_key: str | None = Field(default=None, max_length=300)
    anthropic_model: str | None = Field(default=None, max_length=80)


def _mask(v: str) -> str:
    return ("•" * 6 + v[-4:]) if len(v) > 8 else "•" * len(v)


class SettingsStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def save(self, upd: SettingsUpdate) -> dict:
        data = self.load()
        for k, v in upd.model_dump(exclude_none=True).items():
            if isinstance(v, str):
                v = v.strip()
                if k == "toss_account_seq" and v and not v.isdigit():
                    raise ValueError("계좌 번호(accountSeq)는 숫자여야 합니다.")
                if k == "usd_krw_fallback" and v:
                    float(v.replace(",", ""))
                    v = v.replace(",", "")
                if k == "ecos_api_key" and v and not re.fullmatch(r"[A-Za-z0-9]{8,64}", v):
                    raise ValueError("ECOS 인증키는 영문·숫자로만 이루어져 있습니다.")
                if k == "briefing_watchlist" and v:
                    syms = [x for x in v.replace(" ", ",").upper().split(",") if x]
                    if len(syms) > 20 or not all(re.fullmatch(r"[A-Z0-9.\-]{1,15}", x) for x in syms):
                        raise ValueError("관심 종목은 쉼표로 구분한 종목코드·티커 20개 이하로 입력하세요.")
                    v = ",".join(dict.fromkeys(syms))
                if k == "anthropic_api_key" and v and not re.fullmatch(r"sk-ant-[A-Za-z0-9_\-]{10,250}", v):
                    raise ValueError("Claude API 키는 sk-ant- 로 시작합니다. Anthropic Console 에서 복사한 키를 붙여넣으세요.")
                if k == "anthropic_model" and v and not re.fullmatch(r"claude-[a-z0-9.\-]{2,60}", v):
                    raise ValueError("모델 이름 형식이 맞지 않습니다 (예: claude-opus-5-5).")
                if v == "":
                    data.pop(k, None)
                    continue
            data[k] = v
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        return data

    def merged(self, base: Settings) -> Settings:
        """.env 기반 설정에 파일 값을 덮어쓴 사본."""
        data = self.load()
        upd: dict = {}
        for k in FIELDS:
            if k not in data:
                continue
            v = data[k]
            if k in SECRET_FIELDS:
                v = SecretStr(v)
            elif k == "toss_account_seq":
                v = int(v)
            elif k == "usd_krw_fallback":
                v = float(v)
            upd[k] = v
        return base.model_copy(update=upd)

    def public_view(self, s: Settings) -> dict:
        """화면용: 비밀 값은 가리고 출처(파일/.env)를 표시."""
        data = self.load()

        def item(k: str, value: str):
            src = "ui" if k in data else ("env" if value else None)
            shown = _mask(value) if (k in SECRET_FIELDS and value) else value
            return {"value": shown, "set": bool(value), "source": src}

        return {
            "toss_client_id": item("toss_client_id", s.toss_client_id),
            "toss_client_secret": item("toss_client_secret", s.toss_client_secret.get_secret_value()),
            "toss_account_seq": item("toss_account_seq", str(s.toss_account_seq or "")),
            "upbit_access_key": item("upbit_access_key", s.upbit_access_key),
            "upbit_secret_key": item("upbit_secret_key", s.upbit_secret_key.get_secret_value()),
            "usd_krw_fallback": item("usd_krw_fallback", str(s.usd_krw_fallback or "")),
            "ecos_api_key": item("ecos_api_key", s.ecos_api_key.get_secret_value()),
            "briefing_watchlist": item("briefing_watchlist", s.briefing_watchlist),
            "molit_service_key": item("molit_service_key", s.molit_service_key.get_secret_value()),
            "anthropic_api_key": item("anthropic_api_key", s.anthropic_api_key.get_secret_value()),
            "anthropic_model": item("anthropic_model", s.anthropic_model),
            "claude_enabled": bool(s.anthropic_api_key.get_secret_value()),
            "mock": s.mock,
            "trading_enabled": s.trading_enabled,
            "toss_enabled": s.toss_enabled,
            "upbit_enabled": s.upbit_enabled,
            "storage_path": str(self.path.resolve()),
        }
