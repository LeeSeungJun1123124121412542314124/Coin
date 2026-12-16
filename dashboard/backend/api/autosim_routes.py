"""시뮬레이터 API (스펙 12절). 학습 라우터(learning_routes) 아래에 붙어 같은 인증을 쓴다.

무거운 조회·계산은 일반 `def` 핸들러라 FastAPI가 스레드풀에서 돌려 이벤트 루프를 막지 않는다.
응답에는 큰 `state`(추적용 내부 상태)를 넣지 않는다.
"""

from __future__ import annotations

import threading
import time
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from dashboard.backend.db.connection import get_db
from dashboard.backend.services.autosim import backtest, engine, store
from dashboard.backend.services.autosim import constants as C
from dashboard.backend.services.autosim.stats import compare_rulesets, compute_stats
from dashboard.backend.services.learning_settings import LearningError, _validate_autosim, get_settings
from dashboard.backend.services.learning_symbols import list_symbols

router = APIRouter()

MAX_ROWS = 1000
MAX_BACKTEST_DAYS = 3650
_start_lock = threading.Lock()  # 실행 중 확인과 시작 사이에 다른 요청이 끼어들지 못하게


def _bad(message: str) -> HTTPException:
    return HTTPException(status_code=400, detail=message)


def _check_ruleset(ruleset: str) -> str:
    if ruleset not in C.RULESETS:
        raise _bad(f"규칙은 {', '.join(C.RULESETS)} 중 하나여야 합니다: {ruleset}")
    return ruleset


def _check_limit(limit: int, default_max: int = MAX_ROWS) -> int:
    if not 1 <= limit <= default_max:
        raise _bad(f"limit은 1~{default_max} 사이여야 합니다: {limit}")
    return limit


def _check_interval(interval: str | None) -> str | None:
    if interval is not None and interval not in engine.INTERVALS:
        raise _bad(f"봉은 {', '.join(engine.INTERVALS)} 중 하나여야 합니다: {interval}")
    return interval


def _resolve_run(ruleset: str, run_id: int | None) -> int | None:
    """run_id가 있으면 그 실행 단위(없으면 404), 없으면 그 규칙의 자동 실행 단위(아직 없으면 None)."""
    if run_id is not None:
        if store.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail=f"실행을 찾을 수 없습니다: {run_id}")
        return run_id
    return store.find_live_run_id(_check_ruleset(ruleset))


def _with_pnl(row: dict) -> dict:
    row["pnl_net"] = None if row["gross_pnl"] is None else row["gross_pnl"] - row["fees"] + row["funding"]
    return row


# ---------------------------------------------------------------- 상태

def _ruleset_status(ruleset: str) -> dict:
    run_id = store.find_live_run_id(ruleset)
    params = (store.get_run(run_id)["params"] or {}) if run_id is not None else {}
    totals = store.run_totals(run_id) if run_id is not None else {"open": 0, "closed": 0, "margin_in_use": 0, "realized_pnl": 0}
    return {"run_id": run_id, "active": bool(params.get("active")), "analyze_from": params.get("analyze_from"),
            "clock": params.get("clock"), "equity": C.START_EQUITY + totals["realized_pnl"],
            "realized_pnl": totals["realized_pnl"], "open_positions": totals["open"], "closed_positions": totals["closed"],
            "margin_in_use": totals["margin_in_use"]}


@router.get("/status")
def get_status():
    """켜짐 여부, 설정, 대상·제외 종목, 규칙별 자본·실현 손익·열린 포지션 수·처리한 시각, 마지막 잡 기록."""
    settings = get_settings()["autosim"]
    eligible, excluded = [], []
    for item in list_symbols():
        reason = engine.exclusion_reason(item)
        (eligible.append(item["symbol"]) if reason is None else excluded.append({"symbol": item["symbol"], "reason": reason}))
    with get_db() as conn:
        job = conn.execute("SELECT run_at, status, reason FROM learning_collection_runs WHERE source='autosim' "
                           "ORDER BY id DESC LIMIT 1").fetchone()
    return {"enabled": settings["enabled"], "settings": settings, "start_equity": C.START_EQUITY,
            "symbols": {"eligible": eligible, "excluded": excluded},
            "rulesets": {v: _ruleset_status(v) for v in C.RULESETS},
            "last_job": None if job is None else {"run_at": job[0], "status": job[1], "reason": job[2]}}


# ---------------------------------------------------------------- 분석·포지션

@router.get("/analyses")
def get_analyses(ruleset: str = C.DEFAULT_RULESET, run_id: int | None = None, symbol: str | None = None,
                 interval: str | None = None, limit: int = 50):
    run = _resolve_run(ruleset, run_id)
    _check_interval(interval)
    _check_limit(limit)
    if run is None:
        return {"run_id": None, "items": []}
    return {"run_id": run, "items": store.list_analysis_rows(run, symbol.strip().upper() if symbol else None, interval, limit)}


@router.get("/positions")
def get_positions(ruleset: str = C.DEFAULT_RULESET, run_id: int | None = None, status: str | None = None, limit: int = 200):
    run = _resolve_run(ruleset, run_id)
    if status not in (None, "open", "closed"):
        raise _bad(f"status는 open 또는 closed여야 합니다: {status}")
    _check_limit(limit)
    if run is None:
        return {"run_id": None, "items": [], "total": 0}
    items, total = store.list_position_rows(run, status, limit)
    return {"run_id": run, "items": [_with_pnl(r) for r in items], "total": total}


@router.get("/positions/{position_id}")
def get_position(position_id: int):
    """포지션과 그 분석(점수·신호·누락·계획), 사건 목록."""
    position = store.get_position(position_id)
    if position is None:
        raise HTTPException(status_code=404, detail=f"포지션을 찾을 수 없습니다: {position_id}")
    del position["state"]
    analysis = store.get_analysis_by_id(position["analysis_id"])
    return {"position": _with_pnl(position), "analysis": analysis, "events": store.list_events(position_id)}


