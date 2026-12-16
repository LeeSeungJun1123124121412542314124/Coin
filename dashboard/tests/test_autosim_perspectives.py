"""시뮬레이터 관점 점수 여섯 개: 항·조건이 합성 봉에서 켜지고 꺼지는지(AC-2)."""

from __future__ import annotations

import math
from statistics import pstdev

import pytest

from dashboard.backend.services.autosim import perspectives as P


def _bar(o, h, low, c, v=1.0, t=0):
    return {"open_time": t, "open": o, "high": h, "low": low, "close": c, "volume": v}


def _from_closes(closes, v=1.0):
    """시가 = 직전 종가, 고가·저가 = 몸통 ±0.2."""
    bars, prev = [], closes[0]
    for i, c in enumerate(closes):
        bars.append(_bar(prev, max(prev, c) + 0.2, min(prev, c) - 0.2, c, v, i))
        prev = c
    return bars


def _zigzag(blocks, up, down, start=100.0):
    """up 상승 봉(+2씩) 뒤 down 하락 봉(−1씩)을 blocks번 반복. 상승 추세로 끝난다."""
    closes, c = [start], start
    for _ in range(blocks):
        for _ in range(up):
            c += 2
            closes.append(c)
        for _ in range(down):
            c -= 1
            closes.append(c)
    return closes[: len(closes) - down]  # 마지막 하락 구간은 떼어 고점에서 끝낸다


def _mirror(closes):
    return [2 * closes[0] - c + 0.0 for c in closes]


UP = _from_closes(_zigzag(10, 8, 6))
DOWN = _from_closes(_mirror(_zigzag(10, 8, 6)))
FLAT = _from_closes([100.0] * 100)


def _pts(result):
    return {s["code"]: s["pts"] for s in result["signals"]}


# ---------------------------------------------------------------- htf_ltf

def test_htf_ltf_uptrend_turns_all_terms_on():
    r = P.score_htf_ltf(UP, UP)
    pts = _pts(r)
    assert pts["htf_struct"] == 12 and pts["ltf_struct"] == 12
    assert 7.9 < pts["htf_slope"] <= 8 and 7.9 < pts["ltf_slope"] <= 8
    assert r["score"] == 90 and r["missing"] == []


def test_htf_ltf_downtrend_turns_terms_negative():
    r = P.score_htf_ltf(DOWN, DOWN)
    pts = _pts(r)
    assert pts["htf_struct"] == -12 and pts["ltf_struct"] == -12
    assert pts["htf_slope"] < -7.9 and r["score"] == 10


def test_htf_ltf_flat_has_no_signals_and_score_50():
    r = P.score_htf_ltf(FLAT, FLAT)
    assert r == {"score": 50, "signals": [], "missing": []}


def test_htf_ltf_terms_are_independent():
    r = P.score_htf_ltf(FLAT, UP)
    assert set(_pts(r)) == {"ltf_struct", "ltf_slope"}


def test_htf_ltf_short_htf_drops_htf_terms_and_reports_missing():
    r = P.score_htf_ltf(UP[:59], UP)
    assert r["missing"] == ["htf"]
    assert set(_pts(r)) == {"ltf_struct", "ltf_slope"}


def test_htf_ltf_last_bar_is_not_used_to_confirm_swings():
    # 39번(마지막) 봉이 34번 고점 105의 오른쪽 5번째 봉이다. 마지막 봉을 빼면 105는 확정 전이라 직전 스윙 103이 기준이 된다
    bars = [_bar(100, 100.2, 99.8, 100, 1.0, i) for i in range(40)]
    bars[20] = _bar(100, 103, 99.8, 100, 1.0, 20)
    bars[34] = _bar(100, 105, 99.8, 100, 1.0, 34)
    bars[39] = _bar(100, 104.5, 99.8, 104, 1.0, 39)
    assert _pts(P.score_htf_ltf(FLAT, bars))["ltf_struct"] == 12  # 104 > 103 (105는 미확정)
    bars.append(_bar(104, 104.2, 103.8, 104, 1.0, 40))  # 봉이 하나 더 쌓이면 105가 확정된다
    assert "ltf_struct" not in _pts(P.score_htf_ltf(FLAT, bars))  # 104 < 105


# ---------------------------------------------------------------- ict

