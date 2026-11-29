# 龙头判断、候选与快照

状态：已冻结为每日策略，保留催化参考与手工研究能力；不因合并文档而恢复。2026-11-29 合并候选扫描、快照说明。

## 1. 判断什么

寻找高辨识度、逻辑共识与资金承接较强的核心，而不是简单按涨幅找龙头。
固定排序优先级：**辨识度 > 板块地位 > 相对强度 > 流动性 > 催化 > 其它**。
小成交、弱逻辑映射、边缘跟风，即使涨幅高也不等同核心。

实现为 `DragonHeadAnalysisService`，Agent 工具 `analyze_dragon_head`；类型包含 `hybrid_leader / logic_leader / capital_leader / pseudo_leader`。
输出 `leader_probability`、类型、辨识度 / 逻辑共识 / 资金共识 / 板块地位 / 相对强度 / 流动性 / 催化分、`factor_breakdown` 与 `ranking_tuple`。
这些概率和分数是规则判断，不是经校准的上涨概率。

## 2. 候选扫描

`scripts/select_dragon_head_candidates.py` 默认快扫：先复用行情、板块、日线，只对更像候选的股票补主营与催化。
默认保留 `leader_probability >= medium` 且属于前三种龙头类型，不收 `pseudo_leader`。

```bash
python scripts/select_dragon_head_candidates.py --limit 100
```

需要完整证据时才加 `--full-analysis --enable-news-search`；`--minimum-probability low --include-pseudo-leaders` 仅放宽人工观察，不是默认口径。
输出 `data/dragon_head_candidates/dragon_head_candidates.{csv,txt,md}` 及 A 股样本列表。

## 3. 快照与历史

`scripts/collect_dragon_head_snapshots.py` 写现有 `kline_signal_snapshot`，类型 `dragon_head_candidate`。
可用 `--snapshot-date YYYY-MM-DD` 指定记录日；这并不自动使在线取数成为历史 PIT 数据，回放需另核数据可得时点。
`metrics_payload` 保存上述分数、排序与因子；`history_payload` 保存前次日期、间隔与历史次数。

代码保留 `/signals` 查询能力，但冻结后的页面可见性和命中仍受现行 profile / catalog 约束。连续命中不是多次独立成功，不据此给交易权限。
