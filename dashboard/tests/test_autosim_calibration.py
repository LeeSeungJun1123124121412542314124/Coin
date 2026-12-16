"""맞춤 표본 고정 자료 대조 (AC-2b): 구현한 관점 점수가 기준 스크립트 점수와 1점 이내인지.

자료는 D:\\Dev\\coolify-migration\\data\\tyd-analysis\\calib-scripts\\build_fixture.py가 만든다.
기준 점수는 사이트 점수가 아니라 기준 스크립트(fit_*.py)가 낸 점수다. 차이 1은 반올림 규칙
(스크립트는 짝수 쪽, 스펙은 0.5 올림) 때문에 생긴다.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from dashboard.backend.services.autosim import perspectives as P

FIXTURE = Path(__file__).parent / "fixtures" / "autosim_calib" / "calib_samples.json.gz"
TOLERANCE = 1


def _bars(rows):
    return [{"open_time": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]} for r in rows]


def _scores(sm):
    htf, ltf, vbars = _bars(sm["htf"]), _bars(sm["ltf"]), _bars(sm["vpa_bars"])
    o, sf = sm["onchain"], sm["safety"]
    return {
        "htf_ltf": P.score_htf_ltf(htf, ltf)["score"],
        "ict": P.score_ict(htf, ltf)["score"],
        "onchain": P.score_onchain(o["closes"], o["delta"], o["oi"], o["lsr"], o["funding"])["score"],
        "vpa": P.score_vpa(vbars)["score"],
        "wyckoff": P.score_wyckoff(vbars)["score"],
        "safety": P.score_safety(_bars(sf["daily"]), _bars(sf["hourly"]), sf["circ"])["score"],
    }


@pytest.fixture(scope="module")
def samples():
    with gzip.open(FIXTURE, "rt", encoding="utf-8") as f:
        data = json.load(f)
    return data["samples"]


def test_fixture_is_small_and_has_no_site_text(samples):
    assert FIXTURE.stat().st_size <= 2 * 1024 * 1024
    assert set(samples[0]) == {"id", "interval", "ours", "htf", "ltf", "vpa_bars", "onchain", "safety"}
    assert {s["interval"] for s in samples} == {"1h", "4h", "1d"}


@pytest.mark.parametrize("name", ["htf_ltf", "ict", "onchain", "vpa", "wyckoff", "safety"])
def test_perspective_matches_reference_script_within_one_point(samples, name):
    assert len(samples) >= 10
    diffs = [(s["id"], _scores(s)[name], s["ours"][name]) for s in samples]
    bad = [d for d in diffs if abs(d[1] - d[2]) > TOLERANCE]
    assert bad == [], f"{name}: 1점 초과 {len(bad)}건 (id, 구현, 기준) {bad}"
