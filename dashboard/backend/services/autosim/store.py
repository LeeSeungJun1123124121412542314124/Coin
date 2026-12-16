"""autosim_* 테이블 읽기·쓰기. 분석·포지션·사건은 한 트랜잭션으로 저장해 중복 실행에 안전하다."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from dashboard.backend.db.connection import get_db

_JSON_COLS = frozenset({"params", "summary", "scores", "signals", "missing", "plan", "flags", "state"})
_POSITION_COLS = (
    "symbol", "interval", "side", "status", "verdict", "detail", "plan_qty", "leverage", "margin",
    "liq_price", "opened_at", "closed_at", "last_bar_time", "gross_pnl", "fees", "funding",
    "r_gross", "r_net", "flags", "state",
)
_ANALYSIS_COLS = (
    "symbol", "interval", "bar_open_time", "ruleset", "scores", "signals", "missing",
    "wavg", "total", "side", "plan", "skip_reason",
)
_EVENT_COLS = ("kind", "ts", "price", "qty", "fee", "pnl")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _enc(col: str, v):
    return json.dumps(v) if col in _JSON_COLS and v is not None else v


def _rows(cur) -> list[dict]:
    names = [d[0] for d in cur.description]
    out = []
    for r in cur.fetchall():
        d = dict(zip(names, r))
        for k in _JSON_COLS & d.keys():
            if d[k] is not None:
                d[k] = json.loads(d[k])
        out.append(d)
    return out


def _one(cur) -> dict | None:
    rows = _rows(cur)
    return rows[0] if rows else None


# ---- 실행 단위 ----

def create_run(kind: str, params: dict | None = None) -> int:
    now = _now()
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO autosim_runs (kind, params, status, created_at, updated_at) VALUES (?, ?, 'running', ?, ?)",
            (kind, _enc("params", params), now, now),
        )
        return cur.lastrowid


def get_live_run_id(ruleset: str) -> int:
    """자동 실행 run은 규칙(ruleset)마다 1행. 없으면 만든다."""
    with get_db() as conn:
        for run_id, raw in conn.execute("SELECT id, params FROM autosim_runs WHERE kind='live' ORDER BY id").fetchall():
            if raw and json.loads(raw).get("ruleset") == ruleset:
                return run_id
        now = _now()
        return conn.execute(
            "INSERT INTO autosim_runs (kind, params, status, created_at, updated_at) VALUES ('live', ?, 'running', ?, ?)",
            (json.dumps({"ruleset": ruleset}), now, now),
        ).lastrowid


def get_run(run_id: int) -> dict | None:
    with get_db() as conn:
        return _one(conn.execute("SELECT * FROM autosim_runs WHERE id=?", (run_id,)))


def list_runs(kind: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM autosim_runs", ()
    if kind:
        sql, args = sql + " WHERE kind=?", (kind,)
    with get_db() as conn:
        return _rows(conn.execute(sql + " ORDER BY id DESC", args))


def _patch_params(conn, run_id: int, patch: dict) -> None:
    raw = conn.execute("SELECT params FROM autosim_runs WHERE id=?", (run_id,)).fetchone()[0]
    params = {**(json.loads(raw) if raw else {}), **patch}
    conn.execute("UPDATE autosim_runs SET params=?, updated_at=? WHERE id=?", (json.dumps(params), _now(), run_id))


def patch_run_params(run_id: int, patch: dict) -> None:
    """실행 단위 params(JSON)에 patch를 병합한다."""
    with get_db() as conn:
        _patch_params(conn, run_id, patch)


def update_run(run_id: int, status: str | None = None, summary: dict | None = None) -> None:
    sets, args = ["updated_at=?"], [_now()]
    if status is not None:
        sets.append("status=?")
        args.append(status)
    if summary is not None:
        sets.append("summary=?")
        args.append(_enc("summary", summary))
    with get_db() as conn:
        conn.execute(f"UPDATE autosim_runs SET {', '.join(sets)} WHERE id=?", (*args, run_id))


# ---- 분석·포지션·사건 ----

def _insert_events(conn, position_id: int, events: list[dict]) -> None:
    conn.executemany(
        f"INSERT OR IGNORE INTO autosim_events (position_id, {', '.join(_EVENT_COLS)}) "
        f"VALUES (?, {', '.join('?' * len(_EVENT_COLS))})",
        [(position_id, *(e.get(c) for c in _EVENT_COLS)) for e in events],
    )


def _save_analysis(conn, analysis: dict, position: dict | None, events: list[dict]) -> dict:
    cur = conn.execute(
        f"INSERT OR IGNORE INTO autosim_analyses (run_id, created_at, {', '.join(_ANALYSIS_COLS)}) "
        f"VALUES (?, ?, {', '.join('?' * len(_ANALYSIS_COLS))})",
        (analysis["run_id"], _now(), *(_enc(c, analysis.get(c)) for c in _ANALYSIS_COLS)),
    )
    if cur.rowcount == 0:
        row = conn.execute(
            "SELECT id FROM autosim_analyses WHERE run_id=? AND symbol=? AND interval=? AND bar_open_time=?",
            (analysis["run_id"], analysis["symbol"], analysis["interval"], analysis["bar_open_time"]),
        ).fetchone()
        pos = conn.execute("SELECT id FROM autosim_positions WHERE analysis_id=?", (row[0],)).fetchone()
        return {"analysis_id": row[0], "position_id": pos[0] if pos else None, "created": False}
    analysis_id = cur.lastrowid
    position_id = None
    if position is not None:
        cols = [c for c in _POSITION_COLS if c in position]
        pcur = conn.execute(
            f"INSERT INTO autosim_positions (run_id, analysis_id, {', '.join(cols)}) "
            f"VALUES (?, ?, {', '.join('?' * len(cols))})",
            (analysis["run_id"], analysis_id, *(_enc(c, position[c]) for c in cols)),
        )
        position_id = pcur.lastrowid
        _insert_events(conn, position_id, events)
    return {"analysis_id": analysis_id, "position_id": position_id, "created": True}


def save_analysis(analysis: dict, position: dict | None, events: list[dict]) -> dict:
    """분석(+포지션+진입 사건)을 한 트랜잭션으로 저장. (run, 종목, 봉, 봉 시각)이 이미 있으면 아무것도 쓰지 않고
    기존 id와 created=False를 돌려준다."""
    with get_db() as conn:
        return _save_analysis(conn, analysis, position, events)


def get_analysis(run_id: int, symbol: str, interval: str, bar_open_time: int) -> dict | None:
    with get_db() as conn:
        return _one(conn.execute(
            "SELECT * FROM autosim_analyses WHERE run_id=? AND symbol=? AND interval=? AND bar_open_time=?",
            (run_id, symbol, interval, bar_open_time),
        ))


def get_analysis_by_id(analysis_id: int) -> dict | None:
    with get_db() as conn:
        return _one(conn.execute("SELECT * FROM autosim_analyses WHERE id=?", (analysis_id,)))


def last_analyzed_bar(run_id: int, symbol: str, interval: str) -> int | None:
    with get_db() as conn:
        row = conn.execute(
            "SELECT MAX(bar_open_time) FROM autosim_analyses WHERE run_id=? AND symbol=? AND interval=?",
            (run_id, symbol, interval),
        ).fetchone()
    return row[0]


def list_analyses(run_id: int | None = None, symbol: str | None = None,
                  interval: str | None = None, limit: int = 50) -> list[dict]:
    where, args = [], []
    for col, v in (("run_id", run_id), ("symbol", symbol), ("interval", interval)):
        if v is not None:
            where.append(f"{col}=?")
            args.append(v)
    sql = "SELECT * FROM autosim_analyses" + (" WHERE " + " AND ".join(where) if where else "")
    with get_db() as conn:
        return _rows(conn.execute(sql + " ORDER BY bar_open_time DESC, id DESC LIMIT ?", (*args, limit)))


def _update_position(conn, position_id: int, fields: dict, events: list[dict] | None) -> None:
    cols = [c for c in _POSITION_COLS if c in fields]
    if cols:
        conn.execute(
            f"UPDATE autosim_positions SET {', '.join(c + '=?' for c in cols)} WHERE id=?",
            (*(_enc(c, fields[c]) for c in cols), position_id),
        )
    _insert_events(conn, position_id, events or [])


def update_position(position_id: int, fields: dict, events: list[dict] | None = None) -> None:
    """포지션 필드 갱신과 새 사건 저장을 한 트랜잭션으로. 같은 (종류, 시각) 사건은 한 번만 들어간다."""
    with get_db() as conn:
        _update_position(conn, position_id, fields, events)


def commit_hour(run_id: int, t: int, analyses: list[tuple[dict, dict | None, list[dict]]],
                updates: list[tuple[int, dict, list[dict]]]) -> list[int | None] | None:
    """시각 t에서 일어난 모든 변경(포지션 갱신, 새 분석·포지션·사건)과 처리한 시각 `clock`을 한 트랜잭션으로 저장.

    analyses: [(분석, 포지션 또는 None, 사건)], updates: [(포지션 id, 필드, 사건)]. 새 포지션 id 목록을 analyses 순서로
    돌려준다. 이미 t 이후까지 처리돼 있으면(다른 프로세스가 먼저 처리) 아무것도 쓰지 않고 None.
    """
    with get_db() as conn:
        raw = conn.execute("SELECT params FROM autosim_runs WHERE id=?", (run_id,)).fetchone()[0]
        clock = (json.loads(raw) if raw else {}).get("clock")
        if clock is not None and clock >= t:
            return None
        for position_id, fields, events in updates:
            _update_position(conn, position_id, fields, events)
        ids = [_save_analysis(conn, a, p, e)["position_id"] for a, p, e in analyses]
        _patch_params(conn, run_id, {"clock": t})
        return ids


def save_run_results(run_id: int, items: list[tuple[dict, dict, list[dict]]]) -> None:
    """과거 검증 결과 한 번에 저장: [(분석, 포지션, 사건)]을 한 트랜잭션으로. 분석에 run_id는 여기서 채운다."""
    with get_db() as conn:
        for analysis, position, events in items:
            _save_analysis(conn, {**analysis, "run_id": run_id}, position, events)


def realized_pnls(run_id: int) -> list[float]:
    """닫힌 포지션의 순손익(수수료·펀딩 반영)을 닫힌 순서(시각, id)대로."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT gross_pnl, fees, funding FROM autosim_positions WHERE run_id=? AND status='closed' "
            "ORDER BY closed_at, id", (run_id,)).fetchall()
    return [g - f + fu for g, f, fu in rows]


