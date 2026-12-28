# Paper-trading plan (forward test)

Goal: prove or disprove the edge on signals the bot has NOT seen yet,
before any real money is used.

## 1. Freeze the rules
- Frozen version: git tag `paper-v1`, pointing at the current `main` commit.
- Do not change scoring, publishing, or thresholds during the test.
  Any change starts a new tag (`paper-v2`) and a new test window.

## 2. Forward log
- Every live signal is written to `data/journal.jsonl` by the existing scan.
- Record the rule tag with each review so results are never mixed across versions.
- Settle each signal with `python run.py settle` (signal-auditor repo) on the same
  price feed that produced the signal.

## 3. Test window and pass criteria (set before starting)
- Length: at least 3 months and at least 150 settled signals.
- Report expectancy in R per trade, with the trade count and a confidence range.
- Pass only if expectancy stays positive AND the lower bound of the 95%
  range is above zero. Otherwise the edge is not proven.
- Report per pair as well, but treat any pair with fewer than 30 trades as unproven.

## 4. Assumptions to check against your broker
- Use the broker's real spread, not 1 pip.
- Add slippage (assume at least 1 pip on majors, more on oil and indices).
- Include swap/overnight costs for holds past the daily rollover.

## 5. Risk limits (apply before any real trade)
- Risk no more than 1% of the account per trade.
- Max 3 open trades at once, and no more than 2 in the same currency.
- Stop all trading for the month if the account is down 5% from the start of the month.
- Review the results after every 50 trades; stop if the expectancy turns negative.

## 6. Daily direction test
- `research/daily_direction_test.py` tests whether yesterday's move predicts
  today's direction, against a coin-flip baseline, on held-out data.
- Sanity check: on random prices no rule shows a result (z-scores near 0).
- Run it on real daily data before using any daily direction rule.

## Not financial advice
Signal services and trading bots often lose money for their users. This plan
exists to find out whether this bot is one of the exceptions before risking money.
