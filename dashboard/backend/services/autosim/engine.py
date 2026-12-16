"""시뮬레이터 실행 엔진 (스펙 9절). 시계 하나: 1시간 단위 시각 T마다 (1) 열린 포지션을 T에 끝난 1시간봉으로 추적하고
(2) T에 마감된 (종목, 봉)을 분석·진입한다. 반복 함수 `process_hour`는 메모리 자료만 다루는 순수 계산이고,
자동 실행(`run_autosim`)과 과거 검증(backtest.py)이 같이 쓴다. 저장은 호출하는 쪽이 한다.

순서는 결정적이다: 포지션은 진입 순, 분석은 종목 오름차순 → 봉(1h, 4h, 1d) 순.
"""

from __future__ import annotations

import logging
import threading
from bisect import bisect_left
from dataclasses import dataclass

from dashboard.backend.db.connection import get_db
from dashboard.backend.services.learning_settings import get_settings
from dashboard.backend.services.learning_symbols import list_symbols

from . import constants as C
from . import store
from .analyze import analyze
from .bars import upto
from .sizing import size_position
from .tracker import close_untracked, open_position, step

logger = logging.getLogger(__name__)

INTERVALS = ("1h", "4h", "1d")  # 분석 봉, 이 순서로 처리한다
SPOT_INTERVALS = ("1h", "4h", "1d", "1w")
# 시점 t의 분석이 읽는 마지막 봉 수 (analyze.py가 요구하는 최대치에 여유)
LOOKBACK_BARS = {"1h": 2600, "4h": 700, "1d": 800, "1w": 220}
FUTURES_LOOKBACK_BARS = 2200  # 선물 1시간 행: 1d 분석의 80봉(1,920시간) + 여유
FUNDING_TAIL = 4
FUTURES_WAIT_MS = 6 * C.HOUR_MS  # 이보다 오래된 T는 선물 자료가 없어도 진행한다(missing)
FUNDING_PERIOD_MS = 8 * C.HOUR_MS

_run_lock = threading.Lock()


def floor_hour(ms: int) -> int:
    return ms // C.HOUR_MS * C.HOUR_MS


# ---------------------------------------------------------------- 자료

@dataclass
class SymbolData:
    """한 종목의 메모리 자료. 모든 목록은 시간 오름차순."""

    symbol: str
    candles: dict[str, list[dict]]  # 현물 1h·4h·1d·1w
    fut_candles: list[dict]
    stats: list[dict]
    funding: list[dict]

    def __post_init__(self) -> None:
        self.opens = {iv: {b["open_time"] for b in self.candles.get(iv, [])} for iv in SPOT_INTERVALS}
        self.hours = {b["open_time"]: b for b in self.candles["1h"]}
        self.fut_opens = {r["open_time"] for r in self.fut_candles}


def _load_candles(symbol: str, interval: str, lo: int, hi: int) -> list[dict]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT open_time, open, high, low, close, volume FROM learning_candles "
            "WHERE symbol=? AND interval=? AND open_time>=? AND open_time<=? ORDER BY open_time",
            (symbol, interval, lo, hi)).fetchall()
    return [dict(zip(("open_time", "open", "high", "low", "close", "volume"), r)) for r in rows]


def load_symbol_data(symbol: str, first_t: int, last_t: int) -> SymbolData:
    """첫 T(first_t)부터 마지막 T(last_t)까지의 분석에 필요한 자료를 DB에서 한 번에 읽는다."""
    candles = {iv: _load_candles(symbol, iv, max(0, first_t - LOOKBACK_BARS[iv] * C.INTERVAL_MS[iv]), last_t)
               for iv in SPOT_INTERVALS}
    return SymbolData(
        symbol, candles,
        store.get_futures_1h(symbol, max(0, first_t - FUTURES_LOOKBACK_BARS * C.HOUR_MS), last_t),
        store.get_futures_stats(symbol, 0, last_t), store.get_funding(symbol, 0, last_t))


def _closing(t: int) -> list[str]:
    """T에 마감되는 현물 봉 종류."""
    out = ["1h"]
    if t % C.INTERVAL_MS["4h"] == 0:
        out.append("4h")
    if t % C.DAY_MS == 0:
        out.append("1d")
    if (t - C.BUCKET_OFFSET_MS["1w"]) % C.INTERVAL_MS["1w"] == 0:
        out.append("1w")
    return out


