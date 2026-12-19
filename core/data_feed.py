"""
Multi-Timeframe Data Feed Module for Mean Reversion v01 (China A-Shares).
- Daily historical bars (from 2021-01-01): Local cache -> yfinance -> EastMoney -> AkShare -> V1 shared cache -> synthetic fallback.
- Real-time live quotes: Tencent Live Quote API -> EastMoney Live Quote API.
- Intraday 60m context (for live hourly paper-trading scan): Tencent mkline / EastMoney 60m -> V2 cache fallback.
"""

import os
import json
import time
import warnings
import urllib.request
from datetime import datetime, timedelta
from typing import Optional, Dict, Tuple

import numpy as np
import pandas as pd
import requests

warnings.filterwarnings("ignore")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(BASE_DIR, "data", "cache")
_PARENT_DIR = os.path.dirname(BASE_DIR)
V1_CACHE_DIR = (
    os.path.join(_PARENT_DIR, "swing_daily", "data", "cache")
    if os.path.exists(os.path.join(_PARENT_DIR, "swing_daily", "data", "cache"))
    else os.path.join(_PARENT_DIR, "algo_trading_v1", "data", "cache")
)
V2_CACHE_DIR = (
    os.path.join(_PARENT_DIR, "midfreq_t0", "data", "cache")
    if os.path.exists(os.path.join(_PARENT_DIR, "midfreq_t0", "data", "cache"))
    else os.path.join(_PARENT_DIR, "algo_trading_v2", "data", "cache")
)
os.makedirs(CACHE_DIR, exist_ok=True)

COMMON_NAMES: Dict[str, str] = {
    "002463": "沪电股份",
    "688629": "华丰科技",
    "002475": "立讯精密",
    "600176": "中国巨石",
    "600183": "生益科技",
    "603986": "兆易创新",
    "601995": "中金公司",
    "688825": "长鑫科技",
    "600089": "特变电工",
    "601398": "工商银行",
    "600036": "招商银行",
    "600941": "中国移动",
    "601088": "中国神华",
    "600938": "中国海油",
    "600519": "贵州茅台",
    "000333": "美的集团",
    "300750": "宁德时代",
    "300308": "中际旭创",
    "603259": "药明康德",
    "000001": "平安银行",
    "002594": "比亚迪",
    "601318": "中国平安",
    "510300": "沪深300ETF",
    "510500": "中证500ETF",
    "588000": "科创50ETF",
    "512880": "证券ETF",
    "159915": "创业板ETF",
    "000858": "五粮液",
    "601899": "紫金矿业",
    "600900": "长江电力",
}


def is_valid_chinese_name(name: Optional[str]) -> bool:
    if not name or not isinstance(name, str):
        return False
    clean = name.strip()
    if not clean or clean.isdigit() or len(clean) < 2:
        return False
    return any("\u4e00" <= char <= "\u9fff" for char in clean)


def get_market_prefix(code: str) -> str:
    code = str(code).strip().lower()
    if code.startswith(("sh", "sz", "bj")):
        return code[:2]
    clean_code = "".join(filter(str.isdigit, str(code)))
    if clean_code.startswith(("6", "5", "9")):
        return "sh"
    if clean_code.startswith(("0", "3", "1", "2")):
        return "sz"
    if clean_code.startswith(("8", "4", "92")):
        return "bj"
    return "sh"


def get_yfinance_ticker(code: str) -> str:
    clean_code = "".join(filter(str.isdigit, str(code)))
    prefix = get_market_prefix(clean_code)
    suffix = "SS" if prefix == "sh" else "SZ"
    return f"{clean_code}.{suffix}"


def get_secid(code: str) -> str:
    clean_code = "".join(filter(str.isdigit, str(code)))
    prefix = get_market_prefix(clean_code)
    market_id = "1" if prefix == "sh" else "0"
    return f"{market_id}.{clean_code}"


def get_daily_limit_pct(code: str) -> float:
    """Return buffered daily price limit threshold for Main (10%), STAR/ChiNext (20%), BSE (30%)."""
    clean_code = "".join(filter(str.isdigit, str(code)))
    if clean_code.startswith(("300", "301", "688", "689")):
        return 19.5
    if clean_code.startswith(("8", "4", "92")):
        return 29.5
    return 9.8


