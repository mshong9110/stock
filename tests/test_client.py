import json
from urllib.parse import parse_qs

import httpx
import pytest

from msa.broker.toss.errors import TossApiError
from tests.conftest import token_route


async def test_token_issue_form_and_bearer(mock, client):
    tr = token_route(mock)
    pr = mock.get("/api/v1/prices").mock(
        return_value=httpx.Response(200, json={"result": [{"symbol": "005930", "lastPrice": "71000", "currency": "KRW"}]})
    )
    c = client()
    rows = await c.get_prices(["005930"])
    assert rows[0]["lastPrice"] == "71000"
    body = parse_qs(tr.calls[0].request.content.decode())
    assert body == {"grant_type": ["client_credentials"], "client_id": ["cid"], "client_secret": ["secret"]}
    assert pr.calls[0].request.headers["Authorization"] == "Bearer tok1"
    assert pr.calls[0].request.url.params["symbols"] == "005930"


async def test_token_cached_across_clients(mock, client, tmp_path):
    tr = token_route(mock, tokens=("tok1", "tok2"))
    mock.get("/api/v1/prices").mock(return_value=httpx.Response(200, json={"result": []}))
    await client().get_prices(["AAPL"])
    await client().get_prices(["AAPL"])  # 새 프로세스를 흉내: 파일 캐시 재사용
    assert tr.call_count == 1
    assert json.loads((tmp_path / "token.json").read_text())["access_token"] == "tok1"


async def test_expired_token_refreshes_once(mock, client):
    tr = token_route(mock, tokens=("old", "new"))
    pr = mock.get("/api/v1/prices").mock(
        side_effect=[
            httpx.Response(401, json={"error": {"code": "expired-token", "message": ""}}),
            httpx.Response(200, json={"result": []}),
        ]
    )
    await client().get_prices(["AAPL"])
    assert tr.call_count == 2
    assert pr.calls[1].request.headers["Authorization"] == "Bearer new"


async def test_429_retries_get(mock, client):
    token_route(mock)
    pr = mock.get("/api/v1/prices").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {"code": "rate-limit-exceeded"}}),
            httpx.Response(200, json={"result": []}),
        ]
    )
    assert await client().get_prices(["AAPL"]) == []
    assert pr.call_count == 2


async def test_post_not_retried_on_5xx(mock, client):
    token_route(mock)
    orr = mock.post("/api/v1/orders").mock(return_value=httpx.Response(503, json={"error": {"code": "unavailable"}}))
    with pytest.raises(TossApiError) as ei:
        await client(account_seq=1).create_order({"symbol": "005930"})
    assert ei.value.status == 503
    assert orr.call_count == 1  # 중복 주문 방지


async def test_error_shape_parsed(mock, client):
    token_route(mock)
    mock.get("/api/v1/holdings").mock(
        return_value=httpx.Response(
            403, json={"error": {"requestId": "r1", "code": "ip-not-allowed", "message": "허용되지 않은 IP"}}
        )
    )
    with pytest.raises(TossApiError) as ei:
        await client(account_seq=7).get_holdings()
    assert (ei.value.code, ei.value.request_id) == ("ip-not-allowed", "r1")


async def test_account_header(mock, client):
    token_route(mock)
    hr = mock.get("/api/v1/holdings").mock(return_value=httpx.Response(200, json={"result": {"items": []}}))
    await client(account_seq=42).get_holdings()
    assert hr.calls[0].request.headers["X-Tossinvest-Account"] == "42"
