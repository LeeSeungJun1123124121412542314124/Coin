"""autosim_* 테이블과 store 읽기·쓰기 테스트 (임시 DB)."""

from __future__ import annotations

import pytest

from dashboard.backend.services.autosim import store

TABLES = (
    "autosim_runs", "autosim_analyses", "autosim_positions", "autosim_events",
    "autosim_futures_1h", "autosim_futures_stats", "autosim_funding",
)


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


def _analysis(run_id: int, bar: int = 1000, **kw) -> dict:
    base = {
        "run_id": run_id, "symbol": "BTCUSDT", "interval": "1h", "bar_open_time": bar,
        "ruleset": "1.0", "scores": {"htf_ltf": 60}, "signals": {"htf_ltf": []}, "missing": [],
        "wavg": 60.0, "total": 58.5, "side": "LONG", "plan": {"sl": 90.0}, "skip_reason": None,
    }
    base.update(kw)
    return base


def _position(**kw) -> dict:
    base = {
        "symbol": "BTCUSDT", "interval": "1h", "side": "LONG", "status": "open",
        "plan_qty": 2.0, "leverage": 3, "margin": 100.0, "liq_price": 70.0,
        "opened_at": 1000, "last_bar_time": 1000,
        "state": {"b_filled": False, "sl": 90.0}, "flags": [],
    }
    base.update(kw)
    return base


def _event(kind="entry_a", ts=1000) -> dict:
    return {"kind": kind, "ts": ts, "price": 100.0, "qty": 0.6, "fee": 0.03, "pnl": 0.0}


def test_tables_created_without_sim_prefix(state_db) -> None:
    names = {r[0] for r in state_db.get_connection().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(TABLES) <= names
    assert not any(n.startswith("sim_") for n in names)


def test_live_run_is_single_row(state_db) -> None:
    assert store.get_live_run_id("1.0") == store.get_live_run_id("1.0")
    assert store.get_run(store.get_live_run_id("1.0"))["kind"] == "live"


def test_live_run_is_one_row_per_ruleset(state_db) -> None:
    ids = {rs: store.get_live_run_id(rs) for rs in ("1.0", "1.1")}
    assert len(set(ids.values())) == 2
    assert ids == {rs: store.get_live_run_id(rs) for rs in ("1.0", "1.1")}
    assert all(store.get_run(i)["params"]["ruleset"] == rs for rs, i in ids.items())


def test_run_create_and_update(state_db) -> None:
    rid = store.create_run("backtest", {"interval": "1h"})
    store.update_run(rid, status="done", summary={"n": 3})
    run = store.get_run(rid)
    assert run["params"] == {"interval": "1h"} and run["status"] == "done" and run["summary"] == {"n": 3}


def test_save_analysis_with_position_atomic_and_idempotent(state_db) -> None:
    rid = store.get_live_run_id("1.0")
    first = store.save_analysis(_analysis(rid), _position(), [_event()])
    assert first["created"] and first["position_id"]
    again = store.save_analysis(_analysis(rid), _position(), [_event()])
    assert not again["created"] and again["analysis_id"] == first["analysis_id"]
    assert len(store.list_positions(run_id=rid)) == 1
    assert len(store.list_events(first["position_id"])) == 1
    a = store.get_analysis(rid, "BTCUSDT", "1h", 1000)
    assert a["scores"] == {"htf_ltf": 60} and a["plan"] == {"sl": 90.0} and a["total"] == 58.5


def test_failed_position_write_rolls_back_analysis(state_db) -> None:
    rid = store.get_live_run_id("1.0")
    with pytest.raises(Exception):
        store.save_analysis(_analysis(rid), _position(side="BAD"), [_event()])
    assert store.get_analysis(rid, "BTCUSDT", "1h", 1000) is None


def test_analysis_without_position(state_db) -> None:
    rid = store.get_live_run_id("1.0")
    res = store.save_analysis(_analysis(rid, side="NEUTRAL", skip_reason="low_rr"), None, [])
    assert res["position_id"] is None
    assert store.last_analyzed_bar(rid, "BTCUSDT", "1h") == 1000
    assert store.last_analyzed_bar(rid, "ETHUSDT", "1h") is None


def test_position_state_roundtrip_and_update(state_db) -> None:
    rid = store.get_live_run_id("1.0")
    pid = store.save_analysis(_analysis(rid), _position(), [_event()])["position_id"]
    p = store.get_position(pid)
    assert p["state"] == {"b_filled": False, "sl": 90.0} and p["flags"] == []
    store.update_position(
        pid, {"last_bar_time": 4600, "state": {"b_filled": True, "sl": 100.0}, "flags": ["ambiguous"]},
        [_event("entry_b", 2000), _event("entry_b", 2000)],  # 같은 사건 두 번 -> 한 행
    )
    p = store.get_position(pid)
    assert p["last_bar_time"] == 4600 and p["state"]["b_filled"] and p["flags"] == ["ambiguous"]
    assert [e["kind"] for e in store.list_events(pid)] == ["entry_a", "entry_b"]
    assert store.list_positions(run_id=rid, status="open")[0]["id"] == pid
    assert store.list_positions(run_id=rid, status="closed") == []


def test_list_analyses_filters_and_limit(state_db) -> None:
    rid = store.get_live_run_id("1.0")
    for bar in (1000, 2000, 3000):
        store.save_analysis(_analysis(rid, bar), None, [])
    store.save_analysis(_analysis(rid, 1000, symbol="ETHUSDT"), None, [])
    rows = store.list_analyses(run_id=rid, symbol="BTCUSDT", limit=2)
    assert [r["bar_open_time"] for r in rows] == [3000, 2000]


def test_futures_range_reads(state_db) -> None:
    store.save_futures_1h("BTCUSDT", [(1000, 5.0, 2.0), (2000, 6.0, None), (3000, 7.0, 3.0)])
    store.save_futures_1h("BTCUSDT", [(1000, 5.0, 2.0)])  # 재저장해도 행 수 불변
    assert [r["open_time"] for r in store.get_futures_1h("BTCUSDT", 1000, 2000)] == [1000, 2000]
    assert store.get_futures_1h("BTCUSDT", 0, 5000)[1]["taker_buy_volume"] is None
    store.save_futures_stats("BTCUSDT", [(1000, 10.0, 99.0, None), (2000, 11.0, 99.0, 1.5)])
    assert [r["ts"] for r in store.get_futures_stats("BTCUSDT", 0, 1500)] == [1000]
    store.save_funding("BTCUSDT", [(1000, 0.0001), (2000, -0.0002)])
    assert store.get_funding("BTCUSDT", 1500, 3000) == [{"funding_time": 2000, "rate": -0.0002}]