# ---------------------------------------------------------------- 통계·비교

@router.get("/stats")
def get_stats(ruleset: str = C.DEFAULT_RULESET, run_id: int | None = None):
    """11절 통계. run_id가 과거 검증이면 저장된 결과(기준선 포함), 아니면 자동 실행의 닫힌 거래를 지금 계산한다."""
    run = _resolve_run(ruleset, run_id)
    if run is None:
        return {"run_id": None, "kind": "live", "status": None, "stats": compute_stats([])}
    meta = store.get_run(run)
    if meta["kind"] == "backtest":
        return {"run_id": run, "kind": "backtest", "status": meta["status"], "stats": (meta["summary"] or {}).get("stats")}
    return {"run_id": run, "kind": "live", "status": meta["status"], "stats": compute_stats(store.list_trades(run))}


@router.get("/comparison")
def get_comparison():
    """규칙 1.0·1.1 비교(6-1절). 시작은 두 규칙을 합친 첫 분석 봉 시각이다."""
    runs = {v: store.find_live_run_id(v) for v in C.RULESETS}
    trades = {v: [t for t in (store.list_trades(r) if r is not None else []) if t["status"] == "closed"] for v, r in runs.items()}
    started = store.first_analysis_time([r for r in runs.values() if r is not None])
    return {**compare_rulesets(trades, started, int(time.time() * 1000)), "started_at": started}


# ---------------------------------------------------------------- 과거 검증

class BacktestSettings(BaseModel):
    """진입 금액 설정(지정한 것만 학습 설정의 값을 덮어쓴다)."""
    sizing_mode: Literal["risk_fixed", "fixed_multiple"] | None = None
    risk_pct: float | None = None
    leverage: int | None = None
    margin_pct: float | None = None
    max_leverage: int | None = None


class BacktestRequest(BaseModel):
    symbols: list[str]
    intervals: list[str] = Field(default_factory=lambda: list(engine.INTERVALS))
    days: int | None = None  # 없으면 봉별 기본 범위(1h 2년, 4h 4년, 1d 전체)
    ruleset: str = C.DEFAULT_RULESET
    settings: BacktestSettings | None = None


def _backtest_status_label(run: dict) -> str:
    """DB에 running인데 이 프로세스에 진행 기록이 없으면 서버가 다시 떠서 끊긴 실행이다."""
    if run["status"] == "running" and run["id"] not in backtest._progress:
        return "interrupted"
    return run["status"]


@router.post("/backtests", status_code=202)
def post_backtest(req: BacktestRequest):
    symbols = sorted({s.strip().upper() for s in req.symbols if s.strip()})
    if not symbols:
        raise _bad("종목을 하나 이상 고르세요")
    untracked = [s for s in symbols if s not in {x["symbol"] for x in list_symbols()}]
    if untracked:
        raise _bad(f"추적 중이 아닌 종목은 과거 검증을 할 수 없습니다: {', '.join(untracked)}")
    intervals = sorted(set(req.intervals), key=engine.INTERVALS.index) if set(req.intervals) <= set(engine.INTERVALS) else None
    if not intervals:
        raise _bad(f"봉은 {', '.join(engine.INTERVALS)} 중 하나 이상이어야 합니다")
    _check_ruleset(req.ruleset)
    if req.days is not None and not 1 <= req.days <= MAX_BACKTEST_DAYS:
        raise _bad(f"기간은 1~{MAX_BACKTEST_DAYS}일이어야 합니다: {req.days}")
    ranges = {iv: backtest.DEFAULT_RANGES_MS[iv] if req.days is None else req.days * C.DAY_MS for iv in intervals}
    settings = {**get_settings()["autosim"], **(req.settings.model_dump(exclude_none=True) if req.settings else {})}
    try:
        _validate_autosim(settings)
    except LearningError as e:
        raise _bad(str(e)) from e
    with _start_lock:
        if backtest.running_run_id() is not None:
            raise HTTPException(status_code=409, detail="과거 검증이 이미 진행 중입니다. 끝난 뒤 다시 시도하세요")
        run_id = backtest.start_backtest({"symbols": symbols, "ruleset": req.ruleset, "ranges": ranges, "settings": settings})
    return {"run_id": run_id, "status": "running"}


def _is_signal_backtest(run: dict) -> bool:
    return (run["params"] or {}).get("variant") == "signal"


@router.get("/backtests")
def list_backtests(limit: int = 20):
    _check_limit(limit, 100)
    items = []
    for run in [r for r in store.list_runs("backtest") if _is_signal_backtest(r)][:limit]:
        params = run["params"]
        stats = (run["summary"] or {}).get("stats")
        items.append({"run_id": run["id"], "status": _backtest_status_label(run), "created_at": run["created_at"],
                      "symbols": params.get("symbols"), "ruleset": params.get("ruleset", C.DEFAULT_RULESET),
                      "intervals": list((params.get("ranges") or {})), "progress": backtest._progress.get(run["id"]),
                      "overall": None if stats is None else stats["overall"]})
    return {"items": items}


@router.get("/backtests/{run_id}")
def get_backtest(run_id: int):
    run = store.get_run(run_id)
    if run is None or run["kind"] != "backtest" or not _is_signal_backtest(run):
        raise HTTPException(status_code=404, detail=f"과거 검증을 찾을 수 없습니다: {run_id}")
    return {"run_id": run_id, "status": _backtest_status_label(run), "progress": backtest._progress.get(run_id),
            "params": run["params"], "summary": run["summary"]}
