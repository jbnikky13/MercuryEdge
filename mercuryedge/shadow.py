"""Paper-only record of candidates the live guardrails rejected.

Shadow rows are never read by the live currency-exposure guard (that reads
journal.jsonl only) and are never sent to Telegram. They give the algorithm
outcomes to learn from, and let any filter variant be scored later by
replaying the recorded rejection reasons. Live behaviour is unchanged.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

RULE_VERSION = "shadow-v1"
SHADOW_PATH = Path("data/shadow.jsonl")
STATE_PATH = Path("data/no_setup_state.json")


def _only_htf_failed(reason: str) -> bool:
    """True when the 4h-trend check is the only reason for rejection.

    Such a candidate would have passed with the 4h filter switched off, so it
    is the group to score for a 'no 4h check' variant.
    """
    parts = [p.strip() for p in reason.split(";") if p.strip()]
    return bool(parts) and all(p.startswith("4h trend") for p in parts)


def _kind(reason: str) -> str:
    if reason.startswith("ADX") or "4h trend" in reason:
        return "regime"
    if reason.startswith("exposure cap"):
        return "exposure"
    return "data"


def record_rejections(skipped: list[dict], candidates: dict, slot: str,
                      now: datetime | None = None) -> int:
    """Append one shadow row per rejected candidate that has price levels.

    `candidates` maps (symbol, direction) to the scan item for that candidate.
    Returns the number of rows written.
    """
    now = now or datetime.now(timezone.utc)
    rows = []
    for item in skipped:
        key = (item.get("symbol"), str(item.get("direction")))
        cand = candidates.get(key)
        if cand is None:
            continue
        setup = cand["_setup"]
        reason = str(item.get("reason", ""))
        rows.append({
            "rule_version": RULE_VERSION,
            "recorded_utc": now.isoformat(),
            "signal_batch": slot,
            "market": cand["_market"].name,
            "symbol": key[0],
            "direction": key[1],
            "entry": setup.get("entry"),
            "tp1": setup.get("tp1"),
            "tp2": setup.get("tp2"),
            "sl": setup.get("sl"),
            "score": setup.get("score"),
            "signal_time": str(setup.get("timestamp")),
            "reason": reason,
            "kind": _kind(reason),
            "only_htf_failed": _only_htf_failed(reason),
            "status": "SHADOW_OPEN",
        })
    if rows:
        SHADOW_PATH.parent.mkdir(parents=True, exist_ok=True)
        with SHADOW_PATH.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, separators=(",", ":"), default=str) + "\n")
    return len(rows)


def no_setup_sent_today(today: str) -> bool:
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return state.get("last_no_setup_date") == today


def mark_no_setup_sent(today: str) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps({"last_no_setup_date": today}), encoding="utf-8")
