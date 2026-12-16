"""가격 후보(부록 A-8)와 매매 계획(스펙 6절, AC-5)."""

from __future__ import annotations

import random

import pytest

from dashboard.backend.services.autosim import constants as C
from dashboard.backend.services.autosim.levels import price_levels
from dashboard.backend.services.autosim.planner import build_plan


def _bar(o, h, low, c, v=1.0, t=0):
    return {"open_time": t, "open": o, "high": h, "low": low, "close": c, "volume": v}


def _lv(support=(), resistance=()):
    return ([{"price": p, "kind": "support", "source": "test"} for p in support]
            + [{"price": p, "kind": "resistance", "source": "test"} for p in resistance])


# ---------------------------------------------------------------- 가격 후보

def _swing_series():
    """고점 105·103·107·104(스윙 고점)과 저점 95·97·94가 있는 60봉. 마지막 종가 100."""
    bars = [_bar(100, 101, 99, 100, 1.0, i) for i in range(60)]
    for idx, hi in ((10, 105), (20, 103), (30, 107), (40, 104)):
        bars[idx] = _bar(100, hi, 99, 100, 1.0, idx)
    for idx, lo in ((15, 95), (25, 97), (35, 94)):
        bars[idx] = _bar(100, 101, lo, 100, 1.0, idx)
    return bars


def test_levels_ltf_swings_most_recent_three_each():
    r = price_levels([], _swing_series())
    highs = [(x["price"], x["source"]) for x in r if x["kind"] == "resistance" and x["source"] == "ltf_swing_high"]
    lows = [(x["price"], x["source"]) for x in r if x["kind"] == "support" and x["source"] == "ltf_swing_low"]
    assert sorted(p for p, _ in highs) == [103, 104, 107]  # 105는 네 번째로 오래된 것
    assert sorted(p for p, _ in lows) == [94, 95, 97]


def test_levels_range_and_sides_of_price():
    r = price_levels([], _swing_series())
    range_levels = {x["source"]: x["price"] for x in r if x["source"].startswith("range")}
    # 마지막 20봉(40~59번): 고가 104, 저가 99는 현재가 100 아래라 지지, 104는 저항
    assert range_levels == {"range_high": 104, "range_low": 99}
    assert all(x["price"] > 100 for x in r if x["kind"] == "resistance")
    assert all(x["price"] < 100 for x in r if x["kind"] == "support")


def test_levels_discard_wrong_side_of_price():
    bars = _swing_series()
    bars[-1] = _bar(100, 101, 95.5, 96, 1.0, 59)  # 현재가 96: 저점 97·95·94 중 97은 현재가 위라 버려진다
    r = price_levels([], bars)
    assert 97 not in [x["price"] for x in r if x["kind"] == "support"]
    assert 95 in [x["price"] for x in r if x["kind"] == "support"]


def test_levels_htf_last_swing_only_and_sweep_bars():
    htf = _swing_series()
    r = price_levels(htf, _swing_series())
    htf_levels = [x for x in r if x["source"].startswith("htf")]
    assert {(x["source"], x["price"]) for x in htf_levels} == {("htf_swing_high", 104), ("htf_swing_low", 94)}
    # HTF가 60봉 미만이면 HTF 후보는 없다
    assert not [x for x in price_levels(htf[:59], _swing_series()) if x["source"].startswith("htf")]
    # 스윕: 스윙 저점 90을 저가로 깨고 종가는 그 위인 봉의 저가가 지지 후보
    bars = [_bar(100, 101, 99, 100, 1.0, i) for i in range(60)]
    bars[20] = _bar(100, 101, 90, 100, 1.0, 20)
    bars[55] = _bar(100, 101, 89, 98, 1.0, 55)
    sweeps = [x for x in price_levels([], bars) if x["source"] == "bull_sweep"]
    assert [(x["kind"], x["price"]) for x in sweeps] == [("support", 89)]


# ---------------------------------------------------------------- 계획 (롱)

LONG_LEVELS = _lv(support=[98.5, 99, 97, 92], resistance=[101, 102, 105])


