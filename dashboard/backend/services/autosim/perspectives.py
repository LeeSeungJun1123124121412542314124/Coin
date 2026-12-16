"""관점 점수 함수 여섯 개 (순수 함수, DB·네트워크·현재 시각 없음). 규칙은 스펙 부록 A.

봉은 {open_time, open, high, low, close, volume} dict의 시간 오름차순 목록이고 **마지막 봉이 현재 봉**이다.
(자동 실행에서는 막 마감된 신호 봉, 상위 봉 열에서는 진행 중 봉이다.) 스윙 확정에는 마지막 봉을 쓰지 않는다.
반환: {"score": int, "signals": [{"code", "pts", "text"}], "missing": [항 이름]}
"""

from __future__ import annotations

import math
from statistics import pstdev, stdev

from ..learning_indicators import atr, ema, swing_points
from . import constants as C


def _round(x: float) -> int:
    """0.5 올림 반올림."""
    return math.floor(x + 0.5)


def _clip(lo: float, hi: float, x: float) -> float:
    return max(lo, min(hi, x))


def _signal(code: str, pts: float, text: str) -> dict:
    return {"code": code, "pts": round(pts, 2), "text": text}


def _result(score: int, signals: list[dict], missing: list[str]) -> dict:
    return {"score": score, "signals": [s for s in signals if s["pts"] != 0], "missing": missing}


# ---------------------------------------------------------------- 공통 상태 (A-1)

def _tf_state(bars: list[dict]) -> dict:
    """위치 d(−1·0·+1)와 EMA 기울기 s. 스윙은 마지막 봉을 뺀 마감 봉으로만 찾는다."""
    closed = bars[:-1]
    p = bars[-1]["close"]
    highs = swing_points(closed, C.SWING_K, "high")
    lows = swing_points(closed, C.SWING_K, "low")
    d = 1 if highs and p > highs[-1][1] else (-1 if lows and p < lows[-1][1] else 0)
    e = ema([b["close"] for b in bars], C.EMA_N)
    slope = (e[-1] - e[-1 - C.EMA_LAG]) / atr(bars, C.ATR_N)
    return {"d": d, "slope": slope}


def _structure(htf: list[dict], ltf: list[dict]) -> tuple[dict, dict, list[str]]:
    """HTF가 MIN_HTF_BARS 미만이면 HTF 상태는 0이고 missing에 'htf'."""
    if len(htf) < C.MIN_HTF_BARS:
        return {"d": 0, "slope": 0.0}, _tf_state(ltf), ["htf"]
    return _tf_state(htf), _tf_state(ltf), []


def _d_text(name: str, d: int) -> str:
    return {1: f"{name} 현재가가 마지막 스윙 고점 위", -1: f"{name} 현재가가 마지막 스윙 저점 아래"}[d]


# ---------------------------------------------------------------- htf_ltf (A-2)

def score_htf_ltf(htf: list[dict], ltf: list[dict]) -> dict:
    h, lo, missing = _structure(htf, ltf)
    terms = [
        ("htf_struct", C.HTF_LTF_W_STRUCT * h["d"], _d_text("HTF", h["d"]) if h["d"] else ""),
        ("ltf_struct", C.HTF_LTF_W_STRUCT * lo["d"], _d_text("LTF", lo["d"]) if lo["d"] else ""),
        ("htf_slope", C.HTF_LTF_W_SLOPE * math.tanh(h["slope"]), f"HTF EMA20 기울기 {h['slope']:+.2f}"),
        ("ltf_slope", C.HTF_LTF_W_SLOPE * math.tanh(lo["slope"]), f"LTF EMA20 기울기 {lo['slope']:+.2f}"),
    ]
    raw = 50 + sum(t[1] for t in terms)
    return _result(int(_clip(10, 90, _round(raw))), [_signal(*t) for t in terms], missing)


# ---------------------------------------------------------------- ict (A-3)

