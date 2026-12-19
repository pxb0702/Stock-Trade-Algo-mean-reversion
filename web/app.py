"""
Flask Web Dashboard for Stock Trade Algo — Mean Reversion v01
Runs on port 5003 (isolated from V1 :5000 and V2 :5002).
"""

import os
import sys
from datetime import datetime

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import numpy as np
from flask import Flask, render_template, request, jsonify

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from config import MeanReversionConfig, SERVER_HOST, SERVER_PORT
from core.data_feed import load_stock_data, COMMON_NAMES, resolve_stock_name
from core.indicators import add_all_indicators
from core.strategy import AdaptiveMeanReversionStrategy
from core.engine import BacktestEngineMR
from core.metrics import calculate_performance_metrics
from core.watchlist import (
    load_watchlist,
    add_stock_to_watchlist,
    remove_stock_from_watchlist,
    reset_watchlist_to_default,
)
from core.paper_trader import paper_manager_mr
from core.notifier import (
    load_wechat_config,
    save_wechat_config,
    load_notification_logs,
    send_wechat_message,
)

app = Flask(
    __name__,
    template_folder=os.path.join(os.path.dirname(__file__), "templates"),
    static_folder=os.path.join(os.path.dirname(__file__), "static"),
)
paper_manager_mr.start_scheduler()


def _clean_series(series, digits: int = 3):
    out = []
    for v in series:
        try:
            fv = float(v)
            out.append(None if np.isnan(fv) or np.isinf(fv) else round(fv, digits))
        except Exception:
            out.append(None)
    return out


def _config_from_payload(data: dict) -> MeanReversionConfig:
    d = MeanReversionConfig()
    return MeanReversionConfig(
        initial_cash=float(data.get("initial_cash", d.initial_cash)),
        z_period=int(data.get("z_period", d.z_period)),
        z_entry=float(data.get("z_entry", d.z_entry)),
        z_exit=float(data.get("z_exit", d.z_exit)),
        z_overbought=float(data.get("z_overbought", d.z_overbought)),
        rsi_oversold=float(data.get("rsi_oversold", d.rsi_oversold)),
        take_profit_pct=float(data.get("take_profit_pct", d.take_profit_pct)),
        stop_loss_pct=float(data.get("stop_loss_pct", d.stop_loss_pct)),
        atr_multiplier=float(data.get("atr_multiplier", d.atr_multiplier)),
        max_holding_days=int(data.get("max_holding_days", d.max_holding_days)),
        min_mr_score=float(data.get("min_mr_score", d.min_mr_score)),
        max_position_pct=float(data.get("position_pct", d.max_position_pct)),
        enable_regime_filter=bool(data.get("enable_regime_filter", d.enable_regime_filter)),
        enable_extreme_snapback=bool(data.get("enable_extreme_snapback", d.enable_extreme_snapback)),
        enable_sma5_mean_exit=bool(data.get("enable_sma5_mean_exit", d.enable_sma5_mean_exit)),
    )


def _run_single_pipeline(code: str, start_date: str, end_date: str, cfg: MeanReversionConfig):
    df = load_stock_data(code=code, start_date=start_date, end_date=end_date)
    if df is None or len(df) < 15:
        return None
    df_ind = add_all_indicators(
        df,
        z_period=cfg.z_period,
        bb_std=cfg.bb_std,
        rsi_period=cfg.rsi_period,
        rsi_fast_period=cfg.rsi_fast_period,
        rsi_short_period=cfg.rsi_short_period,
        mean_exit_sma=cfg.mean_exit_sma,
        ker_period=cfg.ker_period,
        atr_period=cfg.atr_period,
        cmf_period=cfg.cmf_period,
        sma_fast=cfg.sma_fast,
        sma_trend=cfg.sma_trend,
    )
    strat = AdaptiveMeanReversionStrategy(
        stock_code=code,
        z_entry=cfg.z_entry,
        z_exit=cfg.z_exit,
        z_overbought=cfg.z_overbought,
        rsi_oversold=cfg.rsi_oversold,
        ker_max_trend=cfg.ker_max_trend,
        min_mr_score=cfg.min_mr_score,
        slope_lookback=cfg.slope_lookback,
        enable_regime_filter=cfg.enable_regime_filter,
        enable_extreme_snapback=cfg.enable_extreme_snapback,
        enable_sma5_mean_exit=cfg.enable_sma5_mean_exit,
        lot_size=cfg.lot_size,
    )
    df_sig = strat.generate_signals(df_ind)
    results = BacktestEngineMR(config=cfg).run(df_sig, stock_code=code)
    metrics = calculate_performance_metrics(results["equity_curve"], results["trades"], cfg.initial_cash)
    return df_sig, results, metrics