def resolve_stock_name(code: str, fallback_name: Optional[str] = None) -> str:
    clean_code = "".join(filter(str.isdigit, str(code)))
    if not clean_code or len(clean_code) != 6:
        return fallback_name if (fallback_name and is_valid_chinese_name(fallback_name)) else ""

    if clean_code in COMMON_NAMES:
        return COMMON_NAMES[clean_code]

    prefix = get_market_prefix(clean_code)
    try:
        req = urllib.request.Request(
            f"http://qt.gtimg.cn/q={prefix}{clean_code}",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            parts = resp.read().decode("gbk", errors="ignore").split("~")
            if len(parts) > 2 and is_valid_chinese_name(parts[1].strip()):
                COMMON_NAMES[clean_code] = parts[1].strip()
                return parts[1].strip()
    except Exception:
        pass

    try:
        secid = get_secid(clean_code)
        req = urllib.request.Request(
            f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}&fields=f58",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            resolved = str((data or {}).get("data", {}).get("f58", "")).strip()
            if is_valid_chinese_name(resolved):
                COMMON_NAMES[clean_code] = resolved
                return resolved
    except Exception:
        pass

    if fallback_name and is_valid_chinese_name(fallback_name):
        return fallback_name
    return ""


def fetch_from_yfinance(code: str, start_date: str = "2021-01-01", end_date: Optional[str] = None) -> Optional[pd.DataFrame]:
    try:
        import yfinance as yf
        clean_code = "".join(filter(str.isdigit, str(code)))
        ticker = get_yfinance_ticker(clean_code)
        if not end_date:
            end_date = datetime.now().strftime("%Y-%m-%d")

        data = yf.download(ticker, start=start_date, end=end_date, auto_adjust=True, progress=False)
        if data is None or len(data) < 10:
            return None

        if isinstance(data.columns, pd.MultiIndex):
            data.columns = [c[0].lower() for c in data.columns]
        else:
            data.columns = [c.lower() for c in data.columns]

        df = data.reset_index().rename(columns={"Date": "date", "date": "date"})
        df["date"] = pd.to_datetime(df["date"]).dt.tz_localize(None)
        df["pct_change"] = df["close"].pct_change().fillna(0.0) * 100.0
        df["turnover"] = df["volume"] * df["close"]

        cols = ["date", "open", "high", "low", "close", "volume", "turnover", "pct_change"]
        for col in cols:
            if col not in df.columns:
                df[col] = 0.0
        df = df[cols].sort_values("date").reset_index(drop=True)
        df.attrs["stock_name"] = resolve_stock_name(clean_code)
        df.attrs["stock_code"] = clean_code
        return df
    except Exception:
        return None


def fetch_from_eastmoney(code: str, start_date: str = "2021-01-01", end_date: str = "2030-01-01") -> Optional[pd.DataFrame]:
    try:
        clean_code = "".join(filter(str.isdigit, str(code)))
        secid = get_secid(clean_code)
        url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
        params = {
            "secid": secid,
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            "klt": "101",
            "fqt": "1",
            "beg": start_date.replace("-", ""),
            "end": end_date.replace("-", ""),
            "ut": "fa5fd1943c7b386f172d6893dbfba10b",
            "_": int(time.time() * 1000),
        }
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://quote.eastmoney.com/",
        }
        resp = requests.get(url, params=params, headers=headers, timeout=5)
        if resp.status_code != 200:
            return None
        data = resp.json()
        klines = ((data or {}).get("data") or {}).get("klines")
        if not klines:
            return None

        name = data["data"].get("name") or resolve_stock_name(clean_code)
        rows = []
        for line in klines:
            parts = line.split(",")
            rows.append({
                "date": parts[0],
                "open": float(parts[1]),
                "close": float(parts[2]),
                "high": float(parts[3]),
                "low": float(parts[4]),
                "volume": float(parts[5]),
                "turnover": float(parts[6]),
                "pct_change": float(parts[8]) if len(parts) > 8 else 0.0,
            })
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date").reset_index(drop=True)
        df.attrs["stock_name"] = name
        df.attrs["stock_code"] = clean_code
        return df
    except Exception:
        return None


