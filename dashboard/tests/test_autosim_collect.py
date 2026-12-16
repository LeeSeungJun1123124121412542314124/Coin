"""선물 수집기·수집 잡 테스트 (HTTP 모의 응답, 네트워크 호출 없음)."""

from __future__ import annotations

import httpx
import pytest

from dashboard.backend.collectors import binance_futures as bf
from dashboard.backend.services.autosim import store

H = 3_600_000
NOW = 100 * H + 123  # 100시간째 정각을 막 지난 시각


@pytest.fixture
def state_db(tmp_path, monkeypatch):
    from dashboard.backend.db import connection
    monkeypatch.setattr(connection, "_DB_PATH", str(tmp_path / "state.db"))
    monkeypatch.setattr(connection, "_conn", None)
    connection.get_connection()
    yield connection
    if connection._conn is not None:
        connection._conn.close()
        connection._conn = None


class Api:
    """요청을 기록하고 경로별 핸들러로 응답하는 모의 서버."""

    def __init__(self, monkeypatch, handler):
        self.calls: list[httpx.Request] = []

        def wrapped(req: httpx.Request) -> httpx.Response:
            self.calls.append(req)
            return handler(req)

        client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr(bf, "_get_client", lambda: client)

    def params(self, i: int = -1) -> dict:
        return dict(self.calls[i].url.params)


def _kline(open_time: int, volume: float = 100.0, taker: float = 50.0) -> list:
    return [open_time, "1", "2", "0.5", "1.5", str(volume), open_time + H - 1, "0", 1, str(taker), "0", "0"]


def _klines_handler(first: int, last: int, taker=50.0):
    """첫 봉~마지막 봉(시간 단위 open_time) 전체를 갖고 있는 서버."""
    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        start, limit = int(p["startTime"]), int(p["limit"])
        rows = [_kline(t * H, taker=taker) for t in range(first, last + 1) if t * H >= start][:limit]
        return httpx.Response(200, json=rows)
    return handler


@pytest.mark.asyncio
async def test_candles_saved_closed_only_and_resume_without_duplicates(state_db, monkeypatch):
    monkeypatch.setattr(bf, "_KLINE_LIMIT", 3)
    api = Api(monkeypatch, _klines_handler(0, 100))  # 100번째 봉(open=100H)은 진행 중
    res = await bf.collect_candles("BTCUSDT", NOW, max_requests=50)
    assert res["saved"] == 100 and not res["more"] and not res["no_futures"]
    assert store.last_time("futures_1h", "BTCUSDT") == 99 * H
    n_calls = len(api.calls)
    again = await bf.collect_candles("BTCUSDT", NOW, max_requests=50)
    assert again["saved"] == 0
    assert api.params()["startTime"] == str(99 * H + 1)  # 마지막 저장 시각부터 이어 받음
    assert len(api.calls) == n_calls + 1
    assert len(store.get_futures_1h("BTCUSDT", 0, NOW)) == 100


@pytest.mark.asyncio
async def test_candle_taker_buy_under_one_percent_is_null(state_db, monkeypatch):
    Api(monkeypatch, _klines_handler(0, 2, taker=0.5))  # 거래량 100의 0.5%
    await bf.collect_candles("BTCUSDT", NOW, max_requests=5)
    rows = store.get_futures_1h("BTCUSDT", 0, NOW)
    assert [r["taker_buy_volume"] for r in rows[:1]] == [None]
    assert rows[0]["volume"] == 100.0


@pytest.mark.asyncio
async def test_candles_request_cap_splits_backfill_over_runs(state_db, monkeypatch):
    monkeypatch.setattr(bf, "_KLINE_LIMIT", 10)
    Api(monkeypatch, _klines_handler(0, 100))
    r1 = await bf.collect_candles("BTCUSDT", NOW, max_requests=3)
    assert r1["requests"] == 3 and r1["saved"] == 30 and r1["more"]
    r2 = await bf.collect_candles("BTCUSDT", NOW, max_requests=50)
    assert not r2["more"] and len(store.get_futures_1h("BTCUSDT", 0, NOW)) == 100


@pytest.mark.asyncio
async def test_no_futures_symbol_returns_empty_with_reason(state_db, monkeypatch):
    Api(monkeypatch, lambda req: httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."}))
    for fn in (bf.collect_candles, bf.collect_stats, bf.collect_funding):
        res = await fn("NOPEUSDT", NOW, 5)
        assert res["no_futures"] and res["saved"] == 0 and res["reason"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 418])
