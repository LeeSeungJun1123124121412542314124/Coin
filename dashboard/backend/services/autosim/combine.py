"""관점 점수 합산과 판정 (순수 함수, 스펙 5절)."""

from __future__ import annotations

from . import constants as C


def side_of(total: float) -> str:
    if total >= C.LONG_MIN:
        return "LONG"
    if total <= C.SHORT_MAX:
        return "SHORT"
    return "NEUTRAL"


def combine(scores: dict[str, int]) -> dict:
    """scores: htf_ltf·onchain·vpa·ict·wyckoff·safety 점수. 반환: wavg·pull·total(소수 둘째 자리)·side."""
    wavg = sum(w * scores[k] for k, w in C.WEIGHTS.items()) / C.WEIGHT_SUM
    pull = next((rate for limit, rate in C.SAFETY_PULL if scores["safety"] < limit), 0.0)
    total = round(wavg + (50 - wavg) * pull, 2)
    return {"wavg": round(wavg, 2), "pull": pull, "total": total, "side": side_of(total)}
