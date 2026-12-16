"""실행 엔진 (AC-8의 (a)(b)(c), 꺼짐·롤백·자료 대기·다시 켜기). 합성 시장을 임시 DB에 채워 돌린다."""

from __future__ import annotations

import pytest
from autosim_world import D, H, T0, seed_world, snapshot, use_db

from dashboard.backend.db import connection
from dashboard.backend.db.connection import get_db
from dashboard.backend.services.autosim import backtest, engine, store
from dashboard.backend.services.autosim import constants as C
from dashboard.backend.services.learning_settings import get_settings, update_settings
from dashboard.backend.services.learning_symbols import remove_symbol

HOURS = 72  # 세 번의 00시(1d)와 4h 마감을 지난다
OFFSET = 600_000  # 정각 10분 뒤에 부른다


@pytest.fixture
def world(tmp_path, monkeypatch):
    use_db(connection, monkeypatch, tmp_path / "a.db")
    yield lambda name="b": use_db(connection, monkeypatch, tmp_path / f"{name}.db")
    if connection._conn is not None:
        connection._conn.close()
        connection._conn = None


def _enable_at_t0() -> None:
    assert engine.run_autosim(T0 + 30 * 60_000)["processed"] == 0  # 켠 시각 = T0 + 30분, 시계 = T0


def _live_id() -> int:
    return store.get_live_run_id()


def _count(table: str) -> int:
    with get_db() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_hourly_catch_up_and_repeat_give_same_positions(world):
    seed_world()
    _enable_at_t0()
    for k in range(1, HOURS + 1):
        r = engine.run_autosim(T0 + k * H + OFFSET)
        assert r["status"] == "ok" and r["processed"] == 1
        assert engine.run_autosim(T0 + k * H + OFFSET)["processed"] == 0  # (c) 같은 시각 두 번
    hourly = snapshot(_live_id())
    assert len(hourly["positions"]) >= 3  # 비교가 의미 있으려면 포지션이 있어야 한다

    world("catch_up")
    seed_world()
    _enable_at_t0()
    r = engine.run_autosim(T0 + HOURS * H + OFFSET)  # (b) 한 번에 따라잡기
    assert r["processed"] == HOURS
    assert snapshot(_live_id()) == hourly


def test_every_position_has_its_fill_events_stored(world):
    seed_world()
    _enable_at_t0()
    engine.run_autosim(T0 + HOURS * H + OFFSET)
    positions = store.list_positions(_live_id())
    assert positions
    for p in positions:
        kinds = [e["kind"] for e in store.list_events(p["id"])]
        assert kinds[0] == "entry_a", (p["id"], kinds)
        if p["status"] == "closed":
            assert {"stop", "breakeven", "liquidation", "expired", "tp1", "tp2"} & set(kinds), (p["id"], kinds)


def test_skipped_hours_in_the_middle_catch_up_identically(world):
    seed_world()
    _enable_at_t0()
    for now in (T0 + 5 * H, T0 + 30 * H, T0 + 31 * H, T0 + 60 * H, T0 + HOURS * H):
        engine.run_autosim(now + OFFSET)
    uneven = snapshot(_live_id())
    world("once")
    seed_world()
    _enable_at_t0()
    engine.run_autosim(T0 + HOURS * H + OFFSET)
    assert snapshot(_live_id()) == uneven


def test_disabled_creates_nothing(world):
    seed_world(enabled=False)
    r = engine.run_autosim(T0 + HOURS * H)
    assert r["status"] == "disabled"
    assert all(_count(t) == 0 for t in ("autosim_runs", "autosim_analyses", "autosim_positions", "autosim_events"))


def test_analysis_rows_and_equity_after_run(world):
    seed_world()
    _enable_at_t0()
    engine.run_autosim(T0 + HOURS * H + OFFSET)
    rows = store.list_analyses(_live_id(), limit=1000)
    assert {(r["symbol"], r["interval"]) for r in rows} == {(s, i) for s in ("AAAUSDT", "BBBUSDT") for i in ("1h", "4h", "1d")}
    # 첫 분석은 켠 시각(T0+30분) 뒤 첫 정각의 1시간봉
    assert min(r["bar_open_time"] for r in rows) == T0
    assert {r["skip_reason"] for r in rows} <= {None, "no_stop", "low_rr", "position_open", "no_margin"}
    assert all(r["ruleset"] == C.RULESET_VERSION and r["scores"] is not None for r in rows)
    run = store.get_run(_live_id())
    assert run["params"]["clock"] == T0 + HOURS * H