@app.route("/")
def index():
    today_date = datetime.now().strftime("%Y-%m-%d")
    pf = paper_manager_mr.get_status()
    target_list = pf.get("accounts", [])
    holdings_list = [a for a in target_list if int(a.get("shares_held", 0)) > 0]
    return render_template(
        "index.html",
        watchlist=load_watchlist(),
        target_list=target_list,
        holdings_list=holdings_list,
        start_trading_date=pf.get("start_trading_date", ""),
        today_date=today_date,
        server_port=SERVER_PORT,
    )


@app.route("/api/watchlist", methods=["GET"])
def get_watchlist():
    return jsonify({"success": True, "watchlist": load_watchlist()})


@app.route("/api/watchlist/add", methods=["POST"])
def add_watchlist_api():
    try:
        data = request.get_json() or {}
        code = str(data.get("code", "")).strip()
        name = str(data.get("name", "")).strip() or None
        desc = str(data.get("desc", "")).strip()
        success, msg, item = add_stock_to_watchlist(code, name, desc)
        return jsonify({"success": success, "message": msg, "item": item, "watchlist": load_watchlist()}), (200 if success else 400)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/watchlist/delete", methods=["POST"])
def delete_watchlist_api():
    try:
        data = request.get_json() or {}
        code = str(data.get("code", "")).strip()
        success, msg = remove_stock_from_watchlist(code)
        return jsonify({"success": success, "message": msg, "watchlist": load_watchlist()}), (200 if success else 400)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/watchlist/reset", methods=["POST"])
def reset_watchlist_api():
    try:
        items = reset_watchlist_to_default()
        return jsonify({"success": True, "message": "已成功重置为默认 9 股自选池", "watchlist": items})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/stock/resolve", methods=["GET"])
def resolve_stock_api():
    code = request.args.get("code", "").strip()
    clean_code = "".join(filter(str.isdigit, str(code)))
    if len(clean_code) != 6:
        return jsonify({"success": False, "code": code, "name": "", "message": "请输入6位A股或ETF代码"}), 400
    name = resolve_stock_name(clean_code)
    if not name or name.startswith("标的 "):
        return jsonify({"success": False, "code": clean_code, "name": "", "message": "未能自动识别该代码的证券名称"}), 404
    return jsonify({"success": True, "code": clean_code, "name": name})


