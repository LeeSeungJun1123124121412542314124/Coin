"""실행 엔진 (AC-8의 (a)(b)(c), 꺼짐·롤백·자료 대기·다시 켜기). 합성 시장을 임시 DB에 채워 돌린다."""

from __future__ import annotations

from datetime import datetime, timezone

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


def _run(now: int, ruleset: str = "1.0") -> dict:
    """자동 실행을 한 번 돌리고 그 규칙의 결과를 돌려준다. 두 규칙이 항상 함께 돈다."""
    return engine.run_autosim(now)["rulesets"][ruleset]


def _enable_at_t0() -> None:
    r = engine.run_autosim(T0 + 30 * 60_000)  # 켠 시각 = T0 + 30분, 시계 = T0
    assert all(v["processed"] == 0 for v in r["rulesets"].values())


def _live_id(ruleset: str = "1.0") -> int:
    return store.get_live_run_id(ruleset)


def _count(table: str) -> int:
    with get_db() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_hourly_catch_up_and_repeat_give_same_positions(world):
    seed_world()
    _enable_at_t0()
    for k in range(1, HOURS + 1):
        r = _run(T0 + k * H + OFFSET)
        assert r["status"] == "ok" and r["processed"] == 1
        assert _run(T0 + k * H + OFFSET)["processed"] == 0  # (c) 같은 시각 두 번
    hourly = snapshot(_live_id())
    assert len(hourly["positions"]) >= 3  # 비교가 의미 있으려면 포지션이 있어야 한다

    world("catch_up")
    seed_world()
    _enable_at_t0()
    r = _run(T0 + HOURS * H + OFFSET)  # (b) 한 번에 따라잡기
    assert r["processed"] == HOURS
    assert snapshot(_live_id()) == hourly


def test_every_position_has_its_fill_events_stored(world):
    seed_world()
    _enable_at_t0()
    _run(T0 + HOURS * H + OFFSET)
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
        _run(now + OFFSET)
    uneven = snapshot(_live_id())
    world("once")
    seed_world()
    _enable_at_t0()
    _run(T0 + HOURS * H + OFFSET)
    assert snapshot(_live_id()) == uneven


def test_disabled_creates_nothing(world):
    seed_world(enabled=False)
    r = engine.run_autosim(T0 + HOURS * H)
    assert r["status"] == "disabled"
    assert all(_count(t) == 0 for t in ("autosim_runs", "autosim_analyses", "autosim_positions", "autosim_events"))


def test_analysis_rows_and_equity_after_run(world):
    seed_world()
    _enable_at_t0()
    _run(T0 + HOURS * H + OFFSET)
    rows = store.list_analyses(_live_id(), limit=1000)
    assert {(r["symbol"], r["interval"]) for r in rows} == {(s, i) for s in ("AAAUSDT", "BBBUSDT") for i in ("1h", "4h", "1d")}
    # 첫 분석은 켠 시각(T0+30분) 뒤 첫 정각의 1시간봉
    assert min(r["bar_open_time"] for r in rows) == T0
    assert {r["skip_reason"] for r in rows} <= {None, "no_stop", "low_rr", "position_open", "no_margin"}
    assert all(r["ruleset"] == "1.0" and r["scores"] is not None for r in rows)
    run = store.get_run(_live_id())
    assert run["params"]["clock"] == T0 + HOURS * H


