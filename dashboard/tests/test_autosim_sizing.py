"""진입 금액과 손익 (AC-7)."""

from __future__ import annotations

import pytest

from dashboard.backend.services.autosim.sizing import fee, funding_cash, gross_pnl, r_multiple, size_position

PLAN = {"side": "LONG", "entry_a": 100.0, "entry_b": 95.0, "avg_entry": 96.5, "stop": 94.5, "risk": 2.0}
RISK_FIXED = {"sizing_mode": "risk_fixed", "risk_pct": 1.0, "max_leverage": 10, "leverage": 3, "margin_pct": 10}
FIXED = {**RISK_FIXED, "sizing_mode": "fixed_multiple"}


def test_hand_calculated_example():
    # 자본 10,000, 위험 1% = 100 → Q = 100 ÷ 2 = 50 (A 15개 @100, B 35개 @95)
    # 손절폭 비율 2 ÷ 96.5 = 0.0207 → 0.8 ÷ 0.0207 = 38.6 → 상한 10 → 증거금 50 × 96.5 ÷ 10 = 482.5
    size, skip = size_position(PLAN, 10_000.0, 10_000.0, RISK_FIXED)
    assert skip is None
    assert size["qty"] == pytest.approx(50.0) and size["leverage"] == 10
    assert size["margin"] == pytest.approx(482.5) and size["size_capped"] is False
    # 청산가: 평균 진입가 96.5 × (1 − 1/10 + 0.02) = 89.78 (10배 MMR 0.02)
    assert size["liq_price"] == pytest.approx(96.5 * 0.92)

    # B까지 체결된 뒤 손절 94.5: 총손익 = 15 × (94.5−100) + 35 × (94.5−95) = −82.5 − 17.5 = −100
    gross = gross_pnl("LONG", 100.0, 94.5, 15.0) + gross_pnl("LONG", 95.0, 94.5, 35.0)
    assert gross == pytest.approx(-100.0)
    # 수수료: (15×100 + 35×95 + 50×94.5) × 0.0005 = 9,550 × 0.0005 = 4.775
    fees = fee(100.0, 15.0) + fee(95.0, 35.0) + fee(94.5, 50.0)
    assert fees == pytest.approx(4.775)
    # 펀딩: 롱 50개, 직전 종가 96, 비율 0.0001 → 50 × 96 × 0.0001 = 0.48 지불
    funding = funding_cash("LONG", 50.0, 96.0, 0.0001)
    assert funding == pytest.approx(-0.48)
    # R = 손익 ÷ (1R × 계획 전체 수량 = 100)
    assert r_multiple(gross, 2.0, 50.0) == pytest.approx(-1.0, abs=1e-4)
    assert r_multiple(gross - fees + funding, 2.0, 50.0) == pytest.approx(-1.05255, abs=1e-4)


def test_risk_fixed_loss_equals_risk_pct_of_equity():
    size, _ = size_position(PLAN, 12_345.0, 12_345.0, RISK_FIXED)
    qty = size["qty"]
    loss = gross_pnl("LONG", 100.0, 94.5, 0.3 * qty) + gross_pnl("LONG", 95.0, 94.5, 0.7 * qty)
    assert loss == pytest.approx(-12_345.0 * 0.01)


def test_leverage_makes_stop_come_before_liquidation():
    # 손절폭 20% → 0.8 ÷ 0.2 = 4배, 손절폭 5% → 16배지만 상한 10배, 손절폭 90% → 최소 1배
    for risk, avg, expect in ((20.0, 100.0, 4), (5.0, 100.0, 10), (90.0, 100.0, 1)):
        plan = {**PLAN, "entry_b": None, "avg_entry": avg, "entry_a": avg, "stop": avg - risk, "risk": risk}
        assert size_position(plan, 10_000.0, 10_000.0, RISK_FIXED)[0]["leverage"] == expect


