"""바이낸스 USDT 무기한 선물 수집기 — 시뮬레이터용 1시간 거래량·체결 매수량, 통계, 펀딩비.

한 번의 호출은 요청 수 상한(max_requests)까지만 받고, 마지막 저장 시각부터 이어 받는다.
429·418 등 HTTP 오류는 예외로 올린다(재시도·대기 없음 — 호출한 잡이 그 소스를 멈추고 실패로 기록).
"""

from __future__ import annotations

import logging

import httpx

from dashboard.backend.services.autosim import store

logger = logging.getLogger(__name__)

BASE = "https://fapi.binance.com"
H = 3_600_000
_KLINE_LIMIT = 1500
_STATS_LIMIT = 500
_FUNDING_LIMIT = 1000
# WHY(외부제약): 통계 엔드포인트는 최근 30일만 조회되고 30일 전부터는 400 오류 — 여유를 두고 29일
_STATS_WINDOW_MS = 29 * 24 * H
# WHY(외부제약): 선물 분당 가중치 2,400(1,000개 초과 klines 요청은 가중치 10), 펀딩 200건 초과 요청은 5분 100회,
# 통계는 5분 1,000회. 실행당 상한을 그 한도 안에 둔다.
CANDLE_MAX_REQUESTS_PER_RUN = 100
FUNDING_MAX_REQUESTS_PER_RUN = 50
STATS_MAX_REQUESTS_PER_RUN = 200
_NO_FUTURES = "바이낸스 USDT 선물이 없는 종목"

_http_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=10)
    return _http_client


async def _get(path: str, params: dict):
    """JSON 본문. 심볼 없음(400, code -1121)이면 None. 그 밖의 오류는 예외."""
    resp = await _get_client().get(BASE + path, params=params)
    if resp.status_code == 400 and resp.json().get("code") == -1121:
        return None
    resp.raise_for_status()
    return resp.json()


def _result(saved: int, requests: int, more: bool, no_futures: bool = False) -> dict:
    return {"saved": saved, "requests": requests, "more": more, "no_futures": no_futures,
            "reason": _NO_FUTURES if no_futures else None}


def _opt_float(v) -> float | None:
    return float(v) if v is not None else None


async def collect_candles(symbol: str, now_ms: int, max_requests: int) -> dict:
    """선물 1시간봉의 거래량·체결 매수량(응답 5·9번). 마감 봉만 저장하고, 체결 매수량이 거래량의 1% 미만이면 NULL."""
    last = store.last_time("futures_1h", symbol)
    cursor = 0 if last is None else last + 1
    saved = requests = 0
    while True:
        if requests >= max_requests:
            return _result(saved, requests, more=True)
        rows = await _get("/fapi/v1/klines", {
            "symbol": symbol, "interval": "1h", "startTime": cursor, "limit": _KLINE_LIMIT})
        requests += 1
        if rows is None:
            return _result(0, requests, more=False, no_futures=True)
        closed = []
        for r in rows:
            if int(r[6]) >= now_ms:
                continue
            volume, taker = float(r[5]), float(r[9])
            closed.append((int(r[0]), volume, None if taker < volume * 0.01 else taker))
        store.save_futures_1h(symbol, closed)
        saved += len(closed)
        if len(rows) < _KLINE_LIMIT:
            return _result(saved, requests, more=False)
        cursor = int(rows[-1][6]) + 1


async def collect_stats(symbol: str, now_ms: int, max_requests: int) -> dict:
    """미결제약정·유통량(openInterestHist)과 상위 트레이더 롱숏 계좌 비율(topLongShortAccountRatio), 1시간 단위.
    최근 30일 안에서만 받고, 두 엔드포인트는 각자 마지막 저장 시각부터 이어 받는다."""
    floor = now_ms - _STATS_WINDOW_MS
    merged: dict[int, list] = {}  # ts -> [open_interest, circ_supply, long_short_ratio]
    requests = 0
    more = False
    for path, column in (("/futures/data/openInterestHist", "open_interest"),
                         ("/futures/data/topLongShortAccountRatio", "top_long_short_ratio")):
        last = store.last_time("futures_stats", symbol, column)
        cursor = floor if last is None else max(floor, last + 1)
        while cursor <= now_ms:
            if requests >= max_requests:
                more = True
                break
            end = cursor + (_STATS_LIMIT - 1) * H
            rows = await _get(path, {
                "symbol": symbol, "period": "1h", "startTime": cursor,
                "endTime": min(end, now_ms), "limit": _STATS_LIMIT})
            requests += 1
            if rows is None:
                return _result(0, requests, more=False, no_futures=True)
            for r in rows:
                ts = int(r["timestamp"])
                if ts > now_ms:
                    continue
                slot = merged.setdefault(ts, [None, None, None])
                if column == "open_interest":
                    slot[0], slot[1] = _opt_float(r.get("sumOpenInterest")), _opt_float(r.get("CMCCirculatingSupply"))
                else:
                    slot[2] = _opt_float(r.get("longShortRatio"))
            cursor = end + 1
    store.save_futures_stats(symbol, [(ts, *v) for ts, v in sorted(merged.items())])
    return _result(len(merged), requests, more)


async def collect_funding(symbol: str, now_ms: int, max_requests: int) -> dict:
    """펀딩비 이력. 주기를 가정하지 않고 응답의 fundingTime 행을 그대로 저장한다."""
    last = store.last_time("funding", symbol)
    # WHY(외부제약): 바이낸스는 startTime=0을 "없음"으로 보고 가장 최근 500건만 돌려주므로 처음은 1부터 받는다
    cursor = 1 if last is None else last + 1
    saved = requests = 0
    while True:
        if requests >= max_requests:
            return _result(saved, requests, more=True)
        rows = await _get("/fapi/v1/fundingRate", {"symbol": symbol, "startTime": cursor, "limit": _FUNDING_LIMIT})
        requests += 1
        if rows is None:
            return _result(0, requests, more=False, no_futures=True)
        store.save_funding(symbol, [(int(r["fundingTime"]), float(r["fundingRate"])) for r in rows])
        saved += len(rows)
        if len(rows) < _FUNDING_LIMIT:
            return _result(saved, requests, more=False)
        cursor = int(rows[-1]["fundingTime"]) + 1