def data_ready(d: SymbolData, t: int, now_ms: int | None) -> bool:
    """T의 분석·추적에 필요한 자료가 모였는가. 현물은 항상 필요, 선물은 T가 6시간 안일 때만 기다린다(now_ms=None이면 안 기다림)."""
    if not all(t - C.INTERVAL_MS[iv] in d.opens[iv] for iv in _closing(t)):
        return False
    if now_ms is None or now_ms - t > FUTURES_WAIT_MS:
        return True
    if t - C.HOUR_MS not in d.fut_opens or not d.stats or d.stats[-1]["ts"] < t - C.HOUR_MS:
        return False
    if (t - C.HOUR_MS) % FUNDING_PERIOD_MS == 0:
        i = bisect_left(d.funding, t - C.HOUR_MS, key=lambda r: r["funding_time"])
        return i < len(d.funding) and d.funding[i]["funding_time"] < t
    return True


def spot_hole(d: SymbolData, t: int) -> bool:
    """T에 마감되는 현물 봉 중 빠진 것이 모두 영구히 빠진 것인가(같은 간격의 더 늦은 봉이 이미 저장돼 있다).
    거래소에 없는 봉으로 보고 그 종목의 그 T 분석만 건너뛴다. 하나라도 더 늦은 봉이 없으면(아직 수집 전) False."""
    missing = [iv for iv in _closing(t) if t - C.INTERVAL_MS[iv] not in d.opens[iv]]
    return bool(missing) and all(max(d.opens[iv], default=-1) > t - C.INTERVAL_MS[iv] for iv in missing)


def _fundings(d: SymbolData, bar_open: int) -> list[dict] | None:
    """봉 [open, open+1h) 안의 펀딩. 이 시각까지 펀딩 이력이 전혀 없으면 None."""
    f = d.funding
    if not f or f[0]["funding_time"] >= bar_open + C.HOUR_MS:
        return None
    lo = bisect_left(f, bar_open, key=lambda r: r["funding_time"])
    hi = bisect_left(f, bar_open + C.HOUR_MS, key=lambda r: r["funding_time"])
    return f[lo:hi]


def _as_of(d: SymbolData, t: int) -> tuple[dict, dict]:
    """t까지 마감된 자료만 잘라 낸다. 미래 자료가 섞이면 AssertionError(스펙 10절)."""
    candles = {}
    for iv, rows in d.candles.items():
        end = upto(rows, "open_time", t - C.INTERVAL_MS[iv])
        candles[iv] = rows[max(0, end - LOOKBACK_BARS[iv]):end]
        assert not candles[iv] or candles[iv][-1]["open_time"] + C.INTERVAL_MS[iv] <= t, f"{iv} 봉이 t 이후에 마감됨"
    end = upto(d.fut_candles, "open_time", t - C.HOUR_MS)
    fut_candles = d.fut_candles[max(0, end - FUTURES_LOOKBACK_BARS):end]
    stats = d.stats[:upto(d.stats, "ts", t)]
    j = upto(d.funding, "funding_time", t)
    funding = d.funding[max(0, j - FUNDING_TAIL):j]
    assert not fut_candles or fut_candles[-1]["open_time"] + C.HOUR_MS <= t, "선물 봉이 t 이후에 마감됨"
    assert not stats or stats[-1]["ts"] <= t, "통계 행이 t 이후"
    assert not funding or funding[-1]["funding_time"] <= t, "펀딩 행이 t 이후"
    return candles, {"candles": fut_candles, "stats": stats, "funding": funding}


# ---------------------------------------------------------------- 장부와 반복 함수

class Book:
    """한 계좌의 열린 포지션(진입 순)과 실현 순손익. 자본 = 시작 금액 + 실현 순손익, 현금 = 자본 − 열린 증거금."""

    def __init__(self, realized_pnls=()) -> None:
        self.open: list[dict] = []  # {"id", "symbol", "interval", "opened_at", "state", "events"}
        self.realized = 0.0
        for v in realized_pnls:
            self.realized += v

    def equity(self) -> float:
        return C.START_EQUITY + self.realized

    def cash(self) -> float:
        return self.equity() - sum(r["state"]["margin"] for r in self.open)

    def has_open(self, symbol: str, interval: str) -> bool:
        return any(r["symbol"] == symbol and r["interval"] == interval for r in self.open)


def position_row(rec: dict) -> dict:
    """장부의 포지션을 autosim_positions 열로."""
    s = rec["state"]
    return {
        "symbol": rec["symbol"], "interval": rec["interval"], "side": s["side"], "status": s["status"],
        "verdict": s["verdict"], "detail": s["detail"], "plan_qty": s["plan_qty"], "leverage": s["leverage"],
        "margin": s["margin"], "liq_price": s["liq_price"], "opened_at": rec["opened_at"], "closed_at": s["closed_time"],
        "last_bar_time": s["last_bar_time"], "gross_pnl": s["gross"], "fees": s["fees"], "funding": s["funding"],
        "r_gross": s["r_gross"], "r_net": s["r_net"], "flags": s["flags"], "state": s,
    }


