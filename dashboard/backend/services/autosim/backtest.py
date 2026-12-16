"""과거 검증 (스펙 10절). 자동 실행과 같은 반복 함수(engine.process_hour)를 과거 봉에 시각 순서대로 적용한다.

봉은 시작할 때 메모리로 읽고, 계산 중에는 DB를 잡지 않으며, 포지션이 열린 분석과 그 포지션·사건만 끝에 한 번에 저장한다.
같은 구간을 점수 신호(signal)와 기준선 두 개(always_long·always_short: 점수 대신 방향 고정, 같은 계획·추적)로 돌린다.
백그라운드 실행은 start_backtest, 진행 상태는 backtest_status로 읽는다.
"""

from __future__ import annotations

import logging
import threading
import time

from dashboard.backend.services.learning_settings import get_settings

from . import constants as C
from . import store
from .engine import INTERVALS, Book, data_ready, floor_hour, load_symbol_data, position_row, process_hour
from .stats import compute_stats

logger = logging.getLogger(__name__)

# 기본 범위: 1h 최근 2년, 4h 최근 4년, 1d 전체(None). 키가 없는 봉은 분석하지 않는다.
DEFAULT_RANGES_MS = {"1h": 2 * 365 * C.DAY_MS, "4h": 4 * 365 * C.DAY_MS, "1d": None}
VARIANTS = (("signal", None), ("always_long", "LONG"), ("always_short", "SHORT"))
PROGRESS_EVERY = 200

_progress: dict[int, dict] = {}  # run_id -> {status, done, total, error}


def _resolve(params: dict) -> dict:
    symbols = sorted(set(params["symbols"]))
    if not symbols:
        raise ValueError("종목이 없습니다")
    ranges = params.get("ranges", DEFAULT_RANGES_MS)
    if not ranges or set(ranges) - set(INTERVALS):
        raise ValueError(f"ranges의 봉은 {INTERVALS} 중 하나여야 합니다")
    ruleset = params.get("ruleset", C.DEFAULT_RULESET)
    if ruleset not in C.RULESETS:
        raise ValueError(f"ruleset은 {C.RULESETS} 중 하나여야 합니다")
    return {"symbols": symbols, "ruleset": ruleset, "end_ms": floor_hour(params.get("end_ms") or int(time.time() * 1000)), "ranges": ranges,
            "settings": params.get("settings") or get_settings()["autosim"]}


def _trades(items: list[tuple[dict, dict]]) -> list[dict]:
    return [{"interval": row["interval"], "side": rec["state"]["side"], "total": row["total"], "scores": row["scores"],
             "ruleset": row["ruleset"], "verdict": rec["state"]["verdict"], "r_net": rec["state"]["r_net"],
             "r_gross": rec["state"]["r_gross"], "flags": rec["state"]["flags"], "missing": row["missing"] or []}
            for row, rec in items if rec["state"]["status"] == "closed"]


def _analyze_after(p: dict) -> dict[str, float]:
    """봉별로 T가 이 값보다 클 때만 분석한다: 범위 안(T ≥ 끝 − 기간)이거나 전체(None). 범위에 없는 봉은 분석하지 않는다."""
    out = {}
    for iv in INTERVALS:
        if iv not in p["ranges"]:
            out[iv] = float("inf")
        else:
            out[iv] = -1 if p["ranges"][iv] is None else p["end_ms"] - p["ranges"][iv] - 1
    return out


def _run_all(datas: dict, p: dict, first_t: int, analyze_after: dict, on_hour) -> dict[str, list[tuple[dict, dict]]]:
    """세 가지 설정(신호·기준선 둘)을 같은 시각 순서로 돌린다. 포지션이 열린 (분석, rec) 목록을 설정별로 돌려준다.

    설정별로 장부(자본·포지션)는 따로이고, 같은 T의 분석 계산(봉 정리·가격 후보)은 셋이 나눠 쓴다.
    """
    books = {name: Book() for name, _ in VARIANTS}
    opened: dict[str, list] = {name: [] for name, _ in VARIANTS}
    for t in range(first_t, p["end_ms"] + 1, C.HOUR_MS):
        ready = [s for s, d in datas.items() if data_ready(d, t, None)]
        shared: dict = {}
        for name, side in VARIANTS:
            new, _ = process_hour(t, datas, ready, books[name], p["settings"], analyze_after, side, shared, p["ruleset"])
            opened[name] += [(row, rec) for row, rec, _ in new if rec is not None]
            on_hour()
    return opened


