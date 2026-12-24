"""Repetition diagnostics for backtested signals.

Measures how often the same pattern is picked back-to-back, which is the
feedback-loop behaviour the live selector must not amplify unchecked.
Pure functions only: no effect on live scoring or publishing.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Pick:
    """One backtested signal in chronological order."""

    index: int
    market: str
    direction: str
    setup: str
    outcome: str


def pattern_key(pick: Pick) -> tuple[str, str, str]:
    return (pick.market, pick.direction, pick.setup)


def repetition_stats(picks: list[Pick]) -> dict:
    """Summarise pattern repetition over a chronological list of picks."""
    ordered = sorted(picks, key=lambda p: p.index)
    keys = [pattern_key(p) for p in ordered]
    total = len(keys)
    if total == 0:
        return {"picks": 0, "top_pattern": None, "top_share": 0.0,
                "max_streak": 0, "patterns": {}}

    counts = Counter(keys)
    top_pattern, top_count = counts.most_common(1)[0]

    max_streak, run = 1, 1
    for prev, cur in zip(keys, keys[1:]):
        run = run + 1 if cur == prev else 1
        max_streak = max(max_streak, run)

    per_pattern = {}
    wins_by = defaultdict(lambda: [0, 0])  # [wins, resolved]
    for pick, key in zip(ordered, keys):
        if pick.outcome in ("TP1", "TP2", "SL"):
            wins_by[key][1] += 1
            if pick.outcome in ("TP1", "TP2"):
                wins_by[key][0] += 1
    for key, n in counts.items():
        wins, resolved = wins_by[key]
        per_pattern["|".join(key)] = {
            "count": n,
            "resolved": resolved,
            "win_rate": round(wins / resolved, 4) if resolved else None,
        }

    return {
        "picks": total,
        "top_pattern": "|".join(top_pattern),
        "top_share": round(top_count / total, 4),
        "max_streak": max_streak,
        "patterns": per_pattern,
    }
