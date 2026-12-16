"""시뮬레이터 API (스펙 12절, AC-10): 인증, 응답 구조, 오류 코드, 과거 검증 시작·409, 규칙 비교."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from autosim_world import H, T0, seed_world, use_db
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from dashboard.backend.api import autosim_routes
from dashboard.backend.api.learning_routes import router
from dashboard.backend.db import connection
from dashboard.backend.db.connection import get_db
from dashboard.backend.middleware.auth import create_token, require_auth
from dashboard.backend.services.autosim import backtest, engine, store
from dashboard.backend.services.autosim.stats import compute_stats

BASE = "/api/learning/autosim"
HOURS = 72


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """합성 시장으로 자동 실행 72시간을 돌려 둔 DB 파일. 읽기 테스트가 함께 쓴다."""
    mp = pytest.MonkeyPatch()
    path = tmp_path_factory.mktemp("api") / "built.db"
    use_db(connection, mp, path)
    seed_world()
    engine.run_autosim(T0 + 30 * 60_000)
    engine.run_autosim(T0 + HOURS * H + 600_000)
    connection._conn.close()
    connection._conn = None
    mp.undo()
    return path


def _app(auth: bool) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api", dependencies=[Depends(require_auth)] if auth else [])
    return TestClient(app)


@pytest.fixture
def client(built, monkeypatch):
    use_db(connection, monkeypatch, built)
    yield _app(False)
    connection._conn.close()
    connection._conn = None


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """쓰는 테스트용 새 DB(합성 시장, 엔진은 돌리지 않음)."""
    use_db(connection, monkeypatch, tmp_path / "fresh.db")
    seed_world()
    yield _app(False)
    connection._conn.close()
    connection._conn = None


def _fake_now(monkeypatch, now_ms: int) -> None:
    """합성 시장의 시각에 맞춰 API와 과거 검증이 보는 '지금'을 옮긴다."""
    clock = SimpleNamespace(time=lambda: now_ms / 1000, monotonic=time.monotonic)
    monkeypatch.setattr(autosim_routes, "time", clock)
    monkeypatch.setattr(backtest, "time", clock)


def _live(ruleset="1.0") -> int:
    return store.find_live_run_id(ruleset)


# ---- 인증 ----

@pytest.mark.parametrize("method,path", [
    ("get", "/status"), ("get", "/analyses"), ("get", "/positions"), ("get", "/positions/1"), ("get", "/stats"),
    ("get", "/backtests"), ("get", "/backtests/1"), ("get", "/comparison"), ("post", "/backtests")])
def test_every_route_requires_auth(fresh, method, path):
    c = _app(True)
    assert getattr(c, method)(BASE + path).status_code == 401
    ok = getattr(c, method)(BASE + path, headers={"Authorization": f"Bearer {create_token({'type': 'user'})}"})
    assert ok.status_code != 401


# ---- status ----

def test_status_has_both_rulesets_equity_and_symbol_exclusions(client):
    with get_db() as conn:
        conn.execute("INSERT INTO learning_symbols(symbol, added_at, backfill_status) VALUES ('NEWUSDT','x','pending')")
        conn.execute("INSERT INTO learning_symbols(symbol, added_at, backfill_status) VALUES ('NOFUTUSDT','x','done')")
    s = client.get(BASE + "/status").json()
    assert s["enabled"] is True and s["start_equity"] == 10_000
    assert set(s["rulesets"]) == {"1.0", "1.1"}
    r = s["rulesets"]["1.0"]
    pnls = store.realized_pnls(_live("1.0"))
    assert r["run_id"] == _live("1.0") and r["active"] is True
    assert r["realized_pnl"] == pytest.approx(sum(pnls)) and r["equity"] == pytest.approx(10_000 + sum(pnls))
    assert r["closed_positions"] == len(pnls)
    assert r["open_positions"] == len(store.list_positions(_live("1.0"), "open"))
    assert r["clock"] == T0 + HOURS * H
    assert s["symbols"]["eligible"] == ["AAAUSDT", "BBBUSDT"]
    assert {(e["symbol"], e["reason"]) for e in s["symbols"]["excluded"]} == {
        ("NEWUSDT", "backfill_pending"), ("NOFUTUSDT", "no_futures")}
    assert s["settings"]["sizing_mode"] == "risk_fixed"
    assert s["last_job"] is None


def test_status_before_any_run_is_empty_not_error(fresh):
    s = fresh.get(BASE + "/status").json()
    assert s["rulesets"]["1.1"] == {"run_id": None, "active": False, "analyze_from": None, "clock": None, "equity": 10_000,
                                    "realized_pnl": 0, "open_positions": 0, "closed_positions": 0, "margin_in_use": 0}
    assert store.list_runs("live") == []  # 조회가 실행 행을 만들지 않는다


# ---- positions ----

def test_positions_list_has_no_state_and_filters(client):
    body = client.get(BASE + "/positions", params={"ruleset": "1.0", "limit": 1000}).json()
    rows = body["items"]
    assert body["total"] == len(store.list_positions(_live("1.0"))) == len(rows) and rows
    assert all("state" not in r for r in rows)
    first = rows[0]
    assert {"id", "symbol", "interval", "side", "status", "verdict", "total", "r_net", "pnl_net", "flags", "opened_at"} <= set(first)
    for r in rows:
        stored = store.get_position(r["id"])
        assert r["pnl_net"] == pytest.approx(stored["gross_pnl"] - stored["fees"] + stored["funding"])
    only_open = client.get(BASE + "/positions", params={"status": "open"}).json()
    assert {r["status"] for r in only_open["items"]} <= {"open"}
    assert only_open["total"] == len(store.list_positions(_live("1.0"), "open"))
    assert len(client.get(BASE + "/positions", params={"limit": 2}).json()["items"]) <= 2
    by_run = client.get(BASE + "/positions", params={"run_id": _live("1.1")}).json()
    assert by_run["total"] == len(store.list_positions(_live("1.1")))


@pytest.mark.parametrize("params", [{"ruleset": "9.9"}, {"status": "weird"}, {"limit": 0}, {"limit": 5000}])
def test_positions_bad_values_are_400(client, params):
    r = client.get(BASE + "/positions", params=params)
    assert r.status_code == 400 and r.json()["detail"]


def test_positions_unknown_run_is_404(client):
    assert client.get(BASE + "/positions", params={"run_id": 99999}).status_code == 404


def test_position_detail_joins_analysis_and_events_without_state(client):
    row = client.get(BASE + "/positions", params={"status": "closed"}).json()["items"][0]
    d = client.get(f"{BASE}/positions/{row['id']}").json()
    assert d["position"]["id"] == row["id"] and "state" not in d["position"]
    a = d["analysis"]
    assert set(a["scores"]) == {"htf_ltf", "onchain", "vpa", "ict", "wyckoff", "safety"}
    assert set(a["signals"]) == set(a["scores"]) and a["plan"]["stop"] and "missing" in a
    kinds = [e["kind"] for e in d["events"]]
    assert kinds[0] == "entry_a" and len(kinds) >= 2
    assert d["position"]["pnl_net"] == pytest.approx(sum(e["pnl"] - e["fee"] for e in d["events"]), abs=1e-6)


def test_position_detail_404(client):
    assert client.get(BASE + "/positions/987654").status_code == 404


# ---- analyses ----

def test_analyses_list_filters_limit_and_links_positions(client):
    rows = client.get(BASE + "/analyses", params={"limit": 500}).json()["items"]
    assert rows and all("signals" not in r and "plan" not in r for r in rows)
    assert [r["bar_open_time"] for r in rows] == sorted((r["bar_open_time"] for r in rows), reverse=True)
    assert {r["skip_reason"] for r in rows} - {None} <= {"no_stop", "low_rr", "position_open", "no_margin", "insufficient_bars"}
    with_pos = [r for r in rows if r["position_id"] is not None]
    assert with_pos and all(client.get(f"{BASE}/positions/{r['position_id']}").status_code == 200 for r in with_pos[:3])
    f = client.get(BASE + "/analyses", params={"symbol": "aaausdt", "interval": "4h", "limit": 500}).json()["items"]
    assert f and {(r["symbol"], r["interval"]) for r in f} == {("AAAUSDT", "4h")}
    assert len(client.get(BASE + "/analyses", params={"limit": 3}).json()["items"]) == 3


@pytest.mark.parametrize("params", [{"interval": "5m"}, {"limit": 0}, {"limit": 1001}, {"ruleset": "2.0"}])
def test_analyses_bad_values_are_400(client, params):
    assert client.get(BASE + "/analyses", params=params).status_code == 400


# ---- stats ----

def test_live_stats_match_the_stats_function_on_the_same_trades(client):
    got = client.get(BASE + "/stats", params={"ruleset": "1.1"}).json()
    assert got["run_id"] == _live("1.1") and got["kind"] == "live"
    closed = [p for p in store.list_positions(_live("1.1")) if p["status"] == "closed"]
    assert got["stats"]["overall"]["n"] == len(closed) > 0
    assert got["stats"]["overall"]["avg_r"] == pytest.approx(sum(p["r_net"] for p in closed) / len(closed))
    assert "baselines" not in got["stats"]


def test_stats_of_a_backtest_run_returns_its_stored_stats(fresh):
    run_id = backtest.run_backtest({"symbols": ["AAAUSDT"], "ranges": {"1d": 30 * 86_400_000}, "end_ms": T0 + 20 * H})
    got = fresh.get(BASE + "/stats", params={"run_id": run_id}).json()
    assert got["kind"] == "backtest" and got["stats"] == store.get_run(run_id)["summary"]["stats"]
    assert "baselines" in got["stats"]


def test_stats_unknown_run_404_and_bad_ruleset_400(client):
    assert client.get(BASE + "/stats", params={"run_id": 4242}).status_code == 404
    assert client.get(BASE + "/stats", params={"ruleset": "x"}).status_code == 400


# ---- comparison ----

def test_comparison_before_criteria_has_no_diff(client, monkeypatch):
    _fake_now(monkeypatch, T0 + HOURS * H)
    c = client.get(BASE + "/comparison").json()
    assert c["ready"] is False and c["diff"] is None and c["ci95"] is None
    assert c["weeks"] == 0 and c["remaining_weeks"] == 8  # 첫 분석(T0)부터 3일
    closed = {v: sum(p["status"] == "closed" for p in store.list_positions(_live(v))) for v in ("1.0", "1.1")}
    assert c["trades"] == closed and c["started_at"] == T0  # 첫 분석 봉 시각


def test_comparison_without_runs_is_not_started(fresh):
    c = fresh.get(BASE + "/comparison").json()
    assert c["started_at"] is None and c["weeks"] == 0 and c["ready"] is False


# ---- backtests ----

def _start(client, **body):
    return client.post(BASE + "/backtests", json={"symbols": ["AAAUSDT"], "intervals": ["1d"], "days": 30, **body})


@pytest.mark.parametrize("body,why", [
    ({"symbols": []}, "종목 없음"),
    ({"symbols": ["ZZZUSDT"]}, "추적하지 않는 종목"),
    ({"intervals": ["5m"]}, "잘못된 봉"),
    ({"intervals": []}, "봉 없음"),
    ({"days": 0}, "기간"),
    ({"days": 99999}, "기간"),
    ({"ruleset": "3.0"}, "규칙"),
    ({"settings": {"risk_pct": 99}}, "진입 금액 범위"),
])
def test_backtest_start_bad_values_are_400(fresh, body, why):
    r = _start(fresh, **body)
    assert r.status_code == 400, why
    assert r.json()["detail"]
    assert store.list_runs("backtest") == []


def test_backtest_start_runs_in_background_and_result_is_readable(fresh, monkeypatch):
    _fake_now(monkeypatch, T0 + 20 * H)
    r = _start(fresh, ruleset="1.1", settings={"risk_pct": 2})
    assert r.status_code == 202 and r.json()["status"] == "running"
    run_id = r.json()["run_id"]
    for t in [t for t in threading.enumerate() if t.name.startswith("autosim-backtest-")]:
        t.join(120)
    d = fresh.get(f"{BASE}/backtests/{run_id}").json()
    assert d["status"] == "done" and d["progress"]["done"] == d["progress"]["total"] > 0
    assert d["params"]["ruleset"] == "1.1" and d["params"]["settings"]["risk_pct"] == 2
    assert "overall" in d["summary"]["stats"] and "baselines" in d["summary"]["stats"]
    items = fresh.get(BASE + "/backtests").json()["items"]
    assert [i["run_id"] for i in items] == [run_id]  # 기준선 하위 실행은 목록에 나오지 않는다
    assert items[0]["symbols"] == ["AAAUSDT"] and items[0]["status"] == "done" and items[0]["overall"]["n"] >= 0


def test_backtest_start_while_one_is_running_is_409(fresh):
    running = store.create_run("backtest", {"variant": "signal", "symbols": ["AAAUSDT"], "ruleset": "1.0"})
    backtest._progress[running] = {"status": "running", "done": 1, "total": 10, "error": None}
    try:
        r = _start(fresh)
        assert r.status_code == 409 and r.json()["detail"]
        assert len(store.list_runs("backtest")) == 1
    finally:
        backtest._progress.pop(running)


def test_interrupted_backtest_is_shown_as_stopped(fresh):
    stale = store.create_run("backtest", {"variant": "signal", "symbols": ["AAAUSDT"], "ruleset": "1.0"})  # 진행 기록 없이 running
    assert fresh.get(f"{BASE}/backtests/{stale}").json()["status"] == "interrupted"
    assert fresh.get(BASE + "/backtests").json()["items"][0]["status"] == "interrupted"
    assert _start(fresh).status_code == 202  # 끊긴 실행은 새 실행을 막지 않는다
    for t in [t for t in threading.enumerate() if t.name.startswith("autosim-backtest-")]:
        t.join(120)


def test_backtest_detail_404_for_missing_and_live_runs(client):
    assert client.get(BASE + "/backtests/987654").status_code == 404
    assert client.get(f"{BASE}/backtests/{_live('1.0')}").status_code == 404


def test_backtest_list_shows_default_ruleset_for_runs_saved_before_rulesets(fresh):
    store.create_run("backtest", {"variant": "signal", "symbols": ["AAAUSDT"]})  # ruleset 키가 없던 시절의 실행
    assert fresh.get(BASE + "/backtests").json()["items"][0]["ruleset"] == "1.0"
