/**
 * Stock Trade Algo — Mean Reversion v01 Frontend JS
 * ECharts Candlestick + Bollinger Bands + Z-Score Subchart, Equity/Drawdown,
 * 9-Stock Portfolio Backtester, Watchlist CRUD, and Live Paper Trading Monitor.
 */

let klineChart = null;
let equityChart = null;

document.addEventListener("DOMContentLoaded", () => {
    initCharts();
    initEventListeners();
    initWatchlistHandlers();
    initPaperTradingHandlers();
    runBacktest();
});

function initCharts() {
    const klineDom = document.getElementById("klineChart");
    const equityDom = document.getElementById("equityChart");
    if (klineDom) klineChart = echarts.init(klineDom, "dark");
    if (equityDom) equityChart = echarts.init(equityDom, "dark");
    window.addEventListener("resize", () => {
        if (klineChart) klineChart.resize();
        if (equityChart) equityChart.resize();
    });
}

function showToast(message, type = "info", duration = 3200) {
    const container = document.getElementById("toastContainer");
    if (!container) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    const icon = type === "success"
        ? '<i class="fa-solid fa-circle-check"></i>'
        : type === "error"
            ? '<i class="fa-solid fa-circle-exclamation"></i>'
            : '<i class="fa-solid fa-circle-info"></i>';
    toast.innerHTML = `${icon} <span>${message}</span>`;
    container.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = "0";
        toast.style.transform = "translateY(10px)";
        toast.style.transition = "all 0.25s ease";
        setTimeout(() => toast.remove(), 250);
    }, duration);
}

function bindSlider(id, displayId, formatter) {
    const el = document.getElementById(id);
    const disp = document.getElementById(displayId);
    if (el && disp) {
        el.addEventListener("input", () => {
            disp.textContent = formatter(parseFloat(el.value));
        });
    }
}

function getFormPayload() {
    return {
        code: document.getElementById("stockCode").value.trim(),
        start_date: document.getElementById("startDate").value,
        end_date: document.getElementById("endDate").value,
        initial_cash: parseFloat(document.getElementById("initialCash").value) || 100000,
        z_period: parseInt(document.getElementById("zPeriod").value, 10) || 20,
        z_entry: parseFloat(document.getElementById("zEntry").value),
        z_exit: parseFloat(document.getElementById("zExit").value),
        take_profit_pct: parseFloat(document.getElementById("takeProfitPct").value),
        stop_loss_pct: parseFloat(document.getElementById("stopLossPct").value),
        max_holding_days: parseInt(document.getElementById("maxHoldingDays").value, 10),
        enable_regime_filter: document.getElementById("enableRegime").checked,
        enable_extreme_snapback: document.getElementById("enableExtreme").checked,
        enable_sma5_mean_exit: document.getElementById("enableSma5Exit").checked,
    };
}

function initEventListeners() {
    bindSlider("zPeriod", "zPeriodVal", v => `${v.toFixed(0)} 日`);
    bindSlider("zEntry", "zEntryVal", v => `≤ -${v.toFixed(2)}σ`);
    bindSlider("zExit", "zExitVal", v => `≥ +${v.toFixed(2)}σ`);
    bindSlider("takeProfitPct", "tpVal", v => `+${(v * 100).toFixed(1)}%`);
    bindSlider("stopLossPct", "slVal", v => `-${(v * 100).toFixed(1)}%`);
    bindSlider("maxHoldingDays", "maxDaysVal", v => v === 0 ? "关闭" : `${v.toFixed(0)} 天`);

    document.querySelectorAll(".tab-btn").forEach(btn => {
        btn.addEventListener("click", () => {
            document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
            document.querySelectorAll(".tab-content").forEach(c => c.classList.remove("active"));
            btn.classList.add("active");
            const targetId = btn.getAttribute("data-tab");
            const el = document.getElementById(targetId);
            if (el) {
                el.classList.add("active");
                setTimeout(() => {
                    if (targetId === "klineTab" && klineChart) klineChart.resize();
                    if (targetId === "equityTab" && equityChart) equityChart.resize();
                }, 50);
            }
        });
    });

    const form = document.getElementById("backtestForm");
    if (form) {
        form.addEventListener("submit", e => {
            e.preventDefault();
            runBacktest();
        });
    }

    const portfolioBtn = document.getElementById("runPortfolioBtn");
    if (portfolioBtn) {
        portfolioBtn.addEventListener("click", runPortfolioBacktest);
    }

    const syncBtn = document.getElementById("syncPaperConfigBtn");
    if (syncBtn) {
        syncBtn.addEventListener("click", async () => {
            const payload = getFormPayload();
            try {
                const res = await fetch("/api/paper/config", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                });
                const data = await res.json();
                if (data.success) showToast("已同步当前均值回归参数到 90万 模拟盘", "success");
                else showToast(data.message || "同步失败", "error");
            } catch (err) {
                showToast("网络请求失败: " + err.message, "error");
            }
        });
    }
}

