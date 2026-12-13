# 股票分组扫描

更新：2026-12-07。把讨论过的股票按用途固定在 `config/stock_watch_groups.json`，用同一个脚本复算行情/业绩/分红，避免每次手工重拉、重算。

脚本：`scripts/scan_stock_groups.py`

## 1. 看已整理的分组

```bash
./.venv-linux/bin/python scripts/scan_stock_groups.py --no-network
```

默认输出：

- 全部分组：`data/strategy_review/stock_group_scan_<日期>.md`
- 单组/筛选：文件名追加 `_group_<组名>` 或 `_<screen>`，避免覆盖全量报告
- 加 `--json` 时同时输出 `.json`

当前分组：

| 分组 | 用途 |
|---|---|
| `steady_low_vol` | 低波业绩（中谷物流同类）：有利润、回撤小、跑赢指数，适合底仓+波段 |
| `high_dividend` | 高股息低波（东阿阿胶同类）：股息率 ≥4%，同时看波动和分红覆盖 |
| `steady_upstreak` | 连续阳线（伊利股份同类）：20 日上涨天数多、最长连阳 ≥4 |
| `bank_leaders` | 银行防御/强势：大行、优质股份行、强势城商行 |
| `bank_laggards` | 银行滞涨/下跌：本轮较弱的小行/城商行，只作超跌观察 |

只看某组：

```bash
./.venv-linux/bin/python scripts/scan_stock_groups.py --group high_dividend --no-network
./.venv-linux/bin/python scripts/scan_stock_groups.py --group steady_upstreak --group bank_laggards --no-network
```

## 2. 全市场按画像筛选

```bash
# 中谷物流同类：Q3 净利/营收正增长、低波、回撤小、有振幅
./.venv-linux/bin/python scripts/scan_stock_groups.py --screen steady --no-network --limit 30

# 东阿阿胶同类：高股息 + 低波 + 不追跌
./.venv-linux/bin/python scripts/scan_stock_groups.py --screen dividend --min-dy 4 --no-network

# 伊利股份同类：连续阳线 + 低波
./.venv-linux/bin/python scripts/scan_stock_groups.py --screen upstreak --min-streak 4 --no-network
```

默认剔除银行/保险/证券等金融股；要看金融股加 `--include-financial`。

常用参数：

| 参数 | 默认 | 说明 |
|---|---:|---|
| `--as-of` | 库内最新日 | 行情截止日 |
| `--report-date` | `20260930` | 业绩报告期 |
| `--dividend-year` | `2026` | 股息年度：上一年度 + 当年中期 |
| `--max-vol` | 35% | 60 日年化波动上限 |
| `--max-dd` | 12% | 距年内高点回撤上限 |
| `--min-amount-yi` | 1 亿 | 20 日日均成交额下限 |
| `--min-amp` | 2.5% | 20 日平均振幅下限 |
| `--min-dy` | 4% | 股息率下限 |
| `--min-up20` | 12 | 20 日上涨天数下限 |
| `--min-streak` | 4 | 最长连阳下限 |
| `--limit` | 0 | 每组/筛选最多显示多少只，0=全部 |
| `--no-network` | 关 | 只用缓存，不请求外部接口 |
| `--refresh` | 关 | 强制刷新业绩/分红缓存 |

## 3. 数据口径

- **行情**：本地 `data/stock_analysis.db`，按最后交易日；`--as-of` 可指定。
- **业绩**：`stock_yjbb_em`，默认 2026Q3；复用 `data/cache/earnings_divergence/yjbb_20260930.csv`。
- **分红**：`stock_fhps_em` 的上一年度 + 当年中期，缓存到 `data/cache/stock_groups/`；股息率 = 每股现金分红 / 最新价，**未扣红利税**。
- **本轮起点**：默认取沪深300 当年最高收盘日（当前 2026-06-22）；可用 `--cycle-start` 覆盖。
- **低波/回撤**：60 日年化波动、距当年高点回撤；不是未来风险预测。
- **连续阳线**：20 日上涨天数、最长连阳；本质是动量，不是“便宜”。
- **行情异常**：本地库出现周末行/近似直线的代码会标 `local_data_suspect`，不参与筛选，指标留空。

## 4. 使用边界

- 这是观察/复盘工具，不是买卖信号；分组里的股票不代表推荐。
- 低波股票通常不适合每天高频 T；有振幅的标的也只适合“底仓 + 波段”。
- 高股息要看分红覆盖：TTM 股息率可能包含年度+中期两次分红，不能简单年化。
- 连续阳线是趋势加速信号，追高与回撤风险同时存在。
- 业绩、分红、行情都可能因数据源延迟/口径变化而变；重要结论回到原始公告核对。
