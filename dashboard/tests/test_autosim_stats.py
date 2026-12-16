"""통계 표 (스펙 11절): 묶음, 승률 정의, 표본 부족, 기준선 비교, 입력 완전/누락."""

from __future__ import annotations

import pytest

from dashboard.backend.services.autosim.stats import compare_rulesets, compute_stats


def _t(verdict="hit", r=1.0, side="LONG", interval="1h", total=60.0, scores=None, missing=(), flags=(), ruleset="1.0", r_gross=None):
    return {"interval": interval, "side": side, "total": total, "ruleset": ruleset, "verdict": verdict, "r_net": r,
            "r_gross": r + 0.05 if r_gross is None else r_gross, "flags": list(flags), "missing": list(missing),
            "scores": scores or {"htf_ltf": 60, "onchain": 40, "vpa": 50, "ict": 70, "wyckoff": 30, "safety": 80}}


def test_overall_values_by_hand():
    trades = [_t("hit", 2.0), _t("even", 0.2, flags=["ambiguous"]), _t("miss", -1.0), _t("liquidated", -1.5),
              _t("expired", 0.4), _t("open", 9.0)]
    c = compute_stats(trades)["overall"]
    assert c["n"] == 5  # 진행 중은 세지 않는다
    assert (c["wins"], c["losses"]) == (2, 2) and c["win_rate"] == pytest.approx(0.5)  # 시간 초과는 승률 분모에서 빠진다
    assert c["avg_r"] == pytest.approx((2.0 + 0.2 - 1.0 - 1.5 + 0.4) / 5)
    assert c["median_r"] == pytest.approx(0.2)
    assert c["avg_r_gross"] == pytest.approx(c["avg_r"] + 0.05)
    assert c["ambiguous_rate"] == pytest.approx(0.2)


def test_small_sample_flag_threshold_is_30():
    assert compute_stats([_t() for _ in range(29)])["overall"]["small_sample"] is True
    assert compute_stats([_t() for _ in range(30)])["overall"]["small_sample"] is False


def test_empty_cells_are_present_with_none_values():
    c = compute_stats([])["by_interval"]["4h"]
    assert c["n"] == 0 and c["win_rate"] is None and c["avg_r"] is None and c["small_sample"] is True


def test_groups_by_interval_side_and_ruleset():
    trades = [_t(interval="1h"), _t(interval="4h", side="SHORT", total=40.0), _t(interval="4h", ruleset="1.1")]
    s = compute_stats(trades)
    assert [s["by_interval"][i]["n"] for i in ("1h", "4h", "1d")] == [1, 2, 0]
    assert [s["by_side"][x]["n"] for x in ("LONG", "SHORT")] == [2, 1]
    assert {k: v["n"] for k, v in s["by_ruleset"].items()} == {"1.0": 2, "1.1": 1}


@pytest.mark.parametrize("total,label", [(30.0, "≤30"), (30.01, "30~40"), (40.0, "30~40"), (40.01, "40~47"), (47.0, "40~47"),
                                          (53.0, "53~60"), (59.99, "53~60"), (60.0, "60~70"), (69.99, "60~70"), (70.0, "≥70")])
def test_total_score_bins(total, label):
    s = compute_stats([_t(total=total)])["by_total"]
    assert [k for k, v in s.items() if v["n"] == 1] == [label]


def test_perspective_support_and_oppose_follow_trade_direction():
    long_trade = _t(side="LONG", scores={"htf_ltf": 60, "onchain": 50, "vpa": 40, "ict": 51, "wyckoff": 49, "safety": 90})
    short_trade = _t(side="SHORT", total=40.0, scores={"htf_ltf": 60, "onchain": 50, "vpa": 40, "ict": 51, "wyckoff": 49, "safety": 90})
    by = compute_stats([long_trade, short_trade])["by_perspective"]
    assert set(by) == {"htf_ltf", "onchain", "vpa", "ict", "wyckoff"}
    assert (by["htf_ltf"]["support"]["n"], by["htf_ltf"]["oppose"]["n"]) == (1, 1)  # 롱만 지지
    assert (by["vpa"]["support"]["n"], by["vpa"]["oppose"]["n"]) == (1, 1)  # 숏만 지지
    assert (by["onchain"]["support"]["n"], by["onchain"]["oppose"]["n"]) == (0, 2)  # 50은 중립 = 반대 쪽
    assert (by["ict"]["support"]["n"], by["wyckoff"]["support"]["n"]) == (1, 1)


def test_complete_and_missing_inputs_are_split():
    s = compute_stats([_t(missing=[]), _t(missing=["onchain.zoi20"]), _t(missing=["onchain.zoi20", "safety.mcap"])])["by_input"]
    assert (s["complete"]["n"], s["missing"]["n"]) == (1, 2)