async function runBacktest() {
    const submitBtn = document.getElementById("submitBtn");
    if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> 计算中...';
    }
    try {
        const res = await fetch("/api/backtest", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(getFormPayload()),
        });
        const data = await res.json();
        if (!data.success) {
            showToast(data.error || "回测失败", "error");
            return;
        }
        document.getElementById("currentStockName").textContent = data.stock_name || data.stock_code;
        updateMetricCards(data.metrics);
        renderKlineChart(data.chart_data, data.stock_name, data.stock_code);
        renderEquityChart(data.equity_data);
        renderTradesTable(data.trade_logs);
    } catch (err) {
        showToast("回测请求错误: " + err.message, "error");
    } finally {
        if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.innerHTML = '<i class="fa-solid fa-play"></i> 运行均值回归回测';
        }
    }
}

async function runPortfolioBacktest() {
    const btn = document.getElementById("runPortfolioBtn");
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> 批量回测 9 股中...';
    }
    try {
        const res = await fetch("/api/backtest/portfolio", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(getFormPayload()),
        });
        const data = await res.json();
        if (!data.success) {
            showToast(data.error || "组合回测失败", "error");
            return;
        }
        const s = data.summary;
        const pills = document.getElementById("portfolioSummaryPills");
        const retCls = s.portfolio_return_pct >= 0 ? "pnl-pos" : "pnl-neg";
        pills.innerHTML = `
            <span class="port-pill">总投入: ¥${s.total_initial.toLocaleString()}</span>
            <span class="port-pill">期末资产: ¥${s.total_final.toLocaleString()}</span>
            <span class="port-pill ${retCls}">组合收益: ${s.portfolio_return_pct >= 0 ? "+" : ""}${s.portfolio_return_pct.toFixed(2)}% (¥${s.total_pnl >= 0 ? "+" : ""}${s.total_pnl.toLocaleString()})</span>
            <span class="port-pill">等权基准: ${s.benchmark_return_pct >= 0 ? "+" : ""}${s.benchmark_return_pct.toFixed(2)}%</span>
        `;
        const tbody = document.getElementById("portfolioTableBody");
        tbody.innerHTML = data.rows.map(r => {
            const rc = r.total_return_pct >= 0 ? "pnl-pos" : "pnl-neg";
            const bc = r.benchmark_return_pct >= 0 ? "pnl-pos" : "pnl-neg";
            return `<tr>
                <td>${r.code}</td>
                <td>${r.name}</td>
                <td>${r.trading_days}</td>
                <td class="${rc}">${r.total_return_pct >= 0 ? "+" : ""}${r.total_return_pct.toFixed(2)}%</td>
                <td class="${bc}">${r.benchmark_return_pct >= 0 ? "+" : ""}${r.benchmark_return_pct.toFixed(2)}%</td>
                <td>${r.sharpe_ratio.toFixed(2)}</td>
                <td class="pnl-neg">-${r.max_drawdown_pct.toFixed(2)}%</td>
                <td>${r.total_trades}</td>
                <td>${r.win_rate_pct.toFixed(1)}%</td>
                <td>${r.profit_factor.toFixed(2)}</td>
                <td>${r.avg_holding_days.toFixed(1)}d</td>
                <td>¥${r.final_equity.toLocaleString()}</td>
            </tr>`;
        }).join("");
        showToast("9股均值回归组合回测完成", "success");
    } catch (err) {
        showToast("组合回测失败: " + err.message, "error");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="fa-solid fa-play"></i> 一键回测 9 股均值回归组合 (2021~今)';
        }
    }
}

