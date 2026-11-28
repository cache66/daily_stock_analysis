# 开源股票工程增量调研（2026-11-22）：数据、策略定位、算法取舍、AI 风控

> **适用范围说明（本轮收敛）**：本页保留既有开源候选与调查线索，不是现行施工表或选型承诺；旧章节的 P0～P3、统一因子化/先收敛再闭环等建议不再支配整体方向。后续唯一方案见[个人投研工作台重构方案](../../实现/个人投研工作台重构方案.md)，评价能力见[量化验证子系统](quant-research-architecture.md)。本轮未重新联网核验星数、维护状态、授权或兼容性，真正接入前须针对所选能力复核。

## 1. 这份文档解决什么问题

`docs/architecture/` 下已有一批单仓库深挖（OpenBB / Qlib / QUANTAXIS / RQAlpha / vn.py / WonderTrader / RD-Agent / FinGenius / TradingAgents-CN / myhhub-stock / ai-hedge-fund）与两份汇总（`external-capability-map-for-local-strategies.md`、`external-capability-integration-decision.md`），结论是「不整体替换，按层借力」。

本次不再复述那些大项目，而是回答四个更具体、也更现实的问题：

1. **别人的数据获取与存储，值不值得我们用？** 用了之后我们的取数是否更稳、更全，收盘后复盘是否更有质量？
2. **我们现在的「策略」到底是什么？** 是策略选股 + 回测吗？算实现量化了吗？
3. **文中提到的一堆算法（缠论、指标移植、因子挖矿、组合优化）到底需不需要？**
4. **AI + 风控是不是该当成主线方向？** 怎么落地才不变成又一个黑盒打分器？

一句话结论先放在这里：

> 本工程当前是「信号/规则选股 → LLM 解释与决策 → 观点后验跟踪」，**不是**「策略回测驱动的量化系统」。\
> 下一步最值钱的不是再加策略，而是**把「选股 → 验证 → 风控」这条链的口径补齐**；数据层要做的是「口径与时点」，而不是「更多数据源」。

---

## 2. 先对齐本工程现状（事实盘点）

这一节全部有代码锚点，后面所有建议都以它为前提。若代码演进与本表不一致，以代码为准并顺手修正本文。

### 2.1 数据获取层

| 关注点 | 现状 | 锚点 |
| --- | --- | --- |
| 数据源数量 | 13 个 fetcher：akshare / tushare / baostock / efinance / pytdx / tencent / tickflow / yfinance / finnhub / futu / longbridge / alphavantage / tw_institutional | `data_provider/` |
| 切换机制 | 策略模式 + `DataFetcherManager` 自动 fallback + 熔断（`CircuitBreaker`）+ 指数退避 + 线程闸门 | `data_provider/base.py` |
| 缓存 | 内存 TTL + 磁盘缓存（板块成分、行业排名、业绩上下文、事件目录等） | `DEFAULT_*_CACHE_*` 常量 |
| 实时/历史分工 | 实时行情走腾讯/东财等，历史日线以 Tushare / AKShare / Baostock 为主 | 同上 |
| 质量标记 | 字段质量状态：`available / missing / fallback / stale / estimated / partial / fetch_failed`；另有 `quote_quality.py` 跳变三级检测 | `docs/analysis-context-pack.md`、`src/services/quote_quality.py` |

**结论**：取数层的「多源 + fallback + 熔断 + 质量状态」已经是本工程相对多数开源项目的**优势项**，不需要推翻。

### 2.2 存储层

- 单库 SQLite（`src/storage.py`，SQLAlchemy），约 30 张表，按用途分四组：
  - **行情与信号**：`stock_daily`、`kline_signal_snapshot`、`kline_signal_daily_summary`、`kline_signal_streak_snapshot`、`limit_touch_event`、`signal_fundamental_snapshot`
  - **选股与 AI**：`screening_runs`、`analysis_history`、`decision_signals`、`decision_signal_outcomes`、`decision_signal_feedback`、`skill_opinion_samples/outcomes`、`research_tracks/track_events`
  - **评估**：`backtest_results`、`backtest_summaries`
  - **组合与运维**：`portfolio_*`（账户/交易/持仓/批次/快照/FX）、`alert_*`、`conversation_*`、`llm_usage`、`schema_migrations`
- 行数量级参考（2026-11-09 修复后）：`stock_daily` ≈ 303 万行 / 5,248 个代码。

**已知的真实痛点**（都是口径问题，不是「库不够强」）：

1. **价格口径混用**：缓存里有不复权数据，`stock_daily` 走 qfq 重建；同步层默认拒绝未知口径，需 `--allow-unknown-basis` 放行。
2. **夏令时/交易日历**：本地日历优先，`unknown ≠ 休市`。
3. **幸存者偏差**：库内以「当前可交易代码」为主，退市/长停票覆盖依赖补数，容易漏。
4. **时点（PIT）**：财务与事件若无「当时可见版本」，事后回看会系统性偏乐观。

### 2.3 选股层

