"""통계 표 (스펙 11절): 묶음, 승률 정의, 표본 부족, 기준선 비교, 입력 완전/누락."""

from __future__ import annotations

import pytest

from dashboard.backend.services.autosim.stats import compute_stats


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