def test_ict_uptrend_and_downtrend_signs():
    up, down = _pts(P.score_ict(UP, UP)), _pts(P.score_ict(DOWN, DOWN))
    assert up["ltf_struct"] == 5 and up["htf_struct"] == 5 and up["ltf_break"] == 3 and 10.9 < up["ltf_slope"] <= 11
    assert down["ltf_struct"] == -5 and down["htf_struct"] == -5 and down["ltf_break"] == -3
    assert P.score_ict(UP, UP)["score"] == 71 and P.score_ict(DOWN, DOWN)["score"] == 23


def test_ict_flat_is_base_47():
    assert P.score_ict(FLAT, FLAT) == {"score": 47, "signals": [], "missing": []}


def test_ict_break_is_ltf_only_and_htf_short_is_missing():
    r = P.score_ict(UP[:30], UP)
    assert r["missing"] == ["htf"] and "htf_struct" not in _pts(r)
    assert _pts(P.score_ict(FLAT, UP))["ltf_break"] == 3


# ---------------------------------------------------------------- onchain

def _noisy(n, drift):
    return [100 + drift * i + 0.5 * math.sin(i) for i in range(n)]


def test_onchain_hand_checked_without_series():
    # 펀딩비 0.0002 → fr 2 → −3×2, 롱숏 비율 1.0→1.1 → 20봉 변화 0.1×5 → −2×0.5. 나머지 항은 자료 없음 → 0
    ratios = [1.0] * 20 + [1.1]
    r = P.score_onchain([], [], [], ratios, 0.0002)
    assert r["score"] == 45  # 52 − 6 − 1
    assert _pts(r) == {"fr": -6.0, "lsr_c20": -1.0}
    assert r["missing"] == ["zp20", "zcf20", "zoi20", "c_x_o"]


def test_onchain_price_term_matches_definition():
    closes = _noisy(100, 0.1)
    z = P._z_change(closes, 20)
    v = closes[-72:]
    sd = pstdev([v[i] / v[i - 1] - 1 for i in range(len(v) - 50, len(v))])
    assert z == pytest.approx((v[-1] / v[-21] - 1) / (sd * math.sqrt(20)))
    assert _pts(P.score_onchain(closes, [], [], [], None))["zp20"] == pytest.approx(6 * min(z, 3), abs=0.01)


def test_onchain_terms_turn_on_with_data_and_off_without():
    closes = _noisy(100, 0.1)
    delta = [math.sin(i) + 0.05 * i for i in range(100)]
    oi = _noisy(100, 0.2)
    ratios = [1.0 + 0.01 * i for i in range(21)]
    full = P.score_onchain(closes, delta, oi, ratios, 0.0001)
    assert full["missing"] == []
    assert set(_pts(full)) == {"zp20", "zcf20", "fr", "zoi20", "c_x_o", "lsr_c20"}
    assert _pts(full)["zcf20"] > 0 and _pts(full)["zoi20"] > 0 and _pts(full)["c_x_o"] > 0
    assert _pts(full)["fr"] == -3 and _pts(full)["lsr_c20"] < 0
    # 각 입력을 빼면 해당 항(과 곱 항)만 사라지고 missing에 남는다
    no_delta = P.score_onchain(closes, [], oi, ratios, 0.0001)
    assert "zcf20" not in _pts(no_delta) and "c_x_o" not in _pts(no_delta) and no_delta["missing"] == ["zcf20", "c_x_o"]
    no_fr = P.score_onchain(closes, delta, oi, ratios, None)
    assert "fr" not in _pts(no_fr) and no_fr["missing"] == ["fr"]


def test_onchain_term_is_clipped_to_3_and_gaps_count_as_missing():
    closes = _noisy(100, 0.1)
    assert _pts(P.score_onchain(closes, [], [], [], 0.01))["fr"] == -9  # fr 100 → 3으로 자름
    with_gap = closes[:60] + [None] + closes[61:]
    assert "zp20" in P.score_onchain(with_gap, [], [], [], None)["missing"]


def test_onchain_score_is_clipped_0_to_100():
    ratios = [1.0] * 20 + [100.0]
    assert P.score_onchain([], [], [], ratios, 0.01)["score"] == 52 - 9 - 6


# ---------------------------------------------------------------- vpa