- 规则/因子选股引擎：`src/services/screening/`，改编自 [AlphaSift](https://github.com/ZhuLinsen/alphasift)（Apache-2.0，衍生文件带来源头，见 `src/services/screening/LICENSE` 与 `THIRD_PARTY_NOTICES.md`）。
- 自带策略：`src/services/screening/strategies/` 10 个 YAML（`balanced_alpha`、`momentum_quality`、`quality_value`、`low_volatility_quality`、`blue_chip_income`、`volume_breakout`、`shrink_pullback` 等），流程是「快照 → 硬过滤 → 因子评分 → 风险调整 → LLM 重排（可降级）→ Top 增强」。
- 个人策略矩阵：`src/services/personal_strategy_matrix_service.py#PERSONAL_STRATEGY_CATALOG`（14 条，含 earnings_surprise / hundred_day_high / daily_slow_rise / trend_leader_unified / long_base_release），根目录 `strategies/*.yaml` 另有 9 个专题策略。

### 2.4 「回测」层（最容易被误解的一层）

| 模块 | 实际做什么 | 不做 |
| --- | --- | --- |
| `src/core/backtest_engine.py` + `src/services/backtest_service.py` | 把 **AI 给出的操作建议 / 目标价 / 止损** 拿去对日线做窗口内评估：方向是否正确、是否命中止损/止盈、首个命中类型与天数、模拟收益 | 不做策略组合回测、不含成本/滑点/仓位/资金曲线 |
| `decision_signal_outcomes` + `decision_signal_outcome_service.py` | DecisionSignal 的后验结果落表 | 不构造策略净值 |
| `scripts/evaluate_signal_snapshot_performance.py` | 信号快照的 T+N 表现统计 | 不做横截面 IC / 分层 |
| `src/services/replay_stats_service.py` + `research_tracks` | 回放样本统计与跟踪（T+1/3/5、同窗口超额、跑赢率、MAE） | 不做样本外切分与显著性检验 |

**所以准确说法是**：本工程的「回测」= **观点后验评估 + 信号前向跟踪**，是「事后打分」，不是「策略级量化回测」。

### 2.5 现状定位一句话

```
多源取数 → 规则/因子选股（YAML）→ LLM 解释与二次判断 → 观点与信号的事后跟踪
                          ↑                        ↓
                     组合风控（portfolio_risk_service）  alert / 通知 / 复盘
```

缺的是：**策略层的可度量验证**（成本、分位、样本外）与 **组合层的风险预算**。

---

## 3. 本次调研对象（2026-11-22 数据）

Star 与最近推送时间来自 GitHub API 实测，会随时间变化，仅用于判断「是否还活着」。

### 3.1 数据层

| 项目 | Star / 语言 | 最近推送 | 许可证 | 值得看的一层 |
| --- | --- | --- | --- | --- |
| `rootSunc/CNEquity` | 1.1k / Python | 2026-11-13 | Apache-2.0 | A 股本地数据湖：86 个数据集落 Parquet、增量续跑、**复权 + PIT 内置**、**保留退市股**、行级溯源、MCP |
| `hello245m/free-stockdb` | 3.2k / Python | 2026-11-11 | MIT | 日 K / 分钟 K / ETF 分钟本地引擎，增量同步 + 复权 + 批量查询 + 回测 |
| `simonlin1212/a-stock-data` | 12.0k / Python | 2026-11-03 | Apache-2.0 | 15 层 87 端点 34 数据源的多源工具包，标注了合规级别，适合当「数据源清单」 |
| `chengzuopeng/stock-sdk` | 2.0k / TypeScript | 2026-11-21 | ISC | 零依赖前端/Node 取数 SDK：统一符号模型、可辨识联合、CLI + MCP |
| `mpquant/Ashare` | 3.9k / Python | — | 无 | 新浪+腾讯双核最简封装，可当终极兜底源 |
| `xang1234/stock-screener` | 424 / Python | 2026-11-22 | Apache-2.0 | **12 个市场的统一数据/选股抽象**（CANSLIM、Minervini），多市场字段归一做得干净 |

### 3.2 策略 / 回测 / 工作台

| 项目 | Star / 语言 | 最近推送 | 许可证 | 值得看的一层 |
| --- | --- | --- | --- | --- |
| `shy3130/tick-stock-panel` | 8.2k / Python | 2026-11-21 | MIT | 自托管 A 股工作台：自建策略 + 监控 + 回测；与本工程定位最接近 |
| `sngyai/Sequoia-X` | 8.8k / Python | 2026-07-10 | ⚠️ 无 | baostock→SQLite→收盘后 8 进程增量→飞书推送；6 个经典策略的**可读实现** |
| `khscience/OSkhQuant` | 1.7k / Python | 2026-10-19 | ⚠️ CC BY-NC | Windows 桌面回测：BaoStock/Tushare→DuckDB→策略；**非商用** |
| `akfamily/akquant` | 2.6k / Python | 2026-11-21 | MIT | AKShare 作者的 Rust+Python 高性能研究框架 |
| `nkaz001/hftbacktest` | 5.1k / Rust | 2025-12-23 | MIT | L2 订单簿级回测：延迟、队列位置建模（仅看方法论） |

### 3.3 算法 / 指标 / 结构化形态

| 项目 | Star / 语言 | 最近推送 | 许可证 | 用途判断 |
| --- | --- | --- | --- | --- |
| `mpquant/MyTT` | 2.9k / Python | 2026-06-13 | 无 | 通达信/同花顺/文华公式 → 纯 Python 单文件，百来行覆盖常见指标，**不依赖 TA-Lib** |
| `cedricporter/funcat` | 1.0k / Python | — | — | 麦语言/公式语法在 Python 内求值 |
| `waditu/czsc` | 6.6k / Rust | 2026-11-08 | NOASSERTION | 缠论：笔/段/中枢/买卖点，Rust 核心 |
| `Vespa314/chan.py` | 2.3k / Python | 2026-11-18 | MIT | 缠论框架（公开版仅静态计算，约 5300/22000 行） |
| `yijixiuxin/chanlun-pro` | 1.1k / Python | 2026-11-17 | Apache-2.0 | 缠论分析工具 |

### 3.4 现代 AI / 因子 / 风控（用户重点关注）

| 项目 | Star / 语言 | 最近推送 | 许可证 | 值得看的一层 |
| --- | --- | --- | --- | --- |
| `Miasyster/QuantGPT` | 518 / Python | 2026-11-01 | MIT | Agent 因子研究流水线：挖因子 → 批量回测 → 多维评分 → 反过拟合验证 → 样本外跟踪（MCP） |
| `skfolio` | 2.7k / Python | 2026-11-20 | BSD-3 | 组合优化 + 因子模型构建 + 风险管理，scikit-learn API 风格 |
| `simonlin1212/TradingAgents-astock` | 4.0k / Python | 2026-10-30 | Apache-2.0 | A 股多 Agent 投研框架（含龙虎榜/游资/解禁数据适配） |
| `ta4j` | 2.5k / Java | 2026-11-21 | NOASSERTION | 成熟 TA 库，指标契约与测试组织可参考 |

---

## 4. 问题一：他们的数据获取与存储，值得用吗？

### 4.1 结论

| 层 | 是否替换 | 说明 |
| --- | --- | --- |
| **取数（fetcher）** | ❌ 不替换 | 我们的多源 fallback + 熔断 + 质量状态比多数项目完善；换成任何单一项目的取数都会**退化**（少源、少降级路径） |
| **存储形态** | 🟡 部分借鉴 | 不迁 DuckDB/Parquet 全家桶；对「历史全量」做冷热分层即可 |
| **数据契约** | ✅ 值得抄 | 统一符号模型、数据集目录化、PIT、退市股保留、行级溯源 |
| **缓存与增量** | ✅ 值得抄 | 「数据集级增量 + 续跑 + 覆盖度热力」比现在的分散 TTL 缓存更可解释 |

### 4.2 具体值得借鉴的四件事

1. **数据集目录化（CNEquity 的 `catalog` 思路）**
   现在我们的数据能力散落在 fetcher、缓存目录和 `data_capability_service.py` 里。可加一份「数据集目录」：每个数据集声明 `来源 / 字段 / 复权口径 / PIT 是否成立 / 更新频率 / 覆盖股票数 / 最后成功时间 / 缺口`。
   → 直接收益：**复盘质量可解释**。你打开页面就能知道「今天这条结论背后，哪些数据是缺的、是估算的」。

2. **PIT（时点正确）**
   财报与事件必须有「当时可见版本」和「事后修正版本」两套视角。CNEquity 把它写进数据层契约，我们目前只在字段质量状态里零散体现。
   → 最小改动：`fundamental_snapshot` / 事件表增加 `as_of_date` + `revision` 两列，回看一律按 `as_of_date <= 决策日` 过滤。

3. **退市股与停牌股保留**
   这是复盘质量的最大杀手：用「当前股票池」回看历史，等于提前剔除了失败样本。`stock_daily` 已有 5,248 个代码、含部分退市/长停，但补数流程要把「退市票保留」变成硬规则而不是补丁。

4. **行级溯源（lineage）**
   每条快照记录带上 `source / fetch_time / provider_version / 是否 fallback`。我们已有 `record_provider_run` 与质量状态，把它**落到数据行**上，就能回答「这条结论用的是哪一次取数」。

### 4.3 明确不建议做的

- ❌ **把 SQLite 换成 DuckDB/Parquet 全家桶**：单机 300 万行日线，SQLite + 索引完全够用；迁移成本远大于收益，且会打断现有 fallback、回灌、快照链路。
- ❌ **引入第二套数据管道**（如同时维护 CNEquity 采集 + 自研采集）：两份真源必然漂移。
- ✅ 正确姿势：**Read-only 消费**。需要全量历史/多市场时，把 CNEquity、free-stockdb 当「外部只读数据湖」，用一次性 backfill 脚本导入本地库，而不是接进运行时。

### 4.4 「复盘质量」的提升点排序

1. 口径统一（复权/qfq/PIT）——**收益最大，成本最低**
2. 覆盖度可解释（数据集目录 + 缺口清单）
3. 幸存者偏差消除（退市股保留）
4. 可复现（快照 ID + 行级溯源）
5. 最后才是「加更多数据源」

---

## 5. 问题二：我们的策略与「量化」到底是什么？

### 5.1 拆开看三层

| 层 | 现在是什么 | 是不是量化 |
| --- | --- | --- |
| 选股 | YAML 规则 + 因子加权打分 + 硬过滤 + 风险调整 + LLM 重排 | ✅ 是「规则型量化选股」 |
| AI 分析 | LLM 读上下文出结论、操作建议、目标价、止损 | 🟡 是「决策辅助」，不是预测模型 |
| 验证 | 观点后验评估（方向/止损/收益）+ 信号 T+N 跟踪 | 🟡 是「事后评估」，缺成本与样本外 |
| 组合 | 持仓/账户/风险服务（集中度、回撤类） | 🟡 有骨架，缺风险预算 |

### 5.2 所以回答你的三个疑问

- **「本工程是策略选股然后回测不？」**
  选股是，回测**不是策略级**。现在的 backtest 是「AI 说的话准不准」，不是「这条策略长期能不能赚钱」。
- **「实现量化了吗？」**
  实现了「量化选股 + 量化跟踪」，**没有**实现「量化回测 + 组合优化」。这三个是不同的东西，不要混为一谈。
- **「还是 AI 分析选择的股票？」**
  两者都有，顺序是：**规则选股在前，AI 判断在后**。AI 不负责从 5000 只里挑，它负责对几十只候选做解释、排序（screening 的 LLM 重排）和撰写结论。

### 5.3 缺口的实际影响

没有策略级回测 → 你无法回答三个最该回答的问题：

1. 这条策略的**边际**是真实的，还是我在样本内挑出来的？
2. 加上**交易成本与滑点**后还剩多少？
3. 它在**不同市场状态**（你现在已经有 `signal_regime` 这套 allow/caution/block）下表现如何？

### 5.4 建议：先补「轻量策略验证」，不要上回测框架

理由：我们已有 `stock_daily`（300 万行）+ 信号快照 + `replay_stats`，缺的是**统计口径**，不是引擎。

最小闭环（P1）：

```
信号快照（已有）
  → T+1/3/5/10/20 收益分布（已有雏形）
  → 同期基准（指数 / 同市场中位数）超额
  → 分位与胜率 + bootstrap 置信区间
  → 成本敏感：单边 0.1% / 0.2% / 0.3% 三档
  → 按 regime 分组（已有 signal_regime 维度）
  → 样本外：时间切分（前 70% 定参 / 后 30% 验证）
```

这套东西**不需要** backtrader / vectorbt。等到需要「组合层 + 撮合 + 多标的并行」时，再引入 `vectorbt`（研究）或 `rqalpha`（标准口径）做交叉验证——那时代码量才是值得的。

---

## 6. 问题三：那一堆算法，需要吗？

按「现在就加 / 以后可选 / 不要」三档：

| 算法 / 能力 | 结论 | 理由 |
| --- | --- | --- |
| 横截面排序、分位、IC/IR | ✅ **现在要** | 选股本质就是横截面排序，没有 IC 就没有「选股有效性」证据 |
| 稳健统计（bootstrap、置信区间、多重检验校正） | ✅ **现在要** | 样本几十条时，胜率 60% 和 55% 没区别；不做校正就会自我欺骗 |
| 成本 / 滑点 / 冲击成本模型 | ✅ **现在要** | A 股 T+1 + 涨跌停 + 流动性，不建模的收益全是虚的 |
| 组合约束（权重上限、行业中性、相关性） | ✅ **现在要（轻量）** | 已有 `portfolio_risk_service`，缺优化器；`skfolio` 的约束表达可参考 |
| 指标实现（MyTT 式公式移植） | 🟡 按需 | 如果用通达信公式做二次验证，MyTT 是性价比最高的参考实现（单文件、无 TA-Lib 依赖） |
| 缠论（czsc / chan.py） | 🟡 以后可选 | 作为「结构解释层」有价值（笔/段/中枢可当特征），但**不是**收益来源；不建议进主流程 |
| 因子自动挖矿（QuantGPT 式） | 🟡 观察 | 思路好，但需要先有「防过拟合的评估口径」，否则是自动化过拟合 |
| 深度学习价格预测（LSTM 类） | ❌ 不要 | 样本量、信噪比、非平稳性三重不成立；投入产出比最差 |
| 订单簿/HFT 回测（hftbacktest） | ❌ 不要 | 我们是日线决策，频率完全不匹配 |

一句话：**缺的是统计口径，不是算法数量。**

---

## 7. 问题四：AI + 风控是不是方向？怎么落？

### 7.1 同意你的判断，但要换个说法

> AI 的价值不在「选得更准」，在「解释得更清楚 + 约束得更严格」。

LLM 做预测的期望收益接近零，但在三件事上是明确正收益：

1. **归因与反驳**：为什么这只涨？有哪些反证？——本工程 `ResearchArtifact`（Thesis / Evidence / Invalidation / Next Action / Data Quality）已经是雏形，这是最该继续做的。
2. **风险预算与仓位建议**：给定组合与波动，建议仓位上限、止损距离、单票暴露——这是「规则 + 优化器」的活，AI 只负责把约束翻译成人话。
3. **组合层监控**：相关性突变、集中度、行业漂移、回撤加速——AI 负责归因与报警，数值由 `portfolio_risk_service` 算。

### 7.2 三层落地结构（建议）

```
第一层：规则（确定性，可回测）
  选股过滤 / 止损 / 仓位上限 / 禁买清单

第二层：优化器（确定性，可解释）
  组合权重：均值-方差 / 风险平价 / HRP
  约束：单票上限、行业上限、相关性上限、换手上限
  → skfolio 的约束表达与风险模型可以直接参考

第三层：LLM（非确定性，只做解释与复核）
  读第一二层结果 → 输出理由 / 反证 / 需要人工确认的点
  → 不允许 LLM 直接改权重数值
```

关键纪律：**LLM 的输出永远不能绕过第一二层的约束**。否则风控就是装饰。

### 7.3 QuantGPT 值得抄什么、不该抄什么

| 值得抄 | 不该抄 |
| --- | --- |
| 「挖 → 回测 → 评分 → 反过拟合验证 → 样本外跟踪」的**流水线顺序** | 把「自动挖出高分因子」当成结论 |
| 多维评分（不只年化收益，含稳定性/换手/相关性） | 无多重检验校正的「最优因子」 |
| 独立验证与样本外跟踪的产品化 | 依赖单一云端验证服务的黑盒结论 |

`skfolio` 则相反：它的价值是**现成的、经过测试的组合优化与风险模型**，属于「拿来就能用」的确定性组件，比自己写优化器更稳。

### 7.4 建议的落地顺序

| 阶段 | 做什么 | 验收口径 |
| --- | --- | --- |
| P0 | 数据口径统一（复权/PIT/退市股）+ 数据集目录 | 任取一条历史结论，能回答「用了哪份数据、什么口径、有没有缺口」 |
| P1 | 轻量策略验证（分位/超额/成本敏感/regime 分组/样本外） | 每条主策略有一张「成本后超额 + 置信区间」的表 |
| P2 | 组合层：权重约束 + 风险预算（可参考 skfolio） | 单票/行业上限可配置且被强制生效；组合回撤可归因 |
| P3 | LLM 归因与复核层（ResearchArtifact 扩展） | LLM 输出必须引用第一二层数值；无法引用则输出「数据不足」 |

---

## 8. 风险与许可证清单

> **适用范围说明**：本文档的使用者是个人自用场景（不对外分发、不上线商用）。此前提下许可证**不构成阻断项**，可放心读代码、抄思路、本地跑。仍需注意两点：①若把衍生代码提交到公开仓库，Apache-2.0 / MIT 要求保留来源头与声明（本工程 AlphaSift 的做法即范本）；②抓取类数据接口的合规风险与许可证无关，商用另说。

| 项目 | 风险 |
| --- | --- |
| `sngyai/Sequoia-X` | **无 LICENSE**（默认保留所有权利），只能读思路，不能复制代码 |
| `khscience/OSkhQuant` | CC BY-NC 4.0，**禁止商用** |
| `waditu/czsc`、`thinh-vu/vnstock`、`ta4j` | 显示 NOASSERTION，商用前需逐一确认 |
| `mpquant/MyTT`、`mpquant/Ashare`、`freevolunteer/bondTrader` | 无许可证文件 |
| `nkaz001/hftbacktest` | 最近推送 2025-12，更新趋缓 |
| 所有第三方数据接口 | 抓取类接口存在合规与反爬风险；商用需自备合规数据源 |

引用原则（与 `THIRD_PARTY_NOTICES.md` 一致）：**思路可借鉴，代码需带许可证与来源头**。本工程已有 AlphaSift 的先例（`src/services/screening/LICENSE`），新增衍生代码必须照此办理。

---

## 9. 附：检索方法与复现

- 检索时间：2026-11-22
- 方法：GitHub REST API（`/search/repositories` 按 topic 与关键词，`stars:>N` 过滤）+ `/repos/{owner}/{repo}` 取 `pushed_at` / `license` / `archived`
- 关键词：`stock analysis`、`quantitative-trading`、`backtesting`、`technical-analysis`、`factor-investing`、`stock-screener`、`portfolio-optimization`、`A股 选股`、`缠论`、`通达信 公式`、`龙虎榜`、`tushare`、`股票 回测`、`可转债`、`Rust 量化`
- 局限：star 数不代表质量；未做代码级审计的项目仅按 README 与提交活跃度判断。

## 10. 相关文档

- `docs/个人策略文档/研究/开源研读/external-capability-map-for-local-strategies.md`：外部能力分层地图
- `docs/个人策略文档/研究/开源研读/quant-research-architecture.md`：量化验证子系统（按研究类型提供评价能力，不替代持续研究，也不预设砍策略数量）
- `docs/architecture/implementation-roadmap.md`：实施路线入口（施工顺序以 `docs/个人策略文档/实现/个人投研工作台重构方案.md` §8.3 的 B0～B3 为准）
- `docs/个人策略文档/研究/开源研读/external-capability-integration-decision.md`：集成决策与排序
- `docs/screening-engine.md`：选股引擎实现与 API 契约
- `docs/decision-signals.md`：决策信号与后验评估
- `docs/data-source-stability.md`：数据源 fallback 与故障处理
- `docs/analysis-context-pack.md`：上下文包与字段质量状态

---

## 11. 本工程（上游 DSA）为什么能有 7 万 star

统计于 2026-11-22：`stars=73,650`、`forks=58,035`、`watchers=283`、`created=2026-01-10`、`open issues=31`、`license=MIT`、topics=`a-stock / ai-agent / aigc / llm / quant / quantitative-finance / quantitative-trading`。

### 11.1 先说结论

> star 高**不代表策略有效**，它代表「需求命中 + 分发到位 + 产品化程度高」。

**fork/star ≈ 0.79** 是极其罕见的比例（正常项目在 0.1~0.2）。这说明绝大多数 star 是「我要自己部署一份」而不是「我觉得这个库好用」——它是一个**可复制部署的产品**，不是一个**被依赖的库**。

### 11.2 六个真实原因

| # | 原因 | 证据 |
| --- | --- | --- |
| 1 | **踩中最大公约数需求** | 不是「量化框架」，而是「今天我的自选股怎么样」；零基础可理解、当天可见效果、结论可截图转发 |
| 2 | **部署成本趋零** | GitHub Actions 定时 + Docker + 多通知渠道（企微/飞书/Telegram/Discord/Slack/邮件），fork 即用 |
| 3 | **产品化而非脚本** | Web/Desktop 工作台、任务进度、历史报告、Bot、图片/CSV 导入、认证、浅深色、i18n |
| 4 | **分发渠道齐全** | Trendshift「#1 Python Repository of the Day」、HelloGitHub 推荐、arXiv 论文、多语言 README + GIF 演示、官网、赞助商 |
| 5 | **市场覆盖面** | A/港/美/日/韩/台 + ETF，受众比「只做 A 股」大一个数量级 |
| 6 | **工程可信度** | CI badge、文档中心、CHANGELOG、AGENTS.md 治理、离线契约测试（论文口径 1,457 项） |

### 11.3 技术上的「特别之处」

论文 `arXiv:2608.26990`（*DSA: Evidence-Aware LLM-Agent Orchestration for Multi-Market Stock Research*，2026-08-27）把架构说得很清楚，值得单独记住四点：

1. **证据优先（evidence-aware）**：先组装异质证据 → 结构化上下文 → 模型路由 → 可选角色/Strategy Skill 推理 → 报告 + 诊断；**不可用的数据和模型能力必须显式暴露**。
2. **双 profile**：默认报告 profile 与可选 agentic profile 共享证据与模型路由，但**输出校验与风险兜底不同**。
3. **观点要过闸门**：Strategy Skill 的观点在合成前要经过 signal-eligibility 分区；**分歧显式交给决策 agent**，再叠一层保守的风险覆盖。
4. **论文自己的边界声明**：这 1,457 项测试只证明「实现符合软件契约」，**不证明报告质量、预测精度或投资收益**。

第 4 点非常关键——作者自己都没宣称 alpha。这从侧面印证了第 7 节的判断：**AI 的价值在证据组织、解释与约束，不在预测。**

### 11.4 对我们的启示

- 值得学的是「证据优先 + 显式暴露不可用数据 + 分歧显式化」这套编排纪律，我们已有雏形（`AnalysisContextPack` 的字段质量状态、`ResearchArtifact` 的 Invalidation）。
- 不必学的是「再加一个市场」「再加一个通知渠道」这类横向铺量——对个人自用没有边际收益。
- **star 数不应作为技术选型依据**。本文档第 3 节里的低 star 项目（CNEquity 1.1k、xang1234/stock-screener 424）在数据口径与多市场抽象上比本工程强。

---

## 12. 信息层扩展：让 AI 不只看价格

### 12.1 你的判断是对的，但要换个实现方式

> 「需要更多信息来支撑，不是随便选的，一定的逻辑，也许这个逻辑很搞笑（比如 A 股炒生肖），但在这个市场也许有效。」

这句话的关键不是「多」，而是**「每条信息都能被引用、被反驳、被验证」**。如果只是把更多文本塞进 prompt，结果只会是「更长的理由 + 同样的随机性」。

正确形态是**证据卡片（Evidence Card）**：

| 字段 | 含义 |
| --- | --- |
| `fact` | 事实本身（数值/事件/关系） |
| `source` | 来源（接口/文件/新闻 ID） |
| `as_of` | 时点（PIT，见 §4.2） |
| `quality` | 质量状态（复用 `available/missing/fallback/stale/estimated/partial/fetch_failed`） |
| `relation` | 对当前结论是 support 还是 refute |
| `counterfactual` | 这条证据缺失时结论会怎么变 |

LLM 的职责是**组织与反驳**这些卡片，不是自由联想。

### 12.2 四类值得补的信息

| 类别 | 具体数据 | 现状 | 价值 |
| --- | --- | --- | --- |
| **市场状态（regime）** | 指数趋势/波动/成交额分位、涨跌家数宽度、行业轮动强度 | 已有 `market_breadth`、`signal_regime`，可扩展 | 给所有个股结论加一个**宏观条件**，避免「牛市结论用在熊市」 |
| **资金与关注度** | 龙虎榜席位重复度、融资余额变化、ETF 份额变化（申购/赎回）、涨停连板高度、新闻/研报条数 | 部分已有（`lhb_review_tracking`、`limit_up_review_service`） | 区分「有资金」与「只涨了」 |
| **叙事/题材** | 生肖、地名、谐音、公司名、政策词、技术词 | 基本空白 | 把「搞笑逻辑」变成可测量信号（见 §12.3） |
| **历史类比** | 给定 regime 向量检索历史相似窗口，输出后续 N 日**分布** | 空白 | 提供条件概率，而非预测 |

### 12.3 「炒生肖」该怎么处理才不是笑话

它本质是**名称联想型题材动量**：市场对某个词产生集体关注 → 名字里含该词的票被资金选中。它和「炒地名」「炒谐音」「炒董事长名字」是同一类，不该一年建一条策略，而应合并成一类信号：

```
信号定义：名称/概念命中「当期叙事词典」的股票集合
叙事词典来源：热点新闻高频词 + 板块新增命名 + 社交热度词（按年/季更新）
触发条件：该集合内出现 ≥N 只涨停 或 板块成交额分位突破阈值
验证口径：与「同期全市场」比较 N 日超额、涨停后开板率、次日溢价
归并检验：生肖/地名/谐音 合并为「叙事类」，跨 12 年统一检验
```

**必须做的两件事**：

1. **归并样本**。单看「龙年」只有一次样本，任何结论都是噪声；归并成「叙事类」后样本量才够做 bootstrap。
2. **多重检验校正**。你会同时试几十个叙事词，不做校正必然挑出「显著」的伪信号（这正是 QuantGPT 那类自动挖因子最大的坑）。

### 12.4 建议的第一刀：ETF / 指数层

理由：指数与宽基 ETF 的**数据质量最好、历史最长、样本最多**，且直接对应你说的「下跌和反弹」判断。

最小闭环：

```
标的：沪深300 / 中证500 / 中证1000 / 创业板 / 科创50 + 对应宽基 ETF
标签：趋势（均线上/下）× 波动（ATR 分位高低）× 宽度（涨跌家数比）
产物：当前 regime 标签 + 该 regime 下「未来 N 日收益分布」
用途：作为个股结论的宏观条件；regime 与个股信号结论冲突时，显式提示「环境不支持」
```

这一步不需要新数据源，`stock_daily` + 指数数据即可完成，可以直接挂在现有 `signal_regime` 机制旁边。

### 12.5 优先级

| 顺序 | 做什么 | 为什么排这个位置 |
| --- | --- | --- |
| 1 | 市场状态（regime）+ ETF/指数层 | 数据最干净，且是所有结论的条件 |
| 2 | 证据卡片契约（`fact/source/as_of/quality/relation`） | 决定后面所有信息能否被 LLM 正确使用 |
| 3 | 资金与关注度（龙虎榜/融资/ETF 份额/涨停高度） | 已有部分实现，边际成本低 |
| 4 | 叙事类信号（含生肖），按 §12.3 归并检验 | 样本最少、最容易过拟合，必须最后做且必须带校正 |

一句话：**先把「环境」和「证据格式」做对，再谈题材。**

---

## 13. 追加清单：尚未进入本仓库文档的高分项目

第二轮检索（2026-11-22，按 topic + stars 排序），已剔除 §3 与 `external-capability-map-for-local-strategies.md` 中已记录的项目（qlib / vn.py / QUANTAXIS / RQAlpha / WonderTrader / OpenBB / RD-Agent / FinGenius / TradingAgents-CN / myhhub-stock / ai-hedge-fund / AlphaSift）。

### 13.1 方法论与教程（**优先级最高**）

| 项目 | Star | 语言 | 最近推送 | 价值 |
| --- | --- | --- | --- | --- |
| `Barca0412/Introduction-to-Quantitative-Finance` | 1,895 | Python | 2026-11-21 | 中文项目式量化教程，每讲一个完整小项目；另收 **194 份卖方金工研报目录** + 论文雷达 |
| `hugo2046/QuantsPlaybook` | 6,916 | Jupyter | 2026-10-03 | **券商金工研报复现**集合，可直接看「研究报告长什么样」 |
| `stefan-jansen/machine-learning-for-trading` | 21,938 | Jupyter | 2026-11-21 | ML4T 全书代码：数据→alpha→组合→回测→实盘，章节结构即流程 |
| `lballabio/QuantLib` | 7,794 | C++ | 2026-11-20 | 定价与风险模型的标准实现（衍生品方向才需要） |
| `thuquant/awesome-quant` | 5,740 | — | 2026-11-19 | 中文量化资源索引 |
| `georgezouq/awesome-ai-in-finance` | 6,781 | — | 2026-11-12 | AI × 金融资源索引 |

### 13.2 因子与绩效评估（补「怎么度量」）

| 项目 | Star | 语言 | 最近推送 | 价值 |
| --- | --- | --- | --- | --- |
| `hudson-and-thames/mlfinlab` | 4,973 | Python | 2023-10-02 | 三重障碍、Purged CV、meta-labeling、Deflated Sharpe（停更但方法论仍有效） |
| `quantopian/alphalens` | 4,521 | Jupyter | 2024-02-12 | 因子 IC/分层/换手分析的标准口径（停更，可读） |
| `ranaroussi/quantstats` | 7,902 | Python | 2026-11-02 | 绩效报告：回撤、夏普、月度热力图 |
| `yli188/WorldQuant_alpha101_code` | 884 | Python | 2019-03-07 | Alpha101 公式化因子实现 |
| `zhutoutoutousan/worldquant-miner` | 752 | TypeScript | 2026-02-22 | WorldQuant BRAIN 因子挖掘自动化 |
| `QuantML-Research/wq-alpha-research` | 436 | Python | 2026-06-29 | 自演化 alpha 研究 skill |

### 13.3 回测与研究框架（补齐认知，不一定引入）

| 项目 | Star | 语言 | 最近推送 | 备注 |
| --- | --- | --- | --- | --- |
| `polakowo/vectorbt` | 9,909 | Python | 2026-11-11 | 向量化批量试参，研究利器 |
| `kernc/backtesting.py` | 9,273 | Python | 2026-08-05 | 轻量回测，代码量小易读 |
| `mementum/backtrader` | 23,775 | Python | 2024-08-19 | 经典但停更 |
| `quantopian/zipline` | 20,262 | Python | 2024-02-13 | 标准回测口径参考，停更 |
| `je-suis-tm/quant-trading` | 11,332 | Python | 2026-06-20 | 策略实现 + 推导说明，适合读思路 |
| `shashankvemuri/Finance` | 4,399 | Python | 2026-09-12 | 指标 + 回测 + 组合一体化工具包 |

### 13.4 组合与风险（本工程最缺的一层）

| 项目 | Star | 语言 | 最近推送 | 备注 |
| --- | --- | --- | --- | --- |
| `PyPortfolio/PyPortfolioOpt` | 6,177 | Jupyter | 2026-07-07 | 有效前沿、Black-Litterman、HRP |
| `dcajasn/Riskfolio-Lib` | 4,619 | Python | 活跃 | 风险预算、CVaR、分层风险平价 |
| `skfolio` | 2,666 | Python | 2026-11-20 | 见 §7.3，sklearn 风格 |

### 13.5 AI / Agent 编排（看架构，不看宣传）

| 项目 | Star | 语言 | 最近推送 | 备注 |
| --- | --- | --- | --- | --- |
| `HKUDS/Vibe-Trading` | 38,657 | Python | 2026-11-21 | Personal Trading Agent，附技术报告；star 增长极快，需自行甄别 |
| `Fincept-Corporation/FinceptTerminal` | 34,037 | C++ | 2026-11-19 | 开源财经终端，工程/UI 参考 |
| `OpenByteInc/QuantDinger` | 13,906 | Python | 2026-11-21 | Agentic Trading OS |
| `UFund-Me/Qbot` | 18,851 | Jupyter | 2026-03-11 | AI 量化研究平台（中文） |
| `xbtlin/ai-berkshire` | 17,209 | HTML | 2026-11-21 | 四大师方法论 + 多 Agent 价值投资框架 |
| `qusong0627/QuantMind` | 1,954 | Python | 2026-11-21 | Qlib + RD-Agent 集成平台 |
| `Alpha-Dojo/DojoAgents` | 3,874 | Python | 2026-11-18 | 全市场 AI Copilot |

### 13.6 工程与基础设施（按需）

| 项目 | Star | 语言 | 备注 |
| --- | --- | --- | --- |
| `questdb/questdb` | 17,545 | Java | 时序数据库，数据量上到亿级再考虑 |
| `TA-Lib/ta-lib-python` | 12,426 | Cython | 指标库标准件 |
| `cinar/indicator` | 1,923 | Go | 高性能指标 + 回测（Go 生态） |
| `jundizhou/easy-stock` | 1,993 | Go | A 股 AI 投研（Go） |
| `TNT-Likely/PanWatch` | 2,557 | Python | A/港/美股 AI 监控 |
| `JoinQuant/jqdatasdk` | 1,440 | Python | 聚宽数据 SDK |

### 13.7 结论：真正该读的五个

如果只读五个，按这个顺序：

1. `Barca0412/Introduction-to-Quantitative-Finance` —— 建立流程认知（免费数据跑完整项目）
2. `hugo2046/QuantsPlaybook` —— 看专业研究报告的结构
3. `stefan-jansen/machine-learning-for-trading` —— 全链路章节化
4. `hudson-and-thames/mlfinlab` —— 学会不骗自己
5. `microsoft/qlib`（§3 已列）—— 分层架构怎么切

其余项目：**需要哪一层再打开哪一层**，不要通读。