def _last_break(bars: list[dict], k: int) -> int:
    """봉을 처음부터 훑어 종가가 확정된 마지막 스윙 고점을 넘으면 +1, 저점을 깨면 −1 (넘은 스윙은 지움). 없으면 0."""
    swing_high = swing_low = None
    last = 0
    for t in range(len(bars)):
        i = t - k
        if i >= k:
            v = bars[i]["high"]
            if v > max(bars[j]["high"] for j in range(i - k, i)) and v >= max(bars[j]["high"] for j in range(i + 1, i + k + 1)):
                swing_high = v
            v = bars[i]["low"]
            if v < min(bars[j]["low"] for j in range(i - k, i)) and v <= min(bars[j]["low"] for j in range(i + 1, i + k + 1)):
                swing_low = v
        c = bars[t]["close"]
        if swing_high is not None and c > swing_high:
            last, swing_high = 1, None
        elif swing_low is not None and c < swing_low:
            last, swing_low = -1, None
    return last


def score_ict(htf: list[dict], ltf: list[dict]) -> dict:
    h, lo, missing = _structure(htf, ltf)
    e = _last_break(ltf, C.ICT_EVENT_K)
    terms = [
        ("ltf_struct", C.ICT_W_D_LTF * lo["d"], _d_text("LTF", lo["d"]) if lo["d"] else ""),
        ("ltf_break", C.ICT_W_E_LTF * e, "LTF 마지막 구조 돌파가 " + ("상방" if e > 0 else "하방")),
        ("ltf_slope", C.ICT_W_SLOPE_LTF * math.tanh(lo["slope"]), f"LTF EMA20 기울기 {lo['slope']:+.2f}"),
        ("htf_struct", C.ICT_W_D_HTF * h["d"], _d_text("HTF", h["d"]) if h["d"] else ""),
    ]
    raw = C.ICT_BASE + sum(t[1] for t in terms)
    return _result(int(_clip(10, 90, _round(raw))), [_signal(*t) for t in terms], missing)


# ---------------------------------------------------------------- onchain (A-4)

def _tail(values: list, n: int) -> list | None:
    """마지막 n개. 모자라거나 빈 값(None)이 있으면 None."""
    tail = values[-n:]
    return tail if len(tail) == n and None not in tail else None


def _clip3(x: float) -> float:
    return _clip(-C.ONCHAIN_TERM_CLIP, C.ONCHAIN_TERM_CLIP, x)


def _z_change(values: list[float | None], w: int) -> float | None:
    """w봉 변화율 ÷ (최근 50봉 1봉 변화율의 표준편차 × √w). 자료가 모자라면 None."""
    v = _tail(values, w + 52)
    if v is None:
        return None
    ch = [(v[i] / v[i - 1] - 1) if v[i - 1] else 0.0 for i in range(len(v) - C.ONCHAIN_STD_BARS, len(v))]
    sd = pstdev(ch)
    if sd <= 0 or not v[-1 - w]:
        return None
    return (v[-1] / v[-1 - w] - 1) / (sd * math.sqrt(w))


def _z_delta(delta: list[float | None], w: int) -> float | None:
    """체결 델타의 w봉 합 ÷ (최근 50봉 델타 표준편차 × √w)."""
    v = _tail(delta, w + C.ONCHAIN_STD_BARS)
    if v is None:
        return None
    sd = pstdev(v[-C.ONCHAIN_STD_BARS:])
    return sum(v[-w:]) / (sd * math.sqrt(w)) if sd > 0 else None


def score_onchain(
    closes: list[float],
    delta: list[float | None],
    open_interest: list[float | None],
    long_short: list[float | None],
    funding: float | None,
) -> dict:
    """입력은 모두 LTF 봉에 맞춘 열(마지막이 현재 봉). delta = 2×체결 매수량 − 거래량. funding = t 이전 마지막 펀딩비."""
    w = C.ONCHAIN_WINDOW
    zp, zc, zo = _z_change(closes, w), _z_delta(delta, w), _z_change(open_interest, w)
    ls = _tail(long_short, w + 1)
    raw = {
        "zp20": zp,
        "zcf20": zc,
        "fr": None if funding is None else funding / C.FUNDING_UNIT,
        "zoi20": zo,
        "c_x_o": None if zc is None or zo is None else _clip3(zc) * _clip3(zo),
        "lsr_c20": None if ls is None else (ls[-1] / ls[0] - 1) * C.LSR_CHANGE_SCALE,
    }
    missing = [k for k, v in raw.items() if v is None]
    terms = {k: _clip3(0.0 if v is None else v) for k, v in raw.items()}
    signals = [_signal(k, C.ONCHAIN_W[k] * terms[k], f"{k} {terms[k]:+.2f}") for k in terms]
    score = _clip(0, 100, _round(C.ONCHAIN_BASE + sum(s["pts"] for s in signals)))
    return _result(int(score), signals, missing)


