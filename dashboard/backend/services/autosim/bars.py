"""봉 묶기와 진행 중 상위 봉 (순수 함수). 봉은 {open_time, open, high, low, close, volume} dict, 시간 오름차순."""

from __future__ import annotations

from bisect import bisect_right

from .constants import BUCKET_OFFSET_MS, DAY_MS, HOUR_MS, HTF_OF, INTERVAL_MS


def group_bars(bars: list[dict], bucket_ms: int, offset_ms: int) -> list[dict]:
    """하위 봉을 칸(시작 = offset + n × bucket)별로 묶는다. open_time은 칸 시작."""
    out: list[dict] = []
    for b in bars:
        start = (b["open_time"] - offset_ms) // bucket_ms * bucket_ms + offset_ms
        if out and out[-1]["open_time"] == start:
            g = out[-1]
            g["high"] = max(g["high"], b["high"])
            g["low"] = min(g["low"], b["low"])
            g["close"] = b["close"]
            g["volume"] += b["volume"]
        else:
            out.append({"open_time": start, "open": b["open"], "high": b["high"], "low": b["low"],
                        "close": b["close"], "volume": b["volume"]})
    return out


def _assert_closed(bars: list[dict], interval: str, t: int) -> None:
    assert not bars or bars[-1]["open_time"] + INTERVAL_MS[interval] <= t, f"{interval} 봉이 t 이후에 마감됨"


def htf_with_forming(ltf: str, candles: dict[str, list[dict]], t: int) -> list[dict]:
    """ltf 분석(1h·4h·1d)의 상위 봉 열: t까지 마감된 봉 뒤에 t까지의 진행 중 봉을 붙인다.

    candles에는 t까지 마감된 봉만 들어 있어야 한다(아니면 AssertionError). 필요한 키:
    1h → "1h" / 4h → "1d", "1h" / 1d → "1w", "1d", "1h".
    진행 중 봉은 마감된 하위 봉으로만 만든다. 3d·1w는 마감된 일봉에 오늘 0시부터 t까지의 1시간봉을 더한다.
    """
    htf = HTF_OF[ltf]
    for interval, bars in candles.items():
        _assert_closed(bars, interval, t)
    if htf == "12h":
        lower = candles["1h"]
    else:
        day_start = t // DAY_MS * DAY_MS
        today = [b for b in candles["1h"] if b["open_time"] >= day_start]
        lower = candles["1d"] + group_bars(today, DAY_MS, 0)
    span = INTERVAL_MS[htf]
    grouped = group_bars(lower, span, BUCKET_OFFSET_MS[htf])
    forming = [g for g in grouped if g["open_time"] + span > t]
    closed = candles["1w"] if htf == "1w" else [g for g in grouped if g["open_time"] + span <= t]
    return closed + forming


def upto(rows: list[dict], key: str, limit: int) -> int:
    """key 값이 limit 이하인 앞쪽 행의 개수(rows는 key 오름차순)."""
    return bisect_right(rows, limit, key=lambda r: r[key])


def ltf_futures(ltf: str, t: int, hourly: list[dict], stats: list[dict], funding: list[dict], n: int) -> dict:
    """선물 자료를 t까지 마감된 마지막 n개 LTF 봉에 맞춘다(오래된 것부터).

    delta = 2×체결 매수량 − 거래량(봉 안의 1시간 자료가 하나라도 없거나 체결 매수량이 NULL이면 None).
    open_interest·long_short = 봉 마감 시각 이하의 마지막 통계 행 값(없으면 None).
    circ_supply = t 이하의 마지막 유통량, 없으면 가장 이른 저장값. funding = t 이하의 마지막 펀딩비.
    """
    span = INTERVAL_MS[ltf]
    closes = [t - (n - 1 - i) * span for i in range(n)]
    by_hour = {r["open_time"]: r for r in hourly[max(0, upto(hourly, "open_time", closes[0] - span) - 1):upto(hourly, "open_time", t)]}
    delta, oi, ls = [], [], []
    for c in closes:
        rows = [by_hour.get(c - span + k * HOUR_MS) for k in range(span // HOUR_MS)]
        if any(r is None or r["taker_buy_volume"] is None for r in rows):
            delta.append(None)
        else:
            delta.append(2 * sum(r["taker_buy_volume"] for r in rows) - sum(r["volume"] for r in rows))
        i = upto(stats, "ts", c)
        oi.append(stats[i - 1]["open_interest"] if i else None)
        ls.append(stats[i - 1]["top_long_short_ratio"] if i else None)
    i = upto(stats, "ts", t)
    circ = next((stats[k]["circ_supply"] for k in range(i - 1, -1, -1) if stats[k]["circ_supply"] is not None), None)
    if circ is None:
        circ = next((r["circ_supply"] for r in stats if r["circ_supply"] is not None), None)
    j = upto(funding, "funding_time", t)
    return {"delta": delta, "open_interest": oi, "long_short": ls, "circ_supply": circ,
            "funding": funding[j - 1]["rate"] if j else None}
