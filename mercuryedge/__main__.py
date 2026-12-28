from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone

import pandas as pd

from .analysis import adaptive_modifiers, add_indicators, analyze
from .calendar import ET, WAT, trading_status
from .config import (
    MARKETS,
    LONGBRIDGE_SYMBOLS,
    MAX_CURRENCY_EXPOSURE,
    MAX_SETUPS,
    MIN_ADX,
    REQUIRE_HTF_TREND,
    SIGNAL_HORIZON_HOURS,
)
from .crossmarket import build_context as build_crossmarket_context
from .directional import assess_direction
from .data import load_historical, load_market
from .historical import build_context
from .journal import read_journal, record_signal
from .news import nfp_risk, should_reduce_risk
from . import shadow
from .signal import format_bulletin, send_telegram
from .upgrades import build_features, select_setups
from signal_filters import filter_batch
from market_data import get_live_quote
from .longbridge_data import fetch_quotes as fetch_longbridge_quotes
from scheduler import BATCHES

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


def _signal_slot(now_utc: datetime | None = None) -> str:
    """Use the triggering cron's explicit batch; fall back to Nigeria local time."""
    requested = os.getenv("MERCURY_SIGNAL_SLOT", "").strip().lower()
    valid_slots = {name.lower() for name, _time, _symbols in BATCHES}
    if requested in valid_slots:
        return requested
    now = (now_utc or datetime.now(timezone.utc)).astimezone(WAT)
    minutes = now.hour * 60 + now.minute
    for name, (hour, minute), _symbols in BATCHES:
        if hour * 60 + minute <= minutes < hour * 60 + minute + 20:
            return name.lower()
    slots = [(h * 60 + m, name.lower()) for name, (h, m), _ in BATCHES]
    due = [slot for slot in slots if slot[0] <= minutes]
    return max(due)[1] if due else "overnight"


def _restrict_to_batch(
    candidates: list[dict], slot: str, *, include_indices: bool = True
) -> list[dict]:
    """Restrict candidates to this batch's universe and current market session.

    A delayed GitHub Actions run must not publish stale index setups after the
    US cash-session cutoff, but FX and commodity markets can remain tradable.
    """
    batch_name = slot.upper()
    symbols = next(
        (symbols for name, _time, symbols in BATCHES if name == batch_name),
        set(),
    )
    return [
        item for item in candidates
        if item.get("symbol") in symbols
        and (include_indices or item.get("_market").category != "index")
    ]


