"""포지션 추적 상태 기계 (AC-6). 롱 시나리오를 만들고 가격을 200에서 뒤집어 숏 시나리오로도 돌린다."""

from __future__ import annotations

import pytest

from dashboard.backend.services.autosim.sizing import fee
from dashboard.backend.services.autosim.tracker import open_position, step

H = 3_600_000
T = 1_800_000_000_000

LONG_PLAN = {"side": "LONG", "entry_a": 100.0, "entry_b": 99.0, "weight_a": 0.3, "weight_b": 0.7, "avg_entry": 99.3,
             "stop": 97.0, "risk": 2.3, "risk_free": 101.0, "tp1": 102.0, "tp2": 105.0}


def _size(leverage=5):
    return {"qty": 100.0, "leverage": leverage, "margin": 2000.0}


def _mirror_plan(p):
    out = dict(p, side="SHORT")
    for k in ("entry_a", "entry_b", "avg_entry", "stop", "risk_free", "tp1", "tp2"):
        out[k] = None if p[k] is None else 200 - p[k]
    return out


def _bars(rows, mirror=False):
    """rows: [(시가, 고가, 저가, 종가)]. 첫 봉의 open_time = 진입 시각."""
    out = []
    for i, (o, h, low, c) in enumerate(rows):
        b = {"open_time": T + i * H, "open": o, "high": h, "low": low, "close": c, "volume": 1.0}
        if mirror:
            b.update(open=200 - o, high=200 - low, low=200 - h, close=200 - c)
        out.append(b)
    return out


def _run(rows, side="LONG", plan=None, leverage=5, expiry_bars=100, fundings={}):
    mirror = side == "SHORT"
    base = plan or LONG_PLAN
    state, events = open_position(_mirror_plan(base) if mirror else base, _size(leverage), T, expiry_bars * H)
    all_events = list(events)
    for b in _bars(rows, mirror):
        state, ev = step(state, b, fundings.get(b["open_time"], []) if fundings is not None else None)
        all_events += ev
    return state, all_events


def _kinds(events):
    return [e["kind"] for e in events]


def _price(x, side):
    return x if side == "LONG" else 200 - x


SIDES = pytest.mark.parametrize("side", ["LONG", "SHORT"])

QUIET = (100, 100.5, 99.5, 100)


@SIDES
def test_hit_tp2_with_b_never_filled(side):
    s, ev = _run([QUIET, (100, 101.2, 100.1, 101), (101, 102.5, 100.5, 102), (102, 105.5, 101.5, 105)], side)
    assert (s["status"], s["verdict"], s["detail"]) == ("closed", "hit", "TP2")
    assert _kinds(ev) == ["entry_a", "risk_free", "tp1", "tp2"]
    # 기준 수량 30(A만): 25% = 7.5 @101, 50% = 15 @102, 나머지 7.5 @105
    assert [e["qty"] for e in ev[1:]] == [7.5, 15.0, 7.5]
    assert [e["price"] for e in ev[1:]] == [_price(101, side), _price(102, side), _price(105, side)]
    assert s["gross"] == pytest.approx(7.5 * 1 + 15 * 2 + 7.5 * 5)
    assert s["fees"] == pytest.approx(fee(_price(100, side), 30) + fee(_price(101, side), 7.5) + fee(_price(102, side), 15) + fee(_price(105, side), 7.5))
    assert s["r_gross"] == pytest.approx(75 / 230) and s["r_net"] == pytest.approx((75 - s["fees"]) / 230)
    assert "partial" in s["flags"] and "ambiguous" not in s["flags"]


@SIDES
def test_risk_free_cancels_b_and_moves_stop_to_average(side):
    s, ev = _run([QUIET, (100, 101.2, 100.1, 101)], side)
    assert s["status"] == "open" and s["b_pending"] is False and s["risk_free_hit"] is True
    assert s["stop"] == _price(100.0, side)  # 체결 평균가(A만 체결)
    assert s["held"] == pytest.approx(30 - 7.5)


