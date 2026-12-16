"""분석 한 건으로 엮기: 봉 목록 → 점수·판정·계획. 결정적이고 미래를 보지 않는다(AC-3)."""

from __future__ import annotations

import math
import random

import pytest

from dashboard.backend.services.autosim import constants as C
from dashboard.backend.services.autosim.analyze import analyze
from dashboard.backend.services.autosim.bars import group_bars
from dashboard.backend.services.autosim.combine import combine

H, D = C.HOUR_MS, C.DAY_MS
START = 1_767_225_600_000  # 2026-01-01 00:00 UTC (월요일 정렬 아님: 1w 칸은 offset으로 맞춘다)
DAYS = 200


def _market(seed=7, days=DAYS, trend=0.0):
    """1시간봉을 무작위 걸음으로 만들고 4h·1d·1w는 그것을 묶어서 만든다."""
    rnd = random.Random(seed)
    price, hours = 100.0, []
    for i in range(days * 24):
        o = price
        price = max(1.0, price * (1 + trend + rnd.gauss(0, 0.004)))
        hours.append({"open_time": START + i * H, "open": o, "high": max(o, price) * 1.001, "low": min(o, price) * 0.999,
                      "close": price, "volume": 100 + rnd.random() * 50})
    candles = {"1h": hours, "4h": group_bars(hours, 4 * H, 0), "1d": group_bars(hours, D, 0),
               "1w": group_bars(hours, 7 * D, C.BUCKET_OFFSET_MS["1w"])}
    fut = {
        "candles": [{"open_time": h["open_time"], "volume": h["volume"], "taker_buy_volume": h["volume"] * rnd.uniform(0.4, 0.6)} for h in hours],
        "stats": [{"ts": h["open_time"] + H, "open_interest": 1000 + 5 * math.sin(i / 7) + i * 0.01, "circ_supply": 5e6,
                   "top_long_short_ratio": 1 + 0.1 * math.sin(i / 11)} for i, h in enumerate(hours)],
        "funding": [{"funding_time": START + k * 8 * H + 1, "rate": 0.0001 * math.sin(k / 3)} for k in range(days * 3)],
    }
    return candles, fut


MARKET = _market()


def _t(interval, k):
    """k번째 마감 봉의 마감 시각(봉이 충분히 쌓인 뒤)."""
    return START + 150 * D + k * C.INTERVAL_MS[interval]


def _truncate(candles, fut, t):
    """t 이후에 마감되는 봉과 t 이후 행을 잘라낸 사본."""
    cut = {k: [b for b in v if b["open_time"] + C.INTERVAL_MS[k] <= t] for k, v in candles.items()}
    f = {"candles": [r for r in fut["candles"] if r["open_time"] + H <= t], "stats": [r for r in fut["stats"] if r["ts"] <= t],
         "funding": [r for r in fut["funding"] if r["funding_time"] <= t]}
    return cut, f


@pytest.mark.parametrize("interval", ["1h", "4h", "1d"])
def test_analysis_has_scores_total_side_and_is_deterministic(interval):
    candles, fut = MARKET
    t = _t(interval, 5)
    a = analyze(interval, t, candles, fut)
    assert a == analyze(interval, t, candles, fut)
    assert a["ruleset"] == C.RULESET_VERSION and a["interval"] == interval
    assert a["bar_open_time"] == t - C.INTERVAL_MS[interval]
    assert set(a["perspectives"]) == {"htf_ltf", "onchain", "vpa", "ict", "wyckoff", "safety"}
    assert a["scores"] == {k: v["score"] for k, v in a["perspectives"].items()}
    assert {k: a[k] for k in ("wavg", "pull", "total", "side")} == combine(a["scores"])
    assert a["side"] in ("LONG", "SHORT", "NEUTRAL")
    if a["side"] == "NEUTRAL":
        assert a["plan"] is None and a["skip_reason"] is None
    elif a["plan"] is not None:
        assert a["plan"]["side"] == a["side"] and a["skip_reason"] is None
    else:
        assert a["skip_reason"] in ("no_stop", "low_rr")


def test_every_side_and_plan_outcome_appears_over_many_bars():
    candles, fut = MARKET
    seen = set()
    for k in range(0, 600, 7):
        a = analyze("1h", _t("1h", k), candles, fut)
        seen.add((a["side"], a["skip_reason"], a["plan"] is not None))
    assert {s[0] for s in seen} >= {"LONG", "SHORT", "NEUTRAL"}
    assert ("LONG", None, True) in seen or ("SHORT", None, True) in seen


@pytest.mark.parametrize("interval", ["1h", "4h", "1d"])
def test_result_does_not_change_when_later_bars_are_appended(interval):
    # AC-3: t 뒤의 봉·선물·펀딩 행이 더 있어도 t의 분석은 같다
    candles, fut = MARKET
    for k in (0, 3, 11):
        t = _t(interval, k)
        cut_candles, cut_fut = _truncate(candles, fut, t)
        assert analyze(interval, t, candles, fut) == analyze(interval, t, cut_candles, cut_fut)


def test_changing_future_values_does_not_change_the_result():
    candles, fut = MARKET
    t = _t("1h", 9)
    base = analyze("1h", t, candles, fut)
    poisoned = {k: [dict(b) for b in v] for k, v in candles.items()}
    for k, v in poisoned.items():
        for b in v:
            if b["open_time"] + C.INTERVAL_MS[k] > t:
                b.update(open=1e9, high=1e9, low=1e-9, close=1e9, volume=1e12)
    pf = {"candles": [dict(r, volume=1e12) if r["open_time"] + H > t else r for r in fut["candles"]],
          "stats": [dict(r, open_interest=1e12) if r["ts"] > t else r for r in fut["stats"]],
          "funding": [dict(r, rate=9.0) if r["funding_time"] > t else r for r in fut["funding"]]}
    assert analyze("1h", t, poisoned, pf) == base


def test_too_few_ltf_bars_is_insufficient():
    candles, fut = MARKET
    t = START + 59 * H
    a = analyze("1h", t, candles, fut)
    assert a["skip_reason"] == "insufficient_bars" and a["scores"] is None and a["plan"] is None and a["side"] is None


def test_missing_futures_data_is_reported_not_fatal():
    candles, _ = MARKET
    a = analyze("1h", _t("1h", 2), candles, {"candles": [], "stats": [], "funding": []})
    assert {"zcf20", "zoi20", "c_x_o", "fr", "lsr_c20"} <= set(a["perspectives"]["onchain"]["missing"])
    assert a["perspectives"]["safety"]["missing"] == ["mcap"]


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_force_side_builds_plan_without_scores(side):
    candles, fut = MARKET
    t = _t("1h", 5)
    a = analyze("1h", t, candles, fut, force_side=side)
    assert a["perspectives"] is None and a["scores"] is None and a["total"] is None and a["side"] == side
    assert a["plan"] is None or a["plan"]["side"] == side
    # 점수 분석과 같은 계획 함수·가격 후보를 쓴다: 같은 방향이면 계획이 같다
    scored = analyze("1h", t, candles, fut)
    if scored["side"] == side:
        assert scored["plan"] == a["plan"]
