"""과거 검증 (AC-8 (d), AC-9): 자동 실행과 같은 결과, 미래 참조 검사, 기준선, 백그라운드 실행."""

from __future__ import annotations

import threading
from bisect import bisect_right

import pytest
from autosim_world import H, T0, seed_world, snapshot, use_db

from dashboard.backend.db import connection
from dashboard.backend.db.connection import get_db
from dashboard.backend.services.autosim import backtest, engine, store
from dashboard.backend.services.autosim import constants as C
from dashboard.backend.services.learning_settings import get_settings

HOURS = 72
SYMBOLS = ["AAAUSDT", "BBBUSDT"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    use_db(connection, monkeypatch, tmp_path / "a.db")
    yield lambda name="b": use_db(connection, monkeypatch, tmp_path / f"{name}.db")
    if connection._conn is not None:
        connection._conn.close()
        connection._conn = None


def _params(**kw) -> dict:
    window = (HOURS - 1) * H  # T0+1시간 ~ T0+72시간: 자동 실행이 분석하는 구간과 같다
    return {"symbols": SYMBOLS, "end_ms": T0 + HOURS * H, "ranges": {"1h": window, "4h": window, "1d": window},
            "settings": get_settings()["autosim"], **kw}


def _count(table: str, where: str = "1=1") -> int:
    with get_db() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]


@pytest.mark.parametrize("ruleset", C.RULESETS)
def test_backtest_gives_same_positions_and_events_as_live_run(world, ruleset):
    seed_world()
    engine.run_autosim(T0 + 30 * 60_000)
    engine.run_autosim(T0 + HOURS * H + 600_000)
    live = snapshot(store.get_live_run_id(ruleset))
    assert len(live["positions"]) >= 3

    world("backtest")
    seed_world()
    run_id = backtest.run_backtest(_params(ruleset=ruleset))
    assert snapshot(run_id) == live
    assert store.get_run(run_id)["params"]["ruleset"] == ruleset
    assert {a["ruleset"] for a in store.list_analyses(run_id, limit=5000)} == {ruleset}


def test_backtest_defaults_to_ruleset_1_0_and_baselines_use_the_same_ruleset(world):
    seed_world()
    default_run = backtest.run_backtest(_params())
    assert store.get_run(default_run)["params"]["ruleset"] == "1.0"
    run_11 = backtest.run_backtest(_params(ruleset="1.1"))
    assert snapshot(default_run) != snapshot(run_11)
    for rid in store.get_run(run_11)["summary"]["variant_runs"].values():
        assert store.get_run(rid)["params"]["ruleset"] == "1.1"
        assert {a["ruleset"] for a in store.list_analyses(rid, limit=5000)} == {"1.1"}
    for rid in store.get_run(default_run)["summary"]["variant_runs"].values():
        assert store.get_run(rid)["params"]["ruleset"] == "1.0"
    with pytest.raises(ValueError):
        backtest.run_backtest(_params(ruleset="2.0"))


def test_analyses_saved_only_for_opened_positions_and_baselines_have_own_runs(world):
    seed_world()
    run_id = backtest.run_backtest(_params())
    run = store.get_run(run_id)
    assert run["status"] == "done" and run["kind"] == "backtest"
    runs = {"signal": run_id, **run["summary"]["variant_runs"]}
    assert set(runs) == {"signal", "always_long", "always_short"}
    for name, rid in runs.items():
        positions = store.list_positions(rid)
        assert len(positions) == _count("autosim_analyses", f"run_id={rid}") == run["summary"]["positions"][name] > 0
        assert store.get_run(rid)["status"] == "done"
    assert {p["side"] for p in store.list_positions(runs["always_long"])} == {"LONG"}
    assert {p["side"] for p in store.list_positions(runs["always_short"])} == {"SHORT"}
    # 기준선 분석은 점수가 없다
    assert all(a["scores"] is None for a in store.list_analyses(runs["always_long"], limit=1000))
    assert all(a["scores"] is not None for a in store.list_analyses(run_id, limit=1000))


