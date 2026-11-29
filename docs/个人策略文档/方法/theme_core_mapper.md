# 题材核心映射、扫描与快照

状态：已冻结为每日策略；仅保留专题研究说明，不恢复调度或页面。2026-11-29 合并候选、板块扫描和快照三篇。

## 1. 三层身份

| 字段 | 意义 |
| --- | --- |
| `theme_key` | 大主题，如光通信 |
| `subtheme_key` | 真正的驱动子主题，如预制棒材料、光模块 / CPO |
| `stock_role` | 源头 / 制造 / 景气核心 / 渠道受益、下游成本承压或概念代理 |

同在光通信不代表同条利润逻辑。`subtheme_core_probability` 判断真子主题里的核心度，比宽泛的 `theme_core_probability` 更具体；`core_driver_type` 区分涨价传导、子主题景气、库存重估、成本压力或代理。
`is_direct_beneficiary` 不能只靠概念标签认定。映射当前依赖已配置的 `optical_fiber / memory / hard_disk / copper` 等方向，不是通用行业知识库，也不是涨跌预测。

## 2. 扫描入口

| 要做什么 | 脚本 | 默认产物目录 |
| --- | --- | --- |
| 一批股票按主题 / 子主题分组 | `scripts/select_theme_core_candidates.py` | `data/theme_core_candidates/` |
| 已知板块内拆子主题、找核心 | `scripts/select_board_theme_core_candidates.py` | `data/board_theme_core_candidates/` |
| 保存板块成分与核心候选的日期快照 | `scripts/collect_board_theme_core_snapshots.py` | `data/board_theme_core_snapshots/<snapshot_date>/<board_name>/` |

手工示例（会取数、写文件）：

```bash
python scripts/select_theme_core_candidates.py --commodity-hint optical_fiber --limit 100 --top-per-subtheme 2
python scripts/select_board_theme_core_candidates.py --board-name CPO --board-type concept --commodity-hint optical_fiber --top-per-subtheme 2
```

输出重点为三层身份、驱动类型、两层核心概率、龙头类型 / 概率；板块扫描同时保留成分股列表，不能只看最后两只候选。
涨价传导回答利润方向，龙头判断回答资金核心，两者不因同一票命中就构成独立的多份证据。

## 3. 快照边界

快照脚本可传 `--snapshot-date YYYY-MM-DD`；日期只标明存档，不保证历史 PIT。
产物包括成分 CSV、候选 CSV / TXT / MD 及 `snapshot_manifest.json`，记录板块名 / 类型、商品提示、日期、股票池与入选数量。
此链路以文件快照为主，不等于已接数据库或研究案。代码保留 `BOARD_THEME_CORE_SNAPSHOT_ENABLED` 与 `BOARD_THEME_CORE_SNAPSHOT_TARGETS_JSON` 接口，本次不修改或指导开启。