def test_long_plan_by_hand():
    plan, skip = build_plan("LONG", 100.0, 2.0, LONG_LEVELS)
    assert skip is None
    assert plan["stop"] == 97          # 종가에서 ATR 2 이상 떨어진 가장 가까운 지지: 98.5(1.5)·99(1)는 가깝다
    assert plan["entry_a"] == 100.0 and plan["weight_a"] == 0.3
    assert plan["entry_b"] == 99 and plan["weight_b"] == 0.7  # SL(97)과 A 사이, A에서 0.5 이상 떨어진 가장 가까운 지지
    assert plan["avg_entry"] == pytest.approx(0.3 * 100 + 0.7 * 99)  # 99.3
    assert plan["risk"] == pytest.approx(99.3 - 97)                  # 1R = 2.3
    assert plan["tp1"] == 102          # 평균 진입가에서 1R 이상: 101(1.7)은 가깝고 102(2.7)부터
    assert plan["tp2"] == 105
    assert plan["risk_free"] == 101    # A(100)와 TP1(102) 사이 저항 중 A에 가장 가까운 것
    assert plan["rr"] == pytest.approx((105 - 99.3) / 2.3)
    assert plan["stop"] < plan["entry_b"] < plan["entry_a"] < plan["risk_free"] < plan["tp1"] < plan["tp2"]


def test_long_plan_without_b_tp2_or_resistance_uses_fallbacks():
    plan, skip = build_plan("LONG", 100.0, 2.0, _lv(support=[97, 92], resistance=[101]))
    assert skip is None
    assert plan["entry_b"] is None and plan["weight_a"] == 1.0 and plan["weight_b"] == 0.0
    assert plan["avg_entry"] == 100.0 and plan["risk"] == 3.0
    assert plan["tp1"] == 106.0        # 101은 1R(3)보다 가까워 TP1이 못 됨 → 평균 진입가 + 2R
    assert plan["tp2"] is None
    assert plan["risk_free"] == 101    # A와 TP1 사이 저항 후보
    assert plan["rr"] == pytest.approx(2.0)
    # 저항 후보가 아예 없으면 본절 전환가는 평균 진입가와 TP1의 중간
    plan, _ = build_plan("LONG", 100.0, 2.0, _lv(support=[97]))
    assert plan["risk_free"] == pytest.approx((100.0 + 106.0) / 2)


def test_long_b_needs_to_be_above_stop_and_far_enough_from_a():
    # 99.9는 A에서 0.1(<0.5)이라 B가 못 되고, 손절과 같은 가격 97도 B가 못 된다
    plan, _ = build_plan("LONG", 100.0, 2.0, _lv(support=[99.9, 97]))
    assert plan["entry_b"] is None
    plan, _ = build_plan("LONG", 100.0, 2.0, _lv(support=[99.5, 97]))
    assert plan["entry_b"] == 99.5     # 정확히 0.5 떨어지면 통과


def test_no_stop_when_no_support_far_enough():
    assert build_plan("LONG", 100.0, 2.0, _lv(support=[99, 98.5], resistance=[105])) == (None, "no_stop")
    assert build_plan("LONG", 100.0, 2.0, []) == (None, "no_stop")


def test_low_rr_skip_when_min_rr_is_raised(monkeypatch):
    # 규칙상 TP1은 평균 진입가에서 1R 이상이라 손익비는 항상 1 이상이다. 최소 손익비를 올리면 건너뛴다
    assert build_plan("LONG", 100.0, 2.0, _lv(support=[97]))[1] is None
    monkeypatch.setattr(C, "MIN_RR", 3.0)
    assert build_plan("LONG", 100.0, 2.0, _lv(support=[97])) == (None, "low_rr")


def test_rr_is_never_below_one_by_construction():
    for sup in ([97], [97, 99], [96, 98.2, 99.4]):
        for res in ([], [100.4, 101], [103, 104.9, 120]):
            plan, skip = build_plan("LONG", 100.0, 1.5, _lv(support=sup, resistance=res))
            assert skip is None and plan["rr"] >= 1.0


# ---------------------------------------------------------------- 계획 (숏은 대칭)

def test_short_plan_is_mirror_of_long():
    mirror = [{"price": 200 - x["price"], "kind": "resistance" if x["kind"] == "support" else "support", "source": "m"}
              for x in LONG_LEVELS]
    long_plan, _ = build_plan("LONG", 100.0, 2.0, LONG_LEVELS)
    short_plan, skip = build_plan("SHORT", 100.0, 2.0, mirror)
    assert skip is None
    for key in ("entry_a", "entry_b", "avg_entry", "stop", "tp1", "tp2", "risk_free"):
        assert short_plan[key] == pytest.approx(200 - long_plan[key])
    assert short_plan["risk"] == pytest.approx(long_plan["risk"])
    assert short_plan["rr"] == pytest.approx(long_plan["rr"])
    assert short_plan["tp2"] < short_plan["tp1"] < short_plan["risk_free"] < short_plan["entry_a"] < short_plan["entry_b"] < short_plan["stop"]


