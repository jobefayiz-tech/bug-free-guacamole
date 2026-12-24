"""Parity guard: the Freqtrade strategy must compute the same features as binance_team.agents.
Skipped when freqtrade is not installed (it lives in its own environment)."""
import importlib.util
import pathlib

import numpy as np
import pytest

pytest.importorskip("freqtrade")

from binance_team.agents import build_features
from binance_team.data import synthetic

PATH = pathlib.Path(__file__).resolve().parents[1] / "freqtrade_team/user_data/strategies/TeamTrendStrategy.py"


def load():
    spec = importlib.util.spec_from_file_location("TeamTrendStrategy", PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_features_match_our_agents():
    mod = load()
    df = synthetic(900, seed=3)
    ours = build_features(df)
    theirs = mod.add_features(df.copy())
    for col in ["ema50", "ema200", "px_vs_200", "gap", "slope200", "roc20", "roc60", "rsi", "atr",
                "vol20", "vol_ratio", "vol_x", "dollar_vol"]:
        np.testing.assert_allclose(ours[col].to_numpy(), theirs[col].to_numpy(), equal_nan=True, err_msg=col)


def test_weights_and_threshold_match():
    from binance_team.agents import LeadConfig
    mod = load()
    assert mod.WEIGHTS == LeadConfig().weights and mod.THRESHOLD == LeadConfig().threshold