def test_exception_in_one_hour_rolls_back_the_whole_hour(world, monkeypatch):
    seed_world()
    _enable_at_t0()
    _run(T0 + 20 * H + OFFSET)
    def state() -> tuple:  # 규칙 1.0 기록만. 1.1은 이 실패와 무관하게 계속 진행한다
        return (len(store.list_analyses(_live_id(), limit=100_000)), len(store.list_positions(_live_id())),
                store.get_run(_live_id())["params"]["clock"])

    before = state()

    calls = {"n": 0}
    real = store._save_analysis

    def boom(conn, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:  # 한 시각의 두 번째 분석 저장에서 실패(첫 분석은 같은 트랜잭션에서 이미 들어갔다)
            raise RuntimeError("저장 실패")
        return real(conn, *a, **kw)

    monkeypatch.setattr(store, "_save_analysis", boom)
    with pytest.raises(RuntimeError):
        _run(T0 + 21 * H + OFFSET)
    assert state() == before

    monkeypatch.setattr(store, "_save_analysis", real)
    _run(T0 + HOURS * H + OFFSET)
    resumed = snapshot(_live_id())
    world("clean")
    seed_world()
    _enable_at_t0()
    _run(T0 + HOURS * H + OFFSET)
    assert snapshot(_live_id()) == resumed


def test_exception_during_calculation_leaves_clock_untouched(world, monkeypatch):
    seed_world()
    _enable_at_t0()
    _run(T0 + 10 * H + OFFSET)
    clock = store.get_run(_live_id())["params"]["clock"]
    n = _count("autosim_analyses")
    monkeypatch.setattr(engine, "analyze", lambda *a, **kw: (_ for _ in ()).throw(ValueError("계산 실패")))
    with pytest.raises(ValueError):
        _run(T0 + 11 * H + OFFSET)
    assert store.get_run(_live_id())["params"]["clock"] == clock and _count("autosim_analyses") == n


def test_late_daily_bar_stops_then_resumes(world):
    markets = seed_world()
    day = T0 // D * D + D  # T0 다음 00시
    with get_db() as conn:  # 그 00시에 마감되는 일봉과 그 뒤 일봉이 아직 수집되지 않음(더 늦은 봉이 없는 '늦은' 봉)
        conn.execute("DELETE FROM learning_candles WHERE symbol='AAAUSDT' AND interval='1d' AND open_time>=?", (day - D,))
    _enable_at_t0()
    r = _run(T0 + HOURS * H + OFFSET)
    assert r["status"] == "stalled" and r["stalled_at"] == day and r["clock"] == day - H
    late = [b for b in markets["AAAUSDT"]["candles"]["1d"] if day - D <= b["open_time"] <= T0 + HOURS * H]
    with get_db() as conn:
        conn.executemany("INSERT INTO learning_candles VALUES ('AAAUSDT', '1d', ?, ?, ?, ?, ?, ?)",
                         [(b["open_time"], b["open"], b["high"], b["low"], b["close"], b["volume"]) for b in late])
    r = _run(T0 + HOURS * H + OFFSET)
    assert r["status"] == "ok" and r["clock"] == T0 + HOURS * H
    resumed = snapshot(_live_id())
    world("full")
    seed_world()
    _enable_at_t0()
    _run(T0 + HOURS * H + OFFSET)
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
    r = _run(T0 + HOURS * H + OFFSET)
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
        _run(T0 + k * H + OFFSET)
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
    r = _run(T0 + HOURS * H + OFFSET)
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
    r = _run(T0 + HOURS * H + OFFSET)
    assert r["status"] == "ok"
    assert all("untracked" not in p["flags"] for p in store.list_positions(_live_id(), symbol="AAAUSDT"))
    assert store.get_position(before["id"])["last_bar_time"] > before["last_bar_time"]  # 계속 추적된다


def test_missing_futures_wait_only_within_six_hours(world):
    seed_world()
    t = T0 + 3 * H
    with get_db() as conn:  # t에 필요한 선물 1시간 행이 없다
        conn.execute("DELETE FROM autosim_futures_1h WHERE symbol='AAAUSDT' AND open_time=?", (t - H,))
    _enable_at_t0()
    r = _run(t + OFFSET)
    assert r["status"] == "stalled" and r["stalled_at"] == t
    r = _run(t + 7 * H)  # 6시간 넘게 지나면 선물 없이(missing) 진행
    assert r["status"] == "ok" and r["clock"] == t + 7 * H
    assert any(a["bar_open_time"] == t - H and a["symbol"] == "AAAUSDT" and "onchain.zcf20" in (a["missing"] or [])
               for a in store.list_analyses(_live_id(), "AAAUSDT", "1h", limit=1000))


def test_reenable_tracks_gap_but_analyzes_only_after_new_start(world):
    seed_world()
    _enable_at_t0()
    _run(T0 + 24 * H + OFFSET)
    update_settings({"autosim": {"enabled": False}})
    assert engine.run_autosim(T0 + 40 * H)["status"] == "disabled"
    assert store.get_run(_live_id())["params"]["active"] is False
    update_settings({"autosim": {"enabled": True}})
    again = T0 + 60 * H + 30 * 60_000
    _run(again)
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

    def fake(interval, t, candles, futures, force_side=None, ctx=None, ruleset="1.0"):
        return {"interval": interval, "bar_open_time": t - C.INTERVAL_MS[interval], "t": t, "ruleset": ruleset,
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


# ---------------------------------------------------------------- 규칙 1.0·1.1 나란히 (스펙 9절)

def _alone(world, ruleset: str, monkeypatch, name: str, now: int) -> dict:
    """같은 시장에서 그 규칙 하나만 돌린 결과."""
    world(name)
    monkeypatch.setattr(C, "RULESETS", (ruleset,))
    seed_world()
    _enable_at_t0()
    _run(now, ruleset)
    return snapshot(_live_id(ruleset))


def test_side_by_side_equals_each_alone_with_separate_rows_clocks_and_capital(world, monkeypatch):
    seed_world()
    _enable_at_t0()
    now = T0 + HOURS * H + OFFSET
    r = engine.run_autosim(now)
    assert r["status"] == "ok" and set(r["rulesets"]) == {"1.0", "1.1"}
    assert all(v["status"] == "ok" and v["processed"] == HOURS for v in r["rulesets"].values())
    both = {rs: snapshot(_live_id(rs)) for rs in ("1.0", "1.1")}
    assert _live_id("1.0") != _live_id("1.1")
    assert both["1.0"]["positions"] and both["1.1"]["positions"]
    assert both["1.0"] != both["1.1"]  # 계획이 다르니 청산 기록도 다르다
    for rs in ("1.0", "1.1"):
        run = store.get_run(_live_id(rs))
        assert run["params"]["ruleset"] == rs and run["params"]["clock"] == T0 + HOURS * H
        assert {a["ruleset"] for a in store.list_analyses(_live_id(rs), limit=5000)} == {rs}
    assert engine.run_autosim(now)["rulesets"]["1.1"]["processed"] == 0  # 같은 시각 두 번

    for n, rs in enumerate(("1.0", "1.1")):
        assert _alone(world, rs, monkeypatch, f"alone{n}", now) == both[rs]
        monkeypatch.undo()


def test_same_hour_twice_creates_no_duplicates_for_either_ruleset(world):
    seed_world()
    _enable_at_t0()
    for k in range(1, 30):
        first = engine.run_autosim(T0 + k * H + OFFSET)
        again = engine.run_autosim(T0 + k * H + OFFSET)
        assert all(v["processed"] == 1 for v in first["rulesets"].values())
        assert all(v["processed"] == 0 for v in again["rulesets"].values())
    for table in ("autosim_analyses", "autosim_positions"):
        with get_db() as conn:
            dup = conn.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {table} GROUP BY run_id, "
                               + ("symbol, interval, bar_open_time" if table == "autosim_analyses" else "analysis_id")
                               + " HAVING COUNT(*) > 1)").fetchone()[0]
        assert dup == 0


@pytest.mark.parametrize("failing,healthy", [("1.0", "1.1"), ("1.1", "1.0")])
def test_one_ruleset_failing_does_not_disturb_the_other_and_is_raised(world, monkeypatch, failing, healthy):
    now = T0 + 20 * H + OFFSET
    clean = _alone(world, healthy, monkeypatch, "clean", now)
    monkeypatch.undo()

    world("faulty")
    seed_world()
    _enable_at_t0()
    real = engine.analyze

    def flaky(interval, t, candles, futures, force_side=None, ctx=None, ruleset="1.0"):
        if ruleset == failing:
            raise ValueError("계산 실패")
        return real(interval, t, candles, futures, force_side, ctx, ruleset)

    monkeypatch.setattr(engine, "analyze", flaky)
    with pytest.raises(ValueError):
        engine.run_autosim(now)
    assert snapshot(_live_id(healthy)) == clean  # 다른 규칙은 끝까지 처리됐고
    assert store.get_run(_live_id(healthy))["params"]["clock"] == T0 + 20 * H
    assert store.get_run(_live_id(failing))["params"]["clock"] == T0  # 실패한 규칙은 시계가 그대로
    assert store.list_analyses(_live_id(failing), limit=10) == []
    monkeypatch.setattr(engine, "analyze", real)  # 고쳐지면 이어서 따라잡는다
    assert engine.run_autosim(now)["rulesets"][failing]["processed"] == 20
    assert engine.run_autosim(now)["rulesets"][healthy]["processed"] == 0


# ---- 수집 잡 연결 (스펙 9절) ----

def _runs_of(source: str) -> list[tuple]:
    with get_db() as conn:
        return [tuple(r) for r in conn.execute(
            "SELECT status, reason FROM learning_collection_runs WHERE source=? ORDER BY id", (source,)).fetchall()]


@pytest.fixture
def jobs_stubbed(world, monkeypatch):
    """수집 자체는 모의로 막고(네트워크 없음) 잡의 끝에서 엔진을 부르는지만 본다."""
    from dashboard.backend.jobs import learning_collect as jobs

    async def nothing(*a, **kw):
        return None

    monkeypatch.setattr(jobs, "_collect_candles", nothing)
    monkeypatch.setattr(jobs, "_run_all", nothing)
    monkeypatch.setattr(jobs, "collect_autosim_data", nothing)
    return jobs


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["collect_learning_daily", "collect_learning_4h", "collect_learning_1h", "retry_learning_daily"])
async def test_each_job_ends_with_run_autosim_off_the_event_loop(jobs_stubbed, monkeypatch, name):
    import threading
    seen = []
    monkeypatch.setattr(engine, "run_autosim", lambda now: seen.append(threading.current_thread()) or {"status": "ok"})
    monkeypatch.setattr(jobs_stubbed, "_stale_sources", lambda: [])
    await getattr(jobs_stubbed, name)()
    assert len(seen) == 1 and seen[0] is not threading.main_thread()


