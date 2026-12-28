"""Walk-forward test: can yesterday's data predict today's direction for a pair?

Compares simple rules against a coin-flip baseline on daily closes. A rule
only counts if it beats the baseline on the held-out (later) part of the data.

Usage:
    python -m research.daily_direction_test SYMBOL [--split 0.7]
Requires daily closes via mercuryedge.data.load_market (needs market access).
"""
from __future__ import annotations

import argparse
import math

import numpy as np
import pandas as pd


def rules(close: pd.Series) -> dict[str, pd.Series]:
    """Each rule returns +1 (expect up) or -1 (expect down) for the next day."""
    ret = close.pct_change()
    return {
        "follow_yesterday": np.sign(ret),
        "follow_5d_trend": np.sign(close / close.shift(5) - 1),
        "fade_yesterday": -np.sign(ret),
    }


def hit_rate(signal: pd.Series, next_ret: pd.Series) -> tuple[float, int]:
    mask = signal.ne(0) & next_ret.notna() & next_ret.ne(0)
    hits = (np.sign(next_ret[mask]) == signal[mask]).sum()
    n = int(mask.sum())
    return (hits / n if n else float("nan")), n


def binom_z(p: float, n: int) -> float:
    """Z-score of hit rate vs 50% (coin flip)."""
    if n == 0 or math.isnan(p):
        return float("nan")
    return (p - 0.5) / math.sqrt(0.25 / n)


def run(close: pd.Series, split: float = 0.7) -> pd.DataFrame:
    close = close.dropna()
    next_ret = close.pct_change().shift(-1)  # tomorrow's return, known only at close
    cut = int(len(close) * split)
    rows = []
    for name, sig in rules(close).items():
        for label, sl in (("train", slice(0, cut)), ("test", slice(cut, None))):
            p, n = hit_rate(sig.iloc[sl], next_ret.iloc[sl])
            rows.append({"rule": name, "period": label, "hit_rate": round(p, 4),
                         "n": n, "z_vs_coinflip": round(binom_z(p, n), 2)})
    return pd.DataFrame(rows)


def main() -> None:
    from mercuryedge.data import load_market

    parser = argparse.ArgumentParser()
    parser.add_argument("symbol")
    parser.add_argument("--split", type=float, default=0.7)
    args = parser.parse_args()
    df = load_market(args.symbol)
    print(run(df["Close"], args.split).to_string(index=False))
    print("\nOnly trust a rule if its TEST row beats 0.5 with |z| >= 2 AND its TRAIN row agrees.")


if __name__ == "__main__":
    main()
