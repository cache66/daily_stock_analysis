# 涨价传导判断、候选与快照

状态：已冻结为每日策略；保留产业研究方法，不恢复自动选股。2026-11-29 合并受益扫描与快照说明，删版本施工流水。

## 1. 判断顺序

1. **事件**：品类、日期、来源、持续性；旧闻、转述和无日期传闻降低置信度。
2. **敞口**：主营收入与商品的真实关联，区分上游 / 中游 / 下游 / 分销 / 弱代理。
3. **传导**：议价、合同、库存、供给约束与成本压力；涨价不必然增加利润。
4. **兑现**：订单、营收、利润、现金流和毛利的披露。没有财报支撑只能称预期释放。
5. **技术**：只辅助资金认可与时点，不替代利润链论证。

v1 人工 / prompt 评分框架为事件25、位置25、传导25、经营验证15、技术10；80/65/50 分用于分层解释，**不是当前结构化服务的全部算法或交易门槛**。

## 2. 已有实现与纠错

`CommodityPassThroughService` 与 Agent 工具 `analyze_commodity_pass_through` 提供结构化判断。
映射与正反样例在 `config/commodity_pass_through/{optical_fiber,memory,hard_disk,copper}.json`，不在本文维护第二份全量公司表。

- 光纤材料 / 光缆与光模块 / CPO 不是同一涨价链。
- 存储设计 / 模组 / 授权分销与被动采购的整机厂分开。
- 企业存储 / 渠道库存与监控需求或系统集成分开；A 股可能没有纯正敞口。
- 同时输出 `theme_key / subtheme_key / stock_role`。规则命中只提供映射线索，不能补猜主营占比、库存或利润弹性。
- `combo_reinforcement_score` / `factor_breakdown.combo_reinforcement` 显式记录涨价映射、强逻辑、资金集中叠加；不把它当独立验证或胜率。

## 3. 批量候选

`scripts/select_commodity_beneficiaries.py` 默认扫描 `optical_fiber,memory,hard_disk`，不默认开新闻搜索。
默认保留兑现概率至少 medium、`upstream/midstream`、`direct_beneficiary`，排除精确命中反例的公司。
`--include-distribution` 可放宽渠道 / 间接受益；`--include-counterexamples` 保留反例观察，均不等于默认推荐。

```bash
python scripts/select_commodity_beneficiaries.py --commodities optical_fiber --limit 100
```

输出 `data/commodity_beneficiaries/` 各专题 CSV / TXT / MD 与样本列表。
关键字段：`commodity_key,subtheme_key,chain_role,pass_through_direction,earnings_validation_status,earnings_release_probability,directness,matched_example_bucket`。

## 4. 快照与限制

`scripts/collect_commodity_beneficiary_snapshots.py` 将候选写到 `kline_signal_snapshot`，类型 `commodity_beneficiary__<commodity_key>`。

```bash
python scripts/collect_commodity_beneficiary_snapshots.py --commodities optical_fiber --skip-db-persist
```

`--skip-db-persist` 仅不写数据库，仍取数和导出文件；指定历史 `--snapshot-date` 不保证 PIT。
`criteria_payload` 存专题、概率和放宽项；`metrics_payload` 存角色、方向、兑现状态与分数；`cause_payload` 存理由；`history_payload` 存历史次数与日期。
新闻质量、收入纯度、库存结构和传导弹性仍是限制；小型规则表不是完整产业数据库。不得将手工落库理解为恢复每日策略或已通过收益验证。
