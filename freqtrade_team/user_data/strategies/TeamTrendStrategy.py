# pragma pylint: disable=missing-docstring, invalid-name
"""Our specialist-agent team (trend / momentum / volatility / volume / BTC market) as a Freqtrade strategy.

Same rules as binance_team/agents.py, so Freqtrade's own, widely used backtesting engine, its
look-ahead / recursive-bias checkers and its dry-run (fake money) mode can test them.
Spot, long-only. NEVER set dry_run to false for this project.
"""
import numpy as np
import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy, informative, stoploss_from_absolute, timeframe_to_prev_date

WEIGHTS = {"trend": 0.30, "momentum": 0.25, "market": 0.25, "volume": 0.10, "volatility": 0.10}
THRESHOLD = 0.30


def add_features(d: DataFrame) -> DataFrame:
    c = d["close"]
    d["ema50"] = c.ewm(span=50, adjust=False).mean()
    d["ema200"] = c.ewm(span=200, adjust=False).mean()
    d["px_vs_200"] = c / d["ema200"] - 1
    d["gap"] = d["ema50"] / d["ema200"] - 1
    d["slope200"] = d["ema200"].pct_change(20)
    d["roc20"], d["roc60"] = c.pct_change(20), c.pct_change(60)
    delta = c.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    dn = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    d["rsi"] = 100 - 100 / (1 + up / (dn + 1e-12))
    tr = pd.concat([d["high"] - d["low"], (d["high"] - c.shift()).abs(),
                    (d["low"] - c.shift()).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    r = c.pct_change()
    d["vol20"] = r.rolling(20).std()
    d["vol_ratio"] = d["vol20"] / d["vol20"].rolling(100).mean()
    d["vol_x"] = d["volume"] / d["volume"].rolling(20).mean()
    d["dollar_vol"] = (c * d["volume"]).rolling(20).mean()
    return d


class TeamTrendStrategy(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = "1d"
    can_short = False
    startup_candle_count = 260
    process_only_new_candles = True

    minimal_roi = {"0": 100}          # no profit-target exit: the trend decides
    stoploss = -0.30                  # emergency floor only; the real stop is custom_stoploss (ATR)
    use_custom_stoploss = True
    trailing_stop = False
    use_exit_signal = True
    exit_profit_only = False

    stop_atr, trail_atr, lock_start_atr, lock_frac = 2.5, 3.0, 2.0, 0.4
    risk_per_trade, max_position_frac = 0.02, 0.5

    @informative("1d", "BTC/{stake}", fmt="{column}_btc")
    def populate_indicators_btc_1d(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        return add_features(dataframe)

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        d = add_features(dataframe)
        # ---- trend (structural veto: also forces an exit) ----
        trend_ok = (d["px_vs_200"] >= 0) & (d["gap"] >= 0) & (d["slope200"] >= 0)
        d["s_trend"] = np.minimum(1, 0.3 + 5 * d["px_vs_200"] + 5 * d["gap"])
        # ---- BTC as the market (structural veto) ----
        m_px, m_slope = d["px_vs_200_btc"], d["slope200_btc"]
        market_ok = (m_px >= 0) & (m_slope >= 0)
        d["s_market"] = np.minimum(1, 0.3 + 5 * m_px)
        # ---- momentum (veto only on an overheated RSI) ----
        mom_ok = d["rsi"] <= 85
        d["s_momentum"] = np.clip(2 * d["roc20"] + d["roc60"], -1, 1)
        # ---- volatility (veto on a spike; also asks for a smaller size) ----
        vol_ok = d["vol_ratio"] <= 2.5
        d["s_volatility"] = np.clip(1 - d["vol_ratio"], -1, 1)
        d["size_mult"] = np.clip(0.04 / d["vol20"].clip(lower=1e-6), 0.25, 1.0)
        # ---- volume / liquidity ----
        liq_ok = (d["dollar_vol"] >= 5e6) & d["vol_x"].notna()
        d["s_volume"] = np.clip(0.2 + 0.5 * (d["vol_x"] - 1), -1, 1)

        score = sum(WEIGHTS[k] * d[f"s_{k}"] for k in WEIGHTS) / sum(WEIGHTS.values())
        d["team_score"] = score
        finite = d[["s_trend", "s_market", "s_momentum", "s_volatility", "s_volume"]].notna().all(axis=1)
        d["enter_ok"] = (trend_ok & market_ok & mom_ok & vol_ok & liq_ok & finite & (score >= THRESHOLD))
        d["hold_ok"] = (trend_ok & market_ok) | ~finite          # structural veto only when data exist
        return d

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[dataframe["enter_ok"] & (dataframe["volume"] > 0), ["enter_long", "enter_tag"]] = (1, "team")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[~dataframe["hold_ok"], ["exit_long", "exit_tag"]] = (1, "trend_or_market_broke")
        return dataframe

    # ---- sizing: risk 2% of the account to the stop, scaled by the volatility specialist ----
    def custom_stake_amount(self, pair, current_time, current_rate, proposed_stake, min_stake,
                            max_stake, leverage, entry_tag, side, **kwargs):
        df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
        if df.empty:
            return proposed_stake
        last = df.iloc[-1]
        atr, size = float(last["atr"]), float(last["size_mult"])
        equity = self.wallets.get_total_stake_amount()
        if not np.isfinite(atr) or atr <= 0 or not np.isfinite(size):
            return proposed_stake
        stop_frac = self.stop_atr * atr / current_rate
        stake = min(equity * self.risk_per_trade / stop_frac * size, equity * self.max_position_frac)
        stake = min(stake, max_stake)
        return stake if stake >= (min_stake or 0) else 0.0      # 0 => skip when below exchange minimum

    # ---- ATR stop that only ever moves up: initial, trailing, profit lock ----
    # Like our own backtest and like a real exchange stop order, it is moved ONCE a day from FINISHED
    # candles. It does not trail the unfinished candle: a daily candle's high/low order is unknown,
    # and trailing it tick by tick whipsaws on volatile coins (see README: -84% vs +35% on real data).
    def custom_stoploss(self, pair, trade, current_time, current_rate, current_profit, after_fill, **kwargs):
        df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
        before = df.loc[df["date"] < trade.open_date_utc]
        if before.empty:
            return None
        atr = float(before.iloc[-1]["atr"])
        if not np.isfinite(atr) or atr <= 0:
            return None
        entry = trade.open_rate
        today = timeframe_to_prev_date(self.timeframe, current_time)
        done = df.loc[(df["date"] >= trade.open_date_utc) & (df["date"] < today)]
        high = max(entry, float(done["high"].max())) if not done.empty else entry
        stop = max(entry - self.stop_atr * atr, high - self.trail_atr * atr)
        if high - entry >= self.lock_start_atr * atr:
            stop = max(stop, entry + self.lock_frac * (high - entry))
        return stoploss_from_absolute(stop, current_rate, is_short=False, leverage=trade.leverage)