# ---------------------------------------------------------------- vpa (A-5)

def _climax(bars: list[dict]) -> tuple[int, int]:
    """최근 20봉 안의 (매수, 매도) 클라이맥스 수: 거래량이 직전 20봉 평균의 3배 이상이고 봉 길이가 1.5배 이상."""
    n, buy, sell = len(bars), 0, 0
    for i in range(max(C.VPA_CLIMAX_LOOKBACK + 1, n - 20), n):
        pre = bars[i - C.VPA_CLIMAX_LOOKBACK:i]
        avg_v = sum(b["volume"] for b in pre) / C.VPA_CLIMAX_LOOKBACK or 1e-12
        avg_r = sum(b["high"] - b["low"] for b in pre) / C.VPA_CLIMAX_LOOKBACK or 1e-12
        b = bars[i]
        if b["volume"] >= C.VPA_CLIMAX_VOL_MULT * avg_v and b["high"] - b["low"] >= C.VPA_CLIMAX_RANGE_MULT * avg_r:
            if b["close"] > b["open"]:
                buy += 1
            else:
                sell += 1
    return buy, sell


def sweep_bars(bars: list[dict]) -> tuple[list[dict], list[dict]]:
    """최근 30봉 중 (강세, 약세) 스윕 봉. 강세 = 3봉 이상 앞·50봉 이내 스윙(k=2) 저점들의 최저값을 저가로 깨고 종가는 그 위."""
    n, bull, bear = len(bars), [], []
    highs = swing_points(bars, C.VPA_SWING_K, "high")
    lows = swing_points(bars, C.VPA_SWING_K, "low")
    for i in range(n - C.VPA_SWEEP_BARS, n):
        b = bars[i]
        low_ref = [v for j, v in lows if C.VPA_SWEEP_MIN_AGE <= i - j <= C.VPA_SWEEP_MAX_AGE]
        high_ref = [v for j, v in highs if C.VPA_SWEEP_MIN_AGE <= i - j <= C.VPA_SWEEP_MAX_AGE]
        if low_ref and b["low"] < min(low_ref) < b["close"]:
            bull.append(b)
        if high_ref and b["high"] > max(high_ref) > b["close"]:
            bear.append(b)
    return bull, bear


def score_vpa(ltf: list[dict]) -> dict:
    buy_cl, sell_cl = _climax(ltf)
    bull_bars, bear_bars = sweep_bars(ltf)
    bull, bear = len(bull_bars), len(bear_bars)
    net = bull - bear
    recent = ltf[-20:]
    vol = sum(b["volume"] for b in recent) or 1.0
    est = sum(b["volume"] * ((b["close"] - b["low"]) / (b["high"] - b["low"]) if b["high"] > b["low"] else 0.5)
              for b in recent) / vol - 0.5
    signals = [
        _signal("sell_climax", C.VPA_SELL_CLIMAX_PTS if sell_cl >= 1 else 0, f"최근 20봉 매도 클라이맥스 {sell_cl}개"),
        _signal("buy_climax", C.VPA_BUY_CLIMAX_PTS if buy_cl >= 1 else 0, f"최근 20봉 매수 클라이맥스 {buy_cl}개"),
        _signal("sweep", C.VPA_SWEEP_PTS * (net >= C.VPA_SWEEP_NET) - C.VPA_SWEEP_PTS * (net <= -C.VPA_SWEEP_NET),
                f"최근 30봉 강세 스윕 {bull}개, 약세 스윕 {bear}개"),
        _signal("buy_share", C.VPA_EST_PTS * (est >= C.VPA_EST_THRESHOLD) - C.VPA_EST_PTS * (est <= -C.VPA_EST_THRESHOLD),
                f"최근 20봉 매수 추정 비중 {est + 0.5:.1%}"),
    ]
    score = _clip(0, 100, _round(C.VPA_BASE + sum(s["pts"] for s in signals)))
    return _result(int(score), signals, [])