def _flat60():
    """동일한 봉 60개: 고가 101, 저가 99, 시가·종가 100, 거래량 1. 클라이맥스·스윕·매수 비중 모두 꺼진 상태(비중 0.5)."""
    return [_bar(100, 101, 99, 100, 1.0, i) for i in range(60)]


def test_vpa_base_is_45():
    assert P.score_vpa(_flat60()) == {"score": 45, "signals": [], "missing": []}


def test_vpa_sell_and_buy_climax():
    sell = _flat60()
    sell[-5] = _bar(101, 101.5, 98.5, 100, 10.0)  # 거래량 10배, 길이 3 = 평균 2의 1.5배, 음봉, 봉 안 위치 0.5
    assert _pts(P.score_vpa(sell)) == {"sell_climax": 12.5} and P.score_vpa(sell)["score"] == 58  # 57.5 올림
    buy = _flat60()
    buy[-5] = _bar(100, 101.5, 98.5, 100.25, 10.0)  # 양봉, 매수 추정 비중 0.5287 < 0.53
    assert _pts(P.score_vpa(buy)) == {"buy_climax": -6.25} and P.score_vpa(buy)["score"] == 39
    # 거래량이 3배 미만이거나 길이가 1.5배 미만이면 꺼진다
    weak = _flat60()
    weak[-5] = _bar(101, 101.5, 98.5, 100, 2.9)
    short = _flat60()
    short[-5] = _bar(101, 101.4, 98.6, 100, 10.0)
    assert P.score_vpa(weak)["signals"] == [] and P.score_vpa(short)["signals"] == []


def test_vpa_sweeps_need_net_three():
    bull = _flat60()
    bull[20] = _bar(100, 101, 90, 100, 1.0)  # 스윙(k=2) 저점 90
    for i in (57, 58, 59):
        bull[i] = _bar(100, 111, 89, 100, 1.0)  # 저점 90을 저가로 깨고 종가는 그 위
    assert _pts(P.score_vpa(bull)) == {"sweep": 12.5}
    two = _flat60()
    two[20] = _bar(100, 101, 90, 100, 1.0)
    for i in (58, 59):
        two[i] = _bar(100, 111, 89, 100, 1.0)
    assert P.score_vpa(two)["signals"] == []  # 순 2개는 꺼진다
    bear = _flat60()
    bear[20] = _bar(100, 110, 99, 100, 1.0)
    for i in (57, 58, 59):
        bear[i] = _bar(100, 111, 89, 100, 1.0)
    assert _pts(P.score_vpa(bear)) == {"sweep": -12.5} and P.score_vpa(bear)["score"] == 33  # 32.5 올림


def test_vpa_buy_share_threshold():
    hi, lo = _flat60(), _flat60()
    for i in range(40, 60):
        hi[i] = _bar(100, 101, 99, 100.5, 1.0, i)  # 봉 안 종가 위치 0.75
        lo[i] = _bar(100, 101, 99, 99.5, 1.0, i)   # 0.25
    assert _pts(P.score_vpa(hi)) == {"buy_share": 6.25} and P.score_vpa(hi)["score"] == 51
    assert _pts(P.score_vpa(lo)) == {"buy_share": -6.25} and P.score_vpa(lo)["score"] == 39


# ---------------------------------------------------------------- wyckoff

def _alt(n=60):
    """홀수 번째는 양봉(99.3→100.7), 짝수 번째는 음봉(100.7→99.3). 고가 101, 저가 99. 마지막이 홀수면 양봉."""
    return [_bar(99.3, 101, 99, 100.7, 1.0, i) if i % 2 else _bar(100.7, 101, 99, 99.3, 1.0, i) for i in range(n)]


def test_wyckoff_range_position_terms():
    top = _alt(60)   # 마지막(59)은 양봉, 종가 100.7 → 위치 0.85. 양봉 10 : 음봉 10 → 양음 비율 0
    assert _pts(P.score_wyckoff(top)) == {"range_pos": 6.25} and P.score_wyckoff(top)["score"] == 56
    bottom = _alt(61)  # 마지막(60)은 음봉, 종가 99.3 → 위치 0.15
    bottom = bottom[:-1] + [bottom[-1]]
    assert _pts(P.score_wyckoff(bottom)) == {"range_pos": -6.25} and P.score_wyckoff(bottom)["score"] == 44