def _analysis_row(res: dict, symbol: str, plan: dict | None, skip: str | None) -> dict:
    perspectives = res["perspectives"]
    return {
        "symbol": symbol, "interval": res["interval"], "bar_open_time": res["bar_open_time"], "ruleset": res["ruleset"],
        "scores": res["scores"],
        "signals": None if perspectives is None else {k: v["signals"] for k, v in perspectives.items()},
        "missing": None if perspectives is None else [f"{k}.{m}" for k, v in perspectives.items() for m in v["missing"]],
        "wavg": res["wavg"], "total": res["total"], "side": res["side"], "plan": plan, "skip_reason": skip,
    }


def process_hour(t: int, datas: dict[str, SymbolData], symbols: list[str], book: Book, settings: dict,
                 analyze_after: dict[str, int], force_side: str | None = None,
                 shared: dict | None = None, ruleset: str = C.DEFAULT_RULESET) -> tuple[list, list]:
    """시각 t 하나를 처리해 장부를 갱신하고 변경 목록을 돌려준다.

    symbols: 이 T에 분석할 종목(자료가 모인 것). 추적은 열린 포지션 전부(그 종목의 1시간봉이 있으면).
    analyze_after: 봉별로 T가 이 값보다 클 때만 분석. force_side: 점수 대신 방향 고정(기준선).
    shared: 같은 T에 설정만 다른 반복(과거 검증의 세 가지)이 분석 계산을 나눠 쓰게 하는, T마다 새로 만든 dict.
    ruleset: 매매 계획 규칙(1.0·1.1).
    반환: (새 분석 [(분석 행, 새 포지션 rec 또는 None, 사건)], 갱신 [(rec, 새 사건)]).
    """
    updates: list[tuple[dict, list[dict]]] = []
    for rec in list(book.open):
        d = datas.get(rec["symbol"])
        bar = d.hours.get(t - C.HOUR_MS) if d else None
        if bar is None:
            continue
        state, events = step(rec["state"], bar, _fundings(d, bar["open_time"]))
        if state is rec["state"]:
            continue
        rec["state"] = state
        rec["events"] += events
        updates.append((rec, events))
        if state["status"] == "closed":
            book.open.remove(rec)
            book.realized += state["pnl_net"]

    new: list[tuple[dict, dict | None, list[dict]]] = []
    for symbol in sorted(symbols):
        d = datas[symbol]
        for interval in INTERVALS:
            span = C.INTERVAL_MS[interval]
            if t % span or t <= analyze_after[interval]:
                continue
            candles, futures = _as_of(d, t)
            ctx = None if shared is None else shared.setdefault((symbol, interval), {})
            res = analyze(interval, t, candles, futures, force_side, ctx, ruleset)
            plan, skip, rec, events = res["plan"], res["skip_reason"], None, []
            if plan is not None:
                if book.has_open(symbol, interval):
                    plan, skip = None, "position_open"
                else:
                    size, skip = size_position(plan, book.equity(), book.cash(), settings)
                    if size is None:
                        plan = None
                    else:
                        state, events = open_position(plan, size, t, C.EXPIRY_LTF_BARS * span)
                        if size["size_capped"]:
                            state["flags"].append("size_capped")
                        rec = {"id": None, "symbol": symbol, "interval": interval, "opened_at": t,
                               "state": state, "events": list(events)}
                        book.open.append(rec)
            new.append((_analysis_row(res, symbol, plan, skip), rec, events))
    return new, updates


# ---------------------------------------------------------------- 자동 실행

def exclusion_reason(item: dict) -> str | None:
    """추적 종목(list_symbols의 행)이 분석 대상에서 빠진 사유 코드. 대상이면 None."""
    if item["backfill_status"] != "done":
        return "backfill_failed" if item["backfill_status"] == "failed" else "backfill_pending"
    return "no_futures" if store.last_time("futures_1h", item["symbol"]) is None else None


def _eligible_symbols() -> list[str]:
    """백필이 끝났고 선물 자료가 있는 추적 종목."""
    return [s["symbol"] for s in list_symbols() if exclusion_reason(s) is None]


