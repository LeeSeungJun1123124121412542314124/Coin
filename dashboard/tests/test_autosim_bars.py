"""시뮬레이터 봉 묶기(12h·3d)와 진행 중 상위 봉 테스트."""

from __future__ import annotations

import pytest

from dashboard.backend.services.autosim.bars import group_bars, htf_with_forming

H, D = 3_600_000, 86_400_000
T0 = 1_767_225_600_000  # 2026-01-01 00:00 UTC


def _bar(open_time, o, h, low, c, v):
    return {"open_time": open_time, "open": o, "high": h, "low": low, "close": c, "volume": v}


def _hours(start, n):
    """start부터 n개 1시간봉. 시가=i, 고가=i+10, 저가=-i, 종가=i+0.5, 거래량=1."""
    return [_bar(start + i * H, float(i), i + 10.0, float(-i), i + 0.5, 1.0) for i in range(n)]


def _days(start, n):
    return [_bar(start + i * D, 100.0 + i, 200.0 + i, 50.0 - i, 150.0 + i, 24.0) for i in range(n)]


def test_group_bars_ohlcv():
    g = group_bars(_hours(T0, 12), 12 * H, 0)
    assert g == [_bar(T0, 0.0, 21.0, -11.0, 11.5, 12.0)]


def test_group_bars_buckets_align_to_offset():
    # 3d 칸은 1970-01-02 00:00 UTC부터 72시간 간격: 2026-01-02가 칸 시작, 2026-01-01은 이전 칸(2025-12-30)에 속한다
    days = _days(T0, 5)  # 01-01 ~ 01-05
    g = group_bars(days, 3 * D, D)
    assert [b["open_time"] for b in g] == [T0 - 2 * D, T0 + D, T0 + 4 * D]
    assert all(b["open_time"] % (3 * D) == D for b in g)
    assert g[1]["volume"] == 72.0 and g[1]["open"] == 101.0 and g[1]["close"] == 153.0


def test_12h_forming_bar_uses_only_closed_hours():
    # 01-01 00:00 ~ 01-02 05:00 사이: t = 01-02 05:00, 1시간봉은 04:00 봉까지 마감
    t = T0 + D + 5 * H
    hourly = _hours(T0 - 24 * H, 24 + 24 + 5)  # 12-31 00:00 ~ 01-02 04:00 시작 봉
    out = htf_with_forming("1h", {"1h": hourly}, t)
    forming = out[-1]
    assert forming["open_time"] == T0 + D and forming["open_time"] % (12 * H) == 0
    closed = out[:-1]
    assert closed[-1]["open_time"] == T0 + D - 12 * H
    assert all(b["open_time"] + 12 * H <= t for b in closed)
    # 진행 중 봉은 00:00~04:00 5개 봉으로 만든다
    members = [b for b in hourly if b["open_time"] >= T0 + D]
    assert len(members) == 5
    assert forming["volume"] == 5.0
    assert forming["high"] == max(b["high"] for b in members)
    assert forming["close"] == members[-1]["close"]


def test_12h_no_forming_bar_exactly_at_bucket_boundary():
    t = T0 + 12 * H
    out = htf_with_forming("1h", {"1h": _hours(T0 - 24 * H, 36)}, t)
    assert out[-1]["open_time"] == T0 and out[-1]["open_time"] + 12 * H == t


def test_3d_forming_bar_is_closed_days_plus_todays_hours():
    # 3d 칸 시작 2026-01-02. t = 01-03 06:00 -> 1d 봉은 01-02까지 마감, 오늘(01-03) 0~5시 1시간봉 6개
    t = T0 + 2 * D + 6 * H
    daily = _days(T0 - 5 * D, 6 + 1)  # 12-27 ~ 01-02 (01-02 봉까지 마감)
    hourly = _hours(T0 + 2 * D, 6)
    out = htf_with_forming("4h", {"1d": daily, "1h": hourly}, t)
    forming = out[-1]
    assert forming["open_time"] == T0 + D
    assert forming["volume"] == 24.0 + 6.0
    assert forming["open"] == daily[-1]["open"]
    assert forming["close"] == hourly[-1]["close"]
    assert forming["high"] == max(daily[-1]["high"], max(b["high"] for b in hourly))
    assert out[-2]["open_time"] == T0 - 2 * D
    assert all(b["open_time"] % (3 * D) == D for b in out)


def test_1w_closed_bars_are_stored_weekly_and_forming_from_days():
    week = 7 * D
    monday = T0 + 4 * D  # 2026-01-05 월요일
    weekly = [_bar(monday - 2 * week + i * week, 1.0, 2.0, 0.5, 1.5, 7.0) for i in range(2)]  # 마감된 주봉 2개
    t = monday + 2 * D + 3 * H  # 수요일 03:00
    daily = _days(monday, 2)  # 월·화 마감
    hourly = _hours(monday + 2 * D, 3)
    out = htf_with_forming("1d", {"1w": weekly, "1d": daily, "1h": hourly}, t)
    assert out[:2] == weekly
    assert out[2]["open_time"] == monday and out[2]["volume"] == 48.0 + 3.0


def test_future_bar_raises():
    t = T0 + 5 * H
    hourly = _hours(T0 - 24 * H, 24 + 6)  # 마지막 봉(05:00 시작)은 06:00에 마감 -> t 이후
    with pytest.raises(AssertionError):
        htf_with_forming("1h", {"1h": hourly}, t)
