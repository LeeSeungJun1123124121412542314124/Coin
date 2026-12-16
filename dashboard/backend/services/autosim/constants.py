"""시뮬레이터 규칙 상수. 값을 바꾸면 RULESET_VERSION을 올린다 (스펙 부록 A)."""

from __future__ import annotations

RULESET_VERSION = "1.0"

HOUR_MS = 3_600_000
DAY_MS = 86_400_000

INTERVAL_MS: dict[str, int] = {
    "1h": HOUR_MS, "4h": 4 * HOUR_MS, "12h": 12 * HOUR_MS, "1d": DAY_MS, "3d": 3 * DAY_MS, "1w": 7 * DAY_MS,
}

# 분석 봉 -> 상위 봉 (역산값, 스펙 4절)
HTF_OF: dict[str, str] = {"1h": "12h", "4h": "3d", "1d": "1w"}

# WHY(외부제약): 바이낸스 봉 정렬. 12h는 UTC 0시·12시, 3d는 1970-01-02 00:00 UTC부터 72시간, 1w는 월요일 00:00 UTC 시작
BUCKET_OFFSET_MS: dict[str, int] = {"12h": 0, "3d": DAY_MS, "1w": 4 * DAY_MS}
