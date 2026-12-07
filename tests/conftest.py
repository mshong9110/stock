import os

import httpx
import pytest
import respx

from msa.broker.toss.client import TossClient
from msa.broker.toss.ratelimit import RateLimiter

BASE = "https://openapi.tossinvest.com"


async def _nosleep(_):
    return None


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    """개발 PC 의 실제 .env·환경 변수(실제 키)가 테스트에 섞이지 않도록 막습니다."""
    from msa.config import Settings

    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for k in list(os.environ):
        if k.startswith(("TOSS_", "UPBIT_", "MSA_", "ANTHROPIC_", "ECOS_", "MOLIT_")):
            monkeypatch.delenv(k)


@pytest.fixture
def mock():
    with respx.mock(base_url=BASE, assert_all_called=False) as m:
        yield m


@pytest.fixture
def client(tmp_path):
    def make(**kw):
        return TossClient(
            client_id="cid",
            client_secret="secret",
            token_cache_path=tmp_path / "token.json",
            base_url=BASE,
            http=httpx.AsyncClient(base_url=BASE),
            limiter=RateLimiter(sleep=_nosleep),
            sleep=_nosleep,
            **kw,
        )

    return make


def token_route(mock, tokens=("tok1",), expires_in=3600):
    it = iter(tokens)
    return mock.post("/oauth2/token").mock(
        side_effect=lambda req: httpx.Response(200, json={"access_token": next(it), "token_type": "Bearer", "expires_in": expires_in})
    )