def fetch_from_akshare(code: str, start_date: str = "2021-01-01", end_date: str = "2030-01-01") -> Optional[pd.DataFrame]:
    try:
        import akshare as ak
        clean_code = "".join(filter(str.isdigit, str(code)))
        if not clean_code.startswith(("51", "15", "56", "58")):
            try:
                prefix = get_market_prefix(clean_code)
                df = ak.stock_zh_a_daily(
                    symbol=f"{prefix}{clean_code}",
                    start_date=start_date.replace("-", ""),
                    end_date=end_date.replace("-", ""),
                    adjust="qfq",
                )
                if df is not None and not df.empty:
                    df = df.copy()
                    df["date"] = pd.to_datetime(df["date"])
                    df["turnover"] = pd.to_numeric(df.get("amount", df["volume"] * df["close"]), errors="coerce").fillna(0.0)
                    df = df[["date", "open", "high", "low", "close", "volume", "turnover"]].drop_duplicates("date").sort_values("date").reset_index(drop=True)
                    df["pct_change"] = (df["close"].pct_change().fillna(0.0) * 100.0).round(2)
                    df.attrs["stock_name"] = resolve_stock_name(clean_code)
                    df.attrs["stock_code"] = clean_code
                    return df
            except Exception:
                pass
        if clean_code.startswith(("51", "15", "56", "58")):
            df = ak.fund_etf_hist_em(
                symbol=clean_code, period="daily",
                start_date=start_date.replace("-", ""), end_date=end_date.replace("-", ""), adjust="qfq",
            )
        else:
            df = ak.stock_zh_a_hist(
                symbol=clean_code, period="daily",
                start_date=start_date.replace("-", ""), end_date=end_date.replace("-", ""), adjust="qfq",
            )
        if df is None or df.empty:
            return None
        col_rename = {
            "日期": "date", "开盘": "open", "收盘": "close", "最高": "high",
            "最低": "low", "成交量": "volume", "成交额": "turnover", "涨跌幅": "pct_change",
        }
        df = df.rename(columns=col_rename)
        df["date"] = pd.to_datetime(df["date"])
        df = df[["date", "open", "high", "low", "close", "volume", "turnover", "pct_change"]].sort_values("date").reset_index(drop=True)
        df.attrs["stock_name"] = resolve_stock_name(clean_code)
        df.attrs["stock_code"] = clean_code
        return df
    except Exception:
        return None