function updateMetricCards(m) {
    if (!m) return;
    const setCls = (el, val) => {
        el.classList.remove("positive", "negative");
        if (val > 0) el.classList.add("positive");
        else if (val < 0) el.classList.add("negative");
    };
    const trEl = document.getElementById("valTotalReturn");
    trEl.textContent = `${m.total_return_pct >= 0 ? "+" : ""}${m.total_return_pct.toFixed(2)}%`;
    setCls(trEl, m.total_return_pct);
    document.getElementById("valBenchmarkReturn").textContent = `基准: ${m.benchmark_return_pct >= 0 ? "+" : ""}${m.benchmark_return_pct.toFixed(2)}%`;

    const cagrEl = document.getElementById("valCagr");
    cagrEl.textContent = `${m.cagr_pct >= 0 ? "+" : ""}${m.cagr_pct.toFixed(2)}%`;
    setCls(cagrEl, m.cagr_pct);
    document.getElementById("valExcessReturn").textContent = `超额 Alpha: ${m.excess_return_pct >= 0 ? "+" : ""}${m.excess_return_pct.toFixed(2)}%`;

    document.getElementById("valMaxDrawdown").textContent = `-${m.max_drawdown_pct.toFixed(2)}%`;
    document.getElementById("valCalmar").textContent = `卡玛比率: ${m.calmar_ratio.toFixed(2)}`;
    document.getElementById("valSharpe").textContent = m.sharpe_ratio.toFixed(2);
    document.getElementById("valSortino").textContent = `索提诺比率: ${m.sortino_ratio.toFixed(2)}`;
    document.getElementById("valWinRate").textContent = `${m.win_rate_pct.toFixed(1)}%`;
    document.getElementById("valWinLossRatio").textContent = `盈亏比: ${m.win_loss_ratio.toFixed(2)} | 获利因子: ${m.profit_factor.toFixed(2)}`;
    document.getElementById("valFinalEquity").textContent = `¥${m.final_equity.toLocaleString("zh-CN", { maximumFractionDigits: 0 })}`;
    document.getElementById("valTradeCount").textContent = `总交易: ${m.total_trades} 笔 (均持 ${m.avg_holding_days.toFixed(1)} 天 | 暴露 ${m.market_exposure_pct.toFixed(1)}%)`;
}

