# 业绩事件：字段、评分与放行契约

2026-11-29 合并原质量子评分说明；按当前代码纠正旧“55分直通、35分任一确认”的过时表述。未改算法、阈值或配置。

## 1. 实现入口

- 扫描、打分与去重：`scripts/select_earnings_surprise_candidates.py`。
- 查询抽取：`src/services/signal_snapshot_service.py`；API：`api/v1/schemas/signals.py`；Web 类型：`apps/dsa-web/src/types/signals.ts`。
- 确定性回归：`tests/test_earnings_surprise_signal_flow.py`。参数预设在扫描脚本，不另建注册中心。

输入为 `growth`、`earnings` 中预告 / 快报 / 财报及多季度序列、质量画像；事件日期、价格反应、行业确认与资金画像来自现有链路。`earnings_quality` 是子评分与确认依据，不是另一条独立选股线。

## 2. 混合评分

单项为 `clamp(raw_score,0,raw_max)/raw_max*weight`；缺单项得0只描述评分算法，不把原始缺数认作真实零值。加权合计扣风险后限制在0～100。

| 因子 key | 原始满分 | 权重 |
| --- | --- | --- |
| event_surprise | 20 | 24 |
| growth_continuity | 35 | 26 |
| profit_quality | 25 | 22 |
| profitability | 20 | 14 |
| disclosure_signal | 20 | 8 |
| cycle_phase | 10 | 10 |
| event_freshness | 10 | 10 |
| event_reaction | 10 | 6 |
| persistent_quality | 20 | 6 |
| surprise_history | 12 | 6 |
| industry_confirmation | 10 | 4 |

`quarterly_continuity` 原始满分15，只作诊断，不另加权。**权重合计136，代码最终截到100，不应宣称为权重总和100的模型。**
周期分：再加速10、扩张9、恢复7、成熟6、混合4、不可用3、下行0、其它4。
新鲜度按事件间隔≤7/15/30/60/120天分别10/9/8/6/4分，更旧或未知2分。
风险严重 / 中等 / 轻度分别扣12/5/2分，上限30。
分数标签≥75 strong、≥60 qualified、≥35 watch，否则 weak；**标签不等于 gate**。

## 3. 确认与拦截顺序

确认输入：
- `positive_text_signal`：正向文本；负向文本优先拦截。
- `growth_signal`：所有已启用增长阈值满足；ROE等关闭项不强制。
- `earnings_quality_signal`：质量 verdict 为 good/strong，或质量分≥65。

顺序如下：
1. 负向文本 → `blocked_negative_text`。
2. 若配置要求文本 / 增长而缺失 → `blocked_missing_positive_text / blocked_missing_growth_thresholds`。
3. 硬质量风险 → `blocked_quality_risk`：下行周期且无文本 / 增长确认；或现金流非正、净利同比缺失或非正且无正向文本。
4. 达直通线且 strict/balanced 质量底板不足 → `blocked_direct_quality_floor`，不能回落到观察通道绕过。
5. 否则：达到直通线且底板通过，或达到观察线且观察确认通过。
6. 通过后按 `event_key` 检查冷却；期内重复拦截，期外可记 `passed_duplicate_event_after_cooldown`，仍不算新独立事件。

直通底板（strict/balanced）为质量信号，或质量分≥50且 `cycle_phase in {recovering,reaccelerating,expanding,neutral}`；relaxed 不要求。
观察确认在 strict/balanced 为 `earnings_quality_signal or (positive_text_signal and growth_signal)`；relaxed 为三种确认任一成立。具体值允许显式 CLI 覆写，不能用旧手册替代当前 criteria。
缺观察质量确认 / 低分 / 无任何确认，分别保留对应 gate 原因，不统一抹成“未命中”。

## 4. 快照中的最小排查字段

| 组 | 关键字段 |
| --- | --- |
| 结果 | `earnings_strategy_score / label / gate_status`，分项 `factor_breakdown` |
| 质量 | `earnings_quality_signal / score / verdict / cycle_phase` 与风险标记 |
| 事件 | `event_key`、报告期、各类真实公告日期、重复标记 / 前次日期 / 间隔 |
| 新鲜度与反应 | `earnings_event_freshness_score`、事件后1/3日收益、反应标签 |
| 连续性 | `earnings_surprise_history_score`、正向季度数量 / 比例 / 连续数、财务序列质量 |
| 补充证据 | `quality_overlay_* / industry_strength_*`、行业确认与原始理由 |

兼容 `signal_score` 不是主排序分。完整新增字段以查询抽取、API和客户端类型为准，本文不维护第三份字段全集。

`report_date` 与 announcement date 各有含义；代码在缺公告日时的回退不能证明历史可得性。指定快照日、历史去重或带时间字段均不自动构成 PIT；样本需另核公开时间、去重范围、成本与可交易性。