def _open_signals(horizon_hours: int = 24) -> list[dict]:
    """Only treat recent OPEN journal rows as exposure already on the book."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=horizon_hours)
    active = []
    for row in read_journal():
        if row.get("status") != "OPEN":
            continue
        try:
            ts = pd.Timestamp(row["signal_time"])
            ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
        except (KeyError, TypeError, ValueError):
            continue
        if ts.to_pydatetime() >= cutoff:
            active.append(row)
    return active


def main() -> None:
    slot = _signal_slot()
    # Overnight and pre-London batches target FX/commodities, so don't gate them
    # on the US cash-session calendar. Afternoon/evening retain the US-market guard.
    if slot in {"overnight", "morning"}:
        now_local = datetime.now(WAT)
        if now_local.weekday() >= 5:
            logging.info("MercuryEdge batch skipped: local weekend")
            return
    else:
        allowed, reason = trading_status()
        if not allowed:
            if reason == "past 16:00 ET scan cutoff" and slot in {"afternoon", "evening"}:
                # GitHub Actions can start scheduled jobs hours late. Preserve
                # useful FX/commodity coverage, but never issue stale US-index
                # setups outside the cash-session window.
                logging.warning(
                    "MercuryEdge %s scan started after the US index cutoff; "
                    "continuing with FX/commodities only (ET now %s).",
                    slot,
                    datetime.now(ET).strftime("%H:%M %Z"),
                )
            else:
                logging.info("MercuryEdge scan skipped: %s", reason)
                return

    late_us_scan = slot in {"afternoon", "evening"} and datetime.now(ET).hour >= 16
    # Longbridge is supplemental quote context only. It never replaces the
    # established candle source for FX/commodities and never creates setups.
    longbridge_quotes = (
        fetch_longbridge_quotes(list(LONGBRIDGE_SYMBOLS))
        if LONGBRIDGE_SYMBOLS
        else []
    )
    for quote in longbridge_quotes:
        logging.info(
            "LONGBRIDGE QUOTE %s last=%s session=%s status=%s observed=%s",
            quote.get("symbol"),
            quote.get("last"),
            quote.get("trade_session"),
            quote.get("trade_status"),
            quote.get("observed_at_utc"),
        )

    news = nfp_risk()
    if news.high_impact:
        logging.info("News risk detected: %s", news.reason)

    candidates = []
    market_data = {}
    market_history = {}
    historical_loaded = 0

    for market in MARKETS:
        logging.info("Loading %s", market.name)
        frame = load_market(market.symbol)
        if not frame.empty:
            market_data[market.name] = frame
        history = load_historical(market.symbol)
        if not history.empty:
            market_history[market.name] = history

    for market in MARKETS:
        df = market_data.get(market.name)
        if df is None or df.empty:
            continue

        enriched = add_indicators(df)
        base = analyze(enriched)
        if not base:
            continue

        history = market_history.get(market.name)
        context = (
            build_context(
                history,
                direction=base["direction"],
                timestamp=enriched.index[-1],
            )
            if history is not None and not history.empty
            else None
        )
        if context:
            historical_loaded += 1

        result = analyze(enriched, context)
        if not result:
            continue

        # Hard-fail malformed direction/SL/TP geometry. M/W and matured
        # per-direction outcomes remain advisory pending OOS validation.
        directional = assess_direction(market.name, result, df)
        result.update(directional)
        if not directional["direction_integrity_ok"]:
            logging.error(
                "DIRECTIONAL INTEGRITY REJECTED %s %s: %s",
                market.name, result.get("direction"),
                directional["direction_integrity_reason"],
            )
            continue

        crossmarket = build_crossmarket_context(
            market.name, result["direction"], market_data
        )
        result["crossmarket_score"] = crossmarket.score
        result["crossmarket_confidence"] = crossmarket.confidence
        result["crossmarket_agreement"] = crossmarket.agreement
        result["crossmarket_observations"] = crossmarket.observations
        result["crossmarket_relationships"] = crossmarket.relationships
        result["crossmarket_note"] = crossmarket.note

        adaptive = adaptive_modifiers(
            result.get("historical_score", 0),
            crossmarket.score,
            crossmarket.agreement,
        )
        result["adaptive_enabled"] = adaptive["enabled"]
        result["adaptive_historical_modifier"] = adaptive["historical"]
        result["adaptive_crossmarket_modifier"] = adaptive["crossmarket"]
        result["adaptive_agreement_modifier"] = adaptive["agreement"]

        result["score"] = int(
            max(
                0,
                min(
                    100,
                    result["score"]
                    + crossmarket.score
                    + adaptive["historical"]
                    + adaptive["crossmarket"]
                    + adaptive["agreement"],
                ),
            )
        )

        if should_reduce_risk(market.category, news, market.name):
            result["score"] = max(0, result["score"] - 8)
            result["news_risk"] = news.label

        # The upgrade layer receives the market's canonical display symbol
        # (EURUSD, XAUUSD, USOIL, etc.) so currency exposure is interpretable.
        candidates.append(
            {
                "symbol": market.name,
                "direction": result["direction"],
                "score": result["score"],
                "_market": market,
                "_setup": result,
                "_frame": df,
            }
        )

    # Restrict before ranking and MAX_SETUPS so off-session markets cannot
    # consume the slots and then be discarded afterward.
    batch_candidates = _restrict_to_batch(
        candidates, slot, include_indices=not late_us_scan
    )
    if late_us_scan:
        logging.warning(
            "Late %s batch: excluded US index candidates; evaluating FX/commodities only.",
            slot,
        )

    # Apply the audit gate to the complete in-session candidate pool before
    # regime/exposure ranking and MAX_SETUPS. Otherwise a weak candidate could
    # occupy a slot and then be rejected, hiding a stronger eligible setup.
    now_utc = datetime.now(timezone.utc)
    recent_symbols = {}
    for row in read_journal():
        try:
            sent_at = pd.Timestamp(row.get("signal_time"))
            sent_at = sent_at.tz_localize("UTC") if sent_at.tzinfo is None else sent_at.tz_convert("UTC")
            age = now_utc - sent_at.to_pydatetime()
            if timedelta(0) <= age < timedelta(hours=12):
                recent_symbols[row.get("market") or row.get("symbol")] = 1
        except (TypeError, ValueError):
            continue

    filter_candidates = []
    candidate_by_key = {}
    for item in batch_candidates:
        setup = item["_setup"]
        # Gate on the shortest historical horizon that clears the directional
        # threshold; slower 3-day and 5-day setups remain eligible, not discarded.
        horizon = setup.get("historical_holding_period", "NO_HORIZON_EDGE")
        horizon_field = {
            "INTRADAY_0_24H": "historical_win_rate_1d",
            "SWING_24_72H": "historical_win_rate_3d",
            "POSITION_3_5D": "historical_win_rate_5d",
        }.get(horizon)
        rate = setup.get(horizon_field) if horizon_field else None
        setup["holding_period"] = horizon
        filter_sig = {
            "symbol": item["symbol"], "direction": item["direction"],
            "entry": setup.get("entry"), "atr": setup.get("atr"), "score": setup.get("score"),
            "hit_rate": float(rate) * 100 if rate is not None else None,
            "analogues": setup.get("historical_samples"),
            "regime": setup.get("historical_regime"),
            "confirmation": setup.get("crossmarket_score", 0),
            "tp1": setup.get("tp1"), "tp2": setup.get("tp2"), "sl": setup.get("sl"),
        }
        filter_candidates.append(filter_sig)
        candidate_by_key[(item["symbol"], item["direction"])] = item

    kept, dropped = filter_batch(
        filter_candidates,
        price_lookup=get_live_quote,
        already_sent_today=recent_symbols,
    )
    eligible_candidates = [
        candidate_by_key[(sig["symbol"], sig["direction"])] for sig in kept
    ]
    for sig, why in dropped:
        logging.info("AUDIT FILTER DROPPED %s %s: %s", sig.get("symbol"), sig.get("direction"), why)

    open_signals = _open_signals(SIGNAL_HORIZON_HOURS)
    selected_candidates, skipped = select_setups(
        eligible_candidates,
        market_data,
        max_setups=MAX_SETUPS,
        existing=open_signals,
        min_adx=MIN_ADX,
        require_htf=REQUIRE_HTF_TREND,
        max_per_ccy=MAX_CURRENCY_EXPOSURE,
    )
    candidates.sort(key=lambda item: item["score"], reverse=True)

    print("\nMERCURYEDGE MARKET INTELLIGENCE SCAN")
    print(f"Signal window: {slot}")
    print(f"Markets loaded: {len(market_data)}/{len(MARKETS)}")
    print(f"Longbridge supplemental quotes: {len(longbridge_quotes)}/{len(LONGBRIDGE_SYMBOLS)}")
    print(f"Historical profiles loaded: {historical_loaded}")
    print(f"Technical candidates found: {len(candidates)}")
    print(f"Audit gate passed: {len(kept)}/{len(filter_candidates)}")
    print(f"Regime/exposure selected: {len(selected_candidates)}/{MAX_SETUPS}")
    print(f"Existing open exposure: {len(open_signals)}")
    print(f"Guardrails: ADX>={MIN_ADX:g}, 4H={'ON' if REQUIRE_HTF_TREND else 'OFF'}, currency cap={MAX_CURRENCY_EXPOSURE:g}")
    print(f"Adaptive learning: {selected_candidates[0].get('_setup', {}).get('adaptive_enabled', False) if selected_candidates else False}")
    print(f"News: {news.label}")
    print("=" * 70)

    for item in skipped:
        logging.info(
            "SKIPPED %s %s: %s",
            item.get("symbol"),
            item.get("direction"),
            item.get("reason"),
        )

    # Paper-only: keep rejected candidates for outcome learning. Never affects live picks.
    try:
        shadow.record_rejections(
            skipped,
            {(item["symbol"], str(item["direction"])): item for item in eligible_candidates},
            slot,
        )
    except OSError as exc:
        logging.warning("Shadow log not written: %s", exc)

    if not selected_candidates:
        if not eligible_candidates:
            print("No candidates passed the audit score/feed/duplicate gate; regime/exposure selection had nothing to evaluate.")
        else:
            print("No qualifying setups after regime/exposure filtering.")
        # Send the "no setups" notice at most once per UTC day.
        today = datetime.now(timezone.utc).date().isoformat()
        if not shadow.no_setup_sent_today(today):
            if send_telegram(
                "🧠 MERCURYEDGE\n"
                f"{slot.upper()} SIGNAL • NO QUALIFYING SETUPS\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "No setup passed the regime and exposure guardrails in this scan window.\n"
                "No trade signal was issued.\n"
                "Paper/research signals only."
            ):
                shadow.mark_no_setup_sent(today)
        return

    selected = []
    for item in selected_candidates:
        market = item["_market"]
        setup = item["_setup"]
        frame = item["_frame"]
        setup["usd_exposed"] = "USD" in market.name
        setup["nfp_data_status"] = (
            "HEADLINE ONLY — FORECAST/ACTUAL UNAVAILABLE"
            if news.high_impact else
            "FEED UNAVAILABLE" if not news.data_available else
            "NO NFP HEADLINE — CALENDAR/FIGURES UNVERIFIED"
        )
        setup["nfp_data_reason"] = news.reason

        features = build_features(
            market.name,
            setup["direction"],
            setup["entry"],
            setup["sl"],
            setup["tp1"],
            setup["tp2"],
            setup["score"],
            frame,
            ts=setup.get("timestamp"),
            min_adx=MIN_ADX,
        )
        setup.update(
            {
                "regime_adx": features["adx"],
                "regime_htf_trend": features["htf_trend"],
                "regime_htf_agree": features["htf_agree"],
                "atr_pct": features["atr_pct"],
                "risk_pct": features["risk_pct"],
                "entry_stretch_atr": features["entry_stretch_atr"],
                "rr_tp1": features["rr_tp1"],
                "rr_tp2": features["rr_tp2"],
                "hour_utc": features["hour_utc"],
                "weekday": features["weekday"],
                "ccy_exposure": features["ccy_exposure"],
                "selection_filter": "adx+4h_trend+currency_exposure",
            }
        )
        selected.append((market, setup))

    bulletin = format_bulletin(
        [(market.name, market.category, setup) for market, setup in selected],
        slot,
    )
    print(bulletin)
    delivered = send_telegram(bulletin)
    if delivered:
        # Journal only published signals; failed Telegram delivery must not
        # poison the 12-hour duplicate guard or appear as an issued setup.
        for market, setup in selected:
            record_signal(market, setup, news)
    else:
        logging.error("MercuryEdge generated a bulletin but Telegram delivery failed.")


if __name__ == "__main__":
    main()