function renderKlineChart(chartData, stockName, stockCode) {
    if (!klineChart || !chartData) return;
    const dates = chartData.dates;
    const buyPoints = (chartData.buy_markers || []).map(b => ({
        name: "买入",
        coord: [b.date, b.price],
        value: `${b.mode} Z=${b.z}`,
        itemStyle: { color: "#ef4444" },
    }));
    const sellPoints = (chartData.sell_markers || []).map(s => ({
        name: "卖出",
        coord: [s.date, s.price],
        value: `${s.return_pct >= 0 ? "+" : ""}${s.return_pct}%`,
        itemStyle: { color: s.pnl >= 0 ? "#f59e0b" : "#10b981" },
    }));

    const option = {
        backgroundColor: "transparent",
        title: { text: `${stockName} (${stockCode}) — 布林通道 & 统计 Z-Score 均值回归`, left: 14, top: 8, textStyle: { fontSize: 13, color: "#cbd5e1" } },
        tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
        legend: { top: 8, right: 16, textStyle: { color: "#94a3b8", fontSize: 11 } },
        axisPointer: { link: [{ xAxisIndex: "all" }] },
        grid: [
            { left: 56, right: 24, top: 48, height: "46%" },
            { left: 56, right: 24, top: "61%", height: "12%" },
            { left: 56, right: 24, top: "78%", height: "16%" },
        ],
        xAxis: [
            { type: "category", data: dates, boundaryGap: false, axisLine: { lineStyle: { color: "#334155" } }, axisLabel: { show: false } },
            { type: "category", gridIndex: 1, data: dates, boundaryGap: false, axisLabel: { show: false } },
            { type: "category", gridIndex: 2, data: dates, boundaryGap: false, axisLabel: { color: "#94a3b8", fontSize: 10 } },
        ],
        yAxis: [
            { scale: true, splitLine: { lineStyle: { color: "rgba(148,163,184,0.08)" } }, axisLabel: { color: "#94a3b8" } },
            { scale: true, gridIndex: 1, splitNumber: 2, axisLabel: { show: false }, splitLine: { show: false } },
            { scale: true, gridIndex: 2, splitNumber: 3, axisLabel: { color: "#94a3b8", fontSize: 10 }, splitLine: { lineStyle: { color: "rgba(148,163,184,0.08)" } } },
        ],
        dataZoom: [
            { type: "inside", xAxisIndex: [0, 1, 2], start: Math.max(0, 100 - Math.min(100, Math.round(25000 / Math.max(dates.length, 1)))), end: 100 },
            { show: true, xAxisIndex: [0, 1, 2], type: "slider", bottom: 2, height: 16 },
        ],
        series: [
            {
                name: "K线",
                type: "candlestick",
                data: chartData.ohlc,
                itemStyle: { color: "#ef4444", color0: "#10b981", borderColor: "#ef4444", borderColor0: "#10b981" },
                markPoint: {
                    symbol: "pin",
                    symbolSize: 34,
                    label: { fontSize: 9, color: "#fff" },
                    data: [...buyPoints, ...sellPoints],
                },
            },
            { name: "SMA5", type: "line", data: chartData.sma_5, smooth: true, showSymbol: false, lineStyle: { width: 1.2, color: "#38bdf8" } },
            { name: "BB中轨(SMA20)", type: "line", data: chartData.bb_middle, smooth: true, showSymbol: false, lineStyle: { width: 1.3, color: "#f59e0b" } },
            { name: "BB上轨", type: "line", data: chartData.bb_upper, smooth: true, showSymbol: false, lineStyle: { width: 1, type: "dashed", color: "rgba(148,163,184,0.55)" } },
            { name: "BB下轨", type: "line", data: chartData.bb_lower, smooth: true, showSymbol: false, lineStyle: { width: 1, type: "dashed", color: "rgba(34,211,238,0.7)" } },
            { name: "SMA60", type: "line", data: chartData.sma_60, smooth: true, showSymbol: false, lineStyle: { width: 1.6, color: "#a855f7" } },
            { name: "成交量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: chartData.volumes, itemStyle: { color: "rgba(59,130,246,0.45)" } },
            {
                name: "Z-Score",
                type: "line",
                xAxisIndex: 2,
                yAxisIndex: 2,
                data: chartData.z_score,
                showSymbol: false,
                lineStyle: { width: 1.5, color: "#22d3ee" },
                markLine: {
                    symbol: "none",
                    label: { fontSize: 10, color: "#94a3b8" },
                    data: [
                        { yAxis: chartData.z_entry_neg, lineStyle: { color: "#ef4444", type: "dashed" } },
                        { yAxis: 0, lineStyle: { color: "#64748b", type: "dotted" } },
                        { yAxis: chartData.z_exit_pos, lineStyle: { color: "#10b981", type: "dashed" } },
                    ],
                },
            },
        ],
    };
    klineChart.setOption(option, true);
}

function renderEquityChart(eqData) {
    if (!equityChart || !eqData) return;
    equityChart.setOption({
        backgroundColor: "transparent",
        tooltip: { trigger: "axis" },
        legend: { top: 8, textStyle: { color: "#cbd5e1" } },
        grid: [
            { left: 64, right: 24, top: 48, height: "54%" },
            { left: 64, right: 24, top: "68%", height: "22%" },
        ],
        xAxis: [
            { type: "category", data: eqData.dates, axisLabel: { show: false } },
            { type: "category", gridIndex: 1, data: eqData.dates, axisLabel: { color: "#94a3b8", fontSize: 10 } },
        ],
        yAxis: [
            { scale: true, splitLine: { lineStyle: { color: "rgba(148,163,184,0.08)" } }, axisLabel: { color: "#94a3b8" } },
            { gridIndex: 1, max: 0, splitLine: { lineStyle: { color: "rgba(148,163,184,0.08)" } }, axisLabel: { color: "#94a3b8", formatter: "{value}%" } },
        ],
        series: [
            { name: "均值回归策略净值", type: "line", data: eqData.strategy, showSymbol: false, lineStyle: { width: 2.2, color: "#22d3ee" } },
            { name: "买入持有基准", type: "line", data: eqData.benchmark, showSymbol: false, lineStyle: { width: 1.5, type: "dashed", color: "#94a3b8" } },
            { name: "策略回撤 (%)", type: "line", xAxisIndex: 1, yAxisIndex: 1, data: eqData.drawdown, showSymbol: false, areaStyle: { color: "rgba(239,68,68,0.22)" }, lineStyle: { width: 1.2, color: "#ef4444" } },
        ],
    }, true);
}

function renderTradesTable(trades) {
    const tbody = document.getElementById("tradesTableBody");
    const badge = document.getElementById("tradesBadgeCount");
    if (badge) badge.textContent = trades ? trades.length : 0;
    if (!tbody) return;
    if (!trades || trades.length === 0) {
        tbody.innerHTML = '<tr><td colspan="14" class="empty-state">该参数组合在所选区间无成交记录。</td></tr>';
        return;
    }
    tbody.innerHTML = trades.map(t => {
        const cls = t.net_pnl >= 0 ? "pnl-pos" : "pnl-neg";
        const isStop = (t.exit_reason || "").includes("止损");
        return `<tr>
            <td>#${t.trade_id}</td>
            <td><span class="tag-reason">${t.entry_mode || "均值"}</span></td>
            <td>${t.entry_date}</td>
            <td>¥${t.entry_price.toFixed(2)}</td>
            <td>${t.entry_z >= 0 ? "+" : ""}${t.entry_z.toFixed(2)}</td>
            <td>${t.exit_date}</td>
            <td>¥${t.exit_price.toFixed(2)}</td>
            <td>${t.exit_z >= 0 ? "+" : ""}${t.exit_z.toFixed(2)}</td>
            <td>${t.shares}</td>
            <td>¥${t.fees.toFixed(2)}</td>
            <td class="${cls}">${t.net_pnl >= 0 ? "+" : ""}¥${t.net_pnl.toFixed(2)}</td>
            <td class="${cls}">${t.return_pct >= 0 ? "+" : ""}${t.return_pct.toFixed(2)}%</td>
            <td>${t.holding_days}d</td>
            <td><span class="tag-reason ${isStop ? "stop" : ""}">${t.exit_reason}</span></td>
        </tr>`;
    }).join("");
}

function initWatchlistHandlers() {
    const container = document.getElementById("watchlistContainer");
    const codeInput = document.getElementById("stockCode");
    const nameBadge = document.getElementById("currentStockName");

    const bindPills = () => {
        document.querySelectorAll(".watchlist-pill").forEach(pill => {
            const code = pill.getAttribute("data-code");
            const selBtn = pill.querySelector(".pill-select-btn");
            const delBtn = pill.querySelector(".pill-del-btn");
            if (selBtn) {
                selBtn.onclick = () => {
                    document.querySelectorAll(".watchlist-pill").forEach(p => p.classList.remove("active"));
                    pill.classList.add("active");
                    codeInput.value = code;
                    nameBadge.textContent = selBtn.querySelector(".name").textContent;
                    runBacktest();
                };
            }
            if (delBtn) {
                delBtn.onclick = async e => {
                    e.stopPropagation();
                    const res = await fetch("/api/watchlist/delete", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ code }),
                    });
                    const data = await res.json();
                    if (data.success) {
                        renderWatchlistPills(data.watchlist);
                        showToast(data.message, "success");
                    } else showToast(data.message, "error");
                };
            }
        });
    };

    const renderWatchlistPills = items => {
        const activeCode = codeInput.value.trim();
        container.innerHTML = items.map(item => `
            <div class="watchlist-pill ${item.code === activeCode ? "active" : ""}" data-code="${item.code}">
                <button class="pill-select-btn" type="button" title="${item.desc || item.name}">
                    <span class="code">${item.code}</span>
                    <span class="name">${item.name}</span>
                </button>
                <button class="pill-del-btn" type="button" title="移除 ${item.name}" data-code="${item.code}">
                    <i class="fa-solid fa-xmark"></i>
                </button>
            </div>
        `).join("");
        bindPills();
    };

    bindPills();

    const modal = document.getElementById("addStockModal");
    const mCode = document.getElementById("modalStockCode");
    const mName = document.getElementById("modalStockName");
    const mBadge = document.getElementById("modalResolvedBadge");

    document.getElementById("openAddModalBtn")?.addEventListener("click", () => { modal.style.display = "flex"; mCode.focus(); });
    document.getElementById("closeAddModalBtn")?.addEventListener("click", () => { modal.style.display = "none"; });
    document.getElementById("cancelAddModalBtn")?.addEventListener("click", () => { modal.style.display = "none"; });

    mCode?.addEventListener("input", async () => {
        const clean = mCode.value.replace(/\D/g, "");
        if (clean.length === 6) {
            const res = await fetch(`/api/stock/resolve?code=${clean}`);
            const data = await res.json();
            if (data.success) {
                mName.value = data.name;
                mBadge.textContent = data.name;
            }
        }
    });

    document.getElementById("addStockForm")?.addEventListener("submit", async e => {
        e.preventDefault();
        const res = await fetch("/api/watchlist/add", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                code: mCode.value.trim(),
                name: mName.value.trim(),
                desc: document.getElementById("modalStockDesc").value.trim(),
            }),
        });
        const data = await res.json();
        if (data.success) {
            renderWatchlistPills(data.watchlist);
            modal.style.display = "none";
            showToast(data.message, "success");
        } else showToast(data.message, "error");
    });

    document.getElementById("sidebarAddWatchlistBtn")?.addEventListener("click", async () => {
        const res = await fetch("/api/watchlist/add", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ code: codeInput.value.trim() }),
        });
        const data = await res.json();
        if (data.success) { renderWatchlistPills(data.watchlist); showToast(data.message, "success"); }
        else showToast(data.message, "error");
    });

    document.getElementById("sidebarRemoveWatchlistBtn")?.addEventListener("click", async () => {
        const res = await fetch("/api/watchlist/delete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ code: codeInput.value.trim() }),
        });
        const data = await res.json();
        if (data.success) { renderWatchlistPills(data.watchlist); showToast(data.message, "success"); }
        else showToast(data.message, "error");
    });

    document.getElementById("resetWatchlistBtn")?.addEventListener("click", async () => {
        const res = await fetch("/api/watchlist/reset", { method: "POST" });
        const data = await res.json();
        if (data.success) { renderWatchlistPills(data.watchlist); showToast(data.message, "success"); }
    });
}

