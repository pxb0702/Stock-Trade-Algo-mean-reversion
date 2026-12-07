"""
CLI Backtest Runner for Stock Trade Algo — Mean Reversion v01
Usage:
    python algo_trading_mr_v01/run_backtest.py --code 002463
    python algo_trading_mr_v01/run_backtest.py --portfolio
"""

import argparse
import os
import sys

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rich.console import Console
from rich.table import Table
from rich.panel import Panel

from config import MeanReversionConfig
from core.data_feed import load_stock_data
from core.indicators import add_all_indicators
from core.strategy import AdaptiveMeanReversionStrategy
from core.engine import BacktestEngineMR
from core.metrics import calculate_performance_metrics
from core.watchlist import load_watchlist


def run_single(
    code: str = "002463",
    start_date: str = "2021-01-01",
    end_date: str = None,
    initial_cash: float = 100_000.0,
    z_period: int = 20,
    z_entry: float = 1.20,
    z_exit: float = 0.50,
    take_profit_pct: float = 0.16,
    stop_loss_pct: float = 0.08,
    max_holding_days: int = 12,
    enable_regime: bool = True,
    enable_extreme: bool = True,
    enable_sma5_exit: bool = True,
):
    console = Console()
    cfg = MeanReversionConfig(
        initial_cash=initial_cash,
        z_period=z_period,
        z_entry=z_entry,
        z_exit=z_exit,
        take_profit_pct=take_profit_pct,
        stop_loss_pct=stop_loss_pct,
        max_holding_days=max_holding_days,
        enable_regime_filter=enable_regime,
        enable_extreme_snapback=enable_extreme,
        enable_sma5_mean_exit=enable_sma5_exit,
    )

    df = load_stock_data(code=code, start_date=start_date, end_date=end_date)
    stock_name = df.attrs.get("stock_name", code)
    if df is None or len(df) < 20:
        console.print(f"[bold red]Insufficient data for {code}[/bold red]")
        return

    df_ind = add_all_indicators(
        df, z_period=cfg.z_period, bb_std=cfg.bb_std,
        rsi_period=cfg.rsi_period, rsi_fast_period=cfg.rsi_fast_period,
        rsi_short_period=cfg.rsi_short_period, mean_exit_sma=cfg.mean_exit_sma,
        ker_period=cfg.ker_period, atr_period=cfg.atr_period,
        cmf_period=cfg.cmf_period, sma_fast=cfg.sma_fast, sma_trend=cfg.sma_trend,
    )
    strat = AdaptiveMeanReversionStrategy(
        stock_code=code, z_entry=cfg.z_entry, z_exit=cfg.z_exit,
        z_overbought=cfg.z_overbought, rsi_oversold=cfg.rsi_oversold,
        ker_max_trend=cfg.ker_max_trend, min_mr_score=cfg.min_mr_score,
        enable_regime_filter=cfg.enable_regime_filter,
        enable_extreme_snapback=cfg.enable_extreme_snapback,
        enable_sma5_mean_exit=cfg.enable_sma5_mean_exit,
    )
    df_sig = strat.generate_signals(df_ind)
    res = BacktestEngineMR(cfg).run(df_sig, stock_code=code)
    m = calculate_performance_metrics(res["equity_curve"], res["trades"], initial_cash)

    console.print(Panel(
        f"[bold cyan]Stock Trade Algo — Mean Reversion v01[/bold cyan]\n"
        f"Asset: [yellow]{stock_name} ({code})[/yellow] | Bars: [white]{len(df)}[/white] | "
        f"Range: {str(df['date'].iloc[0])[:10]} ~ {str(df['date'].iloc[-1])[:10]}\n"
        f"Params: Z-Entry <= -{z_entry:.2f} | Z-Exit >= +{z_exit:.2f} | TP +{take_profit_pct*100:.1f}% | SL -{stop_loss_pct*100:.1f}% | TimeStop {max_holding_days}d",
        border_style="cyan",
    ))

    tbl = Table(title="Mean Reversion v01 Performance Summary", header_style="bold magenta")
    tbl.add_column("Metric", style="cyan", width=26)
    tbl.add_column("MR Strategy", style="bold white", width=20)
    tbl.add_column("Buy & Hold", style="dim white", width=20)
    tbl.add_row("Total Return", f"{m['total_return_pct']:+.2f}%", f"{m['benchmark_return_pct']:+.2f}%")
    tbl.add_row("Excess Alpha", f"{m['excess_return_pct']:+.2f}%", "-")
    tbl.add_row("CAGR (Annualized)", f"{m['cagr_pct']:+.2f}%", f"{m['benchmark_cagr_pct']:+.2f}%")
    tbl.add_row("Sharpe / Sortino", f"{m['sharpe_ratio']:.2f} / {m['sortino_ratio']:.2f}", "-")
    tbl.add_row("Max Drawdown", f"-{m['max_drawdown_pct']:.2f}%", "-")
    tbl.add_row("Win Rate / Profit Factor", f"{m['win_rate_pct']:.1f}% / {m['profit_factor']:.2f}", "-")
    tbl.add_row("Total Trades (MR Hits)", f"{m['total_trades']} ({m['mr_target_hits']})", "-")
    tbl.add_row("Avg Holding / Exposure", f"{m['avg_holding_days']:.1f}d / {m['market_exposure_pct']:.1f}%", "100.0%")
    tbl.add_row("Final Equity", f"¥{m['final_equity']:,.2f}", "-")
    console.print(tbl)


