# 板块扫描与辨识度排序

状态：已冻结为每日策略；本页只保留专题方法、手工复现入口与数据限制，不授权恢复调度或首页展示。2026-11-29 合并原辨识度排序说明。

## 1. 方法与输入

`board_cycle_scan` 对指定板块的成分股扫描，不是全市场自动发现板块：

- 板块分数：`breadth_score + leadership_score + earnings_support_score + structure_score`，标签为 `strengthening / watch / idle`。
- 个股角色：`leader / earnings_supported / watch`；龙头需逻辑匹配与正向业绩支撑，不仅是涨幅领先。
- 多板块归属保留 `related_boards`，另给 `primary_board` 与理由，避免候选重复膨胀。
- **成分股取数失败产生的 `idle`、0 成分、空候选不是市场事实**，先读 warning。

入口：`scripts/select_board_cycle_candidates.py`；实现：`src/services/board_cycle_scan_service.py`。
本地 CSV 至少含 `board_name,code,name`；可选 `board_type,logic_keywords,leader_candidates,belong_boards`，以及营收 / 净利同比、报告日、质量结论 / 分数、周期阶段。已提供的可选基本面列可本地覆写，减少远端取数。

## 2. 成分维护与复现

- 显式 `--board-universe-file` 指定本地成分；未指定时优先复用官方 seed `data/board_cycle_scan_seed/board_universe.csv`，并记录 `board_universe_file_mode=official_seed`。
- `--use-local-cache --board-universe-cache-dir` 允许远端为空 / 失败后回退本地成分 CSV；检查来源和日期，不把旧缓存当实时。
- `scripts/generate_board_universe_template.py` 生成模板；失败板块留 `needs_manual_fill` 占位，不代表已取到成分。
- `scripts/import_board_universe_seed.py` 导入人工成分；同目录 meta 记录来源、导入时间、有效期、行数与板块数。
- 板块池刷新工具 `scripts/refresh_board_concept_pool.py` 输出 `data/board_concept_pool/board_concept_pool.csv` 及元信息；扫描结果不能反向当作自动板块发现。

以下命令会取数并写产物，只有决定手工研究时才运行：

```bash
python scripts/select_board_cycle_candidates.py --boards 锂矿,猪肉 --board-type concept --board-universe-file <成分CSV> --output-dir <输出目录>
```

默认目录 `data/board_cycle_scan/`：`board_summary.*`、`board_stock_candidates.*`、`run_summary.txt`；重点看板块分数 / 标签、龙头及业绩支撑数量、个股角色 / 排名 / 入选理由。
变化产物为 `board_change_summary.*`、`board_tracking_history.csv`。先对比同目录旧结果，否则找同级最近且板块有交集的结果；无基线记首次运行。标签、龙头、业绩支撑数变化或分差绝对值 ≥2 触发更新，**更新不等于策略有效**。

## 3. 基于已有快照的板块 TopN

`scripts/collect_board_recognizability_rankings.py` 不重新扫描全市场；默认读取最新 `hundred_day_high`，板块内取前 3。
优先用结构化龙头 / 辨识度 / 逻辑 / 资金 / 相对强度等字段；缺失时用历史命中、连续性、市值、近期新高等强势特征回退，不冒充完整龙头分析。

```bash
python scripts/collect_board_recognizability_rankings.py --source-signal-type hundred_day_high --top-n 3 --skip-db-persist
```

输出 `data/board_recognizability_rankings/<snapshot_date>/board_recognizability_topn.{csv,txt,md}`。
不带 `--skip-db-persist` 会写 `kline_signal_snapshot`，类型为 `board_recognizability__<safe_name>_<hash>`；附板块排名 / 候选数、来源类型 / 日期、归因和历史出现次数。同股多板块靠独立类型避免唯一键冲突。

旧 `BOARD_RECOGNIZABILITY_SNAPSHOT_*` 配置与查询能力保留在代码；本页不再给开启 schedule 的教程。手工快照不自动回到每日主链路。