function initPaperTradingHandlers() {
    document.getElementById("paperTabBtn")?.addEventListener("click", refreshPaperStatus);

    document.getElementById("paperScanNowBtn")?.addEventListener("click", async () => {
        const btn = document.getElementById("paperScanNowBtn");
        btn.disabled = true;
        btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> 扫描行情中...';
        try {
            const res = await fetch("/api/paper/scan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ allow_trade: true }) });
            const data = await res.json();
            if (data.success) {
                renderPaperState(data.portfolio, null, data.notifications);
                showToast(`盘中扫描完成，触发 ${data.executed_trades?.length || 0} 笔交易`, "success");
            } else showToast(data.message, "error");
        } finally {
            btn.disabled = false;
            btn.innerHTML = '<i class="fa-solid fa-radar"></i> 立即执行盘中扫描';
        }
    });

    document.getElementById("paperReportNowBtn")?.addEventListener("click", async () => {
        const btn = document.getElementById("paperReportNowBtn");
        btn.disabled = true;
        try {
            const res = await fetch("/api/paper/report", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ send_wechat: true }) });
            const data = await res.json();
            if (data.success) {
                renderPaperState(data.portfolio, null, data.notifications);
                showToast("已生成闭市持仓盈亏汇报表并尝试推送微信", "success");
            }
        } finally {
            btn.disabled = false;
        }
    });

    document.getElementById("paperResetBtn")?.addEventListener("click", async () => {
        if (!confirm("确定重置 90万 均值回归模拟盘吗？")) return;
        const res = await fetch("/api/paper/reset", { method: "POST" });
        const data = await res.json();
        if (data.success) {
            renderPaperState(data.portfolio, null, []);
            showToast(data.message, "success");
        }
    });

    document.getElementById("saveWechatBtn")?.addEventListener("click", async () => {
        const provider = document.getElementById("wechatProvider").value;
        const secret = document.getElementById("wechatSecretInput").value.trim();
        const payload = { provider, enabled: true };
        if (secret) {
            if (provider === "serverchan") payload.serverchan_key = secret;
            else if (provider === "pushplus") payload.pushplus_token = secret;
            else payload.wecom_webhook = secret;
        }
        const res = await fetch("/api/paper/wechat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
        const data = await res.json();
        if (data.success) {
            document.getElementById("wechatSecretInput").value = "";
            updateWechatPill(data.wechat);
            showToast("微信推送配置已保存", "success");
        }
    });

    document.getElementById("testWechatBtn")?.addEventListener("click", async () => {
        const res = await fetch("/api/paper/wechat/test", { method: "POST" });
        const data = await res.json();
        showToast(data.result?.detail || "已发送测试通知", data.result?.status === "sent" ? "success" : "info");
        refreshPaperStatus();
    });
}