def get_position(position_id: int) -> dict | None:
    with get_db() as conn:
        return _one(conn.execute("SELECT * FROM autosim_positions WHERE id=?", (position_id,)))


def list_positions(run_id: int | None = None, status: str | None = None, symbol: str | None = None) -> list[dict]:
    where, args = [], []
    for col, v in (("run_id", run_id), ("status", status), ("symbol", symbol)):
        if v is not None:
            where.append(f"{col}=?")
            args.append(v)
    sql = "SELECT * FROM autosim_positions" + (" WHERE " + " AND ".join(where) if where else "")
    with get_db() as conn:
        return _rows(conn.execute(sql + " ORDER BY opened_at, id", args))


def list_events(position_id: int) -> list[dict]:
    with get_db() as conn:
        return _rows(conn.execute(
            "SELECT * FROM autosim_events WHERE position_id=? ORDER BY ts, id", (position_id,)))


# ---- 선물·통계·펀딩 ----

def save_futures_1h(symbol: str, rows: list[tuple]) -> None:
    """rows: (open_time, volume, taker_buy_volume)."""
    with get_db() as conn:
        conn.executemany(
            """INSERT INTO autosim_futures_1h (symbol, open_time, volume, taker_buy_volume) VALUES (?, ?, ?, ?)
               ON CONFLICT(symbol, open_time) DO UPDATE SET
                 volume=excluded.volume, taker_buy_volume=excluded.taker_buy_volume""",
            [(symbol, *r) for r in rows],
        )


