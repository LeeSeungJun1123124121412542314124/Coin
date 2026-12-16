"""포지션 추적 상태 기계 (순수 함수, 스펙 7절).

1시간봉 한 개와 그 봉 사이의 펀딩 목록을 받아 다음 상태와 사건 목록을 돌려준다. 숏은 가격 부호를 뒤집어
롱과 같은 식으로 계산한다. 상태는 실제 가격 좌표로 저장한다. 한 봉 안의 선후는 알 수 없으므로 불리한 쪽을
먼저 처리하고 `ambiguous` 플래그를 남긴다.
"""

from __future__ import annotations

from ..sim_engine import calc_liquidation_price
from . import constants as C
from .sizing import fee, funding_cash, gross_pnl, r_multiple


def _event(kind: str, time: int, price: float, qty: float, fee_paid: float = 0.0, pnl: float = 0.0) -> dict:
    return {"kind": kind, "ts": time, "price": price, "qty": qty, "fee": fee_paid, "pnl": pnl}


def _liq(side: str, avg: float, leverage: int) -> float:
    return calc_liquidation_price(avg, leverage, "long" if side == "LONG" else "short")


def open_position(plan: dict, size: dict, entry_time: int, expiry_ms: int) -> tuple[dict, list[dict]]:
    """신호 봉 종가(entry_time = 그 봉의 마감 시각)에 A가 체결된 상태. B는 대기."""
    plan_qty = size["qty"]
    qty_a = plan_qty * plan["weight_a"]
    state = {
        "side": plan["side"], "plan_qty": plan_qty, "leverage": size["leverage"], "margin": size["margin"],
        "risk": plan["risk"], "entry_a": plan["entry_a"], "entry_b": plan["entry_b"],
        "qty_a": qty_a, "qty_b": plan_qty - qty_a, "b_pending": plan["entry_b"] is not None, "b_filled": False,
        "stop": plan["stop"], "risk_free": plan["risk_free"], "tp1": plan["tp1"], "tp2": plan["tp2"],
        "held": qty_a, "avg": plan["entry_a"], "liq_price": _liq(plan["side"], plan["entry_a"], size["leverage"]),
        "base_qty": None, "risk_free_hit": False, "tp1_hit": False, "tp2_hit": False,
        "gross": 0.0, "fees": fee(plan["entry_a"], qty_a), "funding": 0.0,
        "flags": [], "last_close": plan["entry_a"], "last_bar_time": entry_time - C.HOUR_MS,
        "expires_at": entry_time + expiry_ms, "status": "open", "verdict": "open", "detail": None,
        "closed_time": None, "pnl_net": None, "r_gross": None, "r_net": None,
    }
    return state, [_event("entry_a", entry_time, plan["entry_a"], qty_a, state["fees"])]


def _flag(s: dict, name: str) -> None:
    if name not in s["flags"]:
        s["flags"].append(name)


def _sell(s: dict, events: list[dict], kind: str, time: int, price: float, qty: float) -> None:
    qty = min(qty, s["held"])
    pnl = gross_pnl(s["side"], s["avg"], price, qty)
    paid = fee(price, qty)
    s["gross"] += pnl
    s["fees"] += paid
    s["held"] -= qty
    events.append(_event(kind, time, price, qty, paid, pnl))


def _finalize(s: dict, kind: str, time: int) -> None:
    """전량 청산이 끝난 포지션의 판정·플래그·손익을 정한다. kind: stop·breakeven·liquidation·expired·tp."""
    if kind == "liquidation":
        s["verdict"] = "liquidated"
    elif s["tp1_hit"]:
        s["verdict"], s["detail"] = "hit", "TP2" if s["tp2_hit"] else "TP1"
    elif kind == "expired":
        s["verdict"] = "expired"
    else:
        s["verdict"] = "even" if s["risk_free_hit"] else "miss"
    if s["entry_b"] is not None and not s["b_filled"]:
        _flag(s, "partial")
    s["status"], s["closed_time"] = "closed", time
    s["pnl_net"] = s["gross"] - s["fees"] + s["funding"]
    s["r_gross"] = r_multiple(s["gross"], s["risk"], s["plan_qty"])
    s["r_net"] = r_multiple(s["pnl_net"], s["risk"], s["plan_qty"])


def _exit_all(s: dict, events: list[dict], kind: str, time: int, price: float) -> None:
    _sell(s, events, kind, time, price, s["held"])
    _finalize(s, kind, time)


def close_untracked(state: dict, time: int) -> tuple[dict, list[dict]]:
    """추적 목록에서 빠진 종목의 열린 포지션을 마지막으로 처리한 종가로 전량 청산한다(판정은 시간 초과와 같은 규칙, 스펙 9절)."""
    s = {**state, "flags": list(state["flags"])}
    events: list[dict] = []
    _flag(s, "untracked")
    _exit_all(s, events, "expired", time, s["last_close"])
    return s, events