def test_short_no_stop_and_fallbacks():
    assert build_plan("SHORT", 100.0, 2.0, _lv(resistance=[101]))[1] == "no_stop"
    plan, _ = build_plan("SHORT", 100.0, 2.0, _lv(resistance=[103]))
    assert plan["entry_b"] is None and plan["tp1"] == 94.0 and plan["tp2"] is None and plan["risk_free"] == 97.0


# ---------------------------------------------------------------- 검토 수정: 본절 전환가·TP1 대체값

def test_risk_free_fallback_never_below_a_when_average_is_far_below():
    # B가 체결되면 평균 진입가(99.44)가 A(100)보다 낮아, 평균과 TP1의 중간(99.87)은 A보다 불리하다 → A와 TP1의 중간
    plan, skip = build_plan("LONG", 100.0, 1.0, _lv(support=[99.2, 99.0], resistance=[100.3]))
    assert skip is None
    assert plan["avg_entry"] == pytest.approx(99.44) and plan["tp1"] == 100.3
    assert plan["risk_free"] == pytest.approx((100.0 + 100.3) / 2)
    assert plan["entry_a"] < plan["risk_free"] < plan["tp1"]


def test_tp1_fallback_takes_farther_of_two_r_and_a_plus_one_r():
    # 저항 후보가 없다: 평균 진입가 + 2R = 100.32, A + 1R = 100.44 → 먼 쪽
    plan, _ = build_plan("LONG", 100.0, 1.0, _lv(support=[99.2, 99.0]))
    assert plan["risk"] == pytest.approx(0.44)
    assert plan["tp1"] == pytest.approx(100.44)
    assert plan["risk_free"] == pytest.approx((100.0 + 100.44) / 2)
    # B가 없으면 평균 진입가 = A라서 기존 식(평균 진입가 + 2R)이 먼 쪽이다
    plan, _ = build_plan("LONG", 100.0, 2.0, _lv(support=[97]))
    assert plan["tp1"] == pytest.approx(106.0)


def _random_levels(rnd, price):
    out = []
    for _ in range(rnd.randint(0, 8)):
        out.append({"price": price * (1 - rnd.uniform(0.001, 0.08)), "kind": "support", "source": "r"})
    for _ in range(rnd.randint(0, 8)):
        out.append({"price": price * (1 + rnd.uniform(0.001, 0.08)), "kind": "resistance", "source": "r"})
    return out


def test_plan_price_order_holds_for_random_candidates():
    rnd = random.Random(20261210)
    made = 0
    for _ in range(4000):
        price = rnd.uniform(1, 100_000)
        atr = price * rnd.uniform(0.0005, 0.03)
        levels = _random_levels(rnd, price)
        for side in ("LONG", "SHORT"):
            lv = levels if side == "LONG" else [
                {**x, "price": 2 * price - x["price"], "kind": "resistance" if x["kind"] == "support" else "support"} for x in levels]
            plan, _ = build_plan(side, price, atr, lv)
            if plan is None:
                continue
            made += 1
            sign = 1 if side == "LONG" else -1
            chain = [plan["stop"], plan["entry_b"] if plan["entry_b"] is not None else plan["stop"] + (plan["entry_a"] - plan["stop"]) / 2,
                     plan["entry_a"], plan["risk_free"], plan["tp1"], plan["tp2"] if plan["tp2"] is not None else plan["tp1"] + abs(plan["tp1"]) * 1e-6 * sign]
            chain = [sign * v for v in chain]
            assert all(a < b for a, b in zip(chain, chain[1:])), (side, plan)
    assert made > 2000


# ---------------------------------------------------------------- 규칙 1.1 (스펙 6-1절)

def _mirror(price, levels):
    return [{**x, "price": 2 * price - x["price"], "kind": "resistance" if x["kind"] == "support" else "support"} for x in levels]


def test_ruleset_1_0_is_the_default_and_unknown_is_rejected():
    for seed in range(300):
        rnd = random.Random(seed)
        price, atr = rnd.uniform(1, 1000), rnd.uniform(0.001, 0.03) * 100
        levels = _random_levels(rnd, price)
        assert build_plan("LONG", price, atr, levels, "1.0") == build_plan("LONG", price, atr, levels)
    with pytest.raises(ValueError):
        build_plan("LONG", 100.0, 2.0, LONG_LEVELS, "9.9")


