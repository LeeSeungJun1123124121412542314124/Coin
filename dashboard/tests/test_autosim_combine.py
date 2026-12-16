"""합산과 판정(AC-4): 역산 문서의 값과 맞는지."""

from __future__ import annotations

import pytest

from dashboard.backend.services.autosim.combine import combine, side_of


def _scores(htf_ltf, onchain, vpa, ict, wyckoff, safety=70):
    return {"htf_ltf": htf_ltf, "onchain": onchain, "vpa": vpa, "ict": ict, "wyckoff": wyckoff, "safety": safety}


def test_weighted_average_from_reverse_engineering():
    # (50×1 + 98×1.25 + 57×1.25 + 65×1 + 75×1) ÷ 5.5 = 383.75 ÷ 5.5 = 69.77
    r = combine(_scores(50, 98, 57, 65, 75, safety=70))
    assert r["wavg"] == 69.77 and r["pull"] == 0.0 and r["total"] == 69.77 and r["side"] == "LONG"


def test_safety_pulls_total_toward_50():
    # wavg 355.75 ÷ 5.5 = 64.68, 보정 30%: 64.6818 + (50 − 64.6818) × 0.30 = 60.2773 → 60.28
    r = combine(_scores(60, 80, 55, 67, 60, safety=39))
    assert r["wavg"] == 64.68 and r["pull"] == 0.30 and r["total"] == 60.28


@pytest.mark.parametrize("safety, pull", [(39, 0.30), (40, 0.12), (69, 0.12), (70, 0.0), (97, 0.0), (5, 0.30)])
def test_pull_bands(safety, pull):
    assert combine(_scores(60, 60, 60, 60, 60, safety=safety))["pull"] == pull


def test_pull_formula_per_band():
    # 모두 60점이면 wavg 60: 30% → 57, 12% → 58.8, 0% → 60
    assert combine(_scores(60, 60, 60, 60, 60, safety=10))["total"] == 57.0
    assert combine(_scores(60, 60, 60, 60, 60, safety=50))["total"] == 58.8
    assert combine(_scores(60, 60, 60, 60, 60, safety=90))["total"] == 60.0


def test_side_boundaries():
    assert side_of(53.00) == "LONG"
    assert side_of(52.99) == "NEUTRAL"
    assert side_of(47.00) == "SHORT"
    assert side_of(47.01) == "NEUTRAL"


def test_side_uses_rounded_total():
    # 모두 53점이면 5.5로 나누어 정확히 53.0 → 롱. 모두 47점이면 47.0 → 숏
    assert combine(_scores(53, 53, 53, 53, 53))["side"] == "LONG"
    assert combine(_scores(47, 47, 47, 47, 47))["side"] == "SHORT"
    assert combine(_scores(50, 50, 50, 50, 50))["side"] == "NEUTRAL"


def test_pull_can_flip_side_to_neutral():
    # 모두 54점은 롱이지만 safety 낮으면 54 − 4×0.3 = 52.8 → 관망
    assert combine(_scores(54, 54, 54, 54, 54, safety=90))["side"] == "LONG"
    assert combine(_scores(54, 54, 54, 54, 54, safety=20))["side"] == "NEUTRAL"