def test_baseline_comparison_matches_side_and_interval_mix():
    trades = [_t(r=1.0, side="LONG", interval="1h"), _t(r=-1.0, side="SHORT", interval="1h", total=40.0)]
    base = {"always_long": [_t(r=0.2, side="LONG"), _t(r=0.4, side="LONG"), _t(r=9.0, interval="4h")],
            "always_short": [_t(r=-0.5, side="SHORT"), _t("open", r=99.0, side="SHORT")]}
    s = compute_stats(trades, base)
    assert s["by_side"]["LONG"]["baseline_avg_r"] == pytest.approx(0.3)
    assert s["by_side"]["LONG"]["diff_vs_baseline"] == pytest.approx(1.0 - 0.3)
    assert s["by_side"]["SHORT"]["diff_vs_baseline"] == pytest.approx(-1.0 - -0.5)
    assert s["overall"]["baseline_avg_r"] == pytest.approx((0.3 + -0.5) / 2)
    assert s["by_interval"]["4h"]["diff_vs_baseline"] is None  # 4h 신호 거래 없음
    assert s["baselines"]["always_long"]["overall"]["n"] == 3
    assert s["baselines"]["always_short"]["by_interval"]["1h"]["n"] == 1
    assert "baselines" not in compute_stats(trades)


# ---- 규칙 1.0·1.1 비교 (스펙 6-1절) ----

WEEK = 7 * 86_400_000
START = 1_800_000_000_000


def _c(r, week, interval="1h"):
    return {"interval": interval, "r_net": r, "closed_at": START + week * WEEK + 1000}


def _cmp_trades(weeks=10, per_week=10, delta=0.5):
    """1.1이 매주 1.0보다 평균 delta 높은 거래를 주마다 per_week건 만든다."""
    a = [_c((-0.2 if i % 2 else 0.2), w) for w in range(weeks) for i in range(per_week)]
    b = [_c(t["r_net"] + delta, w) for w, t in ((k // per_week, x) for k, x in enumerate(a))]
    return {"1.0": a, "1.1": b}


def test_compare_not_ready_before_eight_weeks_gives_no_diff_or_interval():
    out = compare_rulesets(_cmp_trades(), START, START + 7 * WEEK + 5)
    assert out["weeks"] == 7 and out["ready"] is False
    assert out["remaining_weeks"] == 1 and out["remaining_trades"] == {"1.0": 0, "1.1": 0}
    assert out["diff"] is None and out["ci95"] is None and out["conclusion"] is None and out["by_interval"] is None


def test_compare_not_ready_before_100_trades_each():
    trades = _cmp_trades(weeks=10, per_week=9)  # 90건씩
    out = compare_rulesets(trades, START, START + 10 * WEEK)
    assert out["ready"] is False and out["trades"] == {"1.0": 90, "1.1": 90}
    assert out["remaining_trades"] == {"1.0": 10, "1.1": 10} and out["remaining_weeks"] == 0
    assert out["diff"] is None


def test_compare_not_started_when_no_start_time():
    out = compare_rulesets({"1.0": [], "1.1": []}, None, START)
    assert out["weeks"] == 0 and out["ready"] is False and out["trades"] == {"1.0": 0, "1.1": 0}
    assert out["remaining_weeks"] == 8 and out["remaining_trades"] == {"1.0": 100, "1.1": 100}


def test_compare_ready_gives_diff_in_rulesets_order_and_interval_excluding_zero():
    out = compare_rulesets(_cmp_trades(delta=0.5), START, START + 10 * WEEK)
    assert out["ready"] is True and out["weeks"] == 10
    assert out["diff"] == pytest.approx(0.5)  # 1.1 - 1.0
    lo, hi = out["ci95"]
    assert lo <= 0.5 <= hi and lo > 0  # 매주 같은 차이이므로 구간이 0을 포함하지 않는다
    assert out["conclusion"] == "higher"
    assert out["by_interval"]["1h"]["diff"] == pytest.approx(0.5) and out["by_interval"]["4h"]["diff"] is None


def test_compare_interval_containing_zero_is_unknown_and_lower_is_reported():
    a = [_c(1.0 if (w + i) % 2 else -1.0, w) for w in range(10) for i in range(10)]
    b = [_c(1.0 if (w + i + w) % 2 else -1.0, w) for w in range(10) for i in range(10)]  # 주마다 앞뒤가 뒤섞여 차이가 들쭉날쭉
    out = compare_rulesets({"1.0": a, "1.1": b}, START, START + 10 * WEEK)
    assert out["ready"] and out["ci95"][0] <= 0 <= out["ci95"][1] and out["conclusion"] == "unknown"
    worse = compare_rulesets(_cmp_trades(delta=-0.5), START, START + 10 * WEEK)
    assert worse["conclusion"] == "lower" and worse["ci95"][1] < 0


def test_compare_bootstrap_is_reproducible():
    t = {"1.0": [_c(0.1 * ((i * 7) % 5 - 2), i // 10) for i in range(100)],
         "1.1": [_c(0.1 * ((i * 3) % 5 - 1), i // 10) for i in range(100)]}
    assert compare_rulesets(t, START, START + 10 * WEEK)["ci95"] == compare_rulesets(t, START, START + 10 * WEEK)["ci95"]
