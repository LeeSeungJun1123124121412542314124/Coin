"""학습 설정 중 autosim 키 — 기본값과 범위 검증."""

from __future__ import annotations

import pytest

from dashboard.backend.services.learning_settings import LearningError, get_settings, update_settings


@pytest.fixture
def state_db(tmp_path, monkeypatch):
    from dashboard.backend.db import connection
    monkeypatch.setattr(connection, "_DB_PATH", str(tmp_path / "state.db"))
    monkeypatch.setattr(connection, "_conn", None)
    connection.get_connection()
    yield connection
    if connection._conn is not None:
        connection._conn.close()
        connection._conn = None


def test_autosim_defaults(state_db) -> None:
    assert get_settings()["autosim"] == {
        "enabled": False, "sizing_mode": "risk_fixed", "risk_pct": 1.0,
        "leverage": 3, "margin_pct": 10, "max_leverage": 10,
    }


def test_autosim_partial_update_persists(state_db) -> None:
    out = update_settings({"autosim": {"enabled": True, "sizing_mode": "fixed_multiple", "leverage": 5}})
    assert out["autosim"]["enabled"] is True and out["autosim"]["risk_pct"] == 1.0
    assert get_settings()["autosim"]["sizing_mode"] == "fixed_multiple"


@pytest.mark.parametrize("patch", [
    {"enabled": 1},
    {"enabled": "true"},
    {"sizing_mode": "other"},
    {"risk_pct": 0.09}, {"risk_pct": 5.1}, {"risk_pct": "1"}, {"risk_pct": float("nan")},
    {"leverage": 0}, {"leverage": 21}, {"leverage": 2.5}, {"leverage": True},
    {"margin_pct": 0.9}, {"margin_pct": 50.1},
    {"max_leverage": 0}, {"max_leverage": 21},
])
def test_autosim_invalid_rejected(state_db, patch) -> None:
    with pytest.raises(LearningError):
        update_settings({"autosim": patch})
    assert get_settings()["autosim"]["risk_pct"] == 1.0  # 저장되지 않음


@pytest.mark.parametrize("patch", [
    {"risk_pct": 0.1}, {"risk_pct": 5}, {"leverage": 1}, {"leverage": 20},
    {"margin_pct": 1}, {"margin_pct": 50}, {"max_leverage": 1}, {"max_leverage": 20},
])
def test_autosim_boundaries_accepted(state_db, patch) -> None:
    update_settings({"autosim": patch})
