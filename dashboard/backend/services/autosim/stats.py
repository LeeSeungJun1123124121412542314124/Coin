"""통계 표 (순수 함수, 스펙 11절). 거래 목록을 받아 묶음별 값을 낸다.

거래: {interval, side, total, scores, ruleset, verdict, r_net, r_gross, flags, missing}. 진행 중(verdict=open)은 세지 않는다.
관점별 비교는 방향 점수 다섯 개(htf_ltf·onchain·vpa·ict·wyckoff)만 한다. Safety는 방향이 아니라 지지 여부가 없다.
"""

from __future__ import annotations

import random
from statistics import mean, median

from . import constants as C

MIN_TRADES = 30  # 이보다 적은 칸은 "표본 부족"
# 규칙 1.0·1.1 비교의 판단 기준 (스펙 6-1절)
WEEK_MS = 7 * C.DAY_MS
COMPARE_MIN_WEEKS = 8
COMPARE_MIN_TRADES = 100
BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 20261216  # 같은 거래 목록이면 같은 구간이 나오게 고정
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


def _week_bootstrap(trades: dict[str, list[dict]], start_ms: int, buckets: int) -> list[float] | None:
    """주 단위 부트스트랩: 같은 주 묶음을 두 규칙에 똑같이 복원 추출해 평균 R 차이(1.1 − 1.0)를 낸다. 구간 [2.5%, 97.5%]."""
    sums = {v: [[0.0, 0] for _ in range(buckets)] for v in ("1.0", "1.1")}
    for v, ts in trades.items():
        for t in ts:
            cell = sums[v][min(buckets - 1, max(0, (t["closed_at"] - start_ms) // WEEK_MS))]
            cell[0] += t["r_net"]
            cell[1] += 1
    rng = random.Random(BOOTSTRAP_SEED)
    diffs = []
    for _ in range(BOOTSTRAP_RESAMPLES):
        picks = rng.choices(range(buckets), k=buckets)
        n10, n11 = sum(sums["1.0"][i][1] for i in picks), sum(sums["1.1"][i][1] for i in picks)
        if n10 and n11:
            diffs.append(sum(sums["1.1"][i][0] for i in picks) / n11 - sum(sums["1.0"][i][0] for i in picks) / n10)
    if not diffs:
        return None
    diffs.sort()
    return [diffs[int(0.025 * (len(diffs) - 1))], diffs[int(round(0.975 * (len(diffs) - 1)))]]


def compare_rulesets(trades: dict[str, list[dict]], start_ms: int | None, now_ms: int) -> dict:
    """자동 실행의 규칙 1.0·1.1 비교 (스펙 6-1절). trades = {"1.0": 닫힌 거래, "1.1": 닫힌 거래}, 거래: {interval, r_net, closed_at}.
    start_ms = 첫 분석 시작 시각(없으면 아직 시작 전).

    기준(시작 뒤 8주, 두 규칙 모두 닫힌 거래 100건 이상)을 채우기 전에는 차이·구간을 주지 않는다.
    채우면 diff(평균 R 비용 후, 1.1 − 1.0), ci95(주 단위 부트스트랩 95% 구간), conclusion
    (구간이 0을 포함하면 unknown, 아니면 higher|lower = 1.1이 1.0보다 높음|낮음), by_interval(참고: 봉별 차이, 구간 없음).
    """
    weeks = 0 if start_ms is None else max(0, (now_ms - start_ms) // WEEK_MS)
    counts = {v: len(trades.get(v, [])) for v in ("1.0", "1.1")}
    ready = weeks >= COMPARE_MIN_WEEKS and all(n >= COMPARE_MIN_TRADES for n in counts.values())
    out = {"min_weeks": COMPARE_MIN_WEEKS, "min_trades": COMPARE_MIN_TRADES, "weeks": weeks, "trades": counts,
           "remaining_weeks": max(0, COMPARE_MIN_WEEKS - weeks),
           "remaining_trades": {v: max(0, COMPARE_MIN_TRADES - n) for v, n in counts.items()},
           "ready": ready, "diff": None, "ci95": None, "conclusion": None, "by_interval": None}
    if not ready:
        return out
    means = {v: mean(t["r_net"] for t in trades[v]) for v in counts}
    out["diff"] = means["1.1"] - means["1.0"]
    out["ci95"] = _week_bootstrap(trades, start_ms, weeks + 1)
    lo, hi = out["ci95"] or (0.0, 0.0)
    out["conclusion"] = "unknown" if lo <= 0 <= hi else ("higher" if lo > 0 else "lower")
    by = {}
    for iv in INTERVALS:
        avg = {v: _avg([t["r_net"] for t in trades[v] if t["interval"] == iv]) for v in counts}
        by[iv] = {"n": {v: sum(t["interval"] == iv for t in trades[v]) for v in counts}, "avg_r": avg,
                  "diff": None if None in avg.values() else avg["1.1"] - avg["1.0"]}
    out["by_interval"] = by
    return out