@SIDES
def test_hit_stays_hit_when_stopped_at_breakeven_after_tp1(side):
    s, ev = _run([QUIET, (100, 101.2, 100.1, 101), (101, 102.5, 100.5, 102), (102, 102.2, 99.8, 100)], side)
    assert (s["verdict"], s["detail"]) == ("hit", "TP1")
    assert _kinds(ev)[-1] == "breakeven" and ev[-1]["price"] == _price(100.0, side)


@SIDES
def test_even_when_back_to_average_before_tp1(side):
    s, ev = _run([QUIET, (100, 101.2, 100.1, 101), (101, 101.3, 99.9, 100)], side)
    assert s["verdict"] == "even" and s["detail"] is None
    assert s["gross"] == pytest.approx(7.5 * 1)  # 25%만 +1, 나머지 22.5는 본전


@SIDES
def test_miss_after_b_filled_loses_exactly_one_r(side):
    s, ev = _run([(100, 100.2, 98.9, 99.2), (99, 99.5, 96.5, 97)], side)
    assert _kinds(ev) == ["entry_a", "entry_b", "stop"]
    assert s["verdict"] == "miss" and "partial" not in s["flags"]
    assert s["gross"] == pytest.approx(30 * (97 - 100) + 70 * (97 - 99))  # −230 = −1R × 100
    assert s["r_gross"] == pytest.approx(-1.0)
    assert s["pnl_net"] == pytest.approx(s["gross"] - s["fees"])


@SIDES
def test_liquidated_when_liquidation_is_closer_than_stop(side):
    # 20배 청산가 = 100 × (1 − 0.05 + 0.025) = 97.5 > 손절 97 → 손절 전에 청산
    no_b = dict(LONG_PLAN, entry_b=None, weight_a=1.0, weight_b=0.0, avg_entry=100.0, risk=3.0)
    s, ev = _run([(100, 100.2, 97.4, 97.6)], side, plan=no_b, leverage=20)
    assert s["verdict"] == "liquidated" and _kinds(ev)[-1] == "liquidation"
    assert ev[-1]["price"] == pytest.approx(_price(97.5, side))
    # 3배면 청산가는 한참 아래 → 손절이 먼저
    s, ev = _run([(100, 100.2, 96.9, 97.6)], side, plan=no_b, leverage=3)
    assert s["verdict"] == "miss"


@SIDES
def test_expired_after_ltf_100_bars_closes_at_that_hours_close(side):
    s, ev = _run([QUIET, QUIET, (100, 100.4, 99.6, 100.3)], side, expiry_bars=3)
    assert s["verdict"] == "expired" and _kinds(ev)[-1] == "expired"
    assert ev[-1]["price"] == _price(100.3, side) and s["closed_time"] == T + 2 * H
    still, _ = _run([QUIET, QUIET], side, expiry_bars=3)
    assert still["status"] == "open"


@SIDES
def test_ambiguous_bar_stop_comes_first(side):
    # 한 봉에서 손절선(97)과 본절 전환가(101)를 모두 지나감 → 손절 먼저 + ambiguous
    s, ev = _run([(100, 101.5, 96.5, 100)], side)
    assert s["verdict"] == "miss" and "ambiguous" in s["flags"]
    assert _kinds(ev) == ["entry_a", "entry_b", "stop"]


@SIDES
def test_ambiguous_when_stop_moved_and_low_touches_it_same_bar(side):
    s, ev = _run([QUIET, (100, 101.2, 99.9, 101)], side)  # 본절 전환 + 같은 봉 저가가 새 손절선 100 아래
    assert s["verdict"] == "even" and "ambiguous" in s["flags"]