def test_every_evaluation_sees_only_data_closed_by_t(world, monkeypatch):
    """AC-9: 모든 평가 시점에서 분석 함수에 들어가는 봉·선물·펀딩이 t 이후를 담지 않는다."""
    seed_world()
    real, calls = engine.analyze, {"n": 0}

    def checked(interval, t, candles, futures, force_side=None, ctx=None, ruleset="1.0"):
        calls["n"] += 1
        for iv, bars in candles.items():
            assert not bars or bars[-1]["open_time"] + C.INTERVAL_MS[iv] <= t
        assert all(r["open_time"] + H <= t for r in futures["candles"])
        assert all(r["ts"] <= t for r in futures["stats"])
        assert all(r["funding_time"] <= t for r in futures["funding"])
        return real(interval, t, candles, futures, force_side, ctx, ruleset)

    monkeypatch.setattr(engine, "analyze", checked)
    backtest.run_backtest(_params())
    assert calls["n"] > 3 * 2 * HOURS  # 세 가지 설정 × 두 종목 × 매 시각의 1h 분석 이상


def test_as_of_assertion_fires_on_future_rows(monkeypatch):
    bars = [{"open_time": k * H, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1} for k in range(5)]
    d = engine.SymbolData("X", {"1h": bars, "4h": [], "1d": [], "1w": []}, [], [], [])
    candles, _ = engine._as_of(d, 3 * H)
    assert [b["open_time"] for b in candles["1h"]] == [0, H, 2 * H]
    # 자르는 위치가 한 칸 잘못돼 t 이후에 마감되는 봉이 섞이면 검사에 걸린다
    monkeypatch.setattr(engine, "upto", lambda rows, key, limit: bisect_right(rows, limit, key=lambda r: r[key]) + 1)
    with pytest.raises(AssertionError):
        engine._as_of(d, 3 * H)


def test_no_database_access_while_calculating(world, monkeypatch):
    seed_world()
    real = backtest._run_all

    def guarded(*a, **kw):
        def locked(*_a, **_kw):
            raise RuntimeError("계산 중 DB 접근")
        monkeypatch.setattr(engine, "get_db", locked)
        monkeypatch.setattr(store, "get_db", locked)
        try:
            return real(*a, **kw)
        finally:
            monkeypatch.undo()

    monkeypatch.setattr(backtest, "_run_all", guarded)
    backtest.run_backtest(_params())


def test_stats_include_baselines_and_small_sample_flags(world):
    seed_world()
    run_id = backtest.run_backtest(_params())
    stats = store.get_run(run_id)["summary"]["stats"]
    assert set(stats["baselines"]) == {"always_long", "always_short"}
    cells = [stats["overall"], *stats["by_interval"].values(), *stats["by_side"].values()]
    assert all(c["small_sample"] == (c["n"] < 30) for c in cells)
    assert any(c["small_sample"] for c in cells)  # 3일 구간이라 거래 수가 적은 칸은 표본 부족
    assert stats["baselines"]["always_long"]["overall"]["n"] > 0
    assert "diff_vs_baseline" in stats["overall"]


def test_background_run_reports_progress_until_done(world):
    seed_world()
    run_id = backtest.start_backtest(_params())
    next(t for t in threading.enumerate() if t.name == f"autosim-backtest-{run_id}").join(timeout=120)
    status = backtest.backtest_status(run_id)
    assert status["status"] == "done" and status["progress"]["status"] == "done"
    assert status["progress"]["done"] == status["progress"]["total"] == 3 * HOURS
    assert status["summary"]["stats"]["overall"]["n"] >= 0
    assert backtest.backtest_status(99_999) is None


def test_failure_is_recorded_and_raised(world, monkeypatch):
    seed_world()
    monkeypatch.setattr(engine, "analyze", lambda *a, **kw: (_ for _ in ()).throw(ValueError("계산 실패")))
    with pytest.raises(ValueError):
        backtest.run_backtest(_params())
    run = store.list_runs("backtest")[0]
    assert run["status"] == "failed" and "ValueError" in run["summary"]["error"]
    assert backtest.backtest_status(run["id"])["progress"]["status"] == "failed"


def test_bad_params_rejected(world):
    seed_world()
    with pytest.raises(ValueError):
        backtest.run_backtest(_params(symbols=[]))
    with pytest.raises(ValueError):
        backtest.run_backtest(_params(ranges={"5m": 1}))
