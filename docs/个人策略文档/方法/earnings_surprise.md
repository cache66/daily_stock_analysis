# 业绩事件：使用与判读

2026-11-29 合并判读手册。定位：业绩强势代理候选，用于留样、排序和复盘；不是严格卖方一致预期差模型，也不是买入指令。当前默认运行，收益仍待验证。

## 1. 一条信号先看什么

先读 `earnings_strategy_gate_status`（是否放行、为何拦截），再看总分、质量 / 周期、事件日期与理由。`strong/qualified/watch/weak` 只是分数标签，不是放行结果。

| 情形 | 怎么处理 |
| --- | --- |
| `passed_strategy_score` | 分数及适用质量底板通过，仍需核事件身份、价格位置与风险 |
| `passed_watch_with_confirmation` | 观察区间且有相应确认，不等于高质量或可直接成交 |
| `blocked_negative_text` / `blocked_quality_risk` | 先读负向事实与硬风险，不用高分抵消 |
| `blocked_direct_quality_floor` | 总分到直通线但质量底板不足，不能写成“55分直接过” |
| `blocked_duplicate_event` | 同事件冷却期内重复，不是新的业绩催化 |
| 低分、缺确认或缺数据 | 按原拦截理由保留，不能补猜公告或把缺数当零 |

不把多天入选、预告 / 快报 / 正式报告机械当独立成功事件。分数是候选强弱，不是未来收益概率。

## 2. 运行预设

日常 bundle / profile 使用 `balanced + low + latest_report_period`，最近事件7天、1 worker、资金画像 TTL 86400 秒；独立脚本默认深度 `high`、事件范围 `lookback`，两者不要混写。

| 档位 | 营收同比 | 净利同比 | ROE | 直通 / 观察分 |
| --- | --- | --- | --- | --- |
| strict | 15 | 30 | 8 | 60 / 45 |
| balanced | 10 | 20 | 不启用 | 55 / 35 |
| relaxed | 5 | 10 | 不启用 | 45 / 28 |

上表是已启用增长阈值的参数，不表示所有档位都强制同时满足增长；是否要求文本、增长看对应 preset / CLI。
**strict / balanced：**直通还需质量信号，或质量分≥50且周期处于恢复 / 再加速 / 扩张 / 中性；观察区确认是“质量信号 **或** 正向文本且增长同时成立”。relaxed 观察区用任一确认，不要求该直通质量底板。
这些是代码现状的说明，不在本轮调整门槛。精确字段、权重与拦截顺序查 [技术说明](earnings_strategy_breakdown.md)。

## 3. 按需运行

从仓库根目录执行，`<交易日>` 换成实际日期；会抓数、导出并默认落库，`--skip-db-persist` 才跳过写库：

```bash
python scripts/select_earnings_surprise_candidates.py --snapshot-date <交易日> --strategy-profile balanced --scan-depth low --recent-event-scope latest_report_period --recent-event-max-age-days 7
```

`--disable-event-dedupe` 会关闭默认事件去重，仅研究时明确决定后使用。指定历史日期不等于输入为当时可得数据。
日常链路入口为 `scripts/run_fast_review_bundle.py`，启停仍由 `config/local_strategy_profile.json` 维护，本文不额外设置运行开关。

## 4. 复盘边界

- 核事件后1日 / 3日反应、多季度增长与 surprise 连续性、质量和行业确认；单季低基数暴增不能替代质量。
- 财报期末日不是公告日；没有真实公开时点，不当作干净的 PIT / 前向事件。
- 和趋势、题材交叉只能补证据，不重复记样本，也不自动提高仓位。
- 评估复用现有信号评估工具，写清规则版本、时间、成本和可交易性；历史回放不补成真实前向。
