import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from mercuryedge import shadow


@pytest.fixture(autouse=True)
def _tmp_shadow_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(shadow, "SHADOW_PATH", tmp_path / "shadow.jsonl")
    monkeypatch.setattr(shadow, "STATE_PATH", tmp_path / "no_setup_state.json")


def _cand(symbol="EURUSD", direction="BUY"):
    return {
        "symbol": symbol,
        "direction": direction,
        "_market": SimpleNamespace(name=symbol),
        "_setup": {"entry": 1.1, "tp1": 1.11, "tp2": 1.12, "sl": 1.09,
                   "score": 70, "timestamp": "2026-12-28T10:00:00+00:00"},
    }


NOW = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)


def test_only_htf_failure_is_flagged_for_the_no_4h_variant():
    assert shadow._only_htf_failed("4h trend SELL vs BUY")
    assert not shadow._only_htf_failed("ADX 12.0 < 20 without 4h trend confirmation; 4h trend SELL vs BUY")
    assert not shadow._only_htf_failed("exposure cap or beyond max_setups")


def test_rejections_are_recorded_with_reason_and_levels():
    skipped = [
        {"symbol": "EURUSD", "direction": "BUY", "reason": "4h trend SELL vs BUY"},
        {"symbol": "GBPUSD", "direction": "SELL", "reason": "ADX 9.0 < hard floor 15"},
    ]
    cands = {("EURUSD", "BUY"): _cand("EURUSD", "BUY"),
             ("GBPUSD", "SELL"): _cand("GBPUSD", "SELL")}
    assert shadow.record_rejections(skipped, cands, "afternoon", now=NOW) == 2
    rows = [json.loads(l) for l in shadow.SHADOW_PATH.read_text().splitlines()]
    assert rows[0]["only_htf_failed"] is True and rows[0]["kind"] == "regime"
    assert rows[1]["only_htf_failed"] is False
    assert rows[0]["entry"] == 1.1 and rows[0]["status"] == "SHADOW_OPEN"
    assert rows[0]["rule_version"] == shadow.RULE_VERSION


def test_candidates_without_levels_are_skipped():
    skipped = [{"symbol": "NASDAQ", "direction": "BUY", "reason": "no / too little candle data"}]
    assert shadow.record_rejections(skipped, {}, "overnight", now=NOW) == 0
    assert not shadow.SHADOW_PATH.exists()


def test_no_setup_notice_sent_at_most_once_per_day():
    assert not shadow.no_setup_sent_today("2026-12-28")
    shadow.mark_no_setup_sent("2026-12-28")
    assert shadow.no_setup_sent_today("2026-12-28")
    assert not shadow.no_setup_sent_today("2026-12-29")
