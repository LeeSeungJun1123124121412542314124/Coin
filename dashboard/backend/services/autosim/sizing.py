"""진입 금액·수수료·펀딩·손익 (순수 함수, 스펙 8절)."""

from __future__ import annotations

from ..sim_engine import _get_mmr, calc_liquidation_price
from . import constants as C


def _leverage(stop_width: float, max_leverage: int) -> int:
    """max_leverage 이하에서 손절 폭 ≤ 0.8 × (1/L − 유지증거금률(L))을 만족하는 가장 큰 정수. 없으면 1."""
    for lev in range(max_leverage, 1, -1):
        if stop_width <= C.LIQ_STOP_MARGIN * (1 / lev - _get_mmr(lev)):
            return lev
    return 1


def size_position(plan: dict, equity: float, cash: float, settings: dict) -> tuple[dict | None, str | None]:
    """(진입 크기, None) 또는 (None, "no_margin"). equity = 시작 금액 + 실현 순손익, cash = 쓸 수 있는 현금.

    진입 크기: qty(계획 전체 수량), leverage, margin, liq_price, size_capped.
    """
    avg = plan["avg_entry"]
    if settings["sizing_mode"] == "risk_fixed":
        qty = equity * settings["risk_pct"] / 100 / plan["risk"]
        stop_width = abs(plan["entry_a"] - plan["stop"]) / plan["entry_a"]  # B 미체결(A만)에서도 손절이 먼저 오도록 A 기준
        leverage = _leverage(stop_width, settings["max_leverage"])
        margin = qty * avg / leverage
        capped = margin > cash
        if capped:
            margin = cash
            qty = margin * leverage / avg
    else:
        leverage = settings["leverage"]
        margin = equity * settings["margin_pct"] / 100
        qty = margin * leverage / avg
        capped = False
    if margin <= 0 or margin > cash:
        return None, "no_margin"
    liq = calc_liquidation_price(avg, leverage, "long" if plan["side"] == "LONG" else "short")
    return {"qty": qty, "leverage": leverage, "margin": margin, "liq_price": liq, "size_capped": capped}, None


def fee(price: float, qty: float) -> float:
    return price * qty * C.FEE_RATE


def gross_pnl(side: str, entry: float, exit_price: float, qty: float) -> float:
    return (exit_price - entry) * qty if side == "LONG" else (entry - exit_price) * qty


def funding_cash(side: str, qty: float, price: float, rate: float) -> float:
    """펀딩으로 늘거나 줄어드는 현금. 양수 펀딩비는 롱이 지불(음수), 숏이 수취(양수)."""
    amount = qty * price * rate
    return -amount if side == "LONG" else amount


def r_multiple(pnl: float, risk: float, plan_qty: float) -> float:
    """R = 손익 ÷ (1R × 계획 전체 수량). B가 체결되지 않아도 분모는 계획 전체 수량이다."""
    return pnl / (risk * plan_qty)
