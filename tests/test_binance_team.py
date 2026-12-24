import json

import pytest

from binance_team import data
from binance_team.agents import LeadAgent, build_features, opinions
from binance_team.backtest import run_backtest
from binance_team.data import synthetic
from binance_team.paper import PaperTrader

GOOD = dict(px_vs_200=0.10, gap=0.05, slope200=0.02, roc20=0.10, roc60=0.20, rsi=60,
            vol20=0.03, vol_ratio=1.0, vol_x=1.2, dollar_vol=1e8)


def test_each_agent_and_lead():
    lead = LeadAgent()
    assert lead.decide(opinions(GOOD, GOOD)).enter
    down = dict(GOOD, px_vs_200=-0.05)
    d = lead.decide(opinions(down, GOOD))
    assert not d.enter and not d.hold and "trend" in d.reason      # structural veto -> leave position
    d = lead.decide(opinions(GOOD, dict(GOOD, slope200=-0.01)))
    assert not d.enter and not d.hold and "market" in d.reason      # BTC down -> no trade
    d = lead.decide(opinions(dict(GOOD, vol_ratio=4), GOOD))
    assert not d.enter and d.hold                                   # volatility blocks entry only
    assert not lead.decide(opinions(dict(GOOD, dollar_vol=1e5), GOOD)).enter   # illiquid
    assert not lead.decide(opinions(dict(GOOD, rsi=95), GOOD)).enter           # overheated
    assert lead.decide(opinions(dict(GOOD, vol20=0.12), GOOD)).size < 0.5      # wild -> small size
    assert not lead.decide(opinions(GOOD, None)).enter                          # no market data


def test_backtest_runs_with_small_cash():
    dfs = {s: synthetic(2500, seed=i) for i, s in enumerate(["BTCUSDT", "ETHUSDT", "SOLUSDT"])}
    r = run_backtest(dfs, cash=20.0)
    assert r["final_cash"] > 0 and r["team"]["max_drawdown"] <= 0
    assert 0 <= r["avg_exposure"] <= 1.0 + 1e-9
    assert set(r["pnl_by_symbol"]) == set(dfs)


def test_backtest_needs_enough_data():
    with pytest.raises(ValueError):
        run_backtest({"BTCUSDT": synthetic(300)})


def test_klines_paging(monkeypatch):
    def row(t):
        return [t, "1", "2", "0.5", "1.5", "10", 0, 0, 0, 0, 0, 0]
    pages = [[row(1000 + i * 86400000) for i in range(1000)],
             [row(i * 86400000) for i in range(1, 501)]]
    monkeypatch.setattr(data, "_get", lambda path, params: pages.pop(0))
    df = data.fetch_klines("BTCUSDT", "1d", 1500)
    assert len(df) == 1500 and df.index.is_monotonic_increasing


def test_paper_trader_persists_and_respects_minimum(tmp_path):
    frames = {s: synthetic(600, seed=i) for i, s in enumerate(["BTCUSDT", "ETHUSDT"])}
    kw = dict(state=str(tmp_path / "s.json"), journal=str(tmp_path / "j.csv"),
              fetch=lambda sym, itv, n: frames[sym], max_age_days=None, trades_csv=str(tmp_path / "t.csv"))
    t = PaperTrader(["BTCUSDT", "ETHUSDT"], cash=20.0, **kw)
    r = t.step()
    assert r["equity"] > 0 and len(r["table"]) == 2
    saved = json.load(open(tmp_path / "s.json"))
    t2 = PaperTrader(["BTCUSDT", "ETHUSDT"], cash=999.0, **kw)   # restart: state reloaded, not reset
    assert t2.s["cash"] == pytest.approx(saved["cash"])
    assert (tmp_path / "j.csv").exists()
    tiny = PaperTrader(["BTCUSDT"], cash=2.0, state=str(tmp_path / "t.json"),
                       journal=str(tmp_path / "tj.csv"), fetch=lambda s, i, n: frames[s],
                       max_age_days=None, trades_csv=str(tmp_path / "tt.csv"))
    assert not tiny.step()["positions"]                         # 2 USDT can never meet the 5 USDT minimum