def _execute(run_id: int, p: dict) -> dict:
    started = time.monotonic()
    end = p["end_ms"]
    starts = [end - r if r is not None else 0 for r in p["ranges"].values()]
    datas = {s: load_symbol_data(s, max(0, min(starts)), end) for s in p["symbols"]}
    firsts = [d.candles["1h"][0]["open_time"] + C.HOUR_MS for d in datas.values() if d.candles["1h"]]
    first_t = max(-(-min(starts) // C.HOUR_MS) * C.HOUR_MS, min(firsts)) if firsts else end + C.HOUR_MS
    hours = max(0, (end - first_t) // C.HOUR_MS + 1)
    prog = _progress[run_id]
    prog["total"] = hours * len(VARIANTS)

    def tick() -> None:
        prog["done"] += 1

    after = _analyze_after(p)
    results = _run_all(datas, p, first_t, after, tick)
    trades = {name: _trades(items) for name, items in results.items()}
    stats = compute_stats(trades["signal"], {k: v for k, v in trades.items() if k != "signal"})

    variant_runs = {}
    for name, _ in VARIANTS[1:]:
        variant_runs[name] = store.create_run("backtest", {"variant": name, "parent": run_id, "ruleset": p["ruleset"]})
    for name, rid in ((n, r) for n, r in [("signal", run_id), *variant_runs.items()]):
        store.save_run_results(rid, [(row, position_row(rec), rec["events"]) for row, rec in results[name]])
        if rid != run_id:
            store.update_run(rid, "done", {"variant": name, "trades": len(trades[name])})
    summary = {"stats": stats, "variant_runs": variant_runs, "symbols": p["symbols"], "end_ms": end, "first_t": first_t,
               "hours": hours, "positions": {name: len(items) for name, items in results.items()},
               "elapsed_s": round(time.monotonic() - started, 1)}
    store.update_run(run_id, "done", summary)
    prog["status"] = "done"
    return summary


def _guarded(run_id: int, p: dict) -> None:
    """실행하고, 실패하면 run과 진행 상태에 실패를 기록한 뒤 예외를 그대로 올린다."""
    try:
        _execute(run_id, p)
    except Exception as e:
        _progress[run_id].update(status="failed", error=f"{type(e).__name__}: {e}")
        store.update_run(run_id, "failed", {"error": f"{type(e).__name__}: {e}"})
        raise


def _create(params: dict) -> tuple[int, dict]:
    p = _resolve(params)
    run_id = store.create_run("backtest", {**p, "variant": "signal"})
    _progress[run_id] = {"status": "running", "done": 0, "total": None, "error": None}
    return run_id, p


def run_backtest(params: dict) -> int:
    """동기 실행. params: symbols, ruleset(기본 1.0, 기준선도 같은 규칙), end_ms(기본 지금), ranges(봉 → 기간 ms 또는 None=전체), settings(기본 학습 설정). run id를 돌려준다."""
    run_id, p = _create(params)
    _guarded(run_id, p)
    return run_id


def start_backtest(params: dict) -> int:
    """백그라운드(스레드)로 시작하고 run id를 바로 돌려준다. 진행은 backtest_status(run_id)로 읽는다."""
    run_id, p = _create(params)

    def work() -> None:
        try:
            _guarded(run_id, p)
        except Exception:
            logger.exception("과거 검증 실패: run %s", run_id)  # 실패는 run·진행 상태에 이미 기록됐다

    threading.Thread(target=work, name=f"autosim-backtest-{run_id}", daemon=True).start()
    return run_id


def running_run_id() -> int | None:
    """지금 이 프로세스에서 진행 중인 과거 검증의 run id(없으면 None). 서버 재시작으로 끊긴 실행은 세지 않는다."""
    return next((rid for rid, p in _progress.items() if p["status"] == "running"), None)


def backtest_status(run_id: int) -> dict | None:
    """{run_id, status, progress(done/total/error 또는 None), params, summary}. 없는 run이면 None."""
    run = store.get_run(run_id)
    if run is None or run["kind"] != "backtest":
        return None
    return {"run_id": run_id, "status": run["status"], "progress": _progress.get(run_id),
            "params": run["params"], "summary": run["summary"]}
