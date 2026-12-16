"""선물 수집 잡 연결 테스트 (collector는 모의 함수, 네트워크 호출 없음)."""

from __future__ import annotations

import httpx
import pytest

from dashboard.backend.collectors import binance_futures as bf
from dashboard.backend.jobs import learning_collect as jobs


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


# ---- 수집 잡 ----

def _add_symbol(symbol: str) -> None:
    from dashboard.backend.db.connection import get_db
    with get_db() as conn:
        conn.execute("INSERT INTO learning_symbols(symbol, added_at, backfill_status) VALUES (?, 'x', 'done')", (symbol,))


def _runs(source: str) -> list[dict]:
    from dashboard.backend.db.connection import get_db
    with get_db() as conn:
        rows = conn.execute(
            "SELECT status, reason FROM learning_collection_runs WHERE source=? ORDER BY id", (source,)).fetchall()
    return [{"status": r[0], "reason": r[1]} for r in rows]


def _stub(monkeypatch, **fns):
    async def ok(symbol, now_ms, max_requests):
        return {"saved": 1, "requests": 1, "no_futures": False, "more": False, "reason": None}

    for name in ("collect_candles", "collect_stats", "collect_funding"):
        monkeypatch.setattr(bf, name, fns.get(name, ok))


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def fake(job, err):
        calls.append((job, err))

    monkeypatch.setattr(jobs, "notify_job_failure", fake)
    return calls


@pytest.mark.asyncio
async def test_job_records_three_sources_ok_even_when_simulator_disabled(state_db, sent, monkeypatch):
    _add_symbol("BTCUSDT")
    _stub(monkeypatch)
    await jobs.collect_autosim_data()
    for src in ("binance-futures-1h", "binance-futures-stats", "binance-funding"):
        assert _runs(src) == [{"status": "ok", "reason": None}]
    assert sent == []


@pytest.mark.asyncio
async def test_job_skipped_when_no_futures(state_db, sent, monkeypatch):
    _add_symbol("ABCUSDT")

    async def none(symbol, now_ms, max_requests):
        return {"saved": 0, "requests": 1, "no_futures": True, "more": False, "reason": "선물 없음"}

    _stub(monkeypatch, collect_candles=none, collect_stats=none, collect_funding=none)
    await jobs.collect_autosim_data()
    assert _runs("binance-funding")[-1]["status"] == "skipped"


@pytest.mark.asyncio
async def test_job_rate_limit_stops_source_records_failed_others_unaffected(state_db, sent, monkeypatch):
    _add_symbol("AAAUSDT")
    _add_symbol("BBBUSDT")
    seen: list[str] = []

    async def limited(symbol, now_ms, max_requests):
        seen.append(symbol)
        req = httpx.Request("GET", "https://x/?key=SECRET")
        raise httpx.HTTPStatusError("x", request=req, response=httpx.Response(429, request=req))

    _stub(monkeypatch, collect_stats=limited)
    await jobs.collect_autosim_data()
    assert seen == ["AAAUSDT"]  # 첫 종목에서 429 -> 그 소스는 즉시 중단
    assert _runs("binance-futures-stats") == [{"status": "failed", "reason": "AAAUSDT: HTTPStatusError: HTTP 429"}]
    assert _runs("binance-futures-1h")[-1]["status"] == "ok"
    assert _runs("binance-funding")[-1]["status"] == "ok"
    assert sent == []  # 알림 없음


@pytest.mark.asyncio
async def test_job_shares_request_budget_across_symbols(state_db, sent, monkeypatch):
    for s in ("AAAUSDT", "BBBUSDT", "CCCUSDT"):
        _add_symbol(s)
    calls: list[tuple[str, int]] = []

    async def heavy(symbol, now_ms, max_requests):
        calls.append((symbol, max_requests))
        return {"saved": 1, "requests": max_requests, "no_futures": False, "more": True, "reason": None}

    _stub(monkeypatch, collect_candles=heavy)
    await jobs.collect_autosim_data()
    assert [c[0] for c in calls] == ["AAAUSDT"]  # 첫 종목이 예산을 다 쓰면 나머지는 다음 실행
    assert calls[0][1] == bf.CANDLE_MAX_REQUESTS_PER_RUN


@pytest.mark.asyncio
async def test_1h_job_calls_autosim_collection_without_affecting_spot_record(state_db, sent, monkeypatch):
    called = []

    async def fake_autosim():
        called.append(1)

    monkeypatch.setattr(jobs, "collect_autosim_data", fake_autosim)
    await jobs.collect_learning_1h()
    assert called == [1]
    assert _runs("binance-spot-1h")[-1]["status"] == "ok"