@app.route("/api/backtest", methods=["POST"])
def run_backtest_api():
    try:
        data = request.get_json() or {}
        code = str(data.get("code", "002463")).strip()
        start_date = data.get("start_date", "2021-01-01")
        end_date = data.get("end_date", datetime.now().strftime("%Y-%m-%d"))
        cfg = _config_from_payload(data)

        out = _run_single_pipeline(code, start_date, end_date, cfg)
        if out is None:
            return jsonify({"success": False, "error": f"No data found for {code}"}), 400

        df_sig, results, metrics = out
        clean_code = "".join(filter(str.isdigit, str(code)))
        stock_name = getattr(df_sig, "attrs", {}).get("stock_name") or COMMON_NAMES.get(clean_code, clean_code)

        trades = results["trades"]
        equity_curve = results["equity_curve"]

        buy_markers, sell_markers, trade_logs = [], [], []
        for t in trades:
            buy_markers.append({
                "date": t.entry_date, "price": t.entry_price, "shares": t.shares,
                "trade_id": t.trade_id, "mode": t.entry_mode, "z": t.entry_z,
            })
            sell_markers.append({
                "date": t.exit_date, "price": t.exit_price, "shares": t.shares,
                "pnl": t.net_pnl, "return_pct": t.return_pct, "reason": t.exit_reason,
                "trade_id": t.trade_id, "z": t.exit_z,
            })
            trade_logs.append({
                "trade_id": t.trade_id, "entry_mode": t.entry_mode,
                "entry_date": t.entry_date, "entry_price": t.entry_price, "entry_z": t.entry_z,
                "exit_date": t.exit_date, "exit_price": t.exit_price, "exit_z": t.exit_z,
                "shares": t.shares, "gross_pnl": t.gross_pnl, "fees": t.total_fees,
                "net_pnl": t.net_pnl, "return_pct": t.return_pct,
                "holding_days": t.holding_days, "exit_reason": t.exit_reason,
            })

        return jsonify({
            "success": True,
            "stock_code": clean_code,
            "stock_name": stock_name,
            "data_count": len(df_sig),
            "metrics": metrics,
            "chart_data": {
                "dates": [str(d)[:10] for d in df_sig["date"]],
                "ohlc": df_sig[["open", "close", "low", "high"]].round(3).values.tolist(),
                "volumes": df_sig["volume"].astype(int).tolist(),
                "bb_upper": _clean_series(df_sig["bb_upper"], 3),
                "bb_middle": _clean_series(df_sig["bb_middle"], 3),
                "bb_lower": _clean_series(df_sig["bb_lower"], 3),
                "sma_5": _clean_series(df_sig["sma_5"], 3),
                "sma_60": _clean_series(df_sig["sma_60"], 3),
                "z_score": _clean_series(df_sig["z_score"], 3),
                "mr_score": _clean_series(df_sig["mr_score"], 1),
                "rsi_short": _clean_series(df_sig["rsi_short"], 1),
                "z_entry_neg": round(-cfg.z_entry, 2),
                "z_exit_pos": round(cfg.z_exit, 2),
                "buy_markers": buy_markers,
                "sell_markers": sell_markers,
            },
            "equity_data": {
                "dates": [s.date for s in equity_curve],
                "strategy": [s.total_equity for s in equity_curve],
                "benchmark": [s.benchmark_equity for s in equity_curve],
                "drawdown": [s.drawdown for s in equity_curve],
                "cash": [s.cash for s in equity_curve],
            },
            "trade_logs": trade_logs,
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/backtest/portfolio", methods=["POST"])
def run_portfolio_backtest_api():
    try:
        data = request.get_json() or {}
        start_date = data.get("start_date", "2021-01-01")
        end_date = data.get("end_date", datetime.now().strftime("%Y-%m-%d"))
        cfg = _config_from_payload(data)
        watchlist = load_watchlist()

        rows = []
        tot_init = 0.0
        tot_final = 0.0
        tot_bench = 0.0
        for item in watchlist:
            code = item["code"]
            out = _run_single_pipeline(code, start_date, end_date, cfg)
            if out is None:
                continue
            _, _, m = out
            tot_init += cfg.initial_cash
            tot_final += m["final_equity"]
            tot_bench += cfg.initial_cash * (1.0 + m["benchmark_return_pct"] / 100.0)
            rows.append({"code": code, "name": item["name"], **m})

        port_ret = round(((tot_final - tot_init) / tot_init) * 100.0, 2) if tot_init else 0.0
        bench_ret = round(((tot_bench - tot_init) / tot_init) * 100.0, 2) if tot_init else 0.0
        return jsonify({
            "success": True,
            "summary": {
                "stock_count": len(rows),
                "total_initial": round(tot_init, 2),
                "total_final": round(tot_final, 2),
                "total_pnl": round(tot_final - tot_init, 2),
                "portfolio_return_pct": port_ret,
                "benchmark_return_pct": bench_ret,
            },
            "rows": rows,
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================================
# Live Paper Trading & WeChat Notification APIs
# ============================================================

def _mask_secret(val: str) -> str:
    val = (val or "").strip()
    if len(val) <= 8:
        return "*" * len(val)
    return val[:4] + "*" * (len(val) - 8) + val[-4:]


def _public_wechat_config() -> dict:
    cfg = load_wechat_config()
    return {
        "provider": cfg.get("provider", "serverchan"),
        "enabled": bool(cfg.get("enabled", True)),
        "has_serverchan_key": bool((cfg.get("serverchan_key") or "").strip()),
        "has_pushplus_token": bool((cfg.get("pushplus_token") or "").strip()),
        "has_wecom_webhook": bool((cfg.get("wecom_webhook") or "").strip()),
        "serverchan_key_masked": _mask_secret(cfg.get("serverchan_key", "")),
        "pushplus_token_masked": _mask_secret(cfg.get("pushplus_token", "")),
        "wecom_webhook_masked": _mask_secret(cfg.get("wecom_webhook", "")),
    }


@app.route("/api/paper/status", methods=["GET"])
def paper_status_api():
    try:
        return jsonify({
            "success": True,
            "portfolio": paper_manager_mr.get_status(),
            "wechat": _public_wechat_config(),
            "notifications": load_notification_logs(limit=40),
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/paper/scan", methods=["POST"])
def paper_scan_api():
    try:
        data = request.get_json(silent=True) or {}
        allow_trade = bool(data.get("allow_trade", True))
        result = paper_manager_mr.run_hourly_check(allow_trade=allow_trade, verify_today_quote=False)
        return jsonify({
            "success": True,
            "skipped": result.get("skipped", False),
            "executed_trades": result.get("executed_trades", []),
            "portfolio": result.get("portfolio"),
            "notifications": load_notification_logs(limit=40),
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/paper/report", methods=["POST"])
def paper_report_api():
    try:
        data = request.get_json(silent=True) or {}
        send_wechat = bool(data.get("send_wechat", True))
        result = paper_manager_mr.generate_daily_report(send_wechat=send_wechat, verify_today_quote=False)
        return jsonify({
            "success": True,
            "report": result.get("report"),
            "portfolio": result.get("portfolio"),
            "notifications": load_notification_logs(limit=40),
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/paper/reselect", methods=["POST"])
def paper_reselect_api():
    try:
        data = request.get_json(silent=True) or {}
        force_refresh = bool(data.get("force_refresh", False))
        send_wc = bool(data.get("send_wechat", False))
        result = paper_manager_mr.reselect_csi800_slots(force_refresh_cache=force_refresh, send_wechat=send_wc)
        return jsonify({
            "success": True,
            "swaps": result.get("swaps", []),
            "portfolio": result["portfolio"],
            "notifications": load_notification_logs(limit=40),
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/paper/reset", methods=["POST"])
def paper_reset_api():
    try:
        return jsonify({"success": True, "message": "已重置 90万 均值回归模拟盘", "portfolio": paper_manager_mr.reset_portfolio()})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/paper/config", methods=["POST"])
def paper_config_api():
    try:
        data = request.get_json() or {}
        params = paper_manager_mr.update_strategy_params(data)
        return jsonify({"success": True, "strategy_params": params})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/paper/wechat", methods=["POST"])
def paper_wechat_api():
    try:
        data = request.get_json() or {}
        save_wechat_config(data)
        return jsonify({"success": True, "message": "微信推送配置已保存", "wechat": _public_wechat_config()})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/paper/wechat/test", methods=["POST"])
def paper_wechat_test_api():
    try:
        res = send_wechat_message(
            "🔔 均值回归低吸通知通道测试",
            (
                "- **状态**: 均值回归低吸 (mean_revert) 模拟盘微信提醒测试消息\n"
                "- **监控规则**: 交易日盘中每小时读取实时行情与 60m 上下文，触发 Z-Score/RSI 均值回归买卖即时推送，15:05 推送闭市汇报表。\n"
                f"- **发送时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            ),
            event_type="TEST",
        )
        return jsonify({
            "success": res.get("status") in ("sent", "pending_key"),
            "result": res,
            "notifications": load_notification_logs(limit=40),
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


if __name__ == "__main__":
    print("=" * 60)
    print(f"  均值回归低吸 (mean_revert · Port {SERVER_PORT})")
    print(f"  Open: http://127.0.0.1:{SERVER_PORT}")
    print("=" * 60)
    app.run(host=SERVER_HOST, port=SERVER_PORT, debug=False)