def test_risk_fixed_caps_quantity_to_available_cash():
    size, _ = size_position(PLAN, 10_000.0, 200.0, RISK_FIXED)
    assert size["size_capped"] is True
    assert size["margin"] == pytest.approx(200.0)
    assert size["qty"] == pytest.approx(200.0 * 10 / 96.5)


def test_fixed_multiple_and_liquidation_below_stop():
    # 증거금 10% = 1,000, 3배 → 명목 3,000 ÷ 96.5
    size, _ = size_position(PLAN, 10_000.0, 10_000.0, FIXED)
    assert size["qty"] == pytest.approx(3_000.0 / 96.5) and size["leverage"] == 3 and size["margin"] == pytest.approx(1_000.0)
    # 고정 배수는 손절이 멀면 손절 전에 청산가에 닿는다: 20배 청산가 96.5 × 0.975 = 94.09 > 손절 90
    wide = {**PLAN, "stop": 90.0, "risk": 6.5}
    size, _ = size_position(wide, 10_000.0, 10_000.0, {**FIXED, "leverage": 20})
    assert size["liq_price"] == pytest.approx(96.5 * 0.975) and size["liq_price"] > wide["stop"]


def test_no_margin():
    assert size_position(PLAN, 10_000.0, 0.0, RISK_FIXED) == (None, "no_margin")
    assert size_position(PLAN, 10_000.0, 500.0, FIXED) == (None, "no_margin")  # 필요 증거금 1,000 > 500


def test_short_symmetry():
    short = {"side": "SHORT", "entry_a": 100.0, "entry_b": 105.0, "avg_entry": 103.5, "stop": 105.5, "risk": 2.0}
    size, _ = size_position(short, 10_000.0, 10_000.0, RISK_FIXED)
    assert size["qty"] == pytest.approx(50.0) and size["liq_price"] == pytest.approx(103.5 * 1.08)
    assert gross_pnl("SHORT", 100.0, 94.0, 10.0) == pytest.approx(60.0)
    assert funding_cash("SHORT", 50.0, 96.0, 0.0001) == pytest.approx(0.48)  # 양수 펀딩비는 숏이 받는다


def _long_plan(a, b, stop):
    avg = a if b is None else 0.3 * a + 0.7 * b
    return {"side": "LONG", "entry_a": a, "entry_b": b, "avg_entry": avg, "stop": stop, "risk": avg - stop}


def test_leverage_uses_stop_width_from_entry_a():
    # A 100, B 90, 손절 80: 평균 진입가 93 기준이면 5배지만 A만 체결돼도 손절이 먼저 오려면 20% → 4배
    size, _ = size_position(_long_plan(100.0, 90.0, 80.0), 10_000.0, 10_000.0, RISK_FIXED)
    assert size["leverage"] == 4


def test_stop_comes_before_liquidation_whether_or_not_b_fills():
    import random

    from dashboard.backend.services.autosim.sizing import calc_liquidation_price
    rnd = random.Random(7)
    for _ in range(3000):
        a = rnd.uniform(10, 1000)
        stop = a * (1 - rnd.uniform(0.005, 0.5))
        b = None if rnd.random() < 0.3 else stop + (a - stop) * rnd.uniform(0.05, 0.95)
        for side in ("LONG", "SHORT"):
            sign = 1 if side == "LONG" else -1
            plan = _long_plan(a, b, stop)
            if side == "SHORT":
                plan = {"side": "SHORT", **{k: 2 * a - plan[k] for k in ("entry_a", "avg_entry", "stop")},
                        "entry_b": None if b is None else 2 * a - b, "risk": plan["risk"]}
            size, _ = size_position(plan, 10_000.0, 1e12, {**RISK_FIXED, "max_leverage": 10})
            for avg in {plan["entry_a"], plan["avg_entry"]}:
                liq = calc_liquidation_price(avg, size["leverage"], "long" if side == "LONG" else "short")
                assert sign * liq < sign * plan["stop"], (side, plan, size["leverage"])