@SIDES
def test_b_fill_and_risk_free_in_one_bar_ends_at_breakeven(side):
    # B(99)가 체결되고 같은 봉에서 본절 전환가(101)까지 오르면, 새 손절선(평균 99.3)이 같은 봉 저가 98.9 위라 보수적으로 본절 종료
    s, ev = _run([(100, 101.2, 98.9, 101)], side)
    assert "ambiguous" in s["flags"] and s["verdict"] == "even"
    assert _kinds(ev) == ["entry_a", "entry_b", "risk_free", "breakeven"]
    assert s["base_qty"] == pytest.approx(100.0)  # B까지 체결된 수량이 기준 수량
    assert s["gross"] == pytest.approx(25 * (101 - 99.3))


@SIDES
def test_gap_through_stop_fills_at_open(side):
    s, ev = _run([(95, 96, 94, 95.5)], side)
    assert ev[-1]["kind"] == "stop" and ev[-1]["price"] == _price(95.0, side)
    assert s["r_gross"] < -1.0


@SIDES
def test_same_bar_twice_changes_nothing(side):
    state, _ = open_position(LONG_PLAN if side == "LONG" else _mirror_plan(LONG_PLAN), _size(), T, 100 * H)
    bar = _bars([(100, 101.2, 100.1, 101)], side == "SHORT")[0]
    once, _ = step(state, bar, [])
    twice, ev = step(once, bar, [])
    assert twice == once and ev == []


@SIDES
def test_funding_paid_by_long_received_by_short(side):
    f = {T: [{"funding_time": T + 1, "rate": 0.0001}]}
    s, ev = _run([QUIET], side, fundings=f)
    # 보유 30개 × 직전 종가 100(롱) 또는 100(숏 100) × 0.0001
    expected = -0.3 if side == "LONG" else 0.3
    assert s["funding"] == pytest.approx(expected) and ev[-1]["kind"] == "funding"
    none_s, _ = _run([QUIET], side, fundings=None)
    assert "funding_missing" in none_s["flags"]


def test_closed_position_ignores_further_bars():
    s, _ = _run([(100, 100.2, 98.9, 99.2), (99, 99.5, 96.5, 97)])
    again, ev = step(s, _bars([QUIET] * 5)[4], [])
    assert again is s and ev == []


# ---------------------------------------------------------------- 검토 수정

@SIDES
def test_breakeven_exit_comes_before_tp1_when_stop_moved_bar_touches_it(side):
    # 한 봉에서 본절 전환가(101)·TP1(102)까지 오르고 저가(99.9)가 새 손절선(A만 체결, 평균 100) 아래: 본절 청산이 먼저
    s, ev = _run([(100, 102.5, 99.9, 102)], side)
    assert _kinds(ev) == ["entry_a", "risk_free", "breakeven"]
    assert s["verdict"] == "even" and s["tp1_hit"] is False
    assert "ambiguous" in s["flags"]
    # 저가가 새 손절선에 닿지 않으면 그대로 TP1까지 간다
    s, ev = _run([(100, 102.5, 100.1, 102)], side)
    assert _kinds(ev) == ["entry_a", "risk_free", "tp1"] and s["tp1_hit"] is True


@SIDES
def test_liquidation_before_b_fill_when_a_only_liquidation_is_closer_than_b(side):
    # 20배 A만의 청산가 97.5가 B(95)보다 진입가에 가깝다: B 체결 전에 청산, 수량은 A 몫(30)뿐
    plan = dict(LONG_PLAN, entry_b=95.0, avg_entry=96.5, stop=90.0, risk=6.5, risk_free=102.0, tp1=110.0, tp2=None)
    s, ev = _run([(100, 100.2, 94.0, 94.5)], side, plan=plan, leverage=20)
    assert _kinds(ev) == ["entry_a", "liquidation"]
    assert ev[-1]["price"] == pytest.approx(_price(97.5, side)) and ev[-1]["qty"] == pytest.approx(30.0)
    assert s["verdict"] == "liquidated" and "partial" in s["flags"]
    # 청산가가 B보다 먼 경우(3배)에는 B가 먼저 체결된다
    s, ev = _run([(100, 100.2, 94.0, 94.5)], side, plan=plan, leverage=3)
    assert _kinds(ev)[:2] == ["entry_a", "entry_b"]
