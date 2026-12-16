"""통계 표 (순수 함수, 스펙 11절). 거래 목록을 받아 묶음별 값을 낸다.

거래: {interval, side, total, scores, ruleset, verdict, r_net, r_gross, flags, missing}. 진행 중(verdict=open)은 세지 않는다.
관점별 비교는 방향 점수 다섯 개(htf_ltf·onchain·vpa·ict·wyckoff)만 한다. Safety는 방향이 아니라 지지 여부가 없다.
"""

from __future__ import annotations

from statistics import mean, median

MIN_TRADES = 30  # 이보다 적은 칸은 "표본 부족"
WIN = ("hit", "even")
LOSS = ("miss", "liquidated")  # 강제 청산은 승률에서 손절로 센다
DIRECTIONAL = ("htf_ltf", "onchain", "vpa", "ict", "wyckoff")
INTERVALS = ("1h", "4h", "1d")
# 총점 구간: (이름, 해당 여부)
TOTAL_BINS = (
    ("≤30", lambda x: x <= 30),
    ("30~40", lambda x: 30 < x <= 40),
    ("40~47", lambda x: 40 < x <= 47),
    ("53~60", lambda x: 53 <= x < 60),
    ("60~70", lambda x: 60 <= x < 70),
    ("≥70", lambda x: x >= 70),
)


def _avg(values: list[float]) -> float | None:
    return mean(values) if values else None


def _cell(trades: list[dict], refs: dict | None = None) -> dict:
    """한 칸의 값. refs = {(봉, 방향): 기준선 평균 R}가 있으면 이 칸 거래와 같은 (봉, 방향) 구성의 기준선과 비교한다."""
    n = len(trades)
    wins = sum(t["verdict"] in WIN for t in trades)
    losses = sum(t["verdict"] in LOSS for t in trades)
    avg_r = _avg([t["r_net"] for t in trades])
    cell = {
        "n": n, "wins": wins, "losses": losses,
        "win_rate": wins / (wins + losses) if wins + losses else None,
        "avg_r": avg_r, "median_r": median([t["r_net"] for t in trades]) if n else None,
        "avg_r_gross": _avg([t["r_gross"] for t in trades]),
        "ambiguous_rate": sum("ambiguous" in t["flags"] for t in trades) / n if n else None,
        "small_sample": n < MIN_TRADES,
    }
    if refs is not None:
        baseline = _avg([refs[k] for t in trades if (k := (t["interval"], t["side"])) in refs])
        cell["baseline_avg_r"] = baseline
        cell["diff_vs_baseline"] = None if baseline is None or avg_r is None else avg_r - baseline
    return cell


def _supports(trade: dict, name: str) -> bool:
    score = trade["scores"][name]
    return score > 50 if trade["side"] == "LONG" else score < 50


def compute_stats(trades: list[dict], baselines: dict[str, list[dict]] | None = None) -> dict:
    """baselines = {"always_long": 거래 목록, "always_short": 거래 목록}(과거 검증만).

    반환: overall, by_interval, by_side, by_total, by_ruleset, by_perspective{이름: {support, oppose}},
    by_input{complete, missing}, baselines{이름: {overall, by_interval}}. 각 칸은 _cell의 값.
    """
    done = [t for t in trades if t["verdict"] != "open"]
    refs = None
    base_out = None
    if baselines is not None:
        closed = {name: [t for t in ts if t["verdict"] != "open"] for name, ts in baselines.items()}
        refs = {}
        for name, side in (("always_long", "LONG"), ("always_short", "SHORT")):
            for interval in INTERVALS:
                rs = [t["r_net"] for t in closed.get(name, []) if t["interval"] == interval]
                if rs:
                    refs[(interval, side)] = mean(rs)
        base_out = {name: {"overall": _cell(ts), "by_interval": {iv: _cell([t for t in ts if t["interval"] == iv]) for iv in INTERVALS}}
                    for name, ts in closed.items()}

    def cell(ts: list[dict]) -> dict:
        return _cell(ts, refs)

    out = {
        "overall": cell(done),
        "by_interval": {iv: cell([t for t in done if t["interval"] == iv]) for iv in INTERVALS},
        "by_side": {s: cell([t for t in done if t["side"] == s]) for s in ("LONG", "SHORT")},
        "by_total": {label: cell([t for t in done if t["total"] is not None and inside(t["total"])]) for label, inside in TOTAL_BINS},
        "by_ruleset": {v: cell([t for t in done if t["ruleset"] == v]) for v in sorted({t["ruleset"] for t in done})},
        "by_perspective": {
            name: {"support": cell([t for t in done if _supports(t, name)]),
                   "oppose": cell([t for t in done if not _supports(t, name)])}
            for name in DIRECTIONAL},
        "by_input": {"complete": cell([t for t in done if not t["missing"]]),
                     "missing": cell([t for t in done if t["missing"]])},
    }
    if base_out is not None:
        out["baselines"] = base_out
    return out
