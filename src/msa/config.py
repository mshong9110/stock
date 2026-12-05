"""환경 변수(.env) 기반 설정."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr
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

    web_host: str = Field(default="127.0.0.1", alias="MSA_WEB_HOST")
    web_port: int = Field(default=8765, alias="MSA_WEB_PORT")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "msa.sqlite3"

    @property
    def token_cache_path(self) -> Path:
        return self.data_dir / "toss_token.json"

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