# ---------------------------------------------------------------- wyckoff (A-6)

def score_wyckoff(ltf: list[dict]) -> dict:
    window = ltf[-C.WYCKOFF_RANGE_BARS:]
    hi, lo = max(b["high"] for b in window), min(b["low"] for b in window)
    p = ltf[-1]["close"]
    pos = _clip(0.0, 1.0, (p - lo) / (hi - lo)) if hi > lo else 0.5
    recent = ltf[-20:]
    vol = sum(b["volume"] for b in recent) or 1.0
    updown = sum(b["volume"] * (1 if b["close"] >= b["open"] else -1) for b in recent) / vol
    signals = [
        _signal("range_pos", C.WYCKOFF_POS_PTS * (pos >= C.WYCKOFF_POS_HI) - C.WYCKOFF_POS_PTS * (pos <= C.WYCKOFF_POS_LO),
                f"레인지 안 위치 {pos:.2f}"),
        _signal("vol_updown", C.WYCKOFF_UD_PTS * (updown >= C.WYCKOFF_UD_THRESHOLD) - C.WYCKOFF_UD_PTS * (updown <= -C.WYCKOFF_UD_THRESHOLD),
                f"거래량 가중 양음 비율 {updown:+.2f}"),
    ]
    score = _clip(0, 100, _round(50 + sum(s["pts"] for s in signals)))
    return _result(int(score), signals, [])


# ---------------------------------------------------------------- safety (A-7)

def _deduction(value: float, rows: tuple, below: bool) -> float:
    return sum(pts for limit, pts in rows if (value < limit if below else value >= limit))


def score_safety(daily: list[dict], hourly: list[dict], circ_supply: float | None) -> dict:
    """daily = t 이전 마감 일봉(최대 366개 사용), hourly = 마감 1시간봉(마지막 24개 사용), circ_supply = 유통량."""
    days = daily[-C.SAFETY_DAYS_MAX:]
    closes = [b["close"] for b in days]
    ret = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    log_ret = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    n = len(ret)
    quote = [b["close"] * b["volume"] for b in days]
    metrics = {
        "vol": stdev(log_ret) * math.sqrt(365) * 100,
        "spikes": sum(abs(r) > C.SAFETY_SPIKE_RETURN for r in ret) * 365 / n,
        "maxup": max(ret) * 100,
        "vcv": pstdev(quote) / (sum(quote) / len(quote)),
        "qv24": sum(b["close"] * b["volume"] for b in hourly[-24:]),
    }
    missing = []
    mcap = None
    if circ_supply is None:
        missing.append("mcap")
    else:
        mcap = circ_supply * hourly[-1]["close"]
    rows = [
        ("mcap", C.SAFETY_MCAP, True, "시가총액"),
        ("qv24", C.SAFETY_QV24, True, "24시간 거래대금"),
        ("spikes", C.SAFETY_SPIKES, False, "연간 급등락 횟수"),
        ("maxup", C.SAFETY_MAXUP, False, "최대 일일 상승률(%)"),
        ("vcv", C.SAFETY_VCV, False, "거래대금 변동계수"),
        ("vol", C.SAFETY_VOL, False, "연환산 변동성(%)"),
    ]
    values = {**metrics, "mcap": mcap}
    signals = []
    for key, table, below, label in rows:
        if values[key] is not None:
            signals.append(_signal(key, -_deduction(values[key], table, below), f"{label} {values[key]:,.2f}"))
    limit, pts = C.SAFETY_SHORT_DAYS
    signals.append(_signal("days", -pts if n < limit else 0, f"일봉 수익률 {n}개"))
    score = _clip(C.SAFETY_MIN, C.SAFETY_START, C.SAFETY_START + sum(s["pts"] for s in signals))
    return _result(int(score), signals, missing)
