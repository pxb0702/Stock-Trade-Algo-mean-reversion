"""
Configuration for Stock Trade Algo — Mean Reversion v01
Adaptive Statistical Mean Reversion System for China A-Shares.
Combines Rolling Z-Score, Bollinger %B, RSI(6/14), KDJ, Kaufman Efficiency Ratio (KER),
daily macro regime filtering, strict T+1 settlement, 100-share lots, and live hourly monitoring.
"""

from dataclasses import dataclass
from typing import Dict, Any, List


@dataclass
class MeanReversionConfig:
    # Capital & Time Window
    initial_cash: float = 100_000.0        # RMB 100,000 per stock (9 stocks = RMB 900,000)
    data_start_date: str = "2021-01-01"    # Default historical start date

    # A-Share Market Microstructure Rules
    lot_size: int = 100                    # Minimum order unit: 100 shares (1 手)
    t_plus_one: bool = True                # Strict T+1 settlement rule
    max_position_pct: float = 0.95         # Max capital allocation per position
    auto_board_risk_scaling: bool = True   # Scale stops/targets for 20% STAR(688)/ChiNext(300) boards

    # Costs & Slippage (Realistic A-Share Broker Structure)
    commission_rate: float = 0.0003        # 0.03% (万三)
    min_commission: float = 5.0            # Minimum 5 RMB per order
    stamp_duty_rate: float = 0.0005        # 0.05% sell-side stamp duty
    transfer_fee_rate: float = 0.00001     # 0.001% CSDC transfer fee
    slippage_pct: float = 0.0008           # 0.08% execution slippage

    # Mean Reversion Statistical Indicators
    z_period: int = 20                     # Rolling Z-Score & Bollinger lookback window
    bb_std: float = 2.0                    # Bollinger Bands standard deviation multiplier
    z_entry: float = 1.20                  # Entry threshold: Z-Score <= -z_entry
    z_exit: float = 0.50                   # Mean reversion exit target: Z-Score >= z_exit
    z_overbought: float = 1.65             # Force profit-taking on extreme positive stretch
    rsi_period: int = 14                   # Standard RSI period
    rsi_fast_period: int = 6               # Fast RSI(6) period
    rsi_short_period: int = 3              # Short-term Connors-style RSI(3) period
    rsi_oversold: float = 22.0             # Short-term RSI(3) oversold threshold for Mode A
    mean_exit_sma: int = 5                 # Short-term mean exit baseline (SMA5)
    ker_period: int = 10                   # Kaufman Efficiency Ratio lookback
    ker_max_trend: float = 0.62            # Avoid strong directional crash when KER > threshold
    atr_period: int = 14
    cmf_period: int = 20
    sma_fast: int = 20
    sma_trend: int = 60
    slope_lookback: int = 5

    # Strategy Mode Toggles
    enable_regime_filter: bool = True      # Macro SMA60 / KER regime filter
    enable_extreme_snapback: bool = True   # Capture extreme panic Z-Score reversals
    enable_sma5_mean_exit: bool = True     # Fast mean exit when Close > SMA5 (or Z >= z_exit)
    min_mr_score: float = 45.0             # Minimum composite MR Score (0-100) for entry

    # Risk, Mean-Target & Time-Stop Management
    take_profit_pct: float = 0.16          # Swing cap take-profit (+16%, scaled for 20% boards)
    stop_loss_pct: float = 0.08            # Hard stop-loss (-8.0%, scaled for 20% boards)
    atr_multiplier: float = 2.8            # ATR Chandelier trailing lock distance
    trailing_activate_pct: float = 0.06    # Activate ATR trailing lock after +6.0% gain
    min_mean_exit_gain_pct: float = 0.0    # Allow immediate mean-target exit once Close > SMA5 or Z >= z_exit
    max_holding_days: int = 12             # Time-stop in trading days if position stagnates (0 disables)


# Server configuration (distinct from V1 :5000 and V2 :5002)
SERVER_HOST = "0.0.0.0"
SERVER_PORT = 5003

# Default 9-stock A-share watchlist (RMB 100k per stock = RMB 900k total, per stock simu.txt)
DEFAULT_WATCHLIST: List[Dict[str, Any]] = [
    {
        "code": "002463",
        "name": "沪电股份",
        "market": "SZ",
        "desc": "PCB印制电路板龙头 | AI服务器高多层板及新能源汽车车载板核心供应商",
    },
    {
        "code": "688629",
        "name": "华丰科技",
        "market": "SH",
        "desc": "防务与通讯连接器龙头 | 高速背板连接器核心标的，深度受益算力基础设施",
    },
    {
        "code": "002475",
        "name": "立讯精密",
        "market": "SZ",
        "desc": "精密制造与消费电子龙头 | 苹果核心供应链，汽车线束与通信业务多轮驱动",
    },
    {
        "code": "600176",
        "name": "中国巨石",
        "market": "SH",
        "desc": "玻璃纤维全球绝对龙头 | 规模与成本壁垒极高，风电与高端复材需求支撑",
    },
    {
        "code": "600183",
        "name": "生益科技",
        "market": "SH",
        "desc": "覆铜板CCL全球领先 | 高频高速覆铜板技术领先，AI算力及通信升级受益",
    },
    {
        "code": "603986",
        "name": "兆易创新",
        "market": "SH",
        "desc": "存储芯片与MCU龙头 | NOR Flash全球前列，汽车级MCU与DRAM协同布局",
    },
    {
        "code": "601995",
        "name": "中金公司",
        "market": "SH",
        "desc": "头部投行券商旗舰 | 跨境业务与投资银行综合实力卓越，财富管理快速增长",
    },
    {
        "code": "688825",
        "name": "长鑫科技",
        "market": "SH",
        "desc": "存储芯片自主创新核心标的 | 国产DRAM存储产业链核心基石，成长空间广阔",
    },
    {
        "code": "600089",
        "name": "特变电工",
        "market": "SH",
        "desc": "输变电与多晶硅龙头 | 全球特高压核心设备供应商，兼具新能源与煤电双轮驱动",
    },
]