def save_futures_stats(symbol: str, rows: list[tuple]) -> None:
    """rows: (ts, open_interest, circ_supply, top_long_short_ratio). NULL은 기존 값을 지우지 않는다
    (미결제약정과 롱숏 비율은 엔드포인트가 달라 따로 들어온다)."""
    with get_db() as conn:
        conn.executemany(
            """INSERT INTO autosim_futures_stats (symbol, ts, open_interest, circ_supply, top_long_short_ratio)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(symbol, ts) DO UPDATE SET
                 open_interest=COALESCE(excluded.open_interest, open_interest),
                 circ_supply=COALESCE(excluded.circ_supply, circ_supply),
                 top_long_short_ratio=COALESCE(excluded.top_long_short_ratio, top_long_short_ratio)""",
            [(symbol, *r) for r in rows],
        )


def save_funding(symbol: str, rows: list[tuple]) -> None:
    """rows: (funding_time, rate)."""
    with get_db() as conn:
        conn.executemany(
            """INSERT INTO autosim_funding (symbol, funding_time, rate) VALUES (?, ?, ?)
               ON CONFLICT(symbol, funding_time) DO UPDATE SET rate=excluded.rate""",
            [(symbol, *r) for r in rows],
        )


def _range(table: str, tcol: str, symbol: str, start: int, end: int) -> list[dict]:
    """[start, end] 구간(양끝 포함) 시간 오름차순."""
    with get_db() as conn:
        return _rows(conn.execute(
            f"SELECT * FROM {table} WHERE symbol=? AND {tcol}>=? AND {tcol}<=? ORDER BY {tcol}",
            (symbol, start, end),
        ))


def get_futures_1h(symbol: str, start: int, end: int) -> list[dict]:
    return [{k: v for k, v in r.items() if k != "symbol"} for r in _range("autosim_futures_1h", "open_time", symbol, start, end)]


def get_futures_stats(symbol: str, start: int, end: int) -> list[dict]:
    return [{k: v for k, v in r.items() if k != "symbol"} for r in _range("autosim_futures_stats", "ts", symbol, start, end)]


def get_funding(symbol: str, start: int, end: int) -> list[dict]:
    return [{k: v for k, v in r.items() if k != "symbol"} for r in _range("autosim_funding", "funding_time", symbol, start, end)]


def last_time(table: str, symbol: str, column: str | None = None) -> int | None:
    """저장된 마지막 시각. table은 futures_1h|futures_stats|funding. column은 stats에서 그 열이 채워진 행만 볼 때."""
    tcol = {"futures_1h": "open_time", "futures_stats": "ts", "funding": "funding_time"}[table]
    sql = f"SELECT MAX({tcol}) FROM autosim_{table} WHERE symbol=?"
    if column:
        if column not in ("open_interest", "top_long_short_ratio"):
            raise ValueError(column)
        sql += f" AND {column} IS NOT NULL"
    with get_db() as conn:
        return conn.execute(sql, (symbol,)).fetchone()[0]
