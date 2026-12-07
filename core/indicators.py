"""
Statistical Mean Reversion & Regime Indicators (Mean Reversion v01).
Includes Rolling Z-Score, Bollinger Bands (%B & Width), Kaufman Efficiency Ratio (KER),
Ornstein-Uhlenbeck Half-Life estimate, RSI(6/14), KDJ, CMF, ATR/NATR, MACD, and SMAs.
"""

from typing import Tuple
import numpy as np
import pandas as pd


def calculate_ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def calculate_sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window=window, min_periods=1).mean()


def calculate_z_score(close: pd.Series, period: int = 20) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """Compute rolling mean, rolling std, and statistical Z-Score = (close - mean) / std."""
    mean = close.rolling(window=period, min_periods=2).mean()
    std = close.rolling(window=period, min_periods=2).std(ddof=0).replace(0, np.nan)
    z = ((close - mean) / std).fillna(0.0)
    return z, mean.bfill().fillna(close), std.fillna(0.0)


def calculate_bollinger_bands(
    close: pd.Series,
    period: int = 20,
    num_std: float = 2.0,
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    middle = close.rolling(window=period, min_periods=1).mean()
    std = close.rolling(window=period, min_periods=1).std(ddof=0).fillna(0.0)
    upper = middle + num_std * std
    lower = middle - num_std * std
    return upper, middle, lower


def calculate_kaufman_er(close: pd.Series, period: int = 10) -> pd.Series:
    """
    Kaufman Efficiency Ratio (KER) in [0, 1]:
    - Near 0: noisy / mean-reverting oscillation
    - Near 1: strong persistent directional trend (avoid catching falling knives)
    """
    net_change = (close - close.shift(period)).abs()
    volatility = close.diff().abs().rolling(window=period, min_periods=1).sum().replace(0, np.nan)
    return (net_change / volatility).clip(0.0, 1.0).fillna(0.5)


def calculate_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / (avg_loss + 1e-10)
    return (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)


def calculate_kdj(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    n: int = 9,
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    low_min = low.rolling(window=n, min_periods=1).min()
    high_max = high.rolling(window=n, min_periods=1).max()
    denom = (high_max - low_min).replace(0, np.nan)
    rsv = ((close - low_min) / denom * 100.0).fillna(50.0)
    k = rsv.ewm(com=2, adjust=False).mean()
    d = k.ewm(com=2, adjust=False).mean()
    j = 3.0 * k - 2.0 * d
    return k, d, j


def calculate_macd(
    close: pd.Series,
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    ema_fast = calculate_ema(close, fast_period)
    ema_slow = calculate_ema(close, slow_period)
    dif = ema_fast - ema_slow
    dea = calculate_ema(dif, signal_period)
    return dif, dea, 2.0 * (dif - dea)


def calculate_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    atr = tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    return atr.bfill().fillna(0.0)


def calculate_cmf(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    period: int = 20,
) -> pd.Series:
    hl_range = (high - low).replace(0, np.nan)
    mf_mult = (((close - low) - (high - close)) / hl_range).fillna(0.0)
    mf_vol = mf_mult * volume
    sum_mf = mf_vol.rolling(window=period, min_periods=1).sum()
    sum_vol = volume.rolling(window=period, min_periods=1).sum().replace(0, np.nan)
    return (sum_mf / sum_vol).fillna(0.0)


def calculate_rolling_half_life(close: pd.Series, window: int = 60) -> pd.Series:
    """
    Estimate rolling Ornstein-Uhlenbeck mean-reversion half-life (in bars) from detrended log prices:
    dX_t = lambda * X_{t-1} + eps  =>  half_life = -ln(2) / lambda (when lambda < 0).
    """
    log_p = np.log(close.clip(lower=1e-6))
    spread = log_p - log_p.rolling(window=20, min_periods=5).mean()
    lag = spread.shift(1)
    diff = spread - lag

    cov = (lag * diff).rolling(window=window, min_periods=15).mean() - (
        lag.rolling(window=window, min_periods=15).mean()
        * diff.rolling(window=window, min_periods=15).mean()
    )
    var = lag.rolling(window=window, min_periods=15).var(ddof=0).replace(0, np.nan)
    lam = (cov / var).fillna(0.0)

    hl = np.where(lam < -0.02, -np.log(2.0) / np.minimum(lam, -0.02), 60.0)
    return pd.Series(np.clip(hl, 1.0, 60.0), index=close.index)


def add_all_indicators(
    df: pd.DataFrame,
    z_period: int = 20,
    bb_std: float = 2.0,
    rsi_period: int = 14,
    rsi_fast_period: int = 6,
    rsi_short_period: int = 3,
    mean_exit_sma: int = 5,
    ker_period: int = 10,
    atr_period: int = 14,
    cmf_period: int = 20,
    sma_fast: int = 20,
    sma_trend: int = 60,
) -> pd.DataFrame:
    data = df.copy()

    # Moving Averages & Trend Baseline
    data["sma_5"] = calculate_sma(data["close"], mean_exit_sma)
    data["sma_20"] = calculate_sma(data["close"], sma_fast)
    data["sma_60"] = calculate_sma(data["close"], sma_trend)
    data["sma_120"] = calculate_sma(data["close"], 120)
    data["ema_fast"] = calculate_ema(data["close"], 12)
    data["ema_slow"] = calculate_ema(data["close"], 26)

    # Statistical Z-Score & Bollinger Bands
    z_score, z_mean, z_std = calculate_z_score(data["close"], period=z_period)
    data["z_score"] = z_score
    data["z_mean"] = z_mean
    data["z_std"] = z_std

    bb_up, bb_mid, bb_low = calculate_bollinger_bands(data["close"], period=z_period, num_std=bb_std)
    data["bb_upper"] = bb_up
    data["bb_middle"] = bb_mid
    data["bb_lower"] = bb_low
    bb_width = (bb_up - bb_low).replace(0, np.nan)
    data["bb_pos"] = ((data["close"] - bb_low) / bb_width).fillna(0.5)
    data["bb_width_pct"] = (bb_width / bb_mid.replace(0, np.nan) * 100.0).fillna(0.0)
    data["dist_sma20_pct"] = ((data["close"] - data["sma_20"]) / data["sma_20"].replace(0, np.nan) * 100.0).fillna(0.0)

    # Mean-Reversion Regime & Speed
    data["ker"] = calculate_kaufman_er(data["close"], period=ker_period)
    data["half_life"] = calculate_rolling_half_life(data["close"], window=60)

    # Oscillators
    data["rsi"] = calculate_rsi(data["close"], rsi_period)
    data["rsi_fast"] = calculate_rsi(data["close"], rsi_fast_period)
    data["rsi_short"] = calculate_rsi(data["close"], rsi_short_period)
    k, d, j = calculate_kdj(data["high"], data["low"], data["close"], n=9)
    data["kdj_k"] = k
    data["kdj_d"] = d
    data["kdj_j"] = j

    # MACD
    dif, dea, hist = calculate_macd(data["close"], 12, 26, 9)
    data["macd_dif"] = dif
    data["macd_dea"] = dea
    data["macd_hist"] = hist

    # Volatility & Flow
    data["atr"] = calculate_atr(data["high"], data["low"], data["close"], atr_period)
    data["natr_pct"] = (data["atr"] / data["close"].replace(0, np.nan) * 100.0).fillna(1.5)
    data["vol_ma"] = calculate_sma(data["volume"], 10)
    data["vol_ratio"] = (data["volume"] / data["vol_ma"].replace(0, np.nan)).fillna(1.0)
    data["cmf"] = calculate_cmf(data["high"], data["low"], data["close"], data["volume"], period=cmf_period)

    return data