def run_autosim(now_ms: int) -> dict:
    """규칙(C.RULESETS)마다 저장된 시계 다음 시각부터 처리 가능한 마지막 T까지 따라잡는다. 한 프로세스에서 동시에 두 번 돌지 않는다:
    같은 때 부르면 뒤의 호출은 건너뛰지 않고 앞의 실행이 끝난 뒤 이어서 돈다(방금 받은 봉의 분석이 한 시간 늦지 않게).

    규칙마다 실행 행·시계·자본·포지션이 따로라 한 규칙의 실패가 다른 규칙의 기록에 닿지 않는다. 실패한 규칙이 있어도
    나머지 규칙을 끝까지 돌린 뒤 첫 예외를 그대로 올린다(나머지 예외는 로그).
    반환: {"status", "rulesets": {규칙: {status, processed, clock, ...}}}. 규칙별 status: stale(다른 프로세스가 먼저 처리) |
    stalled(자료 대기) | ok. 전체 status: disabled(꺼짐, rulesets 없음) | 규칙별 status 중 처음 ok가 아닌 것(모두 ok면 ok).
    선물·펀딩 수집은 collect_autosim_data()가 하므로 여기서 하지 않는다.
    """
    with _run_lock:
        settings = get_settings()["autosim"]
        if not settings["enabled"]:
            for run in store.list_runs("live"):
                if (run["params"] or {}).get("active"):
                    store.patch_run_params(run["id"], {"active": False})  # 다시 켤 때 analyze_from을 새로 잡기 위해
            return {"status": "disabled"}
        results, errors = {}, []
        for ruleset in C.RULESETS:
            try:
                results[ruleset] = _catch_up(now_ms, ruleset, settings)
            except Exception as e:
                logger.exception("autosim: 규칙 %s 실패", ruleset)
                errors.append(e)
        if errors:
            raise errors[0]
        return {"status": next((r["status"] for r in results.values() if r["status"] != "ok"), "ok"), "rulesets": results}


def _catch_up(now_ms: int, ruleset: str, settings: dict) -> dict:
    run_id = store.get_live_run_id(ruleset)
    params = store.get_run(run_id)["params"] or {}
    if not params.get("active"):
        patch = {"active": True, "analyze_from": now_ms}
        if "clock" not in params:
            patch["clock"] = floor_hour(now_ms)
        store.patch_run_params(run_id, patch)
        params = {**params, **patch}
    analyze_after = dict.fromkeys(INTERVALS, params["analyze_from"])

    book = Book(store.realized_pnls(run_id))
    for row in store.list_positions(run_id, "open"):
        book.open.append({"id": row["id"], "symbol": row["symbol"], "interval": row["interval"],
                          "opened_at": row["opened_at"], "state": row["state"], "events": []})
    eligible = _eligible_symbols()
    listed = {s["symbol"] for s in list_symbols()}
    untracked = [r for r in book.open if r["symbol"] not in listed]  # 목록에서 빠진 종목(백필 중·실패는 목록에 있다)
    symbols = sorted(set(eligible) | {r["symbol"] for r in book.open if r["symbol"] in listed})

    first_t = params["clock"] + C.HOUR_MS
    if not book.open:  # 추적할 것도 분석할 시각도 없는 구간은 건너뛴다
        first_t = max(first_t, floor_hour(params["analyze_from"]) + C.HOUR_MS)
    last_t = floor_hour(now_ms)
    result = {"status": "ok", "processed": 0, "clock": params["clock"]}
    if first_t > last_t or not (symbols or untracked):
        return result

    datas = {s: load_symbol_data(s, first_t, last_t) for s in symbols}
    for t in range(first_t, last_t + 1, C.HOUR_MS):
        ready = []
        for s in symbols:
            if data_ready(datas[s], t, now_ms):
                ready.append(s)
            elif not spot_hole(datas[s], t):
                logger.info("autosim: 자료 대기, %s에서 멈춤", t)
                return {**result, "status": "stalled", "stalled_at": t}
        closed = []  # 빠진 종목의 포지션은 이번 실행의 첫 T에 마지막 종가로 청산한다
        for rec in untracked:
            rec["state"], events = close_untracked(rec["state"], t)
            rec["events"] += events
            book.open.remove(rec)
            book.realized += rec["state"]["pnl_net"]
            closed.append((rec, events))
        untracked = []
        new, updates = process_hour(t, datas, [s for s in eligible if s in ready], book, settings, analyze_after,
                                    ruleset=ruleset)
        updates = closed + updates
        ids = store.commit_hour(
            run_id, t,
            [({**row, "run_id": run_id}, None if rec is None else position_row(rec), events) for row, rec, events in new],
            [(rec["id"], position_row(rec), events) for rec, events in updates])
        if ids is None:
            return {**result, "status": "stale"}
        for (_, rec, _), position_id in zip(new, ids):
            if rec is not None:
                rec["id"] = position_id
        result["processed"] += 1
        result["clock"] = t
    return result
