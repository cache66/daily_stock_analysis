# 兼容入口：个人策略修改记录

这个旧路径只为兼容仓库内已有引用保留。

最新设计修订见[个人策略修改记录](./个人策略文档/个人策略修改记录.md)“2026-11-22（B0 口径复审：一致性快照、关联质量与限定范围的 B1 准入，仅文档）”：在原方案补快照/全量 SQL、关联人工标定与统计口径、字段双分母、预算测量、回执载体及无人复核默认处置；[主方案 §8.4](./个人策略文档/个人投研工作台重构方案.md#84-b0-可执行验收清单本轮只定义未执行)区分 B0 取证/定合同与 B1 实现验收，按限定范围使用合取式开工条件。正式 B0 尚未执行，预算/阈值仍待实测评审；不改代码、生产/冻结或资金权限。完整范围、验证及增量回退只在修改记录维护，此前评审收敛及真实实施证据保留。

历史实现修复见[个人策略修改记录](./个人策略文档/个人策略修改记录.md)“2026-11-09（工作台复审：批次准入、证据版本与交易日测量）”：完成批次与版本贯通导入，公开时间未知留空，交易日检查点、行情修订与原子关闭补回归。具体实施范围以该次记录为准，不代表当前合同或策略收益已验收。

当前个人策略修改记录请改看：

- [`docs/个人策略文档/个人策略修改记录.md`](./个人策略文档/个人策略修改记录.md)

历史方案修订见该记录“2026-11-08（生产编排复审：时区、完成证据与健康边界）”：核对五条既有 cron、11-06 日志/审计和 screening UTC 字段，补现有编排登记、按完成证据读取及跨时区语义；保留 matrix 后处理失败/筛选降级限制。此前“扩展接入设计与三层方案评审收敛”“三层投研重构：策略执行地图与主工程复用”等记录继续作为历史过程；业务设计已在 11-22 主方案继续修订（待评审），既有启停与权限仍按原真源，历史状态不代表现阶段实现验收。

2026-11-07 的资格分离、描述状态边界、规则登记与阳光电源选举事件核验，见该记录“第四轮：资格分离与纵向事件核验”条目；此前见“分层落地与首批 L0”“口径复审与数据可行性”“评审补充”“架构修订”条目。本文件继续只作兼容导航，不另维护一份变更记录。

## 2026-11-11 炸板窗口口径更正（first_seal 缺失 → 56% 假值）

- 文件：`src/services/break_window_service.py`（重写，SCHEMA=2）、`src/services/broken_followup_service.py`、
  `src/services/broken_score.py`、`apps/dsa-web/src/pages/WorkbenchPage.tsx`、`apps/dsa-web/src/api/workbench.ts`、
  `tests/test_break_window.py`、`tests/test_broken_score.py`
- 根因：`broken_followup_service` 调用 `analyze_break_window` 时未传 `first_seal`；
  `seal_time_str(None)` 返回 `09:30:00`；且原指标是「开板至收盘累计成交占比」。
- 处置：改「炸板瞬间 5 分钟」为 `moment_ratio`；`open_ratio` 仅参考；分档净额限定在开板后；
  打分新增 30/40/45/50 封顶硬规则；占比特征系数置 0 待重拟合；缓存 schema 升级。
- 命令：`pytest tests/test_break_window.py tests/test_broken_score.py tests/test_broken_followup.py`
  → 全部通过；`npm run lint && npm run build` → 通过；`curl /api/v1/workbench/broken-followup?...&refresh=true`
  验证 8 只 11-11 炸板全部 ≤39 分（不跟）。


## 2026-11-23 工作台全量显示股票名称

- 文件：`src/services/stock_name_index.py`（新增）、`scripts/scan_triggers.py`、
  `api/v1/endpoints/workbench.py`、`apps/dsa-web/src/api/workbench.ts`、
  `apps/dsa-web/src/pages/WorkbenchPage.tsx`、`tests/test_stock_name_index.py`（新增）
- 动因：界面只有 6 位代码，用户无法判断「这只票是什么」；触发清单/待办/观察/
  账本明细/长线变化都要能一眼认出标的。
- 处置：新增名称索引（AkShare `data/cache/akshare_name_map.json` 反查 +
  龙虎榜 events 兜底，TTL 600s）；扫描脚本每条信号写 `name`；
  各读层（`_aggregate_cases` / `_compact` / `_research_observe` / `_breakout_confirm`）
  统一 `attach_names`，已存在的非空 name 不覆盖；前端 7 处列表补渲染。
- 验证：`pytest tests/test_stock_name_index.py` 2 passed；`flake8 --select=E9,F63,F7,F82` 0；
  `npx tsc --noEmit` / `npm run lint` / `npm run build` 通过；
  `/api/v1/workbench/home?refresh=true` 实测 超跌 100/100、横盘 78/78、走强 58/58、
  待确认 100/100 全部带名称；页面 ⑧⑨⑩ 与账本明细实测显示「代码 + 名称」。

## 2026-11-23 超跌口径改「10 日级」两类（用户口径修正）

- 文件：`config/triggers.json`、`scripts/scan_triggers.py`、`src/services/market_cap.py`（新增）、
  `scripts/fetch_market_cap.py`（新增）、`scripts/run_workbench_postprocess.sh`、`.env.example`、
  `api/v1/endpoints/workbench.py`、`apps/dsa-web/src/{api/workbench.ts,pages/WorkbenchPage.tsx}`、
  `tests/test_scan_triggers.py`、`tests/test_workbench_trigger_scan.py`
- 用户原话：40 日超跌统计出来非常多、没用；要的是「短期大涨→快速大跌→小红/小跌止跌」这种（如莱美药业），
  且「盘子不能大、不能是机构股，不然反弹不动」。
- 处置：下线 `oversold`/`oversold_watch`（近 60 日回撤，11-23 刷出 1,385 只），改为
  `crash_stall`（急涨急跌止跌，7 只）+ `slide_stall`（长跌跌不动，11 只）；两类都要求
  流通市值 ≤120/150 亿、20 日均换手 ≥3%/2%、排除 ST，缺市值快照整类跳过。
  新增新浪流通市值快照抓取与夜间 `market_cap` 步骤。
- 验证：`pytest tests/test_scan_triggers.py tests/test_workbench_trigger_scan.py` 22 passed；
  `flake8 --select=E9,F63,F7,F82` 0；`tsc --noEmit` / `npm run lint` / `npm run build` 通过；
  真实 `scan()` 回放 29 个交易日：`crash_stall` 215 个信号，次日 ≥9% 7.9%（基准 1.8%），
  `slide_stall` 213 个，T+3 +1.12%/胜率 61%（基准 -1.43%）；11-20 的 11 个 `crash_stall`
  次日 8 只 ≥9%（含莱美药业 +20.05%）。

## 2026-11-24 超跌 + 龙虎榜资金 + 事件型下跌排除

- 文件：`config/triggers.json`、`scripts/scan_triggers.py`、
  `apps/dsa-web/src/{api/workbench.ts,pages/WorkbenchPage.tsx}`、`tests/test_scan_triggers.py`
- 用户口径：凡拓数创/东方海洋/襄阳轴承的例子是「涨多 → 急跌 → 资金（量化）在买 → 企稳反弹」，
  要把龙虎榜当作与超跌交叉的第二策略；但公司负面导致的下跌（高管被抓/造假/丢大客户）不博反弹，
  反例=闻泰科技、华达科技。
- 处置：新增 `flow_dip`（资金逆势接观察池）、`_flow_tag`（超跌项「×资金」交叉）、
  `load_lhb_flow`（events 去重 + seats 机构专用）、`detect_event_risk`（连续跌停/一字跌停）、
  `detect_news_risk`（本地个股新闻关键词）；UI 新增分组与标记，`limitations` 明确 flow_dip 不是买点。
- 验证：57 passed；flake8 0；tsc/lint/build 通过；回放 14 个交易日：flow_dip 次日 -3.5%（观察池），
  crash_stall+×资金 次日 +2.61%；案例 凡拓/襄阳/东方海洋命中、华达被事件防护排除、龙版因净流出不列。