def test_wyckoff_middle_position_is_off():
    # 최근 20봉: 양봉 9 + 도지 1(양봉 취급) : 음봉 10 → 양음 비율 0, 종가는 레인지 한가운데
    mid = _alt(59) + [_bar(100, 101, 99, 100, 1.0, 59)]
    assert P.score_wyckoff(mid) == {"score": 50, "signals": [], "missing": []}


def test_wyckoff_volume_weighted_up_down_terms():
    up = [_bar(99.5, 101, 99, 100, 1.0, i) for i in range(60)]    # 종가 위치 0.5, 전부 양봉
    down = [_bar(100.5, 101, 99, 100, 1.0, i) for i in range(60)]  # 종가 위치 0.5, 전부 음봉
    assert _pts(P.score_wyckoff(up)) == {"vol_updown": 12.5} and P.score_wyckoff(up)["score"] == 63  # 62.5 올림
    assert _pts(P.score_wyckoff(down)) == {"vol_updown": -12.5} and P.score_wyckoff(down)["score"] == 38  # 37.5 올림
    both = [_bar(99.3, 101, 99, 100.7, 1.0, i) for i in range(60)]
    assert _pts(P.score_wyckoff(both)) == {"range_pos": 6.25, "vol_updown": 12.5}
    assert P.score_wyckoff(both)["score"] == 69  # 68.75


def test_wyckoff_range_is_last_19_bars():
    # 40번 봉은 마지막 19봉(41~59번) 밖이라 극단 고가가 있어도 레인지에 들지 않는다
    bars = _alt(60)
    bars[40] = _bar(100.7, 150, 99, 99.3, 1.0, 40)
    assert _pts(P.score_wyckoff(bars)) == {"range_pos": 6.25}
    bars[41] = _bar(99.3, 150, 99, 100.7, 1.0, 41)  # 레인지 안 → 종가 위치가 0.033으로 내려간다
    assert _pts(P.score_wyckoff(bars)) == {"range_pos": -6.25}


# ---------------------------------------------------------------- safety

def _days(n, close=100.0, volume=1_000_000.0):
    return [_bar(close, close, close, close, volume, i) for i in range(n)]


def _hours(close=100.0, volume=1_000_000.0):
    return [_bar(close, close, close, close, volume, i) for i in range(24)]


def test_safety_clean_is_97_and_mcap_missing_is_reported():
    r = P.score_safety(_days(366), _hours(), 1e9)
    assert r == {"score": 97, "signals": [], "missing": []}
    assert P.score_safety(_days(366), _hours(), None)["missing"] == ["mcap"]


def test_safety_deductions_accumulate_per_item():
    # 시가총액 5천만: <1억 −12, <10억 −4, <50억 −1 모두 적용
    assert _pts(P.score_safety(_days(366), _hours(), 5e5)) == {"mcap": -17}
    # 24시간 거래대금 2.4e6(100 × 1e3 × 24): <1천만 −7, <1억 −6, <10억 −2 (100만 미만은 아님)
    r = P.score_safety(_days(366), _hours(volume=1_000.0), 1e9)
    assert _pts(r) == {"qv24": -15} and r["score"] == 82


def test_safety_spikes_days_and_clip():
    closes = [100.0]
    for i in range(1, 150):
        closes.append(closes[-1] * (1.2 if i % 30 == 0 else 1.0 if i % 30 != 1 else 1 / 1.2))
    daily = [_bar(c, c, c, c, 1_000_000.0, i) for i, c in enumerate(closes)]
    r = P.score_safety(daily, _hours(), 1e9)
    # |수익률| > 15%인 날: 30·60·90·120일의 +20%, 1·31·61·91·121일의 −16.7% = 9회 → 9×365÷149 = 22.0
    # 5 이상 −10, 10 이상 −9 누적 = −19 (50 이상은 아님), 일봉 수익률 149개 < 200 → −3
    assert _pts(r) == {"spikes": -19, "days": -3}
    # 75일째 +200% 급등(최대 일일 상승률 −5−6−9)과 한 날의 거래대금 폭증(변동계수 −6−10−4)까지 더하면 97에서 한참 내려가도 5에서 멈춘다
    wild = [dict(b, close=b["close"] * (3 if b["open_time"] >= 75 else 1), volume=1e9 if b["open_time"] == 100 else 1e6) for b in daily]
    assert P.score_safety(wild, _hours(volume=1.0), 1.0)["score"] == 5