async def test_rate_limit_raises_immediately_without_retry(state_db, monkeypatch, status):
    api = Api(monkeypatch, lambda req: httpx.Response(status, json={"code": -1003}))
    with pytest.raises(httpx.HTTPStatusError):
        await bf.collect_candles("BTCUSDT", NOW, max_requests=50)
    assert len(api.calls) == 1


def _stats_handler(first: int, last: int):
    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        s, e = int(p["startTime"]), int(p["endTime"])
        ts = [t * H for t in range(first, last + 1) if s <= t * H <= e]
        if req.url.path.endswith("openInterestHist"):
            return httpx.Response(200, json=[
                {"symbol": "X", "sumOpenInterest": "10.5", "CMCCirculatingSupply": "1000", "timestamp": t}
                for t in ts])
        return httpx.Response(200, json=[
            {"symbol": "X", "longShortRatio": "1.25", "timestamp": t} for t in ts])
    return handler


@pytest.mark.asyncio
async def test_stats_limited_to_30_days_and_merged(state_db, monkeypatch):
    now = 1000 * H  # 1000시간 = 약 41일
    api = Api(monkeypatch, _stats_handler(0, 1000))
    res = await bf.collect_stats("BTCUSDT", now, max_requests=50)
    starts = [int(r.url.params["startTime"]) for r in api.calls]
    assert min(starts) >= now - 30 * 24 * H
    rows = store.get_futures_stats("BTCUSDT", 0, now)
    assert res["saved"] == len(rows) > 600
    assert rows[0]["open_interest"] == 10.5 and rows[0]["circ_supply"] == 1000.0
    assert rows[0]["top_long_short_ratio"] == 1.25
    assert all(r["ts"] <= now for r in rows)
    n = len(rows)
    await bf.collect_stats("BTCUSDT", now, max_requests=50)
    assert len(store.get_futures_stats("BTCUSDT", 0, now)) == n


@pytest.mark.asyncio
async def test_stats_resume_from_last_saved(state_db, monkeypatch):
    now = 1000 * H
    api = Api(monkeypatch, _stats_handler(0, 1000))
    await bf.collect_stats("BTCUSDT", now, max_requests=50)
    api.calls.clear()
    await bf.collect_stats("BTCUSDT", now + 2 * H, max_requests=50)
    assert {int(r.url.params["startTime"]) for r in api.calls} == {1000 * H + 1}


def _funding_handler(times: list[int]):
    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        rows = [{"symbol": "X", "fundingTime": t, "fundingRate": "0.0001", "markPrice": "1"}
                for t in times if t >= int(p["startTime"])][:int(p["limit"])]
        return httpx.Response(200, json=rows)
    return handler


@pytest.mark.asyncio
async def test_funding_paginates_resumes_and_respects_request_cap(state_db, monkeypatch):
    monkeypatch.setattr(bf, "_FUNDING_LIMIT", 5)
    times = [i * 8 * H + 2 for i in range(23)]
    api = Api(monkeypatch, _funding_handler(times))
    r1 = await bf.collect_funding("BTCUSDT", NOW, max_requests=2)
    assert r1["saved"] == 10 and r1["more"] and r1["requests"] == 2
    r2 = await bf.collect_funding("BTCUSDT", NOW, max_requests=50)
    assert not r2["more"]
    assert [r["funding_time"] for r in store.get_funding("BTCUSDT", 0, 10**15)] == times
    assert api.params(0)["startTime"] == "1"


@pytest.mark.asyncio
async def test_funding_first_request_does_not_use_start_time_zero(state_db, monkeypatch):
    # WHY(외부제약): 바이낸스는 startTime=0을 "없음"으로 보고 가장 최근 행만 돌려준다 — 처음 받을 때는 0이 아닌 값으로 시작해야 전체 이력이 온다
    monkeypatch.setattr(bf, "_FUNDING_LIMIT", 5)
    times = [i * 8 * H + 2 for i in range(23)]
    full = _funding_handler(times)

    def binance_like(req: httpx.Request) -> httpx.Response:
        if int(req.url.params["startTime"]) == 0:
            return httpx.Response(200, json=full(httpx.Request("GET", "http://x", params={"startTime": str(times[-3]), "limit": "5"})).json())
        return full(req)

    Api(monkeypatch, binance_like)
    await bf.collect_funding("BTCUSDT", NOW, max_requests=50)
    assert [r["funding_time"] for r in store.get_funding("BTCUSDT", 0, 10**15)] == times


def test_funding_limit_stays_above_200_so_cap_must_hold():
    # 200건 초과 요청은 5분 100회 한도 — 실행당 요청 상한이 그 한도 안에 있어야 한다
    assert bf.FUNDING_MAX_REQUESTS_PER_RUN <= 100
