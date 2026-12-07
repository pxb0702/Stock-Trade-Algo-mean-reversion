"""
Adaptive Statistical Mean Reversion Strategy v01 (China A-Shares)
Combines:
1. Rolling Statistical Z-Score & Bollinger %B Oversold Detection
2. Macro & Volatility Regime Guard (SMA60 trend floor + Kaufman Efficiency Ratio KER filter)
3. Composite Mean Reversion Score (0-100 MR Alpha Score)
4. Two Entry Modes:
   - Mode A (Statistical Pullback MR): Constructive macro regime pullback with Z-Score <= -z_entry & RSI(3) <= rsi_oversold
   - Mode B (Extreme Panic Snapback): Extreme Z-Score <= -2.1 & RSI(6) <= 20 with bullish reversal confirmation
"""

import numpy as np
import pandas as pd

from core.data_feed import get_daily_limit_pct


class AdaptiveMeanReversionStrategy:
    """Adaptive Statistical Mean Reversion strategy tailored for China A-Shares."""

    def __init__(
        self,
        stock_code: str = "002463",
        z_entry: float = 1.20,
        z_exit: float = 0.50,
        z_overbought: float = 1.65,
        rsi_oversold: float = 22.0,
        ker_max_trend: float = 0.62,
        min_mr_score: float = 45.0,
        slope_lookback: int = 5,
        enable_regime_filter: bool = True,
        enable_extreme_snapback: bool = True,
        enable_sma5_mean_exit: bool = True,
        lot_size: int = 100,
    ):
        self.stock_code = stock_code
        self.z_entry = z_entry
        self.z_exit = z_exit
        self.z_overbought = z_overbought
        self.rsi_oversold = rsi_oversold
        self.ker_max_trend = ker_max_trend
        self.min_mr_score = min_mr_score
        self.slope_lookback = slope_lookback
        self.enable_regime_filter = enable_regime_filter
        self.enable_extreme_snapback = enable_extreme_snapback
        self.enable_sma5_mean_exit = enable_sma5_mean_exit
        self.lot_size = lot_size

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        data = df.copy()
        limit_pct = get_daily_limit_pct(self.stock_code)

        # Daily price limits
        data["is_limit_up"] = (data["close"] >= data["high"] - 1e-4) & (data["pct_change"] >= limit_pct)
        data["is_limit_down"] = (data["close"] <= data["low"] + 1e-4) & (data["pct_change"] <= -limit_pct)

        # 1. Macro & Mean-Reversion Regime Filter
        not_freefall = ~((data["ker"] > self.ker_max_trend) & (data["close"] < data["close"].shift(10)) & (data["close"] < data["sma_60"]))
        data["is_bull_regime"] = (data["close"] > data["sma_60"]) & (data["ker"] <= self.ker_max_trend)

        candle_range = (data["high"] - data["low"]).replace(0, 1e-6)
        close_pos = (data["close"] - data["low"]) / candle_range

        # 2. Composite Mean Reversion Score (0 - 100)
        z = data["z_score"]
        rsi_short = data.get("rsi_short", data["rsi_fast"])
        s_z = np.where(
            z <= -2.0, 35.0,
            np.where(z <= -self.z_entry, 28.0,
                     np.where(z <= -0.9, 18.0,
                              np.where(z <= -0.5, 8.0, 0.0))),
        )
        s_osc = (
            np.where(rsi_short <= 15.0, 15.0, np.where(rsi_short <= self.rsi_oversold, 11.0, 0.0))
            + np.where(data["rsi_fast"] <= 25.0, 7.0, np.where(data["rsi_fast"] <= 35.0, 4.0, 0.0))
            + np.where(data["kdj_j"] <= 15.0, 8.0, np.where(data["kdj_j"] <= 30.0, 4.0, 0.0))
        )
        hook_up = (
            (data["rsi_fast"] > data["rsi_fast"].shift(1))
            | (data["kdj_j"] > data["kdj_j"].shift(1))
            | (data["close"] > data["open"])
        )
        s_stab = (
            np.where((data["close"] > data["open"]) | (close_pos >= 0.45), 8.0, 0.0)
            + np.where(hook_up, 7.0, 0.0)
        )
        s_regime = (
            np.where(data["is_bull_regime"], 12.0, 0.0)
            + np.where(data["ker"] <= 0.50, 5.0, 0.0)
            + np.where((data["natr_pct"] >= 0.8) & (data["natr_pct"] <= 7.0), 3.0, 0.0)
        )

        data["score_z"] = s_z
        data["score_osc"] = s_osc
        data["score_stab"] = s_stab
        data["score_regime"] = s_regime
        data["mr_score"] = np.clip(s_z + s_osc + s_stab + s_regime, 0.0, 100.0)

        # 3. Mode A: Statistical Pullback Mean Reversion
        regime_ok = data["is_bull_regime"] if self.enable_regime_filter else not_freefall
        pullback_entry = (
            regime_ok
            & (data["z_score"] <= -self.z_entry)
            & (rsi_short <= self.rsi_oversold)
            & (data["mr_score"] >= self.min_mr_score)
            & (~data["is_limit_up"])
            & (~data["is_limit_down"])
        )

        # 4. Mode B: Extreme Panic Z-Score Snapback
        if self.enable_extreme_snapback:
            extreme_entry = (
                (data["z_score"] <= -2.1)
                & (data["rsi_fast"] <= 20.0)
                & (data["close"] > data["open"])
                & (close_pos >= 0.50)
                & (data["close"] >= data["close"].shift(1) * 0.985)
                & (~data["is_limit_up"])
                & (~data["is_limit_down"])
            )
        else:
            extreme_entry = pd.Series(False, index=data.index)

        data["raw_buy_pullback"] = pullback_entry
        data["raw_buy_extreme"] = extreme_entry
        data["raw_buy_signal"] = pullback_entry | extreme_entry

        # Mean reversion exit flag
        sma5_exit = (data["close"] > data["sma_5"]) if (self.enable_sma5_mean_exit and "sma_5" in data.columns) else False
        data["raw_sell_signal"] = sma5_exit | (data["z_score"] >= self.z_exit)

        return data