def step(state: dict, bar: dict, fundings: list[dict] | None) -> tuple[dict, list[dict]]:
    """1시간봉 하나를 처리한다. fundings = 이 봉 안의 펀딩 [{funding_time, rate}], 펀딩 이력이 없으면 None.

    state가 닫혔거나 이미 처리한 봉이면 그대로 돌려준다(중복 실행 안전).
    """
    if state["status"] != "open" or bar["open_time"] <= state["last_bar_time"]:
        return state, []
    s = {**state, "flags": list(state["flags"])}
    events: list[dict] = []
    t = bar["open_time"]
    sign = 1 if s["side"] == "LONG" else -1
    # 롱 좌표(m): 숏이면 가격 부호를 뒤집고 고가·저가를 맞바꾼다
    o = sign * bar["open"]
    h, low = (bar["high"], bar["low"]) if sign == 1 else (-bar["low"], -bar["high"])

    if fundings is None:
        _flag(s, "funding_missing")
    else:
        for f in fundings:
            cash = funding_cash(s["side"], s["held"], s["last_close"], f["rate"])
            s["funding"] += cash
            events.append(_event("funding", f["funding_time"], s["last_close"], s["held"], 0.0, cash))

    # 다음에 닿아야 하는 유리한 가격
    if not s["risk_free_hit"]:
        next_up = sign * s["risk_free"]
    elif not s["tp1_hit"]:
        next_up = sign * s["tp1"]
    else:
        next_up = sign * s["tp2"] if s["tp2"] is not None else float("inf")
    favorable_possible = h >= next_up

    # 1. 불리한 쪽 먼저: B 체결 → 청산·손절
    b_filled_now = False
    # A만의 청산가가 B보다 진입가에 가까우면 B에 닿기 전에 청산된다(아래 청산 판정이 처리)
    if s["b_pending"] and low <= sign * s["entry_b"] and sign * s["liq_price"] <= sign * s["entry_b"]:
        qty_b, price_b = s["qty_b"], s["entry_b"]
        s["avg"] = (s["avg"] * s["held"] + price_b * qty_b) / (s["held"] + qty_b)
        s["held"] += qty_b
        paid = fee(price_b, qty_b)
        s["fees"] += paid
        s["b_pending"] = False
        s["liq_price"] = _liq(s["side"], s["avg"], s["leverage"])
        s["b_filled"] = True
        events.append(_event("entry_b", t, price_b, qty_b, paid))
        b_filled_now = True
    liq_first = sign * s["liq_price"] > sign * s["stop"]
    level = sign * (s["liq_price"] if liq_first else s["stop"])
    if low <= level:
        kind = "liquidation" if liq_first else ("breakeven" if s["risk_free_hit"] else "stop")
        price = level if liq_first else min(level, o)  # 시가가 손절선 밖으로 갭하면 시가에 체결(보수적)
        if favorable_possible:
            _flag(s, "ambiguous")
        _exit_all(s, events, kind, t, sign * price)
        return _finish(s, bar, events)
    if b_filled_now and favorable_possible:
        _flag(s, "ambiguous")

    # 2. 유리한 쪽: 가격 순서대로
    if not s["risk_free_hit"] and h >= sign * s["risk_free"]:
        s["b_pending"] = False
        s["base_qty"] = s["held"]
        s["risk_free_hit"] = True
        _sell(s, events, "risk_free", t, s["risk_free"], C.EXIT_RISK_FREE_PCT * s["base_qty"])
        s["stop"] = s["avg"]
        # 손절 기준이 옮겨진 봉의 저가가 새 기준에 닿으면 TP1·TP2보다 본절 청산이 먼저(보수적)
        if low <= sign * s["stop"]:
            _flag(s, "ambiguous")
            _exit_all(s, events, "breakeven", t, s["stop"])
            return _finish(s, bar, events)
    if s["risk_free_hit"] and not s["tp1_hit"] and h >= sign * s["tp1"]:
        s["tp1_hit"] = True
        qty = s["held"] if s["tp2"] is None else C.EXIT_TP1_PCT * s["base_qty"]
        _sell(s, events, "tp1", t, s["tp1"], qty)
    if s["tp1_hit"] and s["tp2"] is not None and not s["tp2_hit"] and s["held"] > 0 and h >= sign * s["tp2"]:
        s["tp2_hit"] = True
        _sell(s, events, "tp2", t, s["tp2"], s["held"])
    if s["held"] <= 0:
        _finalize(s, "tp", t)
        return _finish(s, bar, events)

    # 3. 시간 초과
    if t + C.HOUR_MS >= s["expires_at"]:
        _exit_all(s, events, "expired", t, bar["close"])
    return _finish(s, bar, events)


def _finish(s: dict, bar: dict, events: list[dict]) -> tuple[dict, list[dict]]:
    s["last_close"], s["last_bar_time"] = bar["close"], bar["open_time"]
    return s, events