def test_ruleset_1_1_by_hand():
    # 1.0과 같은 후보: 손절 97, B 99, 평균 99.3, 1R 2.3. 1.1은 TP1을 A(100)에서 1R(2.3) 이상으로 잡아 102.3 이상 → 105
    plan, skip = build_plan("LONG", 100.0, 2.0, LONG_LEVELS, "1.1")
    assert skip is None
    assert plan["stop"] == 97 and plan["entry_b"] == 99 and plan["avg_entry"] == pytest.approx(99.3)
    assert plan["tp1"] == 105 and plan["tp2"] is None
    # 본절 전환가: A와 TP1 사이 저항 중 A에서 0.5R(1.15) 이상 → 101(1.0)은 가깝고 102(2.0)가 처음 통과
    assert plan["risk_free"] == 102
    assert plan["rr"] == pytest.approx((105 - 99.3) / 2.3)


def test_ruleset_1_1_risk_free_fallback_is_midpoint_of_a_and_tp1():
    plan, _ = build_plan("LONG", 100.0, 2.0, _lv(support=[97], resistance=[101]), "1.1")  # 저항 101은 0.5R(1.5)보다 가깝다
    assert plan["tp1"] == 106.0 and plan["risk_free"] == pytest.approx(103.0)
    # 후보가 TP1 자리(A에서 정확히 1R)에 있으면 TP1이 되고, 본절 전환가 후보는 엄격히 TP1 아래여야 해서 중간값이 쓰인다
    plan, _ = build_plan("LONG", 100.0, 2.0, _lv(support=[97], resistance=[103]), "1.1")
    assert plan["tp1"] == 103 and plan["risk_free"] == pytest.approx(101.5)


def test_ruleset_1_1_threshold_is_inclusive():
    # A=100, 1R=3 → 0.5R=1.5: 정확히 101.5이면 통과
    plan, _ = build_plan("LONG", 100.0, 2.0, _lv(support=[97], resistance=[101.5]), "1.1")
    assert plan["risk_free"] == 101.5
    plan, _ = build_plan("LONG", 100.0, 2.0, _lv(support=[97], resistance=[101.4]), "1.1")
    assert plan["risk_free"] == pytest.approx(103.0)


def test_ruleset_1_1_short_is_mirror_of_long():
    long_plan, _ = build_plan("LONG", 100.0, 2.0, LONG_LEVELS, "1.1")
    short_plan, skip = build_plan("SHORT", 100.0, 2.0, _mirror(100.0, LONG_LEVELS), "1.1")
    assert skip is None
    for key in ("entry_a", "entry_b", "avg_entry", "stop", "tp1", "tp2", "risk_free"):
        if long_plan[key] is None:
            assert short_plan[key] is None
        else:
            assert short_plan[key] == pytest.approx(200 - long_plan[key])


def test_ruleset_1_1_only_changes_tp1_risk_free_and_what_follows():
    rnd = random.Random(11)
    for _ in range(500):
        price = rnd.uniform(1, 100_000)
        levels = _random_levels(rnd, price)
        old, _ = build_plan("LONG", price, price * 0.01, levels, "1.0")
        new, _ = build_plan("LONG", price, price * 0.01, levels, "1.1")
        assert (old is None) == (new is None)
        if old is None:
            continue
        for key in ("side", "atr", "entry_a", "entry_b", "weight_a", "weight_b", "avg_entry", "stop", "risk"):
            assert new[key] == old[key]


def test_ruleset_1_1_distances_and_order_hold_for_random_candidates():
    rnd = random.Random(20261216)
    made = 0
    for _ in range(4000):
        price = rnd.uniform(1, 100_000)
        atr = price * rnd.uniform(0.0005, 0.03)
        levels = _random_levels(rnd, price)
        for side in ("LONG", "SHORT"):
            plan, _ = build_plan(side, price, atr, levels if side == "LONG" else _mirror(price, levels), "1.1")
            if plan is None:
                continue
            made += 1
            sign = 1 if side == "LONG" else -1
            tol = 1e-9 * price
            r = plan["risk"]
            a, rf, tp1, stop = (sign * plan[k] for k in ("entry_a", "risk_free", "tp1", "stop"))
            b = a if plan["entry_b"] is None else sign * plan["entry_b"]
            tp2 = None if plan["tp2"] is None else sign * plan["tp2"]
            assert stop < b <= a < rf < tp1 and (tp2 is None or tp1 < tp2), (side, plan)
            assert (rf - a) >= 0.5 * r - tol, (side, plan)
            assert (tp1 - a) >= 1.0 * r - tol, (side, plan)
    assert made > 2000
