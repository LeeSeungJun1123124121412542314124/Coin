"""시뮬레이터 엔진·과거 검증 테스트가 함께 쓰는 합성 시장. 임시 DB에 봉·선물 자료·추적 종목을 채운다."""

from __future__ import annotations

import math
import random

from dashboard.backend.db.connection import get_db
from dashboard.backend.services.autosim import constants as C
from dashboard.backend.services.autosim import store
from dashboard.backend.services.autosim.bars import group_bars
from dashboard.backend.services.learning_settings import update_settings

H, D = C.HOUR_MS, C.DAY_MS
START = 1_767_225_600_000  # 2026-01-01 00:00 UTC (목요일)
DAYS = 120
T0 = START + 100 * D  # 자동 실행을 처음 켜는 시각(정각)


def use_db(connection, monkeypatch, path) -> None:
    """DB 하나를 닫고 path의 새 DB로 바꾼다."""
    if connection._conn is not None:
        connection._conn.close()
    monkeypatch.setattr(connection, "_DB_PATH", str(path))
    monkeypatch.setattr(connection, "_conn", None)
    connection.get_connection()


def make_market(seed: int, days: int = DAYS, vol: float = 0.006) -> dict:
    """무작위 걸음 1시간봉과 거기서 묶은 4h·1d·1w(완전한 칸만), 선물 1시간·통계·펀딩."""
    rnd = random.Random(seed)
    price, drift, hours = 100.0, 0.0, []
    for i in range(days * 24):
        if i % 120 == 0:
            drift = rnd.uniform(-0.0015, 0.0015)
        o = price
        price = max(1.0, price * (1 + drift + rnd.gauss(0, vol)))
        hours.append({"open_time": START + i * H, "open": o, "high": max(o, price) * (1 + rnd.random() * 0.002),
                      "low": min(o, price) * (1 - rnd.random() * 0.002), "close": price, "volume": 100 + rnd.random() * 50})
    end = START + days * D
    weeks = [b for b in group_bars(hours, 7 * D, C.BUCKET_OFFSET_MS["1w"]) if b["open_time"] >= START and b["open_time"] + 7 * D <= end]
    candles = {"1h": hours, "4h": group_bars(hours, 4 * H, 0), "1d": group_bars(hours, D, 0), "1w": weeks}
    fut = {
        "candles": [(h["open_time"], h["volume"], h["volume"] * rnd.uniform(0.4, 0.6)) for h in hours],
        "stats": [(h["open_time"] + H, 1000 + 5 * math.sin(i / 7) + i * 0.01, 5e6, 1 + 0.1 * math.sin(i / 11))
                  for i, h in enumerate(hours)],
        "funding": [(START + k * 8 * H + 1, 0.0001 * math.sin(k / 3)) for k in range(days * 3)],
    }
    return {"candles": candles, "fut": fut}


def seed_world(symbols: tuple[str, ...] = ("AAAUSDT", "BBBUSDT"), enabled: bool = True, **autosim) -> dict[str, dict]:
    """임시 DB에 종목마다 다른 시장을 채우고 설정을 저장한다. 시장 목록을 돌려준다."""
    markets = {}
    for n, sym in enumerate(symbols):
        m = markets[sym] = make_market(seed=11 + n)
        with get_db() as conn:
            conn.execute("INSERT INTO learning_symbols(symbol, added_at, backfill_status) VALUES (?, 'x', 'done')", (sym,))
            for iv, bars in m["candles"].items():
                conn.executemany(
                    "INSERT INTO learning_candles (symbol, interval, open_time, open, high, low, close, volume) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [(sym, iv, b["open_time"], b["open"], b["high"], b["low"], b["close"], b["volume"]) for b in bars])
        store.save_futures_1h(sym, m["fut"]["candles"])
        store.save_futures_stats(sym, m["fut"]["stats"])
        store.save_funding(sym, m["fut"]["funding"])
    update_settings({"autosim": {"enabled": enabled, **autosim}})
    return markets


def snapshot(run_id: int) -> dict:
    """비교용: 포지션과 사건 전부(봉 단위 분석은 제외)."""
    out = []
    for p in store.list_positions(run_id):
        out.append({
            "pos": {k: p[k] for k in ("symbol", "interval", "side", "status", "verdict", "detail", "plan_qty", "leverage",
                                       "margin", "liq_price", "opened_at", "closed_at", "last_bar_time", "gross_pnl",
                                       "fees", "funding", "r_gross", "r_net", "flags")},
            "events": [{k: e[k] for k in ("kind", "ts", "price", "qty", "fee", "pnl")} for e in store.list_events(p["id"])],
        })
    return {"positions": out}