def test_sweep_summary():
    from binance_team.sweep import run_sweep
    dfs = {s: synthetic(2500, seed=i) for i, s in enumerate(["BTCUSDT", "ETHUSDT"])}
    rows, m = run_sweep(dfs, grid=dict(risk=[0.01, 0.03], lead_threshold=[0.3], stop_atr=[2.5],
                                          rank=["conviction", "per_risk"]))
    assert len(rows) == 4 == m["configs"] and set(m["by_rank"]) == {"conviction", "per_risk"}
    assert 0 <= m["share_positive"] <= 1 and m["dd_worst"] <= m["dd_median"] <= 0


def test_top_symbols_filters_stables_and_illiquid(monkeypatch):
    t = [{"symbol": "BTCUSDT", "quoteVolume": "9e9"}, {"symbol": "USDCUSDT", "quoteVolume": "8e9"},
         {"symbol": "ETHUSDT", "quoteVolume": "5e9"}, {"symbol": "TINYUSDT", "quoteVolume": "1e5"},
         {"symbol": "ETHBTC", "quoteVolume": "7e9"},
         {"symbol": "NEWSTABLEUSDT", "quoteVolume": "6e9", "lastPrice": "1.0002", "highPrice": "1.0010", "lowPrice": "0.9995"}]
    monkeypatch.setattr(data, "_get", lambda path, params: t)
    assert data.top_symbols(10) == ["BTCUSDT", "ETHUSDT"]


def test_scan_and_position_cap():
    from binance_team.scan import scan
    frames = {s: synthetic(600, seed=i) for i, s in enumerate(["BTCUSDT", "ETHUSDT", "SOLUSDT"])}
    rows = scan(list(frames), fetch=lambda s, itv, n: frames[s])
    assert len(rows) == 3 and all("reason" in r for r in rows)
    assert [r["enter"] for r in rows] == sorted([r["enter"] for r in rows], reverse=True)
    dfs = {s: synthetic(2500, seed=i) for i, s in enumerate(["BTCUSDT", "A", "B", "C", "D"])}
    r = run_backtest(dfs, cash=1000.0, max_positions=2)
    assert r["max_open"] <= 2


def test_rank_modes():
    from binance_team.scan import scan
    frames = {s: synthetic(600, seed=i) for i, s in enumerate(["BTCUSDT", "ETHUSDT", "SOLUSDT"])}
    f = lambda s, itv, n: frames[s]
    for rk in ("conviction", "per_risk"):
        assert len(scan(list(frames), fetch=f, rank=rk)) == 3
    dfs = {s: synthetic(2500, seed=i) for i, s in enumerate(["BTCUSDT", "A", "B"])}
    for rk in ("conviction", "per_risk"):
        assert run_backtest(dfs, cash=1000.0, rank=rk)["final_cash"] > 0


def test_paper_trader_data_kill_switch_and_daily_loss(tmp_path):
    frames = {s: synthetic(600, seed=i) for i, s in enumerate(["BTCUSDT", "ETHUSDT"])}
    base = dict(state=str(tmp_path / "s.json"), journal=str(tmp_path / "j.csv"),
                trades_csv=str(tmp_path / "t.csv"), max_age_days=None)

    def broken(sym, itv, n):                       # BTC feed down
        if sym == "BTCUSDT":
            raise RuntimeError("network down")
        return frames[sym]
    r = PaperTrader(["ETHUSDT"], cash=1000.0, fetch=broken, **base).step()
    assert any("KILL SWITCH" in e for e in r["events"]) and r["halted"] and not r["positions"]
    # stale data is rejected when the freshness check is on
    r = PaperTrader(["ETHUSDT"], cash=1000.0, fetch=lambda s, i, n: frames[s],
                    **{**base, "state": str(tmp_path / "s2.json"), "max_age_days": 2}).step()
    assert any("stale" in e for e in r["events"]) and r["halted"]
    # a bad day blocks new entries
    t = PaperTrader(["ETHUSDT"], cash=1000.0, fetch=lambda s, i, n: frames[s],
                    **{**base, "state": str(tmp_path / "s3.json")})
    day = str(frames["BTCUSDT"].index[-1].date())
    t.s["day"], t.s["day_start"] = day, 1100.0     # started the day at 1100, now 1000 (-9%)
    r = t.step()
    assert r["halted"] and any("lost more than" in e for e in r["events"])


