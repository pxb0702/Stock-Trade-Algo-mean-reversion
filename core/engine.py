"""
China A-Share Mean Reversion Backtesting Engine (v01)
Event-driven simulation honoring:
- Strict T+1 settlement (shares bought on day t unlock on day t+1)
- 100-share lot size & limit-up / limit-down execution locks
- Board-aware risk scaling for 20% ChiNext(300)/STAR(688) vs 10% main board
- Realistic A-share fees (万三 min ¥5 commission, 0.05% sell stamp duty, transfer fee, slippage)
- Mean-Reversion Exit Hierarchy:
  1. Target Take Profit cap
  2. Z-Score Overbought Spike Exit
  3. Z-Score Mean-Target Reversion Exit
  4. Hard Stop Loss
  5. ATR Chandelier Trailing Profit Lock
  6. Stagnant Time-Stop (classic mean-reversion capital recycling)
"""

from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import pandas as pd

from config import MeanReversionConfig


@dataclass
class TradeRecordMR:
    trade_id: int
    stock_code: str
    entry_mode: str
    entry_date: str
    entry_price: float
    entry_z: float
    exit_date: str
    exit_price: float
    exit_z: float
    shares: int
    gross_pnl: float
    total_fees: float
    net_pnl: float
    return_pct: float
    holding_days: int
    exit_reason: str


@dataclass
class DailySnapshotMR:
    date: str
    cash: float
    shares: int
    stock_value: float
    total_equity: float
    daily_return: float
    drawdown: float
    benchmark_equity: float
    in_position: bool
    z_score: float
    mr_score: float