def run_portfolio(start_date: str = "2021-01-01", end_date: str = None, initial_cash: float = 100_000.0):
    console = Console()
    watchlist = load_watchlist()
    tbl = Table(title=f"Mean Reversion v01 — 9-Stock Watchlist Backtest ({start_date}~)", header_style="bold cyan")
    for col in ("Code", "Name", "Days", "MR Ret%", "Bench%", "Sharpe", "MaxDD%", "Trades", "WinRate%", "PF", "AvgHold", "Final(¥)"):
        tbl.add_column(col)

    tot_final = 0.0
    tot_init = 0.0
    tot_bench = 0.0
    for item in watchlist:
        code = item["code"]
        cfg = MeanReversionConfig(initial_cash=initial_cash)
        df = load_stock_data(code=code, start_date=start_date, end_date=end_date)
        df_ind = add_all_indicators(
            df, z_period=cfg.z_period, bb_std=cfg.bb_std,
            rsi_period=cfg.rsi_period, rsi_fast_period=cfg.rsi_fast_period,
            rsi_short_period=cfg.rsi_short_period, mean_exit_sma=cfg.mean_exit_sma,
            ker_period=cfg.ker_period, atr_period=cfg.atr_period,
            cmf_period=cfg.cmf_period, sma_fast=cfg.sma_fast, sma_trend=cfg.sma_trend,
        )
        strat = AdaptiveMeanReversionStrategy(
            stock_code=code, z_entry=cfg.z_entry, z_exit=cfg.z_exit,
            z_overbought=cfg.z_overbought, rsi_oversold=cfg.rsi_oversold,
            ker_max_trend=cfg.ker_max_trend, min_mr_score=cfg.min_mr_score,
            enable_regime_filter=cfg.enable_regime_filter,
            enable_extreme_snapback=cfg.enable_extreme_snapback,
            enable_sma5_mean_exit=cfg.enable_sma5_mean_exit,
        )
        df_sig = strat.generate_signals(df_ind)
        res = BacktestEngineMR(cfg).run(df_sig, stock_code=code)
        m = calculate_performance_metrics(res["equity_curve"], res["trades"], initial_cash)

        tot_final += m["final_equity"]
        tot_init += initial_cash
        tot_bench += initial_cash * (1.0 + m["benchmark_return_pct"] / 100.0)
        tbl.add_row(
            code,
            item["name"],
            str(m["trading_days"]),
            f"{m['total_return_pct']:+.2f}%",
            f"{m['benchmark_return_pct']:+.2f}%",
            f"{m['sharpe_ratio']:.2f}",
            f"-{m['max_drawdown_pct']:.2f}%",
            str(m["total_trades"]),
            f"{m['win_rate_pct']:.1f}%",
            f"{m['profit_factor']:.2f}",
            f"{m['avg_holding_days']:.1f}d",
            f"¥{m['final_equity']:,.0f}",
        )

    console.print(tbl)
    port_ret = (tot_final - tot_init) / tot_init * 100.0 if tot_init else 0.0
    bench_ret = (tot_bench - tot_init) / tot_init * 100.0 if tot_init else 0.0
    console.print(f"[bold green]Portfolio Total: ¥{tot_init:,.0f} -> ¥{tot_final:,.0f} ({port_ret:+.2f}% | Benchmark Avg: {bench_ret:+.2f}%)[/bold green]")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Stock Trade Algo — Mean Reversion v01 CLI Backtest")
    parser.add_argument("--code", type=str, default="002463")
    parser.add_argument("--start", type=str, default="2021-01-01")
    parser.add_argument("--end", type=str, default=None)
    parser.add_argument("--capital", type=float, default=100_000.0)
    parser.add_argument("--z_period", type=int, default=20)
    parser.add_argument("--z_entry", type=float, default=1.20)
    parser.add_argument("--z_exit", type=float, default=0.50)
    parser.add_argument("--tp", type=float, default=0.16)
    parser.add_argument("--sl", type=float, default=0.08)
    parser.add_argument("--max_days", type=int, default=12)
    parser.add_argument("--no_regime", action="store_true")
    parser.add_argument("--no_extreme", action="store_true")
    parser.add_argument("--no_sma5", action="store_true")
    parser.add_argument("--portfolio", action="store_true")
    args = parser.parse_args()

    if args.portfolio:
        run_portfolio(start_date=args.start, end_date=args.end, initial_cash=args.capital)
    else:
        run_single(
            code=args.code,
            start_date=args.start,
            end_date=args.end,
            initial_cash=args.capital,
            z_period=args.z_period,
            z_entry=args.z_entry,
            z_exit=args.z_exit,
            take_profit_pct=args.tp,
            stop_loss_pct=args.sl,
            max_holding_days=args.max_days,
            enable_regime=not args.no_regime,
            enable_extreme=not args.no_extreme,
            enable_sma5_exit=not args.no_sma5,
        )