def test_trade_stats_present():
    dfs = {s: synthetic(2500, seed=i) for i, s in enumerate(["BTCUSDT", "A"])}
    ts = run_backtest(dfs, cash=1000.0)["trade_stats"]
    assert set(ts) >= {"avg_win", "avg_loss", "payoff_ratio", "profit_factor", "expectancy_pct", "biggest_loss"}


def _paper(tmp_path, frames, name):
    return PaperTrader(["ETHUSDT"], cash=1000.0, fetch=lambda s, i, n: frames[s], max_age_days=None,
                       state=str(tmp_path / f"{name}.json"), journal=str(tmp_path / f"{name}.csv"),
                       trades_csv=str(tmp_path / f"{name}_t.csv"))


def test_once_a_day_run_still_catches_yesterdays_low(tmp_path):
    frames = {s: synthetic(600, seed=i) for i, s in enumerate(["BTCUSDT", "ETHUSDT"])}
    eth = frames["ETHUSDT"]
    yday = eth.iloc[-2]                                   # the last FINISHED candle
    pos = dict(qty=1.0, entry=float(yday["close"]), stop=float(yday["low"]) * 1.01, high=float(yday["close"]),
               atr=float(yday["close"]), day=str(eth.index[-4].date()), cursor=str(eth.index[-4].date()), scores={})
    t = _paper(tmp_path, frames, "a")
    t.s["pos"]["ETHUSDT"] = dict(pos)
    r = t.step()
    assert "ETHUSDT" not in r["positions"]                # stopped out although we only look once a day
    assert any("stop hit" in e for e in r["events"])
    # control: a stop far below every low must not fire
    t2 = _paper(tmp_path, frames, "b")
    t2.s["pos"]["ETHUSDT"] = dict(pos, stop=float(eth["low"].min()) * 0.5)
    r2 = t2.step()
    assert not any("stop hit" in e for e in r2["events"])


def test_stops_move_only_from_finished_candles(tmp_path):
    frames = {s: synthetic(600, seed=i) for i, s in enumerate(["BTCUSDT", "ETHUSDT"])}
    eth = frames["ETHUSDT"]
    entry_day = str(eth.index[-4].date())
    t = _paper(tmp_path, frames, "c")
    t.s["pos"]["ETHUSDT"] = dict(qty=1.0, entry=float(eth["close"].iloc[-4]), stop=0.01, high=float(eth["close"].iloc[-4]),
                                 atr=float(eth["close"].iloc[-4]) * 10, day=entry_day, cursor=entry_day, scores={})
    t.step()
    p = t.s["pos"].get("ETHUSDT")
    if p:                                                 # still open: stop trailed from finished candles only
        finished_high = float(eth["high"].iloc[-3:-1].max())
        assert p["high"] <= max(float(eth["close"].iloc[-4]), finished_high) + 1e-9
        assert p["cursor"] == str(eth.index[-2].date())


def test_both_stop_models_run():
    dfs = {s: synthetic(2500, seed=i) for i, s in enumerate(["BTCUSDT", "A", "B"])}
    for mode in ("daily", "continuous"):
        assert run_backtest(dfs, cash=1000.0, intrabar=mode)["final_cash"] > 0