def generate_synthetic_data(code: str = "002463", name: Optional[str] = None, days: int = 750) -> pd.DataFrame:
    clean_code = "".join(filter(str.isdigit, code)) or "002463"
    stock_name = name or resolve_stock_name(clean_code, f"{clean_code}模拟")
    np.random.seed(int(clean_code) % 100000)
    end_dt = datetime.now()
    dates = [end_dt - timedelta(days=i) for i in range(days * 7 // 5)]
    trade_dates = sorted([d for d in dates if d.weekday() < 5][:days])

    dt = 1 / 250.0
    p0 = 50.0 if not clean_code.startswith(("5", "1")) else 3.8
    prices = [p0]
    for i in range(1, days):
        # Mean-reverting Ornstein-Uhlenbeck oscillation around slow drift
        cycle = np.sin(i / 25.0) * 0.08
        drift = (0.06 + cycle) * dt
        shock = 0.24 * np.sqrt(dt) * np.random.normal(0, 1)
        daily_return = np.clip(drift + shock, -0.098, 0.098)
        prices.append(max(0.5, prices[-1] * (1.0 + daily_return)))

    rows = []
    for i, (dt_val, close_p) in enumerate(zip(trade_dates, prices)):
        prev_p = prices[i - 1] if i > 0 else close_p
        daily_range = close_p * np.random.uniform(0.012, 0.035)
        high_p = max(close_p, prev_p) + daily_range * np.random.uniform(0.1, 0.6)
        low_p = min(close_p, prev_p) - daily_range * np.random.uniform(0.1, 0.6)
        open_p = prev_p + (close_p - prev_p) * np.random.uniform(0.2, 0.8)
        vol = int(np.random.lognormal(14, 0.6))
        rows.append({
            "date": dt_val,
            "open": round(open_p, 3),
            "high": round(high_p, 3),
            "low": round(low_p, 3),
            "close": round(close_p, 3),
            "volume": vol,
            "turnover": round(vol * close_p, 2),
            "pct_change": round((close_p - prev_p) / prev_p * 100.0 if prev_p else 0.0, 2),
        })
    df = pd.DataFrame(rows)
    df.attrs["stock_name"] = stock_name
    df.attrs["stock_code"] = clean_code
    return df


def _read_csv_filtered(path: str, clean_code: str, start_date: str, end_date: str) -> Optional[pd.DataFrame]:
    if not os.path.exists(path):
        return None
    try:
        df = pd.read_csv(path)
        df["date"] = pd.to_datetime(df["date"])
        df = df[(df["date"] >= pd.to_datetime(start_date)) & (df["date"] <= pd.to_datetime(end_date))]
        if len(df) >= 15:
            df = df.sort_values("date").reset_index(drop=True)
            df.attrs["stock_name"] = resolve_stock_name(clean_code)
            df.attrs["stock_code"] = clean_code
            return df
    except Exception:
        pass
    return None


def load_stock_data(
    code: str = "002463",
    start_date: str = "2021-01-01",
    end_date: Optional[str] = None,
    use_cache: bool = True,
) -> pd.DataFrame:
    """
    Load daily forward-adjusted OHLCV data for China A-shares.
    """
    clean_code = "".join(filter(str.isdigit, str(code))) or "002463"
    if not end_date:
        end_date = datetime.now().strftime("%Y-%m-%d")

    cache_file = os.path.join(CACHE_DIR, f"{clean_code}_daily.csv")
    csi_cache_file = os.path.join(CACHE_DIR, "csi800", f"{clean_code}_daily.csv")
    v1_cache_file = os.path.join(V1_CACHE_DIR, f"{clean_code}_daily.csv")
    start_dt = pd.to_datetime(start_date)

    # Check primary full-history cache first (avoid serving short CSI800 screen cache for 2021+ backtests)
    if use_cache and os.path.exists(cache_file) and (time.time() - os.path.getmtime(cache_file) < 21600):
        cached = _read_csv_filtered(cache_file, clean_code, start_date, end_date)
        if cached is not None and (cached["date"].min() <= (start_dt + pd.Timedelta(days=120)) or len(cached) >= 600):
            return cached

    # For multi-year requests (e.g., 2021+), fetch full qfq history via AkShare Sina first
    df = None
    if start_dt < pd.Timestamp("2024-06-01"):
        df = fetch_from_akshare(clean_code, start_date=start_date, end_date=end_date)

    # Fast Tencent HTTP daily qfq fallback (up to 640 bars ~2.6 years)
    if df is None or len(df) < 10:
        try:
            prefix = get_market_prefix(clean_code)
            sym = f"{prefix}{clean_code}"
            t_url = f"http://ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,{start_date},{end_date},640,qfq"
            req = urllib.request.Request(t_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
            node = ((payload or {}).get("data") or {}).get(sym) or {}
            raw_rows = node.get("qfqday") or node.get("day") or []
            if len(raw_rows) >= 20:
                is_star = clean_code.startswith(("688", "689"))
                rows = []
                for r in raw_rows:
                    if len(r) < 6:
                        continue
                    op, cl, hi, lo, rv = float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])
                    if cl <= 0 or op <= 0:
                        continue
                    vs = rv if is_star else rv * 100.0
                    rows.append({"date": str(r[0])[:10], "open": op, "high": hi, "low": lo, "close": cl, "volume": rv, "turnover": round(vs * cl, 2)})
                if len(rows) >= 20:
                    df = pd.DataFrame(rows)
                    df["date"] = pd.to_datetime(df["date"])
                    df = df.drop_duplicates("date").sort_values("date").reset_index(drop=True)
                    df["pct_change"] = (df["close"].pct_change().fillna(0.0) * 100.0).round(2)
                    df.attrs["stock_name"] = resolve_stock_name(clean_code)
                    df.attrs["stock_code"] = clean_code
        except Exception:
            df = None

    if df is None or len(df) < 10:
        df = fetch_from_yfinance(clean_code, start_date=start_date, end_date=end_date)
    if df is None or len(df) < 10:
        df = fetch_from_eastmoney(clean_code, start_date=start_date, end_date=end_date)
    if df is None or len(df) < 10:
        df = fetch_from_akshare(clean_code, start_date=start_date, end_date=end_date)

    if df is not None and len(df) >= 10:
        try:
            df.to_csv(cache_file, index=False)
        except Exception:
            pass
        return df

    # Local cache fallback (own cache, CSI 800 cache, then V1 shared cache)
    for fallback_path in (cache_file, csi_cache_file, v1_cache_file):
        cached = _read_csv_filtered(fallback_path, clean_code, start_date, end_date)
        if cached is not None:
            return cached

    return generate_synthetic_data(code=clean_code, name=resolve_stock_name(clean_code))


def fetch_realtime_quote(code: str) -> Optional[Dict[str, object]]:
    clean_code = "".join(filter(str.isdigit, str(code)))
    if len(clean_code) != 6:
        return None

    prefix = get_market_prefix(clean_code)
    try:
        req = urllib.request.Request(
            f"http://qt.gtimg.cn/q={prefix}{clean_code}",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            parts = resp.read().decode("gbk", errors="ignore").split("~")
            if len(parts) > 37:
                name = parts[1].strip() or resolve_stock_name(clean_code)
                price = float(parts[3] or 0)
                prev_close = float(parts[4] or 0)
                open_p = float(parts[5] or 0)
                vol_lots = float(parts[6] or 0)
                raw_ts = parts[30].strip()
                pct_change = float(parts[32] or 0)
                high_p = float(parts[33] or price)
                low_p = float(parts[34] or price)
                turnover_wan = float(parts[37] or 0)

                if price > 0 and len(raw_ts) >= 8:
                    date_str = f"{raw_ts[:4]}-{raw_ts[4:6]}-{raw_ts[6:8]}"
                    time_str = f"{raw_ts[8:10]}:{raw_ts[10:12]}:{raw_ts[12:14]}" if len(raw_ts) >= 14 else "15:00:00"
                    return {
                        "code": clean_code,
                        "name": name,
                        "date": date_str,
                        "time": time_str,
                        "price": price,
                        "open": open_p if open_p > 0 else price,
                        "high": high_p if high_p > 0 else price,
                        "low": low_p if low_p > 0 else price,
                        "prev_close": prev_close if prev_close > 0 else price,
                        "volume": int(vol_lots * 100),
                        "turnover": round(turnover_wan * 10000.0, 2),
                        "pct_change": pct_change,
                    }
    except Exception:
        pass

    try:
        secid = get_secid(clean_code)
        req = urllib.request.Request(
            f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}&fields=f43,f44,f45,f46,f47,f48,f58,f60,f170",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            d = json.loads(resp.read().decode("utf-8")).get("data") or {}
            price = float(d.get("f43") or 0) / 100.0
            if price > 0:
                return {
                    "code": clean_code,
                    "name": str(d.get("f58") or resolve_stock_name(clean_code)),
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "price": price,
                    "open": float(d.get("f46") or price * 100) / 100.0,
                    "high": float(d.get("f44") or price * 100) / 100.0,
                    "low": float(d.get("f45") or price * 100) / 100.0,
                    "prev_close": float(d.get("f60") or price * 100) / 100.0,
                    "volume": int(float(d.get("f47") or 0) * 100),
                    "turnover": float(d.get("f48") or 0),
                    "pct_change": float(d.get("f170") or 0) / 100.0,
                }
    except Exception:
        pass
    return None


def fetch_intraday_60m_context(code: str) -> Optional[Dict[str, float]]:
    """
    Fetch recent 60m intraday bars (Tencent mkline -> V2 cache fallback) to compute
    intraday session VWAP deviation and 60m RSI(6) / Z-Score for hourly paper checks.
    """
    clean_code = "".join(filter(str.isdigit, str(code)))
    prefix = get_market_prefix(clean_code)
    df_60m = None

    try:
        url = f"http://ifzq.gtimg.cn/appstock/app/kline/mkline?param={prefix}{clean_code},m60,,120"
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=3.5)
        if resp.status_code == 200:
            payload = resp.json()
            bars = ((payload.get("data") or {}).get(f"{prefix}{clean_code}") or {}).get("m60") or []
            if len(bars) >= 20:
                rows = []
                for b in bars:
                    ts = str(b[0])
                    dt_str = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]} {ts[8:10]}:{ts[10:12]}" if len(ts) >= 12 else ts
                    rows.append({
                        "datetime": dt_str,
                        "open": float(b[1]),
                        "close": float(b[2]),
                        "high": float(b[3]),
                        "low": float(b[4]),
                        "volume": float(b[5]),
                    })
                df_60m = pd.DataFrame(rows)
    except Exception:
        pass

    if df_60m is None:
        v2_60m = os.path.join(V2_CACHE_DIR, f"{clean_code}_60m.csv")
        if os.path.exists(v2_60m):
            try:
                df_60m = pd.read_csv(v2_60m).tail(120)
            except Exception:
                df_60m = None

    if df_60m is None or len(df_60m) < 20:
        return None

    df_60m = df_60m.copy()
    df_60m["trade_date"] = df_60m["datetime"].astype(str).str.slice(0, 10)
    last_date = df_60m["trade_date"].iloc[-1]
    today_bars = df_60m[df_60m["trade_date"] == last_date]
    tp = (today_bars["high"] + today_bars["low"] + today_bars["close"]) / 3.0
    vol_sum = today_bars["volume"].sum()
    vwap_60m = float((tp * today_bars["volume"]).sum() / vol_sum) if vol_sum > 0 else float(df_60m["close"].iloc[-1])

    close_s = pd.to_numeric(df_60m["close"], errors="coerce")
    mu20 = close_s.rolling(20, min_periods=5).mean().iloc[-1]
    sd20 = close_s.rolling(20, min_periods=5).std(ddof=0).iloc[-1]
    z_60m = float((close_s.iloc[-1] - mu20) / sd20) if sd20 and sd20 > 1e-8 else 0.0

    delta = close_s.diff()
    gain = delta.clip(lower=0).ewm(alpha=1.0 / 6.0, min_periods=6, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1.0 / 6.0, min_periods=6, adjust=False).mean()
    rs = gain.iloc[-1] / (loss.iloc[-1] + 1e-10)
    rsi6_60m = float(100.0 - 100.0 / (1.0 + rs))
    last_close = float(close_s.iloc[-1])
    vwap_dev_pct = (last_close - vwap_60m) / vwap_60m * 100.0 if vwap_60m > 0 else 0.0

    return {
        "vwap_60m": round(vwap_60m, 3),
        "vwap_dev_pct": round(vwap_dev_pct, 2),
        "z_score_60m": round(z_60m, 2),
        "rsi6_60m": round(rsi6_60m, 1),
        "bar_time": str(df_60m["datetime"].iloc[-1])[:16],
    }


