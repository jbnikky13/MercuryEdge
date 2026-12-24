from mercuryedge.repetition import Pick, repetition_stats


def pick(i, setup="TREND CONTINUATION", outcome="SL", market="GBPJPY", direction="SELL"):
    return Pick(index=i, market=market, direction=direction, setup=setup, outcome=outcome)


def test_empty_input():
    stats = repetition_stats([])
    assert stats["picks"] == 0 and stats["top_pattern"] is None


def test_streak_and_top_share():
    picks = [pick(i) for i in range(4)] + [pick(4, setup="BREAKOUT")]
    stats = repetition_stats(picks)
    assert stats["picks"] == 5
    assert stats["max_streak"] == 4
    assert stats["top_share"] == 0.8


def test_order_independent_of_input_order():
    picks = [pick(2, outcome="TP1"), pick(0, outcome="SL"), pick(1, outcome="TP2")]
    stats = repetition_stats(picks)
    assert stats["max_streak"] == 3
    per = stats["patterns"]["GBPJPY|SELL|TREND CONTINUATION"]
    assert per["resolved"] == 3 and per["win_rate"] == 0.6667


def test_unresolved_excluded_from_win_rate():
    picks = [pick(0, outcome="UNRESOLVED"), pick(1, outcome="TP1")]
    per = repetition_stats(picks)["patterns"]["GBPJPY|SELL|TREND CONTINUATION"]
    assert per["resolved"] == 1 and per["win_rate"] == 1.0