async function refreshPaperStatus() {
    try {
        const res = await fetch("/api/paper/status");
        const data = await res.json();
        if (data.success) renderPaperState(data.portfolio, data.wechat, data.notifications);
    } catch (e) {
        console.error(e);
    }
}

function updateWechatPill(w) {
    if (!w) return;
    const pill = document.getElementById("wechatStatusPill");
    const prov = document.getElementById("wechatProvider");
    if (prov && w.provider) prov.value = w.provider;
    const ready = (w.provider === "serverchan" && w.has_serverchan_key)
        || (w.provider === "pushplus" && w.has_pushplus_token)
        || (w.provider === "wecom" && w.has_wecom_webhook);
    pill.textContent = ready ? "已配置 Key (就绪)" : "待配置 Key";
    pill.classList.toggle("ready", ready);
}

function renderStockBoardRows(p) {
    if (!p) return;
    const rows = p.accounts || [];
    const held = rows.filter(r => (r.shares_held || 0) > 0);
    const activeCode = (document.getElementById("stockCode")?.value || "").trim();

    const targetBox = document.getElementById("targetListContainer");
    if (targetBox) {
        if (rows.length === 0) {
            targetBox.innerHTML = '<span class="list-empty-hint">暂未生成中证800目标列表</span>';
        } else {
            targetBox.innerHTML = rows.map(r => {
                const z = Number(r.z_score || 0);
                return `
                    <div class="stock-row-pill target-pill ${r.code === activeCode ? "active" : ""}" data-code="${r.code}" data-name="${r.name}">
                        <button class="pill-select-btn" type="button" title="${(r.selection_reason || r.signal_status || r.name).replace(/"/g, '&quot;')}">
                            <span class="code">${r.code}</span>
                            <span class="name">${r.name}</span>
                            <span class="pill-score">Z${z >= 0 ? "+" : ""}${z.toFixed(2)}</span>
                        </button>
                    </div>
                `;
            }).join("");
        }
    }
    const targetMeta = document.getElementById("targetListMeta");
    if (targetMeta) {
        const startTag = p.start_trading_date ? ` · ${p.start_trading_date}起` : "";
        targetMeta.textContent = `中证800 · ${rows.length} 支${startTag}`;
    }

    const holdBox = document.getElementById("holdingsListContainer");
    if (holdBox) {
        if (held.length === 0) {
            holdBox.innerHTML = '<span class="list-empty-hint">暂无持仓（空仓待开盘 / 等待策略信号）</span>';
        } else {
            holdBox.innerHTML = held.map(r => {
                const pnl = Number(r.unrealized_pct || 0);
                const cls = pnl >= 0 ? "pos" : "neg";
                const sign = pnl >= 0 ? "+" : "";
                return `
                    <div class="stock-row-pill holding-pill ${cls} ${r.code === activeCode ? "active" : ""}" data-code="${r.code}" data-name="${r.name}">
                        <button class="pill-select-btn" type="button" title="持股 ${r.shares_held} 股 (可卖 ${r.shares_available}) | 成本 ¥${Number(r.entry_price || 0).toFixed(2)}">
                            <span class="code">${r.code}</span>
                            <span class="name">${r.name}</span>
                            <span class="pill-qty">${r.shares_held}股</span>
                            <span class="pill-pnl">${sign}${pnl.toFixed(2)}%</span>
                        </button>
                    </div>
                `;
            }).join("");
        }
    }
    const holdMeta = document.getElementById("holdingsListMeta");
    if (holdMeta) holdMeta.textContent = `${held.length} 支持仓`;
}