def load_stock_data_with_live(
    code: str,
    start_date: str = "2021-01-01",
    end_date: Optional[str] = None,
) -> Tuple[pd.DataFrame, Optional[Dict[str, object]]]:
    today_str = end_date or datetime.now().strftime("%Y-%m-%d")
    df = load_stock_data(code=code, start_date=start_date, end_date=today_str, use_cache=True)
    quote = fetch_realtime_quote(code)

    if df is None or len(df) == 0 or quote is None:
        return df, quote

    live_dt = pd.to_datetime(quote["date"])
    last_dt = pd.to_datetime(df["date"].iloc[-1])
    live_row = {
        "date": live_dt,
        "open": float(quote["open"]),
        "high": float(quote["high"]),
        "low": float(quote["low"]),
        "close": float(quote["price"]),
        "volume": float(quote["volume"]),
        "turnover": float(quote["turnover"]),
        "pct_change": float(quote["pct_change"]),
    }

    df = df.copy()
    if live_dt == last_dt:
        idx = df.index[-1]
        for k, v in live_row.items():
            df.at[idx, k] = v
    elif live_dt > last_dt:
        df = pd.concat([df, pd.DataFrame([live_row])], ignore_index=True)

    df.attrs["stock_name"] = quote.get("name") or df.attrs.get("stock_name", code)
    df.attrs["stock_code"] = quote.get("code") or code
    return df, quote