def test_exception_in_one_hour_rolls_back_the_whole_hour(world, monkeypatch):
    seed_world()
    _enable_at_t0()
    engine.run_autosim(T0 + 20 * H + OFFSET)
    before = (_count("autosim_analyses"), _count("autosim_positions"), store.get_run(_live_id())["params"]["clock"])

    calls = {"n": 0}
    real = store._save_analysis

    def boom(conn, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:  # 한 시각의 두 번째 분석 저장에서 실패(첫 분석은 같은 트랜잭션에서 이미 들어갔다)
            raise RuntimeError("저장 실패")
        return real(conn, *a, **kw)

    monkeypatch.setattr(store, "_save_analysis", boom)
    with pytest.raises(RuntimeError):
        engine.run_autosim(T0 + 21 * H + OFFSET)
    assert (_count("autosim_analyses"), _count("autosim_positions"), store.get_run(_live_id())["params"]["clock"]) == before

    monkeypatch.setattr(store, "_save_analysis", real)
    engine.run_autosim(T0 + HOURS * H + OFFSET)
    resumed = snapshot(_live_id())
    world("clean")
    seed_world()
    _enable_at_t0()
    engine.run_autosim(T0 + HOURS * H + OFFSET)
    assert snapshot(_live_id()) == resumed


def test_exception_during_calculation_leaves_clock_untouched(world, monkeypatch):
    seed_world()
    _enable_at_t0()
    engine.run_autosim(T0 + 10 * H + OFFSET)
    clock = store.get_run(_live_id())["params"]["clock"]
    n = _count("autosim_analyses")
    monkeypatch.setattr(engine, "analyze", lambda *a, **kw: (_ for _ in ()).throw(ValueError("계산 실패")))
    with pytest.raises(ValueError):
        engine.run_autosim(T0 + 11 * H + OFFSET)
    assert store.get_run(_live_id())["params"]["clock"] == clock and _count("autosim_analyses") == n


def test_late_daily_bar_stops_then_resumes(world):
    markets = seed_world()
    day = T0 // D * D + D  # T0 다음 00시
    with get_db() as conn:  # 그 00시에 마감되는 일봉과 그 뒤 일봉이 아직 수집되지 않음(더 늦은 봉이 없는 '늦은' 봉)
        conn.execute("DELETE FROM learning_candles WHERE symbol='AAAUSDT' AND interval='1d' AND open_time>=?", (day - D,))
    _enable_at_t0()
    r = engine.run_autosim(T0 + HOURS * H + OFFSET)
    assert r["status"] == "stalled" and r["stalled_at"] == day and r["clock"] == day - H
    late = [b for b in markets["AAAUSDT"]["candles"]["1d"] if day - D <= b["open_time"] <= T0 + HOURS * H]
    with get_db() as conn:
        conn.executemany("INSERT INTO learning_candles VALUES ('AAAUSDT', '1d', ?, ?, ?, ?, ?, ?)",
                         [(b["open_time"], b["open"], b["high"], b["low"], b["close"], b["volume"]) for b in late])
    r = engine.run_autosim(T0 + HOURS * H + OFFSET)
    assert r["status"] == "ok" and r["clock"] == T0 + HOURS * H
    resumed = snapshot(_live_id())
    world("full")
    seed_world()
    _enable_at_t0()
    engine.run_autosim(T0 + HOURS * H + OFFSET)
    assert snapshot(_live_id()) == resumed


def test_permanent_hole_in_spot_bars_skips_only_that_symbol_at_that_t_and_matches_backtest(world):
    seed_world()
    t_hole = T0 + 8 * H
    hole = {"symbol": "AAAUSDT", "interval": "4h", "open": t_hole - 4 * H}

    def punch() -> None:
        with get_db() as conn:  # 같은 종목·같은 간격의 더 늦은 봉은 저장돼 있는 빠진 봉
            conn.execute("DELETE FROM learning_candles WHERE symbol=? AND interval=? AND open_time=?", tuple(hole.values()))

    punch()
    _enable_at_t0()
    r = engine.run_autosim(T0 + HOURS * H + OFFSET)
    assert r["status"] == "ok" and r["clock"] == T0 + HOURS * H and r["processed"] == HOURS
    seen = {(a["symbol"], a["interval"], a["bar_open_time"]) for a in store.list_analyses(_live_id(), limit=5000)}
    assert ("AAAUSDT", "1h", t_hole - H) not in seen and ("AAAUSDT", "4h", t_hole - 4 * H) not in seen  # 그 T의 AAA 분석만 없다
    assert ("BBBUSDT", "1h", t_hole - H) in seen and ("BBBUSDT", "4h", t_hole - 4 * H) in seen
    assert ("AAAUSDT", "1h", t_hole) in seen  # 다음 T부터는 정상
    live = snapshot(_live_id())

    world("backtest")
    seed_world()
    punch()
    window = (HOURS - 1) * H
    run_id = backtest.run_backtest({
        "symbols": ["AAAUSDT", "BBBUSDT"], "end_ms": T0 + HOURS * H, "ranges": {"1h": window, "4h": window, "1d": window},
        "settings": get_settings()["autosim"]})
    assert snapshot(run_id) == live


# ---------------------------------------------------------------- 추적 목록에서 빠진 종목 (스펙 9절)

def _run_until_open(symbol: str) -> None:
    for k in range(1, HOURS // 2):
        engine.run_autosim(T0 + k * H + OFFSET)
        if any(p["symbol"] == symbol for p in store.list_positions(_live_id(), "open")):
            return
    pytest.fail(f"{symbol} 열린 포지션이 생기지 않음")


def test_untracked_symbol_position_is_closed_at_last_close_and_other_symbols_continue(world):
    seed_world()
    _enable_at_t0()
    _run_until_open("AAAUSDT")
    before = next(p for p in store.list_positions(_live_id(), "open") if p["symbol"] == "AAAUSDT")
    clock = store.get_run(_live_id())["params"]["clock"]
    last_close = before["state"]["last_close"]
    n_bbb = len(store.list_analyses(_live_id(), "BBBUSDT", limit=5000))
    remove_symbol("AAAUSDT")
    with get_db() as conn:  # 빠진 종목은 새 봉이 더 들어오지 않는다
        conn.execute("DELETE FROM learning_candles WHERE symbol='AAAUSDT' AND open_time>=?", (clock,))
        conn.execute("DELETE FROM autosim_futures_1h WHERE symbol='AAAUSDT' AND open_time>=?", (clock,))
    r = engine.run_autosim(T0 + HOURS * H + OFFSET)
    assert r["status"] == "ok" and r["clock"] == T0 + HOURS * H

    after = store.get_position(before["id"])
    assert after["status"] == "closed" and after["closed_at"] == clock + H
    assert "untracked" in after["flags"] and after["verdict"] in ("expired", "hit")
    exit_event = store.list_events(before["id"])[-1]
    assert exit_event["kind"] == "expired" and exit_event["ts"] == clock + H and exit_event["price"] == last_close
    assert len(store.list_analyses(_live_id(), "BBBUSDT", limit=5000)) > n_bbb  # 다른 종목은 정상 진행
    assert not [a for a in store.list_analyses(_live_id(), "AAAUSDT", limit=5000) if a["bar_open_time"] >= clock]


def test_symbol_still_listed_but_backfilling_is_not_untracked(world):
    seed_world()
    _enable_at_t0()
    _run_until_open("AAAUSDT")
    before = next(p for p in store.list_positions(_live_id(), "open") if p["symbol"] == "AAAUSDT")
    with get_db() as conn:
        conn.execute("UPDATE learning_symbols SET backfill_status='running' WHERE symbol='AAAUSDT'")
    r = engine.run_autosim(T0 + HOURS * H + OFFSET)
    assert r["status"] == "ok"
    assert all("untracked" not in p["flags"] for p in store.list_positions(_live_id(), symbol="AAAUSDT"))
    assert store.get_position(before["id"])["last_bar_time"] > before["last_bar_time"]  # 계속 추적된다


def test_missing_futures_wait_only_within_six_hours(world):
    seed_world()
    t = T0 + 3 * H
    with get_db() as conn:  # t에 필요한 선물 1시간 행이 없다
        conn.execute("DELETE FROM autosim_futures_1h WHERE symbol='AAAUSDT' AND open_time=?", (t - H,))
    _enable_at_t0()
    r = engine.run_autosim(t + OFFSET)
    assert r["status"] == "stalled" and r["stalled_at"] == t
    r = engine.run_autosim(t + 7 * H)  # 6시간 넘게 지나면 선물 없이(missing) 진행
    assert r["status"] == "ok" and r["clock"] == t + 7 * H
    assert any(a["bar_open_time"] == t - H and a["symbol"] == "AAAUSDT" and "onchain.zcf20" in (a["missing"] or [])
               for a in store.list_analyses(_live_id(), "AAAUSDT", "1h", limit=1000))


def test_reenable_tracks_gap_but_analyzes_only_after_new_start(world):
    seed_world()
    _enable_at_t0()
    engine.run_autosim(T0 + 24 * H + OFFSET)
    update_settings({"autosim": {"enabled": False}})
    assert engine.run_autosim(T0 + 40 * H)["status"] == "disabled"
    assert store.get_run(_live_id())["params"]["active"] is False
    update_settings({"autosim": {"enabled": True}})
    again = T0 + 60 * H + 30 * 60_000
    engine.run_autosim(again)
    spans = {i: C.INTERVAL_MS[i] for i in ("1h", "4h", "1d")}
    closes = [a["bar_open_time"] + spans[a["interval"]] for a in store.list_analyses(_live_id(), limit=2000)]
    assert all(c <= T0 + 24 * H or c > again for c in closes)  # 꺼져 있던 동안(그 사이)은 분석 없음
    assert store.get_run(_live_id())["params"]["clock"] == T0 + 60 * H
    for p in store.list_positions(_live_id(), "open"):  # 열린 포지션은 틈의 봉까지 따라잡았다
        assert p["last_bar_time"] == T0 + 60 * H - H


# ---------------------------------------------------------------- 반복 함수 단위

def _fake_analyze(side="LONG"):
    plan = {"side": side, "atr": 1.0, "entry_a": 100.0, "entry_b": None, "weight_a": 1.0, "weight_b": 0.0,
            "avg_entry": 100.0, "stop": 97.0, "risk": 3.0, "tp1": 106.0, "tp2": None, "risk_free": 103.0, "rr": 2.0}

    def fake(interval, t, candles, futures, force_side=None, ctx=None):
        return {"interval": interval, "bar_open_time": t - C.INTERVAL_MS[interval], "t": t, "ruleset": "x",
                "perspectives": None, "scores": None, "wavg": None, "pull": None, "total": None,
                "side": side, "plan": plan, "skip_reason": None}
    return fake


def _empty(symbol, hours=()):
    return engine.SymbolData(symbol, {"1h": list(hours), "4h": [], "1d": [], "1w": []}, [], [], [])


def test_position_open_and_no_margin_are_recorded(monkeypatch):
    monkeypatch.setattr(engine, "analyze", _fake_analyze())
    settings = {"sizing_mode": "fixed_multiple", "leverage": 3, "margin_pct": 50, "risk_pct": 1, "max_leverage": 10}
    book = engine.Book()
    datas = {s: _empty(s) for s in ("AAA", "BBB", "CCC")}
    after = {"1h": 0, "4h": 0, "1d": 0}
    t = 5 * H
    new, _ = engine.process_hour(t, datas, ["CCC", "AAA", "BBB"], book, settings, after)
    rows = [(r["symbol"], r["skip_reason"]) for r, _, _ in new]
    assert rows == [("AAA", None), ("BBB", None), ("CCC", "no_margin")]  # 종목 오름차순, 현금 소진
    new, _ = engine.process_hour(t + H, datas, ["AAA"], book, settings, after)
    assert [(r["symbol"], r["skip_reason"]) for r, _, _ in new] == [("AAA", "position_open")]
    assert new[0][0]["plan"] is None and new[0][1] is None


def test_analyze_after_gates_analysis_and_cash_follows_realized_pnl():
    book = engine.Book([-250.0, 100.0])
    assert book.equity() == 10_000.0 - 150.0 and book.cash() == book.equity()
    new, updates = engine.process_hour(5 * H, {"AAA": _empty("AAA")}, ["AAA"], book, {}, {"1h": 5 * H, "4h": 0, "1d": 0})
    assert new == [] and updates == []  # 1h은 T가 analyze_after보다 커야 하고, 4h·1d는 T가 봉 경계가 아니다
