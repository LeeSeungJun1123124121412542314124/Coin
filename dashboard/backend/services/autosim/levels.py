"""계획용 가격 후보 (순수 함수, 부록 A-8). 관점 점수와 따로 같은 봉에서 뽑는다."""

from __future__ import annotations

from ..learning_indicators import swing_points
from . import constants as C
from .perspectives import sweep_bars


def _level(price: float, kind: str, source: str) -> dict:
    return {"price": price, "kind": kind, "source": source}


def price_levels(htf: list[dict], ltf: list[dict]) -> list[dict]:
    """[{price, kind(support|resistance), source}]. 현재가 위의 지지와 아래의 저항은 버린다.

    봉 열 규약은 perspectives와 같다(마지막 봉이 현재 봉, 스윙은 마지막 봉을 뺀 마감 봉으로만 확정).
    """
    price = ltf[-1]["close"]
    out = []
    closed = ltf[:-1]
    out += [_level(v, "resistance", "ltf_swing_high") for _, v in swing_points(closed, C.SWING_K, "high")[-C.LEVEL_SWINGS:]]
    out += [_level(v, "support", "ltf_swing_low") for _, v in swing_points(closed, C.SWING_K, "low")[-C.LEVEL_SWINGS:]]
    if len(htf) >= C.MIN_HTF_BARS:
        highs = swing_points(htf[:-1], C.SWING_K, "high")
        lows = swing_points(htf[:-1], C.SWING_K, "low")
        out += [_level(v, "resistance", "htf_swing_high") for _, v in highs[-1:]]
        out += [_level(v, "support", "htf_swing_low") for _, v in lows[-1:]]
    window = ltf[-C.LEVEL_RANGE_BARS:]
    out.append(_level(max(b["high"] for b in window), "resistance", "range_high"))
    out.append(_level(min(b["low"] for b in window), "support", "range_low"))
    bull, bear = sweep_bars(ltf)
    out += [_level(b["low"], "support", "bull_sweep") for b in bull]
    out += [_level(b["high"], "resistance", "bear_sweep") for b in bear]
    return [x for x in out if (x["price"] < price if x["kind"] == "support" else x["price"] > price)]
