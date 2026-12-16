"""매매 계획 (순수 함수, 스펙 6절). 롱 기준으로 쓰고 숏은 가격 부호를 뒤집어 같은 식을 쓴다."""

from __future__ import annotations

from . import constants as C


def build_plan(side: str, price: float, atr: float, levels: list[dict],
               ruleset: str = C.DEFAULT_RULESET) -> tuple[dict | None, str | None]:
    """(계획, None) 또는 (None, 건너뜀 사유). side는 "LONG" 또는 "SHORT", price는 신호 봉 종가.

    ruleset: 1.0 또는 1.1. 둘의 차이는 TP1과 본절 전환가를 재는 기준뿐이다(스펙 6-1절).
    계획: side, atr, entry_a, entry_b, weight_a, weight_b, avg_entry, stop, risk(1R), tp1, tp2, risk_free, rr.
    """
    if ruleset not in C.RULESETS:
        raise ValueError(f"알 수 없는 ruleset: {ruleset}")
    sign = 1 if side == "LONG" else -1
    # 숏은 가격을 뒤집어(−가격) 롱과 같은 식으로 계산하고 마지막에 되돌린다. 지지는 아래쪽 후보, 저항은 위쪽 후보가 된다
    p = sign * price
    below = sorted((sign * x["price"] for x in levels if x["kind"] == ("support" if sign == 1 else "resistance")), reverse=True)
    above = sorted(sign * x["price"] for x in levels if x["kind"] == ("resistance" if sign == 1 else "support"))

    stop = next((v for v in below if p - v >= C.STOP_MIN_ATR * atr), None)
    if stop is None:
        return None, "no_stop"
    entry_b = next((v for v in below if stop < v and p - v >= C.ENTRY_B_MIN_ATR * atr), None)
    weight_a = 1.0 if entry_b is None else C.ENTRY_A_WEIGHT
    avg = p if entry_b is None else weight_a * p + (1 - weight_a) * entry_b
    risk = avg - stop
    tp1_base = avg if ruleset == "1.0" else p  # 1.1은 B가 안 체결된 때의 실제 진입가인 A에서 잰다
    tp1 = next((v for v in above if v - tp1_base >= risk), max(avg + C.TP_FALLBACK_R * risk, p + risk))
    tp2 = next((v for v in above if v > tp1), None)
    if ruleset == "1.0":
        risk_free = next((v for v in above if p < v < tp1), (avg + tp1) / 2)
        if risk_free <= p:  # 평균 진입가가 A보다 많이 낮으면 중간값이 A 아래로 떨어진다
            risk_free = (p + tp1) / 2
    else:  # TP1이 A에서 1R 이상이라 중간값도 0.5R 이상이다
        risk_free = next((v for v in above if p + C.RISK_FREE_MIN_R * risk <= v < tp1), (p + tp1) / 2)
    rr = ((tp1 if tp2 is None else tp2) - avg) / risk
    if rr < C.MIN_RR:
        return None, "low_rr"

    def back(v):
        return None if v is None else sign * v

    return {
        "side": side, "atr": atr, "entry_a": price, "entry_b": back(entry_b),
        "weight_a": weight_a, "weight_b": 1 - weight_a, "avg_entry": back(avg), "stop": back(stop),
        "risk": risk, "tp1": back(tp1), "tp2": back(tp2), "risk_free": back(risk_free), "rr": rr,
    }, None
