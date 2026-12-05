"""환경 변수(.env) 기반 설정."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    toss_client_id: str = Field(default="", alias="TOSS_CLIENT_ID")
    toss_client_secret: SecretStr = Field(default=SecretStr(""), alias="TOSS_CLIENT_SECRET")
    toss_account_seq: int | None = Field(default=None, alias="TOSS_ACCOUNT_SEQ")
    toss_base_url: str = Field(default="https://openapi.tossinvest.com", alias="TOSS_BASE_URL")

    data_dir: Path = Field(default=Path("./var"), alias="MSA_DATA_DIR")
    trading_enabled: bool = Field(default=False, alias="MSA_TRADING_ENABLED")
    mock: bool = Field(default=False, alias="MSA_MOCK")  # true: API 키 없이 모의 데이터로 실행

    upbit_access_key: str = Field(default="", alias="UPBIT_ACCESS_KEY")
    upbit_secret_key: SecretStr = Field(default=SecretStr(""), alias="UPBIT_SECRET_KEY")

    # 공공데이터포털 서비스키 (국토교통부 아파트 매매 실거래가, 부동산 시세 자동 갱신용)
    molit_service_key: SecretStr = Field(default=SecretStr(""), alias="MOLIT_SERVICE_KEY")

    # 토스증권 연동이 없을 때 미국 달러 자산 환산에 쓸 고정 환율
    usd_krw_fallback: float | None = Field(default=None, alias="MSA_USD_KRW")

    # 시장 브리핑: 한국은행 ECOS 무료 인증키(선택), 관심 ETF·코인 목록(쉼표 구분, 비우면 기본 목록)
    ecos_api_key: SecretStr = Field(default=SecretStr(""), alias="ECOS_API_KEY")
    briefing_watchlist: str = Field(default="", alias="MSA_WATCHLIST")

    # Claude 채팅 탭 (선택). 사용량은 Anthropic Console 에서 별도 청구, claude.ai 구독과 무관
    anthropic_api_key: SecretStr = Field(default=SecretStr(""), alias="ANTHROPIC_API_KEY")
    anthropic_model: str = Field(default="claude-opus-5-5", alias="MSA_CLAUDE_MODEL")

    web_host: str = Field(default="127.0.0.1", alias="MSA_WEB_HOST")
    web_port: int = Field(default=8765, alias="MSA_WEB_PORT")

    @field_validator("toss_account_seq", "usd_krw_fallback", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @property
    def db_path(self) -> Path:
        # 모의 모드는 실제 데이터(직접 입력 자산 등)와 섞이지 않게 별도 DB 사용
        return self.data_dir / ("msa-mock.sqlite3" if self.mock else "msa.sqlite3")

    @property
    def toss_enabled(self) -> bool:
        return bool(self.toss_client_id and self.toss_client_secret.get_secret_value())

    @property
    def upbit_enabled(self) -> bool:
        return bool(self.upbit_access_key and self.upbit_secret_key.get_secret_value())

    @property
    def token_cache_path(self) -> Path:
        # client_id 별로 분리: 키를 바꾸면 이전 키의 토큰을 쓰지 않도록
        import hashlib

        tag = hashlib.sha256(self.toss_client_id.encode()).hexdigest()[:10]
        return self.data_dir / f"toss_token_{tag}.json"

    @property
    def settings_path(self) -> Path:
        return self.data_dir / "settings.json"

    def require_credentials(self) -> None:
        if not self.toss_client_id or not self.toss_client_secret.get_secret_value():
            raise RuntimeError(
                "TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 이 설정되지 않았습니다. .env.example 을 참고하세요."
            )


def load_settings() -> Settings:
    # pydantic-settings 는 빈 문자열을 int 로 바꾸지 못하므로 미리 정리
    import os

    if os.environ.get("TOSS_ACCOUNT_SEQ", None) == "":
        os.environ.pop("TOSS_ACCOUNT_SEQ")
    return Settings()
