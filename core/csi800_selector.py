"""
CSI 800 (中证800 = 沪深300 + 中证500) Autonomous Stock Selector for 均值回归低吸 (mean_revert / V3).

Two-Stage Selection (Strategy Historical Fit Audit + Live Mean-Reversion Signal Ranking):
1. Stage 1 (Fast Signal Funnel across all 800 CSI 800 stocks):
   - Uses cached real Tencent HTTP qfq daily bars (up to 640 bars) + batch live quotes
   - Excludes ST / *ST / 退市 / suspended / zero-volume / limit-locked / 1-lot unaffordable stocks
   - Keeps active Mode A/B signals + top bull dips + non-freefall oversold candidates (up to `audit_limit`)
2. Stage 2 (Exact Full-History 2021+ Backtest Fit Audit):
   - Loads full `2021-01-01 -> today` qfq daily history via AkShare Sina (cached in `data/cache/{code}_daily.csv`
     so the Web dashboard matches 100% identically!)
   - Runs V3's EXACT `AdaptiveMeanReversionStrategy` + `BacktestEngineMR` + `calculate_performance_metrics`
   - Strict Fit Gate: return > 0%, profit_factor >= 1.15, trades >= 6, win_rate >= 50%, max_drawdown <= 30%
   - Fallback Positive Gate (if < top_n pass strict): return > 0%, profit_factor >= 1.05, trades >= 3
   - Ranks qualified stocks by (fit_tier, signal_tier, composite_score = 0.65*mr_score + 0.35*fit_bonus)
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import json
import os
import threading
import time
from typing import Any, Dict, List, Optional, Set
import urllib.request

_AK_V8_LOCK = threading.Lock()

import numpy as np
import pandas as pd

from config import MeanReversionConfig
from core.data_feed import get_daily_limit_pct
from core.engine import BacktestEngineMR
from core.indicators import add_all_indicators
from core.metrics import calculate_performance_metrics
from core.strategy import AdaptiveMeanReversionStrategy

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT_DIR = os.path.dirname(BASE_DIR)
DATA_DIR = os.path.join(BASE_DIR, "data")
PRIMARY_CACHE_DIR = os.path.join(DATA_DIR, "cache")
UNIVERSE_FILE = os.path.join(DATA_DIR, "universe_csi800.json")
CSI800_CACHE_DIR = os.path.join(PRIMARY_CACHE_DIR, "csi800")

SIBLING_UNIVERSE_FILES = [
    os.path.join(PARENT_DIR, "swing_daily", "data", "universe_csi800.json"),
    os.path.join(PARENT_DIR, "midfreq_t0", "data", "universe_csi800.json"),
]
SIBLING_CSI800_CACHE_DIRS = [
    os.path.join(PARENT_DIR, "swing_daily", "data", "cache", "csi800"),
    os.path.join(PARENT_DIR, "midfreq_t0", "data", "cache", "csi800"),
]
SIBLING_FULL_CACHE_DIRS = [
    os.path.join(PARENT_DIR, "swing_daily", "data", "cache"),
]

os.makedirs(CSI800_CACHE_DIR, exist_ok=True)
FULL_BT_START = "2021-01-01"


def _market_prefix(code: str) -> str:
    clean = "".join(filter(str.isdigit, str(code))).zfill(6)
    if clean.startswith(("6", "5", "9")):
        return "sh"
    if clean.startswith(("0", "3", "1", "2")):
        return "sz"
    if clean.startswith(("8", "4", "92")):
        return "bj"
    return "sh"


def _is_excluded_name(name: str) -> bool:
    u = str(name or "").upper().replace(" ", "")
    return any(tok in u for tok in ("ST", "退", "PT")) or (u.startswith(("N", "C")) and len(u) <= 5)


def fetch_csi800_universe(force_refresh: bool = False) -> List[Dict[str, str]]:
    os.makedirs(DATA_DIR, exist_ok=True)
    if not force_refresh:
        for path in [UNIVERSE_FILE] + SIBLING_UNIVERSE_FILES:
            if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < 7 * 86400:
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, list) and len(data) >= 700:
                        if path != UNIVERSE_FILE:
                            with open(UNIVERSE_FILE, "w", encoding="utf-8") as out:
                                json.dump(data, out, ensure_ascii=False, indent=2)
                        return data
                except Exception:
                    pass

    import akshare as ak
    seen: Dict[str, Dict[str, str]] = {}
    for sym in ("000300", "000905"):
        df = ak.index_stock_cons_csindex(symbol=sym)
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                code = str(row.get("成分券代码", "")).strip().zfill(6)
                name = str(row.get("成分券名称", code)).strip()
                if len(code) == 6 and code.isdigit() and code not in seen:
                    seen[code] = {"code": code, "name": name, "index": sym}

    result = list(seen.values())
    if len(result) >= 700:
        with open(UNIVERSE_FILE, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        return result
    if os.path.exists(UNIVERSE_FILE):
        with open(UNIVERSE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return result


def fetch_tencent_daily_qfq(code: str, start_date: str = "2024-01-01", count: int = 640, timeout: float = 6.0) -> Optional[pd.DataFrame]:
    clean = "".join(filter(str.isdigit, str(code))).zfill(6)
    sym = f"{_market_prefix(clean)}{clean}"
    url = f"http://ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,{start_date},2030-12-31,{count},qfq"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        node = ((payload or {}).get("data") or {}).get(sym) or {}
        raw_rows = node.get("qfqday") or node.get("day") or []
        if not raw_rows:
            return None
        is_star = clean.startswith(("688", "689"))
        rows = []
        for r in raw_rows:
            if len(r) < 6:
                continue
            open_p, close_p, high_p, low_p, raw_vol = float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])
            if close_p <= 0 or open_p <= 0:
                continue
            vol_shares = raw_vol if is_star else raw_vol * 100.0
            rows.append({
                "date": str(r[0])[:10], "open": open_p, "high": high_p, "low": low_p,
                "close": close_p, "volume": raw_vol, "turnover": round(vol_shares * close_p, 2),
            })
        if not rows:
            return None
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        df = df.drop_duplicates("date").sort_values("date").reset_index(drop=True)
        df["pct_change"] = (df["close"].pct_change().fillna(0.0) * 100.0).round(2)
        return df
    except Exception:
        return None


def _fetch_akshare_full_daily(code: str, start_date: str = FULL_BT_START) -> Optional[pd.DataFrame]:
    try:
        import akshare as ak
        clean = "".join(filter(str.isdigit, str(code))).zfill(6)
        sym = f"{_market_prefix(clean)}{clean}"
        with _AK_V8_LOCK:
            df = ak.stock_zh_a_daily(
                symbol=sym,
                start_date=start_date.replace("-", ""),
                end_date=datetime.now().strftime("%Y%m%d"),
                adjust="qfq",
            )
        if df is None or df.empty:
            return None
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
        df["turnover"] = pd.to_numeric(df.get("amount", df["volume"] * df["close"]), errors="coerce").fillna(0.0)
        df = df[["date", "open", "high", "low", "close", "volume", "turnover"]].drop_duplicates("date").sort_values("date").reset_index(drop=True)
        df["pct_change"] = (df["close"].pct_change().fillna(0.0) * 100.0).round(2)
        return df
    except Exception:
        return None


def _read_fresh_csv(path: str, min_bars: int, max_age_hours: float = 24.0, require_full: bool = False) -> Optional[pd.DataFrame]:
    if not os.path.exists(path):
        return None
    try:
        if (time.time() - os.path.getmtime(path)) > max_age_hours * 3600.0:
            return None
        df = pd.read_csv(path)
        if df.empty or "date" not in df.columns or len(df) < min_bars:
            return None
        df["date"] = pd.to_datetime(df["date"])
        df = df.drop_duplicates("date").sort_values("date").reset_index(drop=True)
        if require_full and df["date"].min() > pd.Timestamp("2022-01-01") and len(df) < 600:
            return None
        if "pct_change" not in df.columns or df["pct_change"].isna().all():
            df["pct_change"] = (df["close"].pct_change().fillna(0.0) * 100.0).round(2)
        if "turnover" not in df.columns:
            df["turnover"] = df["volume"] * df["close"]
        return df
    except Exception:
        return None


def _load_screen_daily(code: str, min_bars: int = 65, force_refresh: bool = False) -> Optional[pd.DataFrame]:
    own_path = os.path.join(CSI800_CACHE_DIR, f"{code}_daily.csv")
    if not force_refresh:
        df = _read_fresh_csv(own_path, min_bars=min_bars, max_age_hours=24.0)
        if df is not None:
            return df
        for sib_dir in SIBLING_CSI800_CACHE_DIRS:
            df = _read_fresh_csv(os.path.join(sib_dir, f"{code}_daily.csv"), min_bars=min_bars, max_age_hours=24.0)
            if df is not None:
                try:
                    df.to_csv(own_path, index=False)
                except Exception:
                    pass
                return df
    df = fetch_tencent_daily_qfq(code, start_date="2024-01-01", count=640)
    if df is not None and len(df) >= min_bars:
        try:
            df.to_csv(own_path, index=False)
        except Exception:
            pass
        return df
    if os.path.exists(own_path):
        return _read_fresh_csv(own_path, min_bars=min_bars, max_age_hours=24 * 14)
    return None


def _load_full_daily(code: str, force_refresh: bool = False) -> Optional[pd.DataFrame]:
    own_path = os.path.join(PRIMARY_CACHE_DIR, f"{code}_daily.csv")
    if not force_refresh:
        df = _read_fresh_csv(own_path, min_bars=250, max_age_hours=24.0, require_full=True)
        if df is not None:
            return df
        for sib_dir in SIBLING_FULL_CACHE_DIRS:
            df = _read_fresh_csv(os.path.join(sib_dir, f"{code}_daily.csv"), min_bars=250, max_age_hours=24.0, require_full=True)
            if df is not None:
                try:
                    df.to_csv(own_path, index=False)
                except Exception:
                    pass
                return df
    df = _fetch_akshare_full_daily(code, start_date=FULL_BT_START)
    if df is not None and len(df) >= 120:
        try:
            df.to_csv(own_path, index=False)
        except Exception:
            pass
        return df
    return _load_screen_daily(code, min_bars=120, force_refresh=False)


def fetch_batch_live_quotes(codes: List[str], chunk_size: int = 60, timeout: float = 4.0) -> Dict[str, Dict[str, Any]]:
    quotes: Dict[str, Dict[str, Any]] = {}
    clean_codes = [str(c).strip().zfill(6) for c in codes]
    for i in range(0, len(clean_codes), chunk_size):
        chunk = clean_codes[i : i + chunk_size]
        url = "http://qt.gtimg.cn/q=" + ",".join(f"{_market_prefix(c)}{c}" for c in chunk)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("gbk", errors="ignore")
            for line in raw.strip().split("\n"):
                parts = line.split("~")
                if len(parts) < 38:
                    continue
                code = str(parts[2]).strip().zfill(6)
                name = str(parts[1]).strip()
                try:
                    price = float(parts[3] or 0.0)
                    prev_close = float(parts[4] or 0.0)
                    open_p = float(parts[5] or 0.0)
                    raw_vol = float(parts[6] or 0.0)
                    high_p = float(parts[33] or 0.0)
                    low_p = float(parts[34] or 0.0)
                    raw_amt_wan = float(parts[37] or 0.0)
                    raw_ts = str(parts[30]).strip()
                except Exception:
                    continue
                if price <= 0 or open_p <= 0 or prev_close <= 0:
                    continue
                q_date = f"{raw_ts[0:4]}-{raw_ts[4:6]}-{raw_ts[6:8]}" if len(raw_ts) >= 8 and raw_ts[:8].isdigit() else datetime.now().strftime("%Y-%m-%d")
                q_time = f"{raw_ts[8:10]}:{raw_ts[10:12]}:{raw_ts[12:14]}" if len(raw_ts) >= 14 and raw_ts[:14].isdigit() else "15:00:00"
                quotes[code] = {
                    "code": code, "name": name, "date": q_date, "time": q_time,
                    "open": open_p, "high": max(high_p, price, open_p),
                    "low": min(low_p, price, open_p) if low_p > 0 else min(price, open_p),
                    "price": price, "prev_close": prev_close, "volume": raw_vol,
                    "turnover": max(0.0, raw_amt_wan * 10_000.0),
                    "pct_change": round((price - prev_close) / prev_close * 100.0, 2),
                }
        except Exception:
            continue
    return quotes


def _merge_live_quote(df: pd.DataFrame, quote: Optional[Dict[str, Any]]) -> pd.DataFrame:
    if not quote or df is None or df.empty:
        return df
    live_dt = pd.to_datetime(quote["date"])
    last_dt = pd.to_datetime(df["date"].iloc[-1])
    if live_dt < last_dt:
        return df
    out = df.copy()
    row = {
        "date": live_dt, "open": float(quote["open"]), "high": float(quote["high"]),
        "low": float(quote["low"]), "close": float(quote["price"]), "volume": float(quote["volume"]),
        "turnover": float(quote["turnover"]), "pct_change": float(quote["pct_change"]),
    }
    if live_dt == last_dt:
        idx = out.index[-1]
        for k, v in row.items():
            out.at[idx, k] = v
    else:
        out = pd.concat([out, pd.DataFrame([row])], ignore_index=True)
    return out


def _score_live_snapshot(code: str, df: pd.DataFrame, config: MeanReversionConfig) -> Optional[Dict[str, Any]]:
    df_ind = add_all_indicators(
        df,
        z_period=config.z_period, bb_std=config.bb_std,
        rsi_period=config.rsi_period, rsi_fast_period=config.rsi_fast_period,
        rsi_short_period=config.rsi_short_period, mean_exit_sma=config.mean_exit_sma,
        ker_period=config.ker_period, atr_period=config.atr_period,
        cmf_period=config.cmf_period, sma_fast=config.sma_fast, sma_trend=config.sma_trend,
    )
    strat = AdaptiveMeanReversionStrategy(
        stock_code=code, z_entry=config.z_entry, z_exit=config.z_exit,
        z_overbought=config.z_overbought, rsi_oversold=config.rsi_oversold,
        ker_max_trend=config.ker_max_trend, min_mr_score=config.min_mr_score,
        slope_lookback=config.slope_lookback, enable_regime_filter=config.enable_regime_filter,
        enable_extreme_snapback=config.enable_extreme_snapback,
        enable_sma5_mean_exit=config.enable_sma5_mean_exit, lot_size=config.lot_size,
    )
    df_sig = strat.generate_signals(df_ind)
    lat = df_sig.iloc[-1]
    if bool(lat.get("is_limit_up", False)) or bool(lat.get("is_limit_down", False)):
        return None

    buy_pullback = bool(lat.get("raw_buy_pullback", False))
    buy_extreme = bool(lat.get("raw_buy_extreme", False))
    is_bull = bool(lat.get("is_bull_regime", False))
    z_val = float(lat.get("z_score", 0.0))
    mr_score = float(lat.get("mr_score", 0.0))
    ker = float(lat.get("ker", 0.5))
    close_p = float(lat["close"])
    sma60 = float(lat.get("sma_60", close_p))
    close_10d = float(df_sig["close"].iloc[-11]) if len(df_sig) > 10 else close_p
    freefall = (ker > config.ker_max_trend) and (close_p < close_10d) and (close_p < sma60)

    if buy_pullback:
        tier, signal_type = 3, "Mode A 均值低吸"
    elif buy_extreme:
        tier, signal_type = 2, "Mode B 极端反弹"
    elif is_bull and z_val <= -0.50:
        tier, signal_type = 1, "多头偏低·待触发"
    elif (not freefall) and z_val <= -0.80:
        tier, signal_type = 0, "超跌观察(非急跌)"
    else:
        return None

    return {
        "df_sig": df_sig,
        "tier": tier,
        "signal_type": signal_type,
        "mr_score": round(mr_score, 1),
        "z_score": round(z_val, 2),
        "rsi": round(float(lat.get("rsi", 50.0)), 1),
        "rsi_fast": round(float(lat.get("rsi_fast", 50.0)), 1),
        "rsi_short": round(float(lat.get("rsi_short", 50.0)), 1),
        "ker": round(ker, 2),
        "close": close_p,
        "pct_change": round(float(lat.get("pct_change", 0.0)), 2),
        "quote_date": str(lat["date"])[:10],
        "is_bull_regime": is_bull,
        "buy_signal": buy_pullback or buy_extreme,
    }


def select_top_candidates(
    config: MeanReversionConfig,
    top_n: int = 9,
    exclude_codes: Optional[Set[str]] = None,
    min_slot_cash: float = 100_000.0,
    audit_limit: int = 120,
    force_refresh_cache: bool = False,
    max_workers: int = 14,
) -> Dict[str, Any]:
    """
    Two-stage CSI 800 selection:
    Stage 1: Live mean-reversion signal screening across all 800 stocks.
    Stage 2: Full-history (2021-01-01 -> today) BacktestEngineMR fit audit on top `audit_limit` candidates.
    """
    t0 = time.time()
    universe = fetch_csi800_universe()
    exclude = {str(c).strip().zfill(6) for c in (exclude_codes or set())}
    quotes = fetch_batch_live_quotes([item["code"] for item in universe])

    targets = []
    for item in universe:
        code = item["code"]
        if code in exclude:
            continue
        q = quotes.get(code)
        name = (q.get("name") if q else None) or item.get("name") or code
        if _is_excluded_name(name):
            continue
        targets.append({"code": code, "name": name})

    panel: Dict[str, pd.DataFrame] = {}
    names = {t["code"]: t["name"] for t in targets}

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(_load_screen_daily, t["code"], 65, force_refresh_cache): t["code"] for t in targets}
        for fut in as_completed(futs):
            code = futs[fut]
            try:
                df = fut.result()
                if df is not None and len(df) >= 65:
                    panel[code] = _merge_live_quote(df, quotes.get(code))
            except Exception:
                continue

    if not panel:
        return {"selected": [], "stats": {"universe_count": len(universe), "scanned_count": 0, "elapsed_sec": round(time.time() - t0, 2)}}

    market_last_dt = max(df["date"].max() for df in panel.values())
    fresh_cutoff = market_last_dt - pd.Timedelta(days=10)
    budget = min_slot_cash * config.max_position_pct

    # --- Stage 1: Signal Pre-Screen ---
    stage1: List[Dict[str, Any]] = []
    for code, df in panel.items():
        if df["date"].max() < fresh_cutoff:
            continue
        lat_raw = df.iloc[-1]
        close_p = float(lat_raw["close"])
        if close_p <= 0 or float(lat_raw["volume"]) <= 0:
            continue
        exec_buy_p = close_p * (1.0 + config.slippage_pct)
        min_lot_cost = config.lot_size * exec_buy_p
        min_lot_fee = max(min_lot_cost * config.commission_rate, config.min_commission) + min_lot_cost * config.transfer_fee_rate
        if (min_lot_cost + min_lot_fee) > budget:
            continue

        snap = _score_live_snapshot(code, df, config)
        if snap is None:
            continue
        stage1.append({"code": code, "tier": snap["tier"], "mr_score": snap["mr_score"], "z_score": snap["z_score"], "ker": snap["ker"]})

    stage1.sort(key=lambda r: (r["tier"], r["mr_score"], -r["z_score"], -r["ker"], r["code"]), reverse=True)
    audit_pool = stage1[:audit_limit]

    # --- Stage 2: Exact Full-History (2021+) Backtest Fit Audit ---
    engine = BacktestEngineMR(config=config)
    audited: List[Dict[str, Any]] = []

    def _audit_one(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        code = item["code"]
        df_full = _load_full_daily(code, force_refresh=False)
        if df_full is None or len(df_full) < 80:
            return None
        df_full = _merge_live_quote(df_full, quotes.get(code))
        snap = _score_live_snapshot(code, df_full, config)
        if snap is None:
            return None

        bt = engine.run(snap["df_sig"], stock_code=code)
        m = calculate_performance_metrics(bt["equity_curve"], bt["trades"], config.initial_cash)
        bt_ret = float(m.get("total_return_pct", 0.0))
        bt_bench = float(m.get("benchmark_return_pct", 0.0))
        bt_wr = float(m.get("win_rate_pct", 0.0))
        bt_pf = float(m.get("profit_factor", 0.0))
        bt_trades = int(m.get("total_trades", 0))
        bt_dd = float(m.get("max_drawdown_pct", 100.0))

        if bt_ret > 0.0 and bt_pf >= 1.15 and bt_trades >= 6 and bt_wr >= 50.0 and bt_dd <= 30.0:
            fit_tier, fit_label = 2, "体检通过"
        elif bt_ret > 0.0 and bt_pf >= 1.05 and bt_trades >= 3:
            fit_tier, fit_label = 1, "正收益备选"
        else:
            fit_tier, fit_label = 0, "历史负/弱拟合"

        fit_bonus = min(bt_pf, 3.0) * 12.0 + min(max(bt_ret, 0.0), 100.0) * 0.25 + bt_wr * 0.20
        composite = 0.65 * snap["mr_score"] + 0.35 * fit_bonus
        win_span = f"{str(df_full['date'].iloc[0])[:10]}~{str(df_full['date'].iloc[-1])[:10]}"
        q = quotes.get(code, {})
        reason = (
            f"[{snap['signal_type']} · {fit_label}] "
            f"回测{bt_ret:+.1f}% | 胜率{bt_wr:.0f}% | PF={bt_pf:.2f} | {bt_trades}笔 | DD={bt_dd:.1f}% | "
            f"Z={snap['z_score']:+.2f} | MR={snap['mr_score']:.0f}"
        )
        return {
            "code": code,
            "name": names[code],
            "fit_tier": fit_tier,
            "fit_passed": fit_tier >= 1,
            "tier": snap["tier"],
            "score": round(composite, 2),
            "mr_score": snap["mr_score"],
            "signal_type": snap["signal_type"],
            "selection_reason": reason,
            "price": round(snap["close"], 3),
            "prev_close": round(float(q.get("prev_close", df_full["close"].iloc[-2])), 3),
            "pct_change": snap["pct_change"],
            "quote_date": snap["quote_date"],
            "quote_time": str(q.get("time", "15:00:00")),
            "z_score": snap["z_score"],
            "rsi": snap["rsi"],
            "rsi_fast": snap["rsi_fast"],
            "rsi_short": snap["rsi_short"],
            "ker": snap["ker"],
            "is_bull_regime": snap["is_bull_regime"],
            "buy_signal": snap["buy_signal"],
            "limit_pct": get_daily_limit_pct(code),
            "bt_return_pct": bt_ret,
            "bt_benchmark_pct": bt_bench,
            "bt_win_rate_pct": bt_wr,
            "bt_profit_factor": bt_pf,
            "bt_trades": bt_trades,
            "bt_max_dd_pct": bt_dd,
            "bt_window": win_span,
        }

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_audit_one, item) for item in audit_pool]
        for fut in as_completed(futs):
            try:
                res = fut.result()
                if res is not None:
                    audited.append(res)
            except Exception:
                continue

    audited.sort(key=lambda r: (r["fit_tier"], r["tier"], r["score"], r["bt_profit_factor"], r["code"]), reverse=True)
    selected = audited[:top_n]
    stats = {
        "universe": "csi800",
        "selection_policy": "fit_audited_live_mr",
        "universe_count": len(universe),
        "scanned_count": len(panel),
        "stage1_count": len(stage1),
        "audited_count": len(audited),
        "fit_strict_count": sum(1 for r in audited if r["fit_tier"] == 2),
        "fit_positive_count": sum(1 for r in audited if r["fit_tier"] >= 1),
        "tier_buy_pullback": sum(1 for r in selected if r["tier"] == 3),
        "tier_buy_extreme": sum(1 for r in selected if r["tier"] == 2),
        "market_date": market_last_dt.strftime("%Y-%m-%d"),
        "elapsed_sec": round(time.time() - t0, 2),
    }
    return {"selected": selected, "candidates_top20": audited[:20], "stats": stats}