@pytest.mark.asyncio
async def test_engine_exception_is_recorded_as_failed_and_does_not_break_spot_record(world, monkeypatch, caplog):
    from dashboard.backend.jobs import learning_collect as jobs

    async def nothing(*a, **kw):
        return None

    monkeypatch.setattr(jobs, "_collect_candles", nothing)
    monkeypatch.setattr(jobs, "collect_autosim_data", nothing)
    monkeypatch.setattr(engine, "run_autosim", lambda now: (_ for _ in ()).throw(ValueError("계산 실패")))
    with caplog.at_level("ERROR"):
        await jobs.collect_learning_1h()  # 예외가 잡 밖으로 나가지 않는다
    assert _runs_of("autosim") == [("failed", "ValueError: 계산 실패")]
    assert any("계산 실패" in (r.exc_text or "") for r in caplog.records)  # 스택트레이스가 로그에 남는다


@pytest.mark.asyncio
async def test_disabled_simulator_leaves_no_run_records(world, jobs_stubbed):
    seed_world(enabled=False)
    await jobs_stubbed.collect_learning_1h()
    assert _runs_of("autosim") == []


@pytest.mark.asyncio
async def test_enabled_job_catches_up_and_records_ok(world, jobs_stubbed, monkeypatch):
    seed_world()
    _enable_at_t0()
    monkeypatch.setattr(jobs_stubbed, "_utc_now", lambda: datetime.fromtimestamp((T0 + 5 * H + OFFSET) / 1000, tz=timezone.utc))
    await jobs_stubbed.collect_learning_1h()
    assert _runs_of("autosim") == [("ok", None)]
    assert store.get_run(_live_id())["params"]["clock"] == T0 + 5 * H


def test_second_caller_waits_for_the_first_instead_of_skipping(world):
    import threading
    seed_world(enabled=False)
    out = []
    with engine._run_lock:
        t = threading.Thread(target=lambda: out.append(engine.run_autosim(T0)))
        t.start()
        t.join(0.3)
        assert t.is_alive() and out == []  # 잠금이 잡혀 있는 동안 기다린다
    t.join(5)
    assert out == [{"status": "disabled"}]  # 건너뛴 "busy"가 아니라 실제로 실행됐다