function bindStockBoardRowClicks() {
    ["targetListContainer", "holdingsListContainer"].forEach(id => {
        const box = document.getElementById(id);
        if (!box || box.dataset.bound) return;
        box.dataset.bound = "1";
        box.addEventListener("click", (e) => {
            const pill = e.target.closest(".stock-row-pill");
            if (!pill) return;
            const code = pill.getAttribute("data-code");
            const name = pill.getAttribute("data-name") || code;
            document.querySelectorAll(".watchlist-pill, .stock-row-pill").forEach(p => p.classList.remove("active"));
            pill.classList.add("active");
            const stockInput = document.getElementById("stockCode");
            const nameBadge = document.getElementById("currentStockName");
            if (stockInput && code) {
                stockInput.value = code;
                if (nameBadge) nameBadge.textContent = name;
                runBacktest();
            }
        });
    });
}
document.addEventListener("DOMContentLoaded", bindStockBoardRowClicks);

function renderPaperState(p, wechat, notifs) {
    if (wechat) updateWechatPill(wechat);
    if (!p) return;
    renderStockBoardRows(p);
    const s = p.summary;
    document.getElementById("paperInitialCap").textContent = `¥${s.total_initial.toLocaleString("zh-CN", { minimumFractionDigits: 2 })}`;
    document.getElementById("paperTotalEquity").textContent = `¥${s.total_equity.toLocaleString("zh-CN", { minimumFractionDigits: 2 })}`;
    const pnlEl = document.getElementById("paperTotalPnl");
    pnlEl.textContent = `${s.total_pnl >= 0 ? "+" : ""}¥${s.total_pnl.toLocaleString("zh-CN", { minimumFractionDigits: 2 })} (${s.total_return_pct >= 0 ? "+" : ""}${s.total_return_pct.toFixed(2)}%)`;
    pnlEl.className = `paper-stat-value ${s.total_pnl >= 0 ? "pnl-pos" : "pnl-neg"}`;
    document.getElementById("paperLastCheckText").textContent = `上次扫描：${p.scheduler?.last_hourly_check || "尚未扫描"}`;
    document.getElementById("paperSchedulerBadge").textContent = p.scheduler?.active
        ? (p.scheduler.in_trading_hours ? "交易时段监控中" : "休市中 (待开盘)")
        : "未启动";

    const tbody = document.getElementById("paperAccountsBody");
    tbody.innerHTML = p.accounts.map(r => {
        const pc = r.pct_change >= 0 ? "pnl-pos" : "pnl-neg";
        const ec = r.total_pnl >= 0 ? "pnl-pos" : "pnl-neg";
        return `<tr>
            <td>${r.code}</td>
            <td>${r.name}</td>
            <td>¥${Number(r.last_price || 0).toFixed(2)}</td>
            <td class="${pc}">${r.pct_change >= 0 ? "+" : ""}${Number(r.pct_change || 0).toFixed(2)}%</td>
            <td>${Number(r.z_score || 0).toFixed(2)} / ${Number(r.z_score_60m || 0).toFixed(2)}</td>
            <td>${Number(r.mr_score || 0).toFixed(0)}</td>
            <td>${r.signal_status}</td>
            <td>${r.shares_held} (${r.shares_available})</td>
            <td>${r.shares_held > 0 ? "¥" + Number(r.entry_price).toFixed(2) : "-"}</td>
            <td>¥${Number(r.cash).toLocaleString()}</td>
            <td>¥${Number(r.total_equity).toLocaleString()}</td>
            <td class="${ec}">${r.total_pnl >= 0 ? "+" : ""}¥${Number(r.total_pnl).toFixed(2)} (${r.total_return_pct >= 0 ? "+" : ""}${r.total_return_pct.toFixed(2)}%)</td>
        </tr>`;
    }).join("");

    const tList = document.getElementById("paperTradesList");
    if (p.trades && p.trades.length > 0) {
        tList.innerHTML = p.trades.slice(0, 30).map(t => `
            <div class="paper-log-item">
                <div class="meta"><span>${t.action} ${t.name}(${t.code})</span><span>${t.timestamp}</span></div>
                <div>价格 ¥${Number(t.price).toFixed(2)} × ${t.shares}股 | ${t.reason} ${t.action === "SELL" ? `| 净盈亏 ${t.net_pnl >= 0 ? "+" : ""}¥${t.net_pnl}` : ""}</div>
            </div>
        `).join("");
    } else {
        tList.innerHTML = '<div class="empty-state-mini">暂无模拟盘买卖成交记录。</div>';
    }

    const nList = document.getElementById("paperNotifList");
    if (notifs && notifs.length > 0) {
        nList.innerHTML = notifs.slice(0, 20).map(n => `
            <div class="paper-log-item">
                <div class="meta"><span>[${n.status}] ${n.title}</span><span>${n.timestamp}</span></div>
                <div>${n.detail}</div>
            </div>
        `).join("");
    } else {
        nList.innerHTML = '<div class="empty-state-mini">暂无通知记录。</div>';
    }
}
