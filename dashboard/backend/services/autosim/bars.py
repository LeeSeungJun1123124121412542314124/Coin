"""봉 묶기와 진행 중 상위 봉 (순수 함수). 봉은 {open_time, open, high, low, close, volume} dict, 시간 오름차순."""

from __future__ import annotations

from .constants import BUCKET_OFFSET_MS, DAY_MS, HTF_OF, INTERVAL_MS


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