class BacktestEngineMR:
    """Realistic A-Share Backtesting Engine for Mean Reversion v01."""

    def __init__(self, config: Optional[MeanReversionConfig] = None):
        self.config = config or MeanReversionConfig()

    def calculate_buy_fees(self, gross_cost: float) -> float:
        commission = max(gross_cost * self.config.commission_rate, self.config.min_commission)
        transfer_fee = gross_cost * self.config.transfer_fee_rate
        return commission + transfer_fee

    def calculate_sell_fees(self, gross_proceeds: float) -> float:
        commission = max(gross_proceeds * self.config.commission_rate, self.config.min_commission)
        transfer_fee = gross_proceeds * self.config.transfer_fee_rate
        stamp_duty = gross_proceeds * self.config.stamp_duty_rate
        return commission + transfer_fee + stamp_duty

    def _effective_risk_params(self, stock_code: str) -> Dict[str, float]:
        clean_code = "".join(filter(str.isdigit, str(stock_code)))
        is_20pct = self.config.auto_board_risk_scaling and clean_code.startswith(("300", "301", "688", "689"))
        scale = 1.25 if is_20pct else 1.0
        return {
            "take_profit_pct": self.config.take_profit_pct * scale,
            "stop_loss_pct": min(0.10, self.config.stop_loss_pct * scale),
            "trailing_activate_pct": self.config.trailing_activate_pct * scale,
            "atr_multiplier": self.config.atr_multiplier * (1.10 if is_20pct else 1.0),
        }

    def evaluate_exit_rule(
        self,
        entry_price: float,
        highest_price_seen: float,
        close_p: float,
        atr_val: float,
        z_score: float,
        holding_days: int,
        sma5_val: Optional[float] = None,
        stock_code: str = "002463",
    ) -> Optional[Dict[str, Any]]:
        """Evaluate mean-reversion exit hierarchy (shared by backtest and live paper trader)."""
        if entry_price <= 0:
            return None

        rp = self._effective_risk_params(stock_code)
        cur_gain = (close_p - entry_price) / entry_price
        gate_gain = (highest_price_seen - entry_price) / entry_price

        # 1. Target Take Profit Cap
        if cur_gain >= rp["take_profit_pct"]:
            return {
                "exit_price": close_p * (1.0 - self.config.slippage_pct),
                "exit_reason": f"波段止盈 (+{rp['take_profit_pct'] * 100:.1f}%)",
            }

        # 2. Extreme Overbought Z-Score Spike Exit
        if z_score >= self.config.z_overbought and cur_gain >= 0.01:
            return {
                "exit_price": close_p * (1.0 - self.config.slippage_pct),
                "exit_reason": f"Z值超买止盈 (Z≥{self.config.z_overbought:.2f})",
            }

        # 3. Fast Short-Term Mean Exit (Close > SMA5)
        if self.config.enable_sma5_mean_exit and sma5_val and sma5_val > 0 and close_p > sma5_val:
            if cur_gain >= self.config.min_mean_exit_gain_pct or cur_gain >= -0.025:
                return {
                    "exit_price": close_p * (1.0 - self.config.slippage_pct),
                    "exit_reason": f"短线均值回归 (Close>SMA{self.config.mean_exit_sma})",
                }

        # 4. Z-Score Mean-Target Reversion Exit
        if z_score >= self.config.z_exit and cur_gain >= self.config.min_mean_exit_gain_pct:
            return {
                "exit_price": close_p * (1.0 - self.config.slippage_pct),
                "exit_reason": f"均值回归兑现 (Z≥{self.config.z_exit:.2f})",
            }

        # 5. Hard Stop Loss (close-confirmed)
        if cur_gain <= -rp["stop_loss_pct"]:
            return {
                "exit_price": close_p * (1.0 - self.config.slippage_pct),
                "exit_reason": f"硬止损 (-{rp['stop_loss_pct'] * 100:.1f}%)",
            }

        # 6. ATR Chandelier Trailing Profit Lock
        if gate_gain >= rp["trailing_activate_pct"]:
            breakeven_floor = entry_price * 1.01
            trailing_level = max(breakeven_floor, highest_price_seen - atr_val * rp["atr_multiplier"])
            if close_p <= trailing_level:
                return {
                    "exit_price": close_p * (1.0 - self.config.slippage_pct),
                    "exit_reason": "ATR 追踪保盈平仓",
                }

        # 7. Stagnant Time-Stop
        if self.config.max_holding_days > 0 and holding_days >= self.config.max_holding_days:
            return {
                "exit_price": close_p * (1.0 - self.config.slippage_pct),
                "exit_reason": f"时间止损 ({self.config.max_holding_days}日到期平仓)",
            }

        return None

    def run(self, df: pd.DataFrame, stock_code: str = "002463") -> Dict[str, Any]:
        data = df.copy().reset_index(drop=True)
        n_bars = len(data)
        if n_bars < 20:
            raise ValueError(f"Insufficient historical data ({n_bars} bars)")

        cash = float(self.config.initial_cash)
        shares_held = 0
        shares_available = 0
        shares_frozen = 0

        entry_price = 0.0
        entry_buy_fees = 0.0
        entry_date = ""
        entry_index = 0
        entry_mode = ""
        entry_z = 0.0
        highest_price_seen = 0.0

        trades: List[TradeRecordMR] = []
        equity_curve: List[DailySnapshotMR] = []

        bench_start_close = float(data.loc[0, "close"])
        bench_shares = int(self.config.initial_cash / bench_start_close) if bench_start_close > 0 else 0
        bench_cash = self.config.initial_cash - bench_shares * bench_start_close

        peak_equity = cash
        trade_counter = 0
        warmup = min(45, max(15, n_bars // 4))

        for i in range(n_bars):
            row = data.iloc[i]
            bar_date = str(row["date"])[:10]
            high_p = float(row["high"])
            close_p = float(row["close"])
            atr_val = float(row.get("atr", close_p * 0.02))
            sma5_val = float(row.get("sma_5", 0.0))
            z_val = float(row.get("z_score", 0.0))
            mr_score = float(row.get("mr_score", 0.0))
            is_limit_up = bool(row.get("is_limit_up", False))
            is_limit_down = bool(row.get("is_limit_down", False))

            # 1. Daily T+1 Settlement
            shares_available += shares_frozen
            shares_frozen = 0

            stock_value = shares_held * close_p
            total_equity = cash + stock_value
            peak_equity = max(peak_equity, total_equity)
            drawdown = (total_equity - peak_equity) / peak_equity if peak_equity > 0 else 0.0
            bench_equity = bench_cash + bench_shares * close_p

            # 2. Check Exits (only unlocked T+1 shares, never on limit-down unless final bar)
            if shares_held > 0 and shares_available > 0 and i > entry_index:
                highest_price_seen = max(highest_price_seen, high_p)
                holding_days = i - entry_index

                exit_decision = None
                if not is_limit_down:
                    exit_decision = self.evaluate_exit_rule(
                        entry_price=entry_price,
                        highest_price_seen=highest_price_seen,
                        close_p=close_p,
                        atr_val=atr_val,
                        z_score=z_val,
                        holding_days=holding_days,
                        sma5_val=sma5_val,
                        stock_code=stock_code,
                    )

                exit_triggered = False
                exit_price = 0.0
                exit_reason = ""

                if exit_decision is not None:
                    exit_triggered = True
                    exit_price = exit_decision["exit_price"]
                    exit_reason = exit_decision["exit_reason"]
                elif i == n_bars - 1:
                    exit_triggered = True
                    exit_price = close_p
                    exit_reason = "回测期末平仓"

                if exit_triggered:
                    trade_counter += 1
                    sell_shares = shares_available
                    gross_proceeds = sell_shares * exit_price
                    sell_fees = self.calculate_sell_fees(gross_proceeds)
                    cash += gross_proceeds - sell_fees

                    invested_cost = sell_shares * entry_price
                    gross_pnl = (exit_price - entry_price) * sell_shares
                    total_fees = entry_buy_fees + sell_fees
                    net_pnl = gross_pnl - total_fees
                    ret_pct = (net_pnl / invested_cost) * 100.0 if invested_cost > 0 else 0.0

                    trades.append(TradeRecordMR(
                        trade_id=trade_counter,
                        stock_code=stock_code,
                        entry_mode=entry_mode,
                        entry_date=entry_date,
                        entry_price=round(entry_price, 3),
                        entry_z=round(entry_z, 2),
                        exit_date=bar_date,
                        exit_price=round(exit_price, 3),
                        exit_z=round(z_val, 2),
                        shares=sell_shares,
                        gross_pnl=round(gross_pnl, 2),
                        total_fees=round(total_fees, 2),
                        net_pnl=round(net_pnl, 2),
                        return_pct=round(ret_pct, 2),
                        holding_days=max(1, holding_days),
                        exit_reason=exit_reason,
                    ))

                    shares_held -= sell_shares
                    shares_available = 0
                    entry_price = 0.0
                    entry_buy_fees = 0.0
                    entry_date = ""
                    entry_mode = ""
                    entry_z = 0.0
                    highest_price_seen = 0.0

            # 3. Check Entries if Flat
            if shares_held == 0 and warmup <= i < n_bars - 1 and not is_limit_up:
                if bool(row.get("raw_buy_signal", False)):
                    exec_buy_price = close_p * (1.0 + self.config.slippage_pct)
                    budget = cash * self.config.max_position_pct
                    buy_shares = (int(budget / exec_buy_price) // self.config.lot_size) * self.config.lot_size
                    if buy_shares >= self.config.lot_size:
                        gross_cost = buy_shares * exec_buy_price
                        buy_fees = self.calculate_buy_fees(gross_cost)
                        if gross_cost + buy_fees <= cash:
                            cash -= gross_cost + buy_fees
                            shares_held = buy_shares
                            if self.config.t_plus_one:
                                shares_frozen = buy_shares
                                shares_available = 0
                            else:
                                shares_available = buy_shares
                                shares_frozen = 0

                            entry_price = exec_buy_price
                            entry_buy_fees = buy_fees
                            entry_date = bar_date
                            entry_index = i
                            entry_mode = "极端反弹" if bool(row.get("raw_buy_extreme", False)) else "均值回调"
                            entry_z = z_val
                            highest_price_seen = close_p

            # 4. Daily Snapshot
            end_equity = cash + shares_held * close_p
            prev_eq = equity_curve[-1].total_equity if equity_curve else self.config.initial_cash
            daily_ret = (end_equity - prev_eq) / prev_eq if prev_eq > 0 else 0.0
            peak_equity = max(peak_equity, end_equity)
            dd = (end_equity - peak_equity) / peak_equity if peak_equity > 0 else 0.0

            equity_curve.append(DailySnapshotMR(
                date=bar_date,
                cash=round(cash, 2),
                shares=shares_held,
                stock_value=round(shares_held * close_p, 2),
                total_equity=round(end_equity, 2),
                daily_return=round(daily_ret * 100.0, 4),
                drawdown=round(dd * 100.0, 2),
                benchmark_equity=round(bench_equity, 2),
                in_position=shares_held > 0,
                z_score=round(z_val, 3),
                mr_score=round(mr_score, 1),
            ))

        return {"equity_curve": equity_curve, "trades": trades, "final_cash": cash}
