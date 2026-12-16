"""t 시점 분석 한 건 (순수 함수). 자동 실행과 과거 검증이 같은 함수를 부른다.

입력 봉·선물 행에 t 이후 것이 섞여 있어도 t 이전(마감 기준)만 쓰므로 호출하는 쪽이 미리 자를 필요가 없다.
"""

from __future__ import annotations

from ..learning_indicators import atr
from . import constants as C
from . import perspectives as P
from .bars import htf_with_forming, ltf_futures, upto
from .combine import combine
from .levels import price_levels
from .planner import build_plan

FUTURES_BARS = 80  # onchain이 보는 최근 LTF 봉 수(표준편차 50봉 + 변화 창 20봉 + 여유)
HOURS_TODAY = 24


def _closed(bars: list[dict], interval: str, t: int, n: int) -> list[dict]:
    """t까지 마감된 봉 중 마지막 n개."""
    end = upto(bars, "open_time", t - C.INTERVAL_MS[interval])
    return bars[max(0, end - n):end]


def _htf_inputs(ltf_interval: str, candles: dict[str, list[dict]], t: int) -> dict[str, list[dict]]:
    ratio = C.INTERVAL_MS[C.HTF_OF[ltf_interval]] // C.INTERVAL_MS["1h"]
    if ltf_interval == "1h":
        return {"1h": _closed(candles["1h"], "1h", t, C.HTF_BARS * ratio + ratio)}
    inputs = {"1h": _closed(candles["1h"], "1h", t, HOURS_TODAY)}
    if ltf_interval == "4h":
        inputs["1d"] = _closed(candles["1d"], "1d", t, C.HTF_BARS * 3 + 3)
    else:
        inputs["1d"] = _closed(candles["1d"], "1d", t, 7)
        inputs["1w"] = _closed(candles["1w"], "1w", t, C.HTF_BARS)
    return inputs


def analyze(interval: str, t: int, candles: dict[str, list[dict]], futures: dict, force_side: str | None = None,
            ctx: dict | None = None, ruleset: str = C.DEFAULT_RULESET) -> dict:
    """interval(1h·4h·1d) 봉이 t에 마감된 시점의 분석. force_side가 있으면 점수 없이 그 방향으로 계획만 만든다(기준선).

    candles: {"1h","4h","1d","1w"} 현물 봉(필요한 것만). futures: {"candles": 선물 1시간 행, "stats": 통계 행, "funding": 펀딩 행}.
    반환: interval, bar_open_time, t, ruleset, perspectives, scores, wavg, pull, total, side, plan, skip_reason.
    ruleset: 매매 계획 규칙(1.0·1.1). 점수는 같고 계획만 다르다.
    ctx: 같은 (종목, 봉, t)의 분석을 여러 번 부를 때(과거 검증의 기준선) 봉 정리·가격 후보를 한 번만 계산하도록 호출하는 쪽이
    넘기는 빈 dict. 계산 결과는 입력이 같을 때만 재사용된다.
    계획을 못 만들면 skip_reason(insufficient_bars·no_stop·low_rr), 관망이면 plan·skip_reason 모두 None.
    """
    if ctx is None:
        ctx = {}
    if "inputs" not in ctx:
        ltf = _closed(candles[interval], interval, t, C.LTF_BARS)
        daily = _closed(candles["1d"], "1d", t, C.SAFETY_DAYS_MAX)
        enough = len(ltf) >= C.MIN_LTF_BARS and len(daily) >= 3
        htf = htf_with_forming(interval, _htf_inputs(interval, candles, t), t)[-C.HTF_BARS:] if enough else None
        ctx["inputs"] = (ltf, daily, htf)
    ltf, daily, htf = ctx["inputs"]
    head = {"interval": interval, "bar_open_time": t - C.INTERVAL_MS[interval], "t": t, "ruleset": ruleset}
    if htf is None:
        return {**head, "perspectives": None, "scores": None, "wavg": None, "pull": None, "total": None,
                "side": None, "plan": None, "skip_reason": "insufficient_bars"}

    if force_side is not None:
        perspectives = scores = None
        combined = {"wavg": None, "pull": None, "total": None, "side": force_side}
    else:
        fut = ltf_futures(interval, t, futures["candles"], futures["stats"], futures["funding"], FUTURES_BARS)
        hourly = _closed(candles["1h"], "1h", t, HOURS_TODAY)
        perspectives = {
            "htf_ltf": P.score_htf_ltf(htf, ltf),
            "onchain": P.score_onchain([b["close"] for b in ltf[-FUTURES_BARS:]], fut["delta"], fut["open_interest"],
                                       fut["long_short"], fut["funding"]),
            "vpa": P.score_vpa(ltf),
            "ict": P.score_ict(htf, ltf),
            "wyckoff": P.score_wyckoff(ltf),
            "safety": P.score_safety(daily, hourly, fut["circ_supply"]),
        }
        scores = {k: v["score"] for k, v in perspectives.items()}
        combined = combine(scores)
    plan, skip = None, None
    if combined["side"] != "NEUTRAL":
        if "plan_inputs" not in ctx:
            ctx["plan_inputs"] = (atr(ltf, C.ATR_N), price_levels(htf, ltf))
        plan, skip = build_plan(combined["side"], ltf[-1]["close"], *ctx["plan_inputs"], ruleset)
    return {**head, "perspectives": perspectives, "scores": scores, **combined, "plan": plan, "skip_reason": skip}
