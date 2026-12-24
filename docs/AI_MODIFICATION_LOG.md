# AI 修改记录

本文件保留已有工作台变更记录；个人策略的详细变更记在 `个人策略文档/个人策略修改记录.md`，不再复述旧规划的阅读顺序与施工状态。

## 2026-12-24 工作台滚动 / 鼠标滑动卡顿优化

- 需求（用户原话）：「今天变了什么 / 上涨线索 这些 我滑动鼠标时候，感觉有点卡，你看一下原因」。
- 核查：工作台首屏仅 442 DOM 节点、2,385px，默认滚动主线程几乎没有耗时；展开多个区块后可达 1.3 万+节点、上万像素。Chrome Trace 实测滚动时主要成本是栅格化：大卡片双层线性渐变 + 半透明底、固定定位的顶部「快捷跳转」按钮 `backdrop-blur-md`、Tooltip `backdrop-blur-xl` 会持续触发重绘/重算模糊；鼠标停在工作台滚动时的 hover 重绘会进一步放大。
- 改了什么：`Shell.tsx` 固定搜索按钮去 `backdrop-blur-md` 改实底 `bg-card`；`Tooltip.tsx` 去 `backdrop-blur-xl` 改实底 `bg-elevated`；`WorkbenchPage.tsx` 内容容器加 `workbench-page`；`index.css` 增加 `.workbench-page .terminal-card` 实底 `hsl(var(--card))` + 实线边框（保留圆角与阴影）。无交互、信息、数据变化。
- 验证：无头 Chrome + 真实 12-24 首页快照 + mock API：页面 `backdrop-filter` 元素 1→0；全展开滚动 2s Trace RasterTask ~200–246ms → ~112ms（约减半），Paint 同步下降；`npm run lint`（仅既有 1 warning）、`npm run build`、`npx vitest run Tooltip.test.tsx WorkbenchInteractions.test.tsx` 54 passed。已重建 static，需硬刷新；纯前端，无需重启服务。
- 回滚：恢复 `Shell.tsx` / `Tooltip.tsx` / `index.css` 的 backdrop 类与 `.terminal-card` 原背景，移除 wrapper class。

## 2026-12-24 持续强板块：剔除转弱股 + 点击板块进入个股详情（30 日 K）

- 需求（用户原话）：「热榜概念 · 多日活跃 半导体概念 为啥选到 康强电子 感觉不强，不需要看」「现在的展示，都是在后面显示个股，我感觉是不是点击板块进入，显示个股情况，每个个股显示一下30日k线，是不是更好一点，同时这个股可以显示多一点，最近走势不错的，或者有业绩的，或者很热的」。
- 原因：`半导体概念` 近 20 日热榜候选 12 只，康强电子仅 1 天出现在复盘口径热榜、近 3 日 -4.46%、最新日 -2.35%，但原过滤只看近 5 日涨幅（+10.74%）为正，所以仍被列入；同时表格行内最多只展示 4~6 只，缺少 30 日 K 与业绩/热度证据。
- 改了什么：`sector_persistence_service` 概念/行业代表股新增近 3 日跌幅 >3% 视为转弱剔除（保留原有 ST/退、北交所/科创板、近 5 日≤0、最新日跌幅>5%），补 `ret3` / 热榜天数 / 最高排名 / 概念热度与本地 `profile/fina_indicator_<code>.csv`（公告日 ≤ as_of）业绩标签（业绩强/有业绩），按走势+热榜+业绩综合强度排序；快照 schema 1→2 增加 `candidate_count` / `stock_count`；新增 `build_sector_detail` 与 `GET /api/v1/workbench/sector-persistence/detail`，按需返回最多 20 只个股、30 日前复权日 K 与业绩/热度字段；首页缓存 schema 31→32。前端 `SectorPersistence.tsx` 表格行不再内联个股，整行/按钮点击进入 `SectorBoardDetail.tsx` 详情（返回按钮、个股卡片、30 日 K SVG、走势/热榜/业绩标签），`api/workbench.ts` 增 `getSectorDetail` 与类型。
- 验证：`tests/test_sector_persistence_service.py` 5 passed（近 3 日走弱但业绩强仍剔除、详情 30 根 K、无效 kind 等）；工作台契约/回归/热榜刷新 74 passed；前端 `SectorPersistence.test.tsx` 2 passed（点击概念/行业进入详情、30 日 K、返回）；`npm run lint` 仅既有 1 warning、`tsc -b` / `npm run build` 通过；12-24 真实数据重建快照与首页缓存：机器人概念候选 38 只过滤后 14 只、半导体概念候选 12 只过滤后仅 1 只（康强电子已剔除）；浏览器用真实快照验证详情 14 张个股卡片与 14 个 30 日 K 图渲染无报错。服务已重启，需硬刷新页面。
- 限制 / 回滚：概念候选来自近 20 日热榜概念标签、行业候选来自近 20 日复盘涨停记录，非完整成分股；业绩与热榜均只读本地缓存，缺失不推断；不改既有策略阈值与调度。回滚 = 移除详情接口/组件、新增过滤与字段，恢复表格行内代表股与 schema/首页缓存版本。

## 2026-12-24 持续强板块跟踪（多日窗口）

- 需求：用户不要每日重排的板块强度榜；要看一段时间内反复被市场选择的板块（中间可调整、
  一直有个股强），证据为板块涨停家数、资金进入、指数新高（也可）与相对强度；概念结合热榜与催化。
- 实现：新增 `src/services/sector_persistence_service.py`（只读 `board_quotes` / `review` /
  `ths_industry_flow` / `hot_board` 本地缓存）、`scripts/build_sector_persistence.py`、
  `config/sector_watchlist.json`；`api/v1/endpoints/workbench.py` 新增 `_sector_persistence`
  与 `sections.sector_persistence`，HOME_CACHE_SCHEMA 30→31；前端新增
  `SectorPersistence.tsx` 并接入工作台；`run_workbench_postprocess.sh` 增加 `sector_persistence` 步骤。
- 验证：`tests/test_sector_persistence_service.py` 3 passed；`scripts/build_sector_persistence.py --as-of 2026-12-24`
  用真实缓存生成 90 行业/186 概念（20 交易日）；`npm run lint`、`npm run build` 通过；相关
  workbench 后端测试通过（见交付说明）。
- 限制 / 回滚：只读新增；不改既有策略、扫描、阈值；行业指数新高为缓存指数、非个股新高；
  异源行情日剔除；概念代表股按 `stock_daily` 过滤 ST/退、北交所/科创板、近5日涨幅≤0、最新日跌超5%的票，
  按近5日复权涨幅排序；个股抗跌与完整成分仍待板块成分映射。回滚 = 移除
  分区/服务/脚本/配置/夜间步骤并回退 schema。

## 2026-12-23 展示层统一隐藏低于 2 元股票

- 需求：用户反馈今日触发扫描里 0.5~1.9 元的低价股可能是退市风险票，不需要看；除热板外其他模块展示时同样不显示低于 2 元的股票。
- 实现：`api/v1/endpoints/workbench.py` 新增 `_low_price_codes(as_of)`（`stock_daily` 当日收盘价 < 2.0）和 `_drop_low_price_stocks` 递归过滤，在 `_client_home_payload` 统一应用并跳过 `hot_board`（覆盖缓存、历史与重算载荷，不改磁盘缓存/导出）；同时隐藏 `codes` 全为低价股的市场快讯条目；触发扫描 `counts` 按隐藏条数扣减、`slow_climb.counts` 重算；`/stock-news/refresh`、`/stock-events/refresh`、`/stock-news/ai` 返回的 `stock_news` 也过滤；`payload.limitations` 追加隐藏条数说明。过滤按当日收盘价，查不到价格或查询失败时不隐藏、不阻断首页。
- 验证：`tests/test_workbench_hot_board_refresh.py` 13 passed（新增低价过滤用例：热榜保留、触发扫描计数 3→1 / 5→4、小涨计数重算、单票低价市场快讯隐藏、混合快讯保留、原载荷不变）；`tests/test_workbench_contracts.py`、`tests/test_workbench_regressions.py`、`tests/test_workbench_trigger_scan.py`、`tests/test_workbench_slow_climb_merged.py` 共 66 passed；12-23 真实载荷隐藏 14 条（触发扫描 9、上涨线索 1、个股快讯 3、待办 1），热榜 15 条不动。
- 限制 / 回滚：仅展示层；不改扫描快照、导出、风险码、策略阈值，市场统计（涨停家数/封板率等）不重算；独立页（炸板后跟踪）与个股页未加此过滤。回滚 = 移除低价 helper、`_client_home_payload`/刷新接口调用与该用例。

## 2026-12-23 小涨连绵 · 逆势慢牛按当天收盘涨跌排序

- 背景：用户要求在「小涨连绵 · 逆势慢牛」增加按当天收盘涨跌幅排序，并提到 20日涨幅 / 抗跌率 / 60日回撤 也可排序。
- 核查：20日涨幅、60日回撤、抗跌率三个排序选项在 12-21 已加入合并列表的「排序」下拉（`SlowClimbMerged.tsx` 的 `SORT_OPTIONS`）；缺的是当天收盘涨跌幅字段与排序。
- 改动：`src/services/defensive_moat_service.py::compute_price_metrics` 新增 `day_chg_pct`（最后一个交易日收益 ×100）；前端 `WorkbenchDefensiveMoatRow['price']` 补类型；`SlowClimbMerged.tsx` 增加 `day_chg` 排序选项「当天收盘涨跌（高→低）」及 `dayChangePct`（缺 `day_chg_pct` 时从 `spark_bars` 最后两根收盘价兜底），行内新增「今日 +x.xx%」显示（不红绿着色）。
- 验证：`pytest tests/test_defensive_moat_service.py -q` 15 passed；`npx vitest run src/pages/__tests__/WorkbenchInteractions.test.tsx` 52 passed（新增 day_chg/win_rate/drawdown 排序断言与今日涨跌断言）；`npm run lint` 0 error、`npm run build` 通过；重建 12-23 首页缓存后 139 行均有 `day_chg_pct`。
- 限制 / 回滚：只影响展示与前端排序，不改小涨连绵/逆势慢牛资格、业绩分级、扫描参数或快照结构；旧快照没有 `day_chg_pct` 时前端从迷你日 K 计算兜底。回滚 = 移除 `day_chg_pct` 字段、排序选项与今日涨跌显示。

## 2026-12-23 个股快讯跨日重复合并与待验证说明

- 背景：用户反馈个股快讯里 002005 德豪润达出现 2 次（12-22、12-23 各一条），并询问「待验证」是什么意思、有没有验证过的。
- 原因：`build_events` 的合并只覆盖 `risk_critical`（同票）与 `risk/order_big/order`（同类型同金额），`catalyst` 完全没参与合并，导致同一并购/授权/要约收购被多家媒体跨日复述时重复展示；「待验证」是 `polarity` 规则标签——只确认公告/快讯里的事件本身，金额占营收、毛利率、生效/回款、审批进展未核对，系统没有自动「已验证」状态（`catalyst_stage=已签署/落地` 只是公告进展）。
- 改动：`src/services/stock_event_service.py` 合并规则扩展为「同票 + 同类型 + 同标签」跨日合并（`catalyst`、`risk`；订单仍按同金额），保留最新日期条目并写 `merged_count`、`merged_dates`；催化剂阶段取合并组里最高进展并同步分析文案与 `confidence`。前端 `api/workbench.ts` 补 `merged_dates` 类型，`StockEventNews.tsx` 显示「合并 N 条（12-22~12-23）」，给「待验证」徽标加悬停解释并新增一行可见说明。
- 验证：`pytest tests/test_stock_event_service.py tests/test_workbench_stock_news.py -q` 26 passed；`npx vitest run src/pages/__tests__/WorkbenchInteractions.test.tsx` 52 passed；真实 12-23 缓存：002005 合并为 1 条（12-23，合并 2 条，12-22~12-23）、002317 合并 1 条（12-22，阶段 已签署）、002857 三晖电气 3 条合并为 1 条；603668/002031 风险跨日重复也合并为 1 条。
- 限制 / 回滚：同股票不同事件类型（如重大风险 vs 普通风险）仍分开显示；合并只影响展示聚合，不改事件识别、风险码和其它策略标红；回滚 = 还原 `stock_event_service.py` 合并分支与前端提示。

## 2026-12-23 每日复盘移除 ② 板块卡

- 背景：用户反馈 ② 板块「感觉没有什么用，只是展示板块、没有排序、什么信息都获取不到」，并问是否要展示今日热点板块。
- 核查：12-23 复盘缓存里 ② 仅 10 行且 10/10 板块涨幅为负（汽车零部 -2.45%、通信设备 -3.77%、半导体 -3.54% 等）；当日真实领涨的银行 +1.18%、保险 +1.12% 因无涨停不在表内。`_sector_moves` 只统计涨停/炸板池行业并按 `(limit_up, broken)` 取前 10；今日热榜已有概念集中度（信创×28 等）与 AI 归纳，单开「热点板块」会重复。
- 改动：`apps/dsa-web/src/pages/WorkbenchPage.tsx` 删除 ② `ReviewSection`（id=sectors）；④ 涨停行业家数改用复盘载荷 `sector_counts` 的完整行业计数（旧快照无该字段退回 `industry_limit_up`）；`apps/dsa-web/src/api/workbench.ts` 的 `WorkbenchMarketReview` 补可选 `sector_counts` 类型；`WorkbenchInteractions.test.tsx` 新增回归用例（② 不渲染、④ 显示完整行业家数）。
- 验证：`npx vitest run src/pages/__tests__/WorkbenchInteractions.test.tsx` 52 passed；`npm run lint` 0 error（2 个既有 warning）、`npm run build` 通过；受影响后端回归 76 passed。
- 限制 / 回滚：后端复盘仍输出 `sectors` 兼容旧客户端（未改 `_sector_moves`、涨停/炸板池或缓存 schema）；回滚 = 恢复 `WorkbenchPage.tsx` 的 ② 区块与 `industryLimitUp` 取值，并撤销类型、测试与文档改动。

## 2026-12-21 个股快讯支持手动刷新，新增授权/许可利好催化

- 背景：用户问「个股快讯 是否需要刷新功能，我看 众生药业 有利好」。核查：个股快讯（采集事件）此前没有刷新入口，只有市场快讯折叠里的「刷新快讯」（只重抓当日全市场快讯）；众生药业 12-21 20:42~22:45 的「控股子公司与 AbbVie 就 RAY1225 项目签署许可协议 / 授予 AbbVie GLP-1/GIP 双受体激动剂全球独家开发、生产及商业化销售权利」晚于夜间个股新闻采集（20:07），且原 `classify_event` 只认增资/并购/控制权，许可协议会被归为 `other` 或不准确落入订单类。
- 后端刷新：`src/services/stock_discovery_service.py` 新增 `refresh_stock_news_parallel`（与夜间串行 `refresh_stock_news` 共用 `fetch_stock_news` 与滚动合并缓存，线程池并发、预算截断、单票失败只记告警）；`api/v1/endpoints/workbench.py` 新增 `_event_refresh_codes`（待办 → 观察 rows/waiting → 热榜 rows/up_rows → 涨停，去重、跳过科创板/北交所）与 `POST /api/v1/workbench/stock-events/refresh`（最多 120 只 / 75 秒预算 / 4 并发，重建事件并仅替换首页缓存中的个股快讯，不整页重算）。
- 事件规则：`src/services/stock_event_service.py` 新增 `LICENSE_CATALYST_RE`（许可协议/对外授权/授权许可/独家开发/商业化销售权利/里程碑付款/首付款），在订单规则前判为 `catalyst`（event_label 授权/许可，polarity 待验证，stage 已签署/落地/待验证，披露金额与到账条件前不直接当确定性业绩）；终止/取消记为 `catalyst_cancel`（利好终止/利空）。
- 前端：`api/workbench.ts` 新增 `refreshStockEvents`（180 秒超时）；`StockEventNews.tsx` 在事件头部与空态增加「刷新个股快讯」按钮，显示刷新中/部分失败/预算截断提示，成功后用返回的 `stock_news` 替换分区。
- 验证：后端 `tests/test_stock_event_service.py`、`tests/test_workbench_stock_news.py`、`tests/test_stock_discovery_service.py` 共 39 项通过（新增许可协议分类、company_news 构建、刷新候选优先级、刷新端点、并行刷新去重/失败汇总 5 项）；前端 `WorkbenchInteractions.test.tsx` 51 项通过（新增刷新个股快讯用例）；`npm run lint` 0 error、`npm run build` 通过；实测单票 002317 1.77s，4 只并发 2.54s；重建 `home_20261221.json` 后众生药业事件进入个股快讯（`catalyst`/授权/许可/待验证/已签署，58 条事件、利好催化 24 条）。
- 限制 / 回滚：刷新只覆盖关注对象与今日热榜/涨停（最多 120 只，超出或预算用尽会提示「剩余 N 只未刷新」并继续在后台完成已提交任务），不是全市场新闻库；不做 AI 评估（仍需点「AI 分析事件」）。回滚 = 移除新端点与前端按钮、`refresh_stock_news_parallel` 与 `LICENSE_CATALYST_RE` 分支，恢复旧事件分类与事件列表。

## 2026-12-21 市场快讯与个股事件极性统一、同股同日重复合并

- 背景：用户反馈「市场快讯」里的百傲化学是中性、「个股快讯」里的百傲化学是利空，并问两个功能是否类似、是否适合合并。核查：前一天 10 天 5 板百傲化学「收到大连证监局行政处罚事先告知书」进了采集事件（`risk`/利空）；当天 18:42 的「12月22日停牌 12月23日起实施其他风险警示」进入市场快讯，而 `_news_polarity` 只看标题、词表缺「风险警示/行政处罚」等 → 判中性；两条是同一件事的不同标题，分属两套新闻源（市场快讯 = 当日全市场快讯按关注票过滤；个股快讯 = 本地按票归档的个股新闻，180 天风险窗口）。
- 后端：`api/v1/endpoints/workbench.py` 的 `_BEARISH_WORDS` / `_STOCK_EVENT_WORDS` 补「风险警示/行政处罚/停牌核查/虚假记载/财务造假/留置/被抓/逮捕/刑拘/监管函/问询函/关注函/重大违法/强制退市」；新增 `_NEWS_RESOLVED_RE`（与 `stock_event_service.RISK_RESOLVED_RE` 对齐）在词表判断前识别撤销/解除/摘帽（含澄清/不实/否认/辟谣时判中性）；新增 `_merge_market_items_into_events`，按「股票代码 + 自然日」把与采集事件重复的市场快讯并入事件 `market_refs` 并标 `merged_market_count`，`matched` 同步扣除，首页构建与 `_stock_news_section` 刷新都走该合并；`src/services/stock_event_service.py` 的 `OTHER_RISK_RE` 补「其他风险警示/风险警示/停牌核查/虚假记载/重大违法/强制退市」，limitations 说明两轨口径。
- 前端：`api/workbench.ts` 类型补 `market_refs` / `merged_market_count` / `merged_into_events` / `merged_note`；`StockEventNews.tsx` 事件卡片显示「含市场快讯 N 条」并列出引用标题/时间；`WorkbenchPage.tsx` 市场快讯统计追加「N 条与同股同日采集事件重复已并入事件」，合并后列表为空时给出对应提示。
- 验证：`tests/test_workbench_stock_news.py` + `tests/test_stock_event_service.py` 新增 3 例（百傲标题两处均利空、停牌筹划资产中性、撤销风险警示利好；同股同日合并；其他风险警示分类），与 `test_stock_news_filter.py` / `test_workbench_hot_board_refresh.py` 共 38 项通过；前端 WorkbenchInteractions 50 项通过；重建 `home_20261221.json`：`merged_into_events=1`，603360 采集事件 `market_refs` 带出「12月23日起实施其他风险警示」且极化为利空、市场快讯列表不再重复展示。
- 限制 / 回滚：两轨不合并成一个功能（市场快讯是当日全市场按关注票过滤、可按按钮刷新；个股快讯是 180 天按票归档事件）；去重只按 same-code + same-day，同股同日不同事件仍会分别展示但不再跨轨重复；回滚 = 移除 `_merge_market_items_into_events` 调用与前端引用展示，词表回退即可恢复旧极性。

## 2026-12-21 长线观察池扩到 20 只、补 30 根迷你日 K 与分页

- 背景：用户问「小涨连绵 · 逆势慢牛」与「长线观察」是否重复，并反馈长线观察展示不全、没有日 K、不够友好，希望多展示一些股票并分页。重叠实测（12-18）：长线池 12 只与小涨池 100 只交集 4 只（601918、603883 为小涨连绵；002468、603939 为逆势慢牛/弱市防守）；与新扩到 20 只后交集 7 只（+002293、600060、603939 等）。两者是不同口径：小涨连绵/逆势慢牛是「当下形态 + 弱市防守资格」的每日名单，长线池是「业绩 3 期正增长 + ROE≥8% + 户数下降 + 站上 MA120」的月度池子，重叠票只是同时满足两种观察口径。
- 后端：`config/longterm_pool.json` 与 `src/services/longterm_pool_service.py::DEFAULTS` 的 `pool_size` 12→20（`industry_cap` 仍 2、月度复核与保留老成员规则不变）；新增 `SPARK_BARS_POINTS=30` 与 `load_spark_bars(codes, as_of)`（从 `stock_daily` 读近 30 根复权 OHLC，用 `adjusted_ohlc` 复用）；`api/v1/endpoints/workbench.py::_longterm_pool` 给每个 row 补 `spark_bars`（`db_path` 传入已校验的本地库路径）。
- 前端：`WorkbenchPage.tsx` ⑦ 长线观察行内加 `CandleSparkline`（testId `longterm-pool-candle-spark`，30 根）；新增 `longtermPoolPage` 状态与 `LONGTERM_POOL_PAGE_SIZE=10`，用现有 `ListPager` 分页；`PeerListKey` 增加 `longterm_pool`，跨名单标「也在长线池」；空快照文案「池子固定20只」；`api/workbench.ts` 行类型补 `spark_bars`。`tests/test_longterm_pool.py` 增扩池断言、`tests/test_workbench_longterm_pool.py` 增 30 根日 K 用例、`WorkbenchInteractions.test.tsx` 增「分页 + 30 根日 K」用例并更新「池子固定20只」。
- 验证：`test_longterm_pool.py` + `test_workbench_longterm_pool.py` 8 项通过；`WorkbenchInteractions.test.tsx` 49 项通过；lint 0 error（2 个既有 warning）、build 通过；`build_longterm_pool.py --as-of 2026-12-18 --force` 重算 `qualified=28 pool=20/20`，12-18 首页缓存行 20 只、`spark_bars` 全部 30 根。
- 限制 / 回滚：`spark_bars` 只画图形，不改选股门槛与评分；池子扩到 20 只后行业上限 2 仍保留，合格候选 28 只中银行等重复行业会被跳过；回滚 = `pool_size` 改回 12、移除 `spark_bars`/分页/`longterm_pool` peer 标签并恢复文案「固定12只」。

## 2026-12-21 迷你日 K 放宽到近 30 个交易日

- 需求：用户反馈指标改成网格后迷你日 K 显示太少，「能否显示 30 个交易日」。
- 后端：`scripts/scan_triggers.py::SPARK_BARS_POINTS = 30`（覆盖全部触发组 `_spark_bars`）；`src/services/strong_watch_service.py::SPARK_BARS_POINTS = 30`（观察名单与领涨参照）；`src/services/defensive_moat_service.py` 新增 `SPARK_BARS_POINTS = 30`，`load_spark_bars` 与 `spark_dates = metric_dates[-SPARK_BARS_POINTS:]` 同步（防守主榜/相对强势/固定观察）。`METRIC_BARS = 61` 原本足够 30 根，无需扩大窗口。
- 前端：`Sparklines.tsx::CandleSparkline` 宽度桌面 112→168px、compact 手机 72→108px，aria 改「近 30 个交易日 K 线」；`api/workbench.ts` 类型注释同步。
- 测试 / 数据：`tests/test_strong_watch.py::_make_db` 夹具从 27 天扩到 35 个交易日（否则 30 根断言拿不到足量数据）；后端三组测试 91 项通过；用新逻辑重建 12-18 `scan_20261218.json`、`snapshot_20261218.json`、`strong_20261218.json` 与 `home_20261218.json`，实测 strong 12+12、slow 124、trigger_scan 289 行 `spark_bars` 均 30 根。
- 回滚：四处 `SPARK_BARS_POINTS` 改回 20、`load_spark_bars`/`spark_dates` 切片改回 `[-20:]`，前端宽度与 aria 文案恢复 112/72 与「近 20 个交易日 K 线」即可；不改策略阈值或筛选逻辑。

## 2026-12-21 小涨连绵 · 逆势慢牛指标对齐

- 需求：用户反馈「业绩 营收 与下一行 上涨 靠齐，其他类似」。原 `SlowClimbMerged.tsx` 的 `RowMetrics` 用 `flex-wrap` + `gap-x-4`，各行列宽随内容变化，列起点无法对齐；报告期是裸 span，与其它指标不同款。
- 改动：`apps/dsa-web/src/components/workbench/SlowClimbMerged.tsx` 新增 `MetricRow`（左侧固定 `w-8` 标签 + `grid` 主体 `grid-cols-2 sm:grid-cols-3 lg:grid-cols-6`）与 `MetricCell`（空占位保持列位置），业绩/小涨/防守三行各 6 格，跨行同列起点对齐；报告期改为 `Metric label="报告期" value={report_period}`；`Metric` 标签与数值之间保留空格文本（测试按文本断言 `净利同比 +50.00%`）；「业绩未通过」缩进改为 `sm:pl-10`，移动端不挤压；标签 `whitespace-nowrap` 防折行。
- 验证：`npx vitest run src/pages/__tests__/WorkbenchInteractions.test.tsx` 48 项通过；`npm run lint` 0 error（2 个既有 warning）；`npm run build` 通过。
- 限制 / 回滚：只调整展示层（列对齐与标签样式），不改数据、排序、筛选或文案；超大值（如 20 日超额位数多）仍可能接近列宽，由 `gap-x-3` 保证最小间距。回滚 = 恢复 `RowMetrics` 原来的 `flex flex-wrap gap-x-4` 结构与报告期裸 span 即可。

## 2026-12-21 聚焦池飙升榜识别修复、权重调整与降级标注

- 背景：用户反馈每日复盘 ⑥ 聚焦池「感觉没有什么用」。回测 11-27~12-17（15 个交易日）聚焦池 12 只 T+1/T+3/T+5 相对全市场中位超额 `+1.14 / -0.21 / -2.34pp`，与热榜前 20 的 `+1.01 / -0.17 / -2.78pp` 几乎一致；根因：① `WEIGHTS` 注意力合计 68 分（结构仅 12），排序等于热榜复制；② `_index_hot` 读 `up_rows` 里不存在的 `up_rank`，24 分有效权重从未触发（24 个快照两榜交集恒 0）；③ 聚焦池自身未剔除北交所/科创板，6/300 行被 API 事后丢弃（今日第 12 名 688058 宝兰德）。另 `lhb/limit_up/structure` 为 0 的周末快照仍输出 `status=ok`。
- 后端 `src/services/focus_pool_service.py`：`WEIGHTS` 改为 `structure 30 / lhb 20 / hot_rank 14 / hot_up 14 / limit_up 14 / concept 8`；`_index_hot` 对 `up_rows` 按 `board=="up"` 或 `rank_jump` 识别飙升榜并写 `up_rank=1` 哨兵；新增 `_is_hidden_board` 在入池前剔除 `4/8/920/688/689`；新增 `_degraded_dimensions/_status_for`，缺失龙虎榜/涨停池/结构指标时标 `degraded` 维度并将 `status` 置为 `degraded`。未采用金额/主动性/超额连续缩放（回测显示连续缩放会稀释结构权重，3 日超额从 +1.45 降到 +1.02pp）。
- 联动：`api/v1/endpoints/workbench.py::_focus_pool` 透出 `degraded`；`scripts/build_focus_pool.py` 打印 `degraded`；`src/services/review_shortlist_service.py` 与 `apps/dsa-web/src/components/workbench/ReviewShortlist.tsx` 接受 `degraded` 状态的聚焦池作为优先核查候选；`apps/dsa-web/src/api/workbench.ts` 类型补 `degraded`；`WorkbenchPage.tsx` `listSummary`、首屏模块检查、⑥ 分区支持 `degraded` 并展示缺失维度提示与「降级」，权重悬停与短板说明更新为 30/20/14/14/14/8 与结构 30 分。
- 验证：`tests/test_hot_board_focus.py` 19 项 + `tests/test_review_shortlist.py` 17 项通过（新增飙升榜无 `up_rank` 识别、隐藏板块过滤与降级、权重顺序、degraded 优先核查预览 4 个用例）；前端 `WorkbenchInteractions.test.tsx` 48 项通过（新增 degraded 提示用例）、`npm run lint` 0 error（2 个既有 warning）、`npm run build` 通过；用新逻辑重建 12-18 与 12-21 聚焦池（12-18 `status=ok` 12 只，前 3 变为思创智联、中创环保、西安饮食）、`scripts/build_workbench_home.py --date 2026-12-18` 重建首页缓存（shortlist=rules 复用 3 只）。
- 限制 / 回滚：回测仅 15 个交易日（T+3/T+5 样本 11~13 天），只能说明方向一致；资金/结构强度仍为二值计分（理由里展示金额与主动性），5 日超额仍偏弱；降级快照在周末/夜间窗口仅反映热榜注意力。回滚 = 恢复旧 `WEIGHTS`、`_index_hot` 旧赋值、移除 `_is_hidden_board`/`_degraded_dimensions` 与前端/API 的 `degraded` 支持、还原 `_structure_risk` 调用方对 `status=='ok'` 的判断即可。

## 2026-12-20 个股快讯风险解除/澄清识别、重复合并与误报忽略

- 背景：用户反馈同一票常同时出现利好与利空难以判断；卓翼科技「冻结资金已解除」被误判为监管风险；兴业科技同票同日出现多条重复「监管/合同风险」；已证伪或解除的旧风险无法从事件列表/风险码表撤下。
- 后端 `stock_event_service.py`：`classify_event` 在 critical 判定前新增 `RISK_RESOLVED_RE` / `RISK_DENIAL_RE` + `RISK_WORD_RE`，将解除冻结/留置/诉讼结案等判为 `risk_resolved`（风险解除，利好），辟谣/澄清不实判为风险澄清（中性）；`build_events` 记录每票最新风险解除日，清理该日及之前的旧 `risk_critical`/`risk` 事件并移除对应 `risk_codes`；同票同类型且金额一致的重复事件按最新一条合并，写 `merged_count`；新增 `_load_ignores` / `_ignored` 读取 `config/stock_event_overrides.json`。
- 前端：`WorkbenchStockEvent` 增 `merged_count`；`StockEventNews.tsx` 将 `risk_resolved` 归入「解除/终止」筛选并给出成功/中性徽标，展示「合并 N 条」；同票同时存在利空与利好后标「多空并存」。
- 配置：新增 `config/stock_event_overrides.json`（默认空 `ignore` 列表），支持按 `code`、`event_id`、`title_contains`、`date` 忽略误报；不删除本地新闻缓存，也不写数据库。
- 验证：后端 `test_stock_event_service.py`（9 项，含解除/澄清分类、旧 critical 清理与风险码清除、重复合并、override 忽略）+ `test_workbench_stock_news.py` 8 项 + `test_workbench_hot_board_refresh.py` 12 项共 29 passed；前端 WorkbenchInteractions 47 项 passed，lint 0 error（2 个既有 warning）；用真实缓存验证 002531/002369/002674 分类与输出。
- 限制 / 回滚：仍无事件数据库，所有判定基于本地新闻快照 JSON；新增规则是关键词启发式，可能仍有个别误判，用 override 配置兜底。回滚移除新正则、`resolved_at`/合并/`_ignored` 逻辑及对应前端展示即可。

## 2026-12-19 个股快讯剔除 ST、移除重大风险票摘要条

- 后端 `stock_event_service.py`：`RISK_DAYS` 90→180；`_is_st_name` 跳过 ST / *ST；事件同类型按日期倒序；`risk_codes` 按日期倒序输出并更新限制说明。
- 前端 `StockEventNews.tsx`：过滤 ST 事件，删除独立的「重大风险票」摘要条（下方采集事件列表已展示）；`EventPulseSummary.tsx` / `WorkbenchPage.tsx` 风险码表同步剔除 ST，风险码表继续供应其它策略行标记；`workbenchDisplay.ts` 提供 `isStStockName`。
- 验证：后端相关 15 passed；前端 WorkbenchInteractions 46 passed；lint/build 通过。
- 回滚：恢复 `RISK_DAYS=90`、移除 ST 过滤与倒序，恢复重大风险票摘要条即可。

## 2026-12-19 每日复盘打开慢修复

- 根因：跨自然日后 `_cache_key` 含热榜锚点变化，同日旧缓存被判不匹配 → API 返回 `pending` 并后台重算（14:50 实测 53.1s，`load_bars` 首次读约 104 万行），前端每 3s 轮询且整页停在生成中；首页 API 载荷 1.5MB。
- 后端：`workbench.py` 新增 `_home_disk_fallback`（键不匹配时先返回同日 stale 载荷并继续重算）与 `_client_home_payload`（仅 API 响应裁掉 `defensive_moat`/`strategy_picks`/`lhb`/`news` 和未展示触发组，减 409KB；磁盘缓存/导出保留完整字段）。
- 前端：`WorkbenchPage.tsx` 对 `stale && rebuilding` 继续每 3 秒静默轮询（不闪 Loading），完成后自动替换旧载荷。
- 验证：后端工作台相关 118 passed；前端工作台相关 65 passed（WorkbenchInteractions 45 项）；lint/build 通过。
- 回滚：去掉 stale fallback 与响应裁剪，恢复轮询只看 pending / load 非 silent 即可。

## 2026-12-18 炸板跟踪并入 ③、重叠票标签与触发导航收敛

- `WorkbenchPage.tsx`：移除独立 ⑤ 炸板后跟踪 `ReviewSection`，摘要与入口并入 ③ 炸板底部，③ 标题摘要加「跟踪观察中 N 只」；新增 `PeerBadges` 跨名单提示（⑥ 聚焦池 / ⑧ 强势观察 / 小涨连绵 / 百日新高互标，小涨通过 `SlowClimbMerged` 新增的 `peerBadges` 渲染）；⑩ 触发扫描分类导航只显示当日有命中的分组。
- 验证：前端工作台相关测试 64 passed（WorkbenchInteractions 44 项）、lint 0 error（2 个既有 warning）、build 通过；后端未改。
- 回滚：恢复 ⑤ 独立分区、移除 `PeerBadges`/`peerSets`/`peerBadges` 属性、恢复全部分组导航即可。

## 2026-12-18 每日复盘首屏收敛与个股事件优先

- 首屏：`WorkbenchPage.tsx` 在优先核查下挂载 `EventPulseSummary.tsx`（重大风险 / 利好催化去重票数与代表股票，点击打开个股快讯）；移除 ③ 炸板、④ 涨停、今日热榜、小涨连绵的 `defaultOpen`，分区仍按会话记忆开合。
- 个股快讯：`StockEventNews.tsx` 以采集事件为主列表、市场快讯放进第二层折叠；筛选拆分为重大风险 / 利好催化 / 订单大单 / 监管合同风险 / 解除终止；`WorkbenchPage.tsx` 分区摘要优先显示事件数。
- 后端：`stock_event_service.py` 新增 `_ai_target_items`（全部 critical + 最近 8 条利好催化，`AI_CATALYST_LIMIT=8`，`AI_PROMPT_VERSION=stock_events_v2`），`generate_ai_analyses` 只补缺失并复用指纹缓存；`workbench.py` 抽出 `_apply_stock_event_feed` / `_preheat_stock_event_ai`，`_build_home_payload(..., ai_shortlist=True)` 夜间预热事件 AI，异常不阻断首页。
- 验证：后端工作台相关 106 passed；前端工作台相关测试 61 passed（WorkbenchInteractions 41 项）；Web lint 0 error（2 个既有 warning）、build 通过。
- 回滚：移除 `EventPulseSummary` 挂载并恢复默认展开；前端恢复旧筛选与平铺；后端移除预热调用、恢复旧 AI 选择逻辑与 prompt 版本即可（不回滚风险码口径）。

## 2026-12-18 长名单分页与个股采集事件

- 分页：新增 `ListPager.tsx`；`SlowClimbMerged.tsx`（20 只/页）、`WorkbenchPage.tsx` 触发扫描（5 只/页）、④ 涨停（15 只/页）、个股快讯（10 条/页）、`StockCatalysts.tsx`（3 组/页、组内 10 只/页）全部由展开改为上一页/下一页。
- 个股事件：新增 `src/services/stock_event_service.py`，扫描 `data/cache/stock_news/<日期>/` 与 `company_news/`，分类 `risk_critical` / `risk` / `order_cancel` / `order_big` / `order`；立案/被抓/留置等 hard rule 超级利空并生成 `risk_codes`，`annotate_risk_flags` 把风险传给其它策略行；订单/大单标「待验证」并分析金额/毛利率/营收占比。新增 `StockEventNews.tsx` 与 `POST /api/v1/workbench/stock-news/ai`，`stock_news` 增加 `collected_events`/`risk_codes`/`event_ai`，首页 schema 30。
- 验证：`tests/test_stock_event_service.py` 4 passed；后端相关 26 passed；前端 WorkbenchInteractions + StockCatalysts 44 passed；lint 0 error；build 通过；12-18 事件 32 条（重大风险 8、订单/大单 6、其它风险 18），risk_codes 13；8000 服务已重启并校验 API schema 30。
- 回滚：前端恢复展开按钮并删除 `StockEventNews` 入口；后端停止 `_attach_stock_events` 和 `stock-news/ai` 路由即可，`stock_news.items` 原市场快讯逻辑不变。

## 2026-12-18 小涨连绵合并列表排版调整

- 需求：用户反馈列表数字全红看着累、三行指标挤在一起，且「详情与口径」里的财报公告日/ROE 口径/防守状态/画像标签没有价值。
- 实现：`SlowClimbMerged.tsx` 将指标拆成固定标签列（业绩/小涨/防守）+ `gap-x-4` 的指标项，数值统一中性字体取消红绿涨跌色；删除 `Detail` 折叠块和详情渲染，仅保留业绩未通过时的简短原因；AI 缓存解读若存在仍展示。
- 验证：WorkbenchInteractions 36 passed；lint 0 error；build 通过；8000 服务已重启。

## 2026-12-18 小涨连绵与弱市防守合并

- 需求：合并「小涨连绵」与「弱市防守 · 逆势慢牛」到一个地方，补业绩逻辑并按业绩优先排序；暂不做交易/T 规则。
- 实现：`defensive_moat_service.py` 抽出 `_evaluate_ticker` 并新增 `evaluate_codes`；`workbench.py` 新增 `_slow_climb_merged` 生成 `sections.slow_climb`（slow climb + moat 并集、双重重合去重、统一业绩 A/B/C/D，默认有业绩在前；`HOME_CACHE_SCHEMA` 29）。前端新增 `SlowClimbMerged.tsx` 替换独立弱市防守卡片，并从 `TRIGGER_GROUPS` 移除小涨连绵；保留 `sections.defensive_moat`、`trigger_scan.items.slow_climb` 和导出/上涨线索读取路径。
- 验证：`tests/test_workbench_slow_climb_merged.py` 2 passed；`test_defensive_moat_service.py` 等 29 passed；前端 WorkbenchInteractions 36 passed；真实 12-18 合并数据 124 只、有业绩 62、双重重合 6。
- 回滚：移除 `sections.slow_climb` 装配和前端合并分区，恢复原独立弱市防守卡片及触发扫描小涨连绵分组即可。

## 2026-12-18 每日复盘隐藏策略矩阵观察

- 需求：用户询问「策略矩阵观察」是否还有必要，考虑去掉。
- 实现：核对当天 8 只命中里 6 只重复百日新高、2 只趋势且质检全部偏弱；`WorkbenchPage.tsx` 删除「策略矩阵观察」卡片及 `strategyPicksQuality/strategyPicksSummary` 辅助函数；导出脚本移除该分类；后端 `_strategy_picks` 仍在首页载荷中供优先核查候选合并，`/personal-strategies` 完整卡片保持。
- 验证：前端测试改为断言该区块不渲染，lint/build 通过；未改矩阵产物和后台接口。
- 回滚：恢复前端区块及导出分类即可。

## 2026-12-18 复盘账本改为当日百日新高

- 需求：用户查看「复盘账本」中的百日新高，发现全是 12-02 等历史日期的样本，不是今天的新高名单。
- 实现：`api/v1/endpoints/workbench.py` 新增 `_hundred_day_high(review_date)`，读 `kline_signal_snapshot` 当日 `hundred_day_high` 并补 `stock_daily` 涨跌，首页 sections 用 `hundred_day_high` 替换 `review_ledger`（schema 27→28）；`WorkbenchPage.tsx` 改为「百日新高」当日卡片，展示质量分/图形标签/量比/市值/距高点/此前命中次数/理由；旧账本函数与生成数据保留给周总结。
- 验证：新增后端测试 2 项 + 旧账本 4 项、前端 34 项通过，lint/build 通过；2026-12-18 读取到 6 只当日百日新高并重建首页、重启服务。
- 回滚：恢复首页 `review_ledger` 渲染与旧账本区块即可。

## 2026-12-18 ⑦ 长线观察改为月度长线选股池

- 需求：用户指出长线不是每日扫描后显示一下就消失、每次换股票；要按业绩、股东下降、小涨连绵图形等明确规则选出真正的长线并持续跟踪。
- 实现：新增 `src/services/longterm_pool_service.py`（业绩连续3期正增长、ROE≥8%、股东户数下降、收盘>MA120、月线正收益≥50%、12月涨幅 0~80%、250日回撤≤30%，业绩40+筹码25+趋势35 打分，12只/行业上限2，月度复核且老成员未破门槛不换股）、`scripts/build_longterm_pool.py`、`config/longterm_pool.json`；`api/v1/endpoints/workbench.py` 新增 `_longterm_pool` 读快照并补最新价，首页 ⑦ 由 `longterm_changes` 换成 `longterm_pool`（`HOME_CACHE_SCHEMA` 27）；`WorkbenchPage.tsx` 改为长线池卡片，显示规则、首次入选/在池月数、理由、退出与备选；`run_workbench_postprocess.sh` 增加 `longterm_pool --if-due` 并默认关闭旧每日自动建案；`.env.example`、`scripts/export_eastmoney_watchlist.py` 同步。
- 验证：2026-12-18 实际生成 `data/cache/workbench/longterm_pool/longterm_pool_20261218.json`：28 只合格候选、入池 12 只（卫星化学、瑞芯微、春风动力、药明康德、亿联网络、申通快递、密尔克卫、益丰药房、中国船舶、老百姓、海康威视、新集能源）；新增后端测试 6 项、前端 WorkbenchInteractions 测试通过；重建 12-18 首页并重启服务后可看到 ⑦ 长线观察。
- 回滚：删除新服务/脚本/配置并恢复前端旧 `⑦ 长线变化` 区块与旧自动建案默认值即可；不改其它策略和账本。

## 2026-12-18 复盘账本只保留百日新高前向验证

- 需求：每日复盘「复盘账本」中只有百日新高有价值，龙虎榜分档回溯基本不看，页面每次展开后信息过多。
- 实现：`api/v1/endpoints/workbench.py` `_review_ledger` 过滤 `replay_rows` 中的龙虎榜档位（`source` 以 `lhb` 开头或 `label` 以「龙虎榜」开头），接口返回空 `replay`，不再下发约 1100 条龙虎榜明细；`WorkbenchPage.tsx` 删除「补录回溯」展示与 `LedgerSpread` 组件，账本只显示「百日新高」前向验证，筛选类仍在折叠区；`WorkbenchReviewLedger.replay` 标注为兼容空字段。生成端 `review_ledger_service`、周总结和账本快照不变。
- 验证：`tests/test_workbench_review_ledger.py` 4 passed（新增隐藏龙虎榜回溯用例）；`WorkbenchInteractions.test.tsx` 35 passed；Web lint 0 error（2 个既有 warning）、build 通过；重建 `home_20261218.json` 后 `review_ledger.replay` 为空、页面只显示百日新高。
- 回滚：移除过滤逻辑并恢复前端补录回溯区块及 `LedgerSpread` 即可；不改账本生成与历史数据。

## 2026-12-16 ③ 炸板改为统计封板成交额与封板大单买

- 需求：用户说明统计炸板的目的是看**封板时多少资金在涨停价成交**，再结合大单判断是否有大资金封板买入；此前展示炸板后回落/开板累计成交没有意义。以中央商场为例核对分笔：封板期间在 3.49 涨停价成交 2.96 亿（占全天 39.0%），其中主动买盘 4534 万（3 笔均 ≥100 万，同时也是 ≥20 万大单买），主动卖盘 2.50 亿；此前主列显示的是首次炸板后 5 分钟低于涨停价成交 2402 万（3.2%），既不是封板成交，也遗漏后续封板/炸板。
- 实现：`src/services/break_window_service.py` 新增 `_seal_stats()`：分笔口径统计首次封板后所有在涨停价成交的累计金额 `seal_trade_amount / seal_trade_ratio`，以及主动买/卖盘 `seal_buy_amount / seal_sell_amount`、其中 ≥20 万快照的 `seal_big_buy_amount / seal_big_sell_amount`；历史 5 分钟线按收在涨停价的 bar 近似封板成交额，方向字段为 None。同步修正东财分笔 09:15~09:25 集合竞价虚拟撮合快照被计入成交额的问题（中央商场 EM 合计 14.87 亿 → 过滤后与腾讯 7.58 亿一致）。`api/v1/endpoints/workbench.py` 透传新字段；`WorkbenchPage.tsx` ③ 表主列改为「封板成交额 / 占全天 / 封板大单买」，列名「首次炸板 / 封板成交额 / 占全天 / 封板大单买」，说明文案明确只算涨停价成交、不是封单也不是净流入。保留 `moment_* / open_*` 字段供炸板跟踪页和历史研究，不改评分、阈值或 schema 版本。
- 验证：`tests/test_break_window.py` 新增封板成交/买卖方向/大单分类、多炸板开板累计及集合竞价过滤用例；相关后端 27 项、前端 34 项通过，lint/build 通过；刷新 12-16 20 只炸板窗口缓存、重建首页并重启服务后，中央商场显示封板成交额 2.96 亿 / 39.0% / 封板大单买 4534 万。
- 回滚：移除 `_seal_stats`/新字段计算与透传，恢复 ③ 表旧列（`炸板时资金` = moment 或 `开板成交额`）及文档即可；不改评分/阈值/历史研究口径。

## 2026-12-16 聚焦池补齐结构指标与优先核查规则说明

- 需求：每日复盘「优先核查」规则预览里出现大量「未确认」，需要说明选择规则并补齐缺失的结构确认。根因是聚焦池此前只给 `hotspot` 方法候选（8 只）提供 20 日超额/MA20，热榜/龙虎榜/涨停候选即使实际站上 MA20 也被判 `in_structure=False`，统一显示成「结构未确认」。
- 实现：`scripts/build_focus_pool.py` 新增 `_structure_metrics()`，用本地复权日线 `coalesce(close_adj, close)` 为全部候选计算 20 日超额与 MA20 偏离并传入 `build_focus_pool(metrics=...)`；`src/services/focus_pool_service.py` 新增结构状态 `confirmed / below_ma20 / underperform / missing_ma20 / missing` 与 `excess20_pp/dist_ma20` 字段，结构分仍只在「跑赢 + 站稳 MA20」时计 12 分；`review_shortlist_service` 与 `ReviewShortlist.tsx` 将结构缺口写成具体原因（扣 MA20 偏离/超额/数据缺失），并在优先核查下增加「怎么排的」规则说明；聚焦池行内证据维度显示低于 MA20 / 超额缺口和悬停详情。
- 验证：`tests/test_hot_board_focus.py` 新增全候选结构指标用例，`tests/test_review_shortlist.py` 新增结构缺口文案用例，相关后端 61 项通过；前端 Vitest 33 项、lint（0 error，2 个既有 warning）、build 通过；重建 12-16 聚焦池后 12 只中 11 只结构确认、仅青山纸业明确为「低于 MA20 1.2%」，优先核查规则预览前三为双环传动、二六三、浙大网新，结构风险消失，剩余均为催化/风险公告事实。
- 回滚：移除 `metrics` 入参与 `_structure_metrics`，恢复 `ReviewShortlist.tsx` 规则说明/精细风险文案及聚焦池结构维度旧展示即可；不改阈值、候选并集或其它策略。

## 2026-12-16 触发扫描下跌榜排序对齐当前平均日跌幅

- 需求：每日复盘「短期急跌榜」按短期跌幅与用时排序，但不能取下跌途中某几天的历史跌速：已横盘多日或今日已反弹的票不应继续靠前（如卡莱特今日反弹后无价值），长虹美菱这类当前自高点 3 天跌约 25% 的票应进入前列；「急涨急跌后止跌」按峰至谷短期跌幅优先。
- 实现：`scripts/scan_triggers.py` 的 `sharp_drop_sort_key` 改为今日是否收跌（今日上涨/反弹排后）→ `drop_pct / peak_age_days`（当前未修复跌幅 ÷ 高点以来交易日数，越负越前）→ 当前 `drop_pct` → `peak_age_days` → `breach_drop_pct` → 快速拉升 → 代码；`detect_sharp_drop` 新增 `today_pct`，`build_reason` 补当前平均日跌幅与今日涨跌；`decline_sort_key` 对 `crash_stall` 先按 `drop_pct`（峰至谷跌幅深优先）、同跌幅再看 `move.pct_per_day`（跌速），已失效仍排最后。`WorkbenchPage.tsx` 短期急跌行摘要改为显示当前跌幅、高点以来交易日、平均日跌幅和今日涨跌（不再用跌破段 `move` 做主摘要），分组说明改为「当前平均日跌幅多的靠前，今日反弹靠后」；`config/triggers.json` 与个人策略/扫描文档同步。
- 验证：pytest `tests/test_scan_triggers.py`（更新 sharp_drop 当前平均日跌幅优先、今日反弹排后、同日均看当前跌幅用例，新增 crash_stall 深度优先/同跌幅看跌速/失效置后用例）通过；Web lint/build 与 WorkbenchInteractions 测试通过。已重算 12-16/12-15 触发扫描与首页缓存并重启服务。
- 回滚：恢复旧排序键与页面旧摘要/文档文案即可；不改阈值、名单和数据结构。

## 2026-12-15 个股详情页专业 K 线与 AI 分析

- 需求：个股页需要像专业软件一样查看 K 线和个股信息，同页完成 AI 分析，不再来回切换。
- 实现：引入 `lightweight-charts`，新增 `StockKlineChart`（OHLC 蜡烛、成交量独立副图、MA5/10/20/60、十字光标行情条、日/周/月线与 60/120/250/500 交易日区间）与 `StockAiPanel`（自动读最近报告、展示操作建议/趋势/核心结论/关键点位、按需调用 `analysisApi.analyzeAsync` 并轮询任务、打开 `ReportMarkdownDrawer`）。`StockProfilePage` 重排为「顶部收盘与估值摘要 + K 线/AI 双栏 + 个股资料页签 + 长线跟踪/研究过程」；周/月线聚合日期改为周期内最后交易日；K 线工具函数放 `src/utils/kline.ts`。
- 验证：`npm run lint`（0 error，2 个既有 warning）、`npm run build` 通过；Vitest `WorkbenchInteractions.test.tsx` + `kline.test.ts` 34 项通过；pytest `tests/test_workbench_kline_resample.py` 通过；重启 Web 服务后无头浏览器验证 600177/600519 页面画布与 AI 报告正常渲染、无控制台报错。
- 回滚：移除 K 线/AI 组件与页面改动，卸载 `lightweight-charts`，恢复 `_resample` 日期键即可；不改数据库/策略/通知链路。

## 2026-12-15 每日复盘分类导出自选股 txt

- 需求：每日复盘页面模块多，先按分类导出 txt，按需选择导入东方财富（例如炸板不导入）。
- 实现：新增 `scripts/export_eastmoney_watchlist.py`，读取最新 `home_*.json` 或 `--date` 指定日期，按重点核查、聚焦池、强势观察（主榜/领涨参照）、弱市防守（主榜/转弱失效/固定观察/业绩待验证）、策略矩阵观察、触发扫描各分组、涨停、炸板、热榜、龙虎榜、长线变化、近期炸板再涨停、上涨线索拆成独立文件；`import/` 下仅放一行一个 6 位代码的纯文本，`00_清单.txt`/`00_预览.txt` 仅供查看。已生成 2026-12-15 的导出（26 个非空分类）到 `data/exports/eastmoney_watchlist/20261215/`。
- 验证：新增 `tests/test_export_eastmoney_watchlist.py` 3 项通过；`py_compile`、`flake8` 通过。
- 回滚：删除脚本、测试与生成目录即可；未改策略、数据源或现有接口。

## 2026-12-14 修复日 K 复权 OHLC 口径混用

- 问题：排查其他日 K 时发现触发扫描「短期急跌」301190 的 11-17 蜡烛为 `[27.9, 27.9, 26.71, 26.91]`，而原始 OHLC 是 `[27.9, 28.19, 27.0, 27.2]`。根因：`stock_daily` 只有 `close_adj/high_adj/low_adj` 没有 `open_adj`，`scan_triggers.load_bars` 与 `strong_watch_service._load_spark_bars` 用复权高低收配原始 `open`，除权日出现混口径。
- 修复：新增 `src/services/adjusted_ohlc.py`，统一生成复权 OHLC SQL 表达式（`open` 按 `close_adj/close` 缩放，高低缺失时同比例兜底，缺复权列回退原始价）；接入 `scripts/scan_triggers.py`、`src/services/strong_watch_service.py`、`src/services/defensive_moat_service.py` 和 `api/v1/endpoints/workbench.py` 的 `/kline/{code}`。重建 12-14 触发扫描/强势观察/防守快照与首页缓存，并重启 Web 服务。
- 验证：`pytest tests/test_scan_triggers.py tests/test_strong_watch.py tests/test_defensive_moat_service.py tests/test_adj_close_backfill.py` 95 passed；`py_compile`、`flake8` 通过。重建后 301190 11-17 K 线为 `[27.6, 27.89, 26.71, 26.91]`，每日复盘全部 351 条 K 线逐根与库内复权 OHLC 一致；个股页 `/kline/301190` 11-17 返回 open 27.6025 / high 27.8894 / low 26.7121 / close 26.91。
- 回滚：移除 `src/services/adjusted_ohlc.py` 并恢复四处调用；快照与首页缓存重建即可恢复旧展示，无 schema 变更。

## 2026-12-14 弱市防守：修复指数补齐失败导致的日 K 滞后

- 问题：用户反馈雅戈尔 12-14 日 K 与当日上涨记忆不符。核查：`stock_daily` 个股 12-14 已同步（600177 开 9.31 / 高 9.85 / 低 9.30 / 收 9.80，+5.26%），但 `000300` 沪深 300 停在 12-11；19:00 `structure_scan_daily.sh` 调用 `backfill_index_daily.py` 时因 Baostock 黑名单失败，防守模块按指数基准日网格取 61 日与 K 线窗口，导致分区实际算到 12-11（雅戈尔最后显示 12-11 的 9.31）。
- 修复：`scripts/backfill_index_daily.py` 指数抓取增加 Baostock → 腾讯 → 东财回退，已补入 `000300` 12-14（收 3998.25）；`defensive_moat_service` 个股 K 线改按 `as_of` 取库内最新日线，指数基准落后时置 `stale` 并在 limitations 写明基准日；重建 `snapshot_20261214.json` 与 `home_20261214.json`。
- 验证：新增指数回退与 stale/日 K 回归用例；`pytest tests/test_backfill_index_daily.py tests/test_defensive_moat_service.py` 21 passed；`py_compile` / `flake8` 通过。重建后雅戈尔 12-14 K 线 `[9.31, 9.85, 9.30, 9.80]`，close 9.80，20 日 13.95%。
- 回滚：恢复 `backfill_index_daily.py` 与 `defensive_moat_service.py` 改动即可；数据库补齐与首页缓存均为本地数据产物，无 schema 变更。

## 2026-12-14 每日复盘隐藏研究案跟踪入口

- 需求：用户反馈每日复盘的研究案跟踪入口「有点鸡肋」，先从每日复盘隐藏。
- 实现：移除 `apps/dsa-web/src/pages/WorkbenchPage.tsx` 的「⑨ 研究跟踪」入口链接；保留 `/workbench/research` 路由、`WorkbenchResearchPage`、后端 `sections.research_observe` / `sections.todos` 字段及夜间观察/复核流程，仍可直接通过 URL 访问。同步每日复盘玩法、策略目录与基线说明。
- 验证：`WorkbenchInteractions` 新增「每日复盘不再显示研究跟踪入口」断言并全部 30 项通过；`npm run lint`、`npm run build` 通过。后端未改。
- 限制 / 风险：研究页无每日复盘入口，只能直接访问 URL；首页载荷字段保留，不影响其它调用方。
- 回滚：恢复 `WorkbenchPage.tsx` 中「⑨ 研究跟踪」Link 块即可；无数据或配置迁移。

## 2026-12-14 上涨线索：过滤行情播报与泛行业噪声

- 需求：12-14 `002467 二六三` 的核对时间线 14 条里，多数是工信部 IDC 计费、美光 NAND、SK 存储、阿波罗/澳新银行行业快讯，以及「急拉涨停/2连板」「85股股东户数」等行情播报和仅提及，用户反馈是垃圾新闻。
- 实现：`stock_catalyst_evidence.py` 增补 `TAPE/RECAP` 噪声词（评级、ETF、涨超/跌超、盘中/收盘、封板、涨停潮、附股、N 天 M 板等）；`stock_catalyst_service._usable_event` 过滤仅提及、纯行情播报（保留澄清/风险反证）、非 actionable 的 sector 新闻和投资者套话/股东会/募集资金变更/投资成立公司等例行公告；热榜 F10 板块只展示，行业关联优先用热度关键词与涨停行业。
- 验证：12-14 重建后 002467 时间线 14→0（未找到明确催化）；全部事件 312→79、仅提及 64→0、行情播报 170→14（剩余均为澄清/风险反证）；`with_primary` 12→8。`tests/test_stock_catalyst_service.py` 18 项通过，相关测试合计 38 项通过。
- 限制：仍保留直接公司事件中未匹配动作词的业务进展/增资/权益变动等供核对；行业关联仍是弱证据，不把行业消息当个股确认。

## 2026-12-14 今日重要事件：过滤纯行情播报题材

- 需求：12-14「题材热点」三条均为「浙江荣泰，急拉涨停！人形机器人概念爆发」「603448、603158，尾盘涨停」等标题新闻，没有可核事件，用户反馈没有价值。
- 实现：`src/services/market_event_service.py` 把题材词拆成事件词与热度词，只保留带上市/融资/政策/量产/订单等可核事件词、且覆盖 ≥2 只股票的同题材报道；纯行情播报标题过滤；`_theme_identity` 忽略「两大」等泛化名称。同步修正「教育部」被 `"教育" in text` 误命中教育方向的问题。`ImportantEvents.tsx` 来源标题为空时兜底显示「原文」。
- 验证：12-14 首页重建后 `hot_themes=[]`，`hot_theme_note` 说明只收带可核事件词的同题材聚合；主事件方向改为养老科技/康复机器人/智能穿戴；`tests/test_market_event_service.py` 23 项通过。
- 限制：仍不要求官方确认，带事件词的传闻仍可能作为「待核」线索展示；重大事件门槛不变。

## 2026-12-14 每日复盘新增弱市防守 · 逆势慢牛

- 新分区：`sections.defensive_moat`（首页缓存 schema 26），位于策略矩阵观察之后；市场偏弱时默认展开。后端 `src/services/defensive_moat_service.py` 纯本地计算，页面请求不联网。
- 资格：非 ST/科创/北交所/B 股，20 日均额 ≥1 亿，财报最多落后两期，净利 >0、ROE ≥5%，且营收/净利增长或股息率 ≥4% 至少一项。防守：20 日超额 >0、波动 <35%、60 日回撤 ≤12%、下跌日抗跌率 ≥60%。主榜再加至少一个趋势标签（连涨/上涨结构），把 12-11 的 142 只防守池收敛到 29 只。
- 分级与状态：A/B/B?/C/D；净利同比缺失单列「数据不足」。每日快照跟踪今日新增/持续入选/趋势转弱/资格失效；首次运行不标新增，技术失效最多 2 个交易日观察，财报硬失效立即退出。固定观察显示未达标原因（如中谷物流波动 36.88%、抗跌率 58.82%），业绩不合格但防守强的股票单独折叠为「相对强势 · 业绩待验证」，不计入主榜。
- AI：`POST /api/v1/workbench/defensive-moat/ai`，只覆盖主榜前 8、新增、转弱/失效和 C 级承压票；同日同事实指纹缓存复用，不参与资格判定。模型不可用时确定性主榜不受影响。
- 前端：抽出 `Sparklines.tsx` 复用 20 根 OHLC 日 K；`DefensiveMoat.tsx` 单列、默认 8 只、筛选和展开状态写 sessionStorage，手机端筛选横向滑动。策略标签、分级和状态统一为中性 Badge/文字，财务与防守数字不再红绿着色；手机端日 K 缩为 72px 并放到标签行右侧，避免挤压财务文字。
- 策略矩阵观察：每日复盘「策略精选」降级为「策略矩阵观察」，默认折叠；质检全部偏弱时只显示命中数与风险摘要，不铺明细表。依据：近 30 个矩阵交易日 551 只候选全为偏弱；12-14 命中 20 只（19 百日新高 + 1 趋势、0 业绩）也全部偏弱。策略阈值、矩阵产物与优先核查来源未改。
- 验证：新增 `tests/test_defensive_moat_service.py` 13 项通过；`py_compile`、flake8（新文件 0 错误）、Web `tsc -b`、`npm run lint`（仅既有 2 条 warning）、`npm run build` 通过。12-11 本机漏斗 4,339 → 1,039 → 456 → 155 → 142 → 29，羚锐/苏泊尔/伊利/公牛进入主榜；中谷物流固定观察原因与用户离线实验一致。真实模型未调用。

## 2026-12-13 每日复盘剔除科创板、默认展开与强势 K 线

- 科创板：`market_review_service` 在建池时剔除 688/689，`workbench._drop_hidden_board_stocks` 递归过滤各分区，`scan_triggers` 用根配置 `exclude_boards=["star"]` 全局剔除；涨停/炸板/跌停家数、触发扫描 counts 跟着变，不在前端只藏行。
- 折叠：`ReviewSection` 支持 `defaultOpen` 并记录 open/closed；③ 炸板、④ 涨停、今日热榜默认展开；热榜内飙升榜默认折叠，人气榜保持展开。
- ⑧：`strong_watch_service` 补 `spark_bars`（近 20 根 OHLC），并剔除科创板；强势观察主表和领涨参照显示日 K。
- 验证：新增 `tests/test_workbench_board_exclusions.py`，`test_strong_watch.py` 覆盖 688 过滤与 OHLC；12-11 首页载荷 0 个 688/689 行，复盘涨停 56、触发扫描 counts 由 57/60/19 等降为剔除后值；Web 交互 28 passed、lint/build 通过。

## 2026-12-13 短期急跌榜增加每日迷你 K 线

- 需求：像「小涨连绵」那样在列表里给短期急跌榜加 K 线，要能按日看出红绿，不需要日期轴。
- 实现：`_spark_bars()` 输出最近 20 根 OHLC（`spark_bars=[open, high, low, close]`，不带日期）；并挂到所有触发的公共 `base`；前端 `CandleSparkline` 放大到 112×34，红涨绿跌，所有分组共用。旧快照仍可按 `slow_climb.spark` 画收盘折线。
- 验证：`tests/test_scan_triggers.py` 69 passed，断言 OHLC 合法；12-11 快照各分组命中行均带 20 根 K 线，页面 33 个预览行均渲染；Web 交互 28 passed、lint/build 通过。

## 2026-12-13 短期急跌榜补充反弹过程标记

- 需求：下跌过程中是否有像样反弹；反弹后次一交易日继续跌要标「反弹失败」；连续小阳线要标「小阳修复」。
- 实现：`sharp_drop` 新增 `_sharp_drop_repair()`。默认从阶段低点反弹 ≥6%（`rebound_pct_min`）且次一交易日收跌 → `failed_rebound`；连续 ≥3 根小阳、单日涨幅 ≤3% → `small_yang_repair`。输出 `rebound_flags`、`rebound_note` 及关键数值；阈值在 `config/triggers.json` 的 `sharp_drop`，页面在名称旁显示徽标，详情里写低点/反弹幅度/次日跌幅。
- 验证：`tests/test_scan_triggers.py` 69 passed（新增失败反弹、小阳修复两例）；12-11 中京电子标出「12-09 低点 → 12-10 反弹 +10.01% 后，次一交易日 -7.67%」，岳阳兴长标出连续 3 日小阳；Web 交互 28 passed、lint/build 通过。

## 2026-12-13 短期急跌榜改为未修复跌幅优先

- 口径：用户要求急跌幅度靠前、同时看扫描日仍未修复的跌幅；急跌后已经修复的票不能因为跌破 20% 那一段快而排在仍在深跌的票前面。
- 实现：`sharp_drop_sort_key` 改为 `drop_pct`（高点至扫描日，越深越前）→ `peak_age_days`（时间越短越前）→ `breach_drop_pct`/`crash_speed`（跌破段深度与速度）→ 快速拉升 → 代码；页面说明改为「未修复跌幅优先，再看时间」。
- 验证：`tests/test_scan_triggers.py` 67 passed；12-11 快照重跑后 57 只，前 5 为华是科技（-34.57%）、全筑股份（-32.76%）、汇洲智能（-31.49%）、盛剑科技（-31.18%）、中京电子（-30.58%）；Web lint/build 通过。

## 2026-12-13 刷新快讯不再重建整页

- 现象：点「刷新快讯」后接口清空首页缓存，前端 `load(true)` 触发整页重算，页面回到「2026-12-11 的复盘正在生成中」，当前阅读位置和展开状态丢失。
- 修复：后端重抓后只重算 `sections.stock_news` 并回写已缓存的 `home_<YYYYMMDD>.json`，清除进程内 memo 但不删除整页缓存；响应带新分区。前端把新分区合并进当前 `data`，不再发第二次 `home?refresh=true`。无缓存时保持当前页面，不在刷新快讯请求里冷算整页。空结果（有快照但没有命中关注票）摘要显示「已抓取 N 条 · 暂无相关」，不再误报「待更新 / 当日快讯未抓取」。
- 验证：`tests/test_workbench_stock_news.py` 5 passed（新增缓存局部更新用例）；`WorkbenchInteractions.test.tsx` 28 passed，断言刷新成功后 `getHome` 不增加、 新快讯标题出现；Web lint 0 error、build 通过。

## 2026-12-13 每日复盘上涨线索、全量池和热榜实际覆盖

- 首页缓存版本 25，`sections.stock_catalysts` 独立于热度解释和三名单初筛。夜间热榜归纳前先补快讯和两榜个股新闻，最终首页补资料、筛前置证据，再做初筛。页面重算不请求模型或补采披露。
- `stock_catalyst_evidence` 汇总本机新闻和 `catalyst_disclosures` 的批量公告、重大合同、巨潮与互动易答复。`stock_catalyst_service` 核对首封和多日区间，拒绝跨票编号、事后新闻和未核实传闻；未知允许留空。初筛不发送股票身份、原始标题或事件 ID。热榜只补概念，聚焦池 / 策略精选只补标签；慢涨取扫描前 12 只，避免候选再次膨胀。
- 2026-12-11 本机快照只读回放：57 只涨停全部进入核查，浙大网新 09:49:13 首封，留存的当日相关报道均晚于首封；首页引用 12-13 热榜两榜合计 14/30 行有 AI 解释，16 行为原始证据。免费源单独试取成功，不回填旧日；无公告结果时巨潮接口可能抛出 KeyError，按单源缺口处理。模型用离线样例验证，未发起计费调用。

- 收尾：候选从 178 收窄到 93（涨停 / 炸板全量、强势观察的观察名单、慢涨前 12 只、波段上涨；热榜 / 聚焦池 / 策略精选只补概念或标签），慢涨无 move 时以第 20 根日线回退起点；AI 超过 80 只有证据候选时明确显示未送模型数量；页面炸板窗口及时间线统一显示「炸板 / 炸板后」，组摘要不再默认列股票名。验证：后端相关 202 项通过；Web 上涨线索 5 项、相关 37 项通过，lint / build 通过；全量 Web 1,284 项仍有 4 项既有失败（治理 / 设置 / 告警 / 决策页，未改 HEAD 亦可复现）。首页 002708 显示「炸板 13:37:15」。

## 2026-12-13 每日复盘短名单与按需展开

- `review_shortlist_service` 在首页统一剔除北交所后合并三份同日观察名单；`sections.review_shortlist` 只使用本地依据、风险及经过校验的编号。夜间最终 `home` 可生成 AI 结果；页面重算只复用同日、相同输入的快照，否则按聚焦池原顺序预览。原始候选和事后验证不回写。
- 工作台长名单与账本默认收起，支持从摘要跳转聚焦池及从个股页返回。2026-12-11 快照在 1440px 桌面默认可见个股去重后从 99 只降至 3 只（规则预览）；390px 手机展开主要表格未导致页面横向溢出。
- 验证：后端相关离线测试 205 项、Web 相关测试 38 项通过，Web lint 和构建通过。真实模型未调用，离线覆盖合法弃选、异常降级、输入变化失效、刷新复用；全仓 flake8 曾发现既有 `scripts/track_from_board.py:45` 缺少 `Optional` 导入（本次一并补齐），补齐后 flake8 0 错误。

## 2026-12-11 每日触发扫描按行情区间阅读

- 工作台⑩从新扫描快照读取 `move`，不在页面猜日期、算交易日或重排旧快照；下跌组先按跌速再按原有形态证据裁剪名单。修正 `flow_dip` 峰谷耗时；入围窗口和次日复核不变。
- 单日扫描 `--write --out-dir` 现在与回补一样尊重指定输出目录，便于隔离验收。测试覆盖窗口、排序、快照保存及页面折叠。
- 验收：12 月 10 日 5,215 只行情复跑，核对日期边界与组内顺序；相关后端 87 项通过，前端构建通过。全量 Web 测试有 4 项失败，在未修改的 HEAD 也能复现。

## 2026-12-13 ⑩ 新增「急涨短回踩再涨」观察组

- 需求：用户要在今日触发扫描里单独看「突然开始上涨 → 只回调 2~3 天、幅度不大 → 立即又开始上涨」的票，典型如浙大网新；热榜的底部回踩筛选保留。
- 实现：`scripts/scan_triggers.py` 新增 `detect_quick_pullback()` 和 `quick_pullback` 触发；`config/triggers.json` 增加参数块（波段高点取近 12 日、距今天数 2~8；启动低点在前 10 日；拉升 15%~80%、≤10 日；回调 2~3 日、-15%~-2%；回踩低点不破启动低点 5%；今日 +≥2% 且收盘 ≥MA10；回踩均量不高于拉升末 5 日均量）。`evaluate()` 在 `sharp_drop` 后追加该触发，排序按「前面涨势优先、再看今日反弹」，理由写启动/波段/回调/再涨与缩量。
- 前端：`WorkbenchTriggerItem` 增加 `base_low/base_date/swing_high/swing_date/swing_age_days/rally_days/rally_gain_pct/pullback_low/pullback_date/pullback_days/pullback_pct/resume_delay_days/resume_pct/volume_shrink`；`WorkbenchPage.tsx` 增加「急涨短回踩再涨」组与⑩标题。
- 验证：`pytest tests/test_scan_triggers.py -q` 67 passed；12-11 全市场扫描命中 60 只，浙大网新第 4（`近 8 日 5.27（11-23） → 7.46（+41.56%，12-03）；回调 3 日 -14.34%（6.39，12-08）；今 +10.01% 再涨；回踩缩量 0.95x；MA10 6.94`）；首页缓存重建后 API 与页面均显示 60 只、前 5 只与 600797 一致；Web lint 0 error（2 条既有 warning）、build 通过。
- 限制：只用本地日线，不识别题材、不预测第二波；60 只说明这是宽观察池，页面默认只展示前 5 只；科创板未在该组排除，若要只看主板需另行配置。

## 2026-12-13 热榜「底部回踩再涨」图形筛选

- 需求：用户要在今日热榜里筛出「类似浙大网新：底部涨起来 → 回调幅度不大 → 继续涨，同时有概念支撑」的票。
- 实现：`hot_board_service` 新增 `_load_recent_bars()` / `_base_pullback_pattern()` / `annotate_hot_patterns()`；`build_hot_board()` 给每行写 `pattern`（底部低点、波段高点、底部涨幅、回踩低点/幅度/天数、MA20、概念数、分数）。条件：底部→波段高涨幅 20%~80%；回踩 3%~15%、2~8 个交易日；回踩低点不低于底部 5%；今日收盘站上 MA20 且重新走强；至少 2 个东财概念标签。
- 前端：`WorkbenchHotBoardRow` 增加 `pattern`；热榜卡顶部加「全部 / 底部回踩再涨 N」筛选，命中行加标签，悬停显示完整底部→高点→回踩→再涨路径。
- 验证：`pytest tests/test_hot_board_patterns.py` 4 passed；热榜相关测试共 61 passed；12-13 快照命中 5 只：浙大网新（底部 5.27 → 高 7.46 +41.6% → 回踩 6.39 -14.3%/3 日 → 今 8.13）、九安医疗、杭钢股份、航锦科技、每日互动；页面已点击筛选验证。
- 限制：只做图形事实，不判断后续；概念数来自东财标签，概念多不等于受益。

## 2026-12-13 热榜题材标签补东财 F10

- 现象：用户指出热榜 AI 分析「感觉不是东财的」——浙大网新当日明明有华为、DeepSeek，AI 只写算力/东数西算。排查发现 `stock_hot_keyword_em` 只取前 2 个热度关键词，且该接口本身不含 DeepSeek；东财 F10 `CoreConception` 的 `ssbk` 里同时有「华为鲲鹏」「DeepSeek概念」。
- 修复：`hot_board_service` 新增 `load_em_concept_boards()`（F10 单次请求，过滤行业/地域/昨日涨停/融资融券/龙虎榜等状态词，只留题材词）；`collect_evidence()` 合并公司新闻标题与 F10 标签，排序为「新闻命中题材 > 华为 > 热度关键词 > 其余 F10」；`build_ai_prompt()` 的概念标签同样合并 F10；`REASON_PROMPT`/`AI_PROMPT` 要求优先写 DeepSeek/华为/算力这类区分度高的题材。
- 验证：`pytest tests/test_hot_board_reasons.py tests/test_hot_board_focus.py tests/test_workbench_hot_board_refresh.py tests/test_hot_board_fetch_retry.py -q` 57 passed；12-13 真实快照：浙大网新逐只 why=`涨停2连板，龙虎榜净买2.05亿；DeepSeek、华为鲲鹏、算力租赁`，总述=`浙大网新（人气榜第1，华为鲲鹏/算力租赁/DeepSeek/信创…）`；页面已刷新确认。
- 限制：F10 是增强项，单次请求失败只少几个标签，不影响榜单；热度关键词仍保留热度值，F10 标签不带热度。

## 2026-12-11 今日重要事件：个股快讯题材热点

- 需求：用户指出只看官方/供需重大事件会漏掉「DeepSeek 上市/估值」这类未证实但可被资金炒作的题材，需要把同题材多票报道聚合成线索，同时明确不是受益确认。
- 实现：`src/services/market_event_service.py` 新增 `COMPANY_NEWS_DIR` 读取 `data/cache/company_news/` 当日个股快讯；`_theme_identity()` 把「DeepSeek 概念早盘拉升」与「DeepSeek 冲刺万亿估值」归为同一题材；`_hot_theme_groups()` 只保留同题材 ≥2 只或强热度词的分组，过滤板块涨跌幅/资金流向/龙虎榜/复盘稿；`_build_hot_themes()` 生成 `hot_themes`，方向写「短线题材偏利好（待核）」并明确「可能被短线资金借题发挥」。
- 前端：`apps/dsa-web/src/api/workbench.ts` 增加 `hot_themes`/`hot_theme_note`；`ImportantEvents.tsx` 在重大事件下单列「题材热点（消息驱动，待核）」，可展开方向、盘面、题材线索与来源。
- 验证：`pytest tests/test_market_event_service.py -q` 21 passed（新增题材聚合/例行稿过滤用例）；`pytest tests/test_workbench_contracts.py tests/test_workbench_regressions.py tests/test_workbench_trigger_scan.py -q` 64 passed；真实 12-11 数据产出 2 条：DeepSeek（5 只个股快讯）与量子科技；页面已确认显示，Web lint 0 error、build 通过。
- 限制：只覆盖本机已采集的 `company_news`，不是全市场；题材映射是热度线索，不证明上市/估值/合作等事实，也不构成个股受益或买卖建议。

## 2026-12-09 个股快讯否认语义修正

- 现象：`000555 神州信息` 的「抗量子密码等领域无在手订单及技术储备」被个股快讯标成「利好」，实际是异动公告里的辟谣/清零，属利空。
- 根因：`_news_polarity` 先匹配利好词「订单」，没有处理「无/没有/不涉及/澄清」等否定语义；另一条拆分标题「没有……在手订单」也没有命中连续短语。
- 修复：`api/v1/endpoints/workbench.py` 新增 `_DENIAL_WORDS` + `_DENIAL_RE`（否定词 + 0~30 字 + 利好宾语），否认语义优先判利空；补 `tests/test_workbench_stock_news.py` 用例（含拆分写法）。
- 验证：`pytest tests/test_workbench_stock_news.py tests/test_stock_news_filter.py -q` 10 passed；重启 `main.py --webui-only` 后重算首页，页面两条神州信息均显示「利空」。

## 2026-12-09 市场风险扫描与短期急跌口径

- 需求：查 A 股大股东质押情况、估算「再跌多少触及平仓线」；整理近期政策密度与政策关心股票；把查找过程留档；短期超跌只按「近 N 日最高收盘 → 今」算跌幅和交易日数。
- 数据源：AkShare `stock_gpzy_pledge_ratio_em`（周频全市场比例）、`stock_gpzy_individual_pledge_ratio_detail_em`（逐笔明细，含预估平仓线）；本机 `news_flash` 缓存（每条带 LLM 的 category/strength/sectors/stocks）。
- 新增：`scripts/pledge_risk_scan.py`（全市场质押市值分布 + 高质押股明细，输出 `data/pledge/`）；`scripts/policy_density_scan.py`（政策事件去重、密度、部委/关键词、方向/个股，输出 `data/policy/`）；`docs/market-risk-scan.md` 记录口径、脚本、快照与限制，并登记到 `docs/INDEX.md`。
- 短期急跌（2026-12-10 简化口径）：剔除 ST；从当前下跌段最近局部高点算，当前至少跌 10%；5 个交易日内跌破 20% 即入榜，去掉 3/4/5 天 25%/30%/35% 阶梯；按跌速（跌破 20% 当天的跌幅 ÷ 天数）排序，快速拉升只作同速时的次序；展示第几天跌破 20%、跌速和 1~5 日逐日跌幅；上市 5~24 根 K 线的新股只跑该榜；`WorkbenchPage.tsx` 文案同步；`tests/test_scan_triggers.py` 覆盖 2 天 20%、3 天 25%、慢跌排除、短历史、峰值口径与跌速排序。
- 短期急跌板块过滤（2026-12-10）：用户口径「先不展示科创板」；`config/triggers.json` 新增 `sharp_drop.exclude_boards=["star"]`，`detect_sharp_drop()` 按 board 直接返回 None，普通与短历史两条调用链都传 board；补 `test_sharp_drop_excludes_star_board`，12-09/12-10 快照重跑后 0 只 688/689，12-10 由 63 条降到 53 条。
- 口径限制：东财「预估平仓线」恒为质押日收盘价 × 0.56（非合同真实值），老质押未复权会失真；政策密度只覆盖本机约 13 天缓存，不能回答历史年度密度；LLM 关联个股只是线索。
- 验证：`py_compile` 通过；`pytest tests/test_scan_triggers.py -q` 59 passed；`npm run lint` 0 error（2 个既有 warning）、`npm run build` 通过；两个扫描脚本均实际跑通（质押 20261204、政策 20261127~20261209）。
- 回滚：删除两个新脚本与 `docs/market-risk-scan.md`，撤销 `scan_triggers.py` / `WorkbenchPage.tsx` / `tests/test_scan_triggers.py` / `docs/CHANGELOG.md` / `docs/INDEX.md` 的对应改动即可，无数据迁移。

## 2026-12-09 夜间后处理失败排查与修复（admission / longterm_evidence / home 回执）

- 现象：首页首屏告警「步骤 admission 失败（failed，exit 1）；步骤 longterm_evidence 失败（failed，exit 1）；缺少步骤回执：home」。
- 根因：
  1. admission：`scripts/track_from_board.py` 固定请求 `信号日+30天`；exchange-calendars 4.13.x 的 XSHG 数据止于 2026-12-31（实测 4.13.4 相同），12-02 起 `DateOutOfBounds`，连续 6 个交易日没有自动建案。
  2. longterm_evidence：12-07 候选扫描建入 B 股 900937（`auto_screen/earnings_improve`）；东财户数明细对 B 股返回空响应，akshare 内部 `TypeError: 'NoneType' object is not subscriptable`，`--refresh-sources` 单票失败按设计返回 1。
  3. home 回执：`EXPECTED_STEPS` 含 home，但 home 回执在首页载荷生成并缓存之后才写，载荷里的 `missing_steps` 必然含 home；30 分钟后的后台重算自动消失，属自引用误报。
- 修复：`src/core/trading_calendar.py` 新增 `calendar_bounds()`；`track_from_board._review_at()` 截断窗口 + 末段回退 + 越界提示升级；`fetch_sub_new_holders.fetch_gdhs_detail_codes` 跳过 900/200 B 股；`select_longterm_candidates` 排除 B 股（`_is_excluded_board`）；`EXPECTED_STEPS` 移除 home。
- 验证：相关 pytest 49 + 57 passed；手动重跑 2026-12-09 admission（exit 0；当日额度已被 LHB 账本 track 占用，新建 0）与 longterm_evidence（exit 0，日志 `[SKIP] gdhs detail 900937: B 股无东财户数明细`）；重建首页缓存后 `failed=[] missing=[]`，页面首屏告警消失。
- 遗留观察：`count_signal_tracks_for_date` 把同日 LHB 账本 track 也计入 30 条建案额度——正常夜间顺序（admission 先于 lhb_daily_review）不受影响，但事后手工重跑 admission 会因额度为 0 不建案；是否按来源拆分额度待定。

## 2026-12-07 复盘评审修复（账本日期边界 / 聚焦池 MA20 / 首屏摘要）

- 需求（用户评审结论）：先修会误导判断的地方，再改首屏布局；不调选股权重、不改市场转折阈值、不换主题。
- 根因与修复：
  1. **账本读到未来**（`workbench.py:_review_ledger`）：找不到当日文件时取目录最新一份 → 11-19 页面显示 12-04 数字。改为只取 `<= 复盘日` 的最新快照并标 `stale`，页面显示实际截止日；无快照返回 pending。
  2. **MA20 缺值仍加分**（`focus_pool_service.py`）：`dist is None` 时仍计结构分并写「站稳 MA20」。改为只有「超额 > 0 且 dist >= 0」才计分；缺失时如实显示超额并标「结构未确认」；行内新增 `in_structure` / `structure_missing_ma20`。
  3. **回溯摘要像策略建议**（`WorkbenchPage.tsx:LedgerSpread`）：只吃 replay，且写「优先跟好的一档」。改为「补录回溯」口径：标 `matured/n` 到期数、与前向档位对照判断，不再下策略结论。
  4. **跨日徽标**：热榜卡「⑥ 聚焦 / ⑧ 强势 / ⑧ 领涨」只比 code。现在比对 `as_of`，不同日显示「MM-DD 曾入池/曾强势/曾领涨」，页头写「复盘 X｜热榜 Y｜横截面 Z」。
  5. **首屏**：新增「先看这里：今天变了什么」卡（日期条、`market.deltas` 环比、失败步骤/未就绪模块、聚焦池前 3 只预览＋缺失证据、锚点跳完整池）；涨跌色统一 `changeTone`（红涨绿跌）；聚焦池手机端卡片列表。
- 后端新增 `market.deltas`：跌停/涨停/炸板/封板率/站上 MA20 与上一交易日对比，MA20 两侧都用 `turn_signal_context`（新增 `prev_trade_date`），只展示、不参与判定。
- 验证：新增 `tests/test_workbench_review_ledger.py`（3 条）+ 聚焦池 2 条边界用例，相关 27 passed；工作台既有测试 21 passed；`py_compile` 通过；真实数据：11-19 账本 pending、12-04 环比「跌停 15→57、站上 MA20 50.1%→25.0%、涨停 87→37」；Web lint 0 error / build 通过。
- 回滚：撤上述文件改动即可，无数据迁移；不改账本产物与评分权重。

## 2026-12-04 工作台短线视图收敛（热榜 / 涨停 / 龙虎榜 / 折叠）

- 需求（用户评审结论）：A 股短线为主，短线原料不再折叠；长线可以收起。龙虎榜现在只是辅助证据，不该铺金额和席位；「每日决策卡 + 次日回显」当前难做，本轮不做。
- 改了什么（纯前端展示，未动接口 / 缓存 / 算法）：
  1. `WorkbenchPage.tsx`：⑦ 长线卡默认折叠，摘要带「N 条有启动痕迹 · 跟踪 M 条」；⑥ 位置、策略精选、复盘账本、研究入口保持不变。
  2. 热榜：名字后固定输出事实标签（涨停 / 炸板 / 资金买 / 资金卖），再接原有的 ⑥ / ⑧ 联动；概念只留名称、热度值进 `title`；盘面行补近 5 日涨幅；`why` 只在 `why_src === 'ai'` 时展示，避免与事实行重复；去掉两榜各自的 `max-h/overflow` 内层滚动。
  3. 涨停：名字后新增「开板 N 次」（`break_count`），连板后新增东财涨停统计（`limit_stat` 6/4 → 6天4板，连续涨停不标），行业后新增当天该行业涨停家数（`industry_limit_up`）。
  4. 龙虎榜收敛：新增 `workbenchDisplay.ts`，净额 ≥1 亿才产出「资金买 / 资金卖」短标签，金额统一 `wanText` 成「亿」；⑥ 的 `龙虎榜净买 N 万` 理由改写成 `资金买 N.NN亿`；⑩ 小涨连绵证据只留一条方向 + 金额；原 16 分权重未动。
  5. ⑩ 横盘组：默认 `<details>` 折叠，标题写「共 N 只（点开看）」；分组计数与次日复核逻辑未改。
- 验证：`npx vitest run src/pages/workbenchDisplay.test.ts` 5/5 通过；`npm run lint` 仅 `StockScreeningPage.tsx` 既有 2 条 warning；`npm run build` 通过；浏览器实测 `home_20261204` 快照（1440×1000）：④ 显示「开板 7 次」「首板 · 3天2板」「IT服务Ⅱ · 3 家涨停」，热榜 26 行标签与近5日涨幅正常，⑦ 与横盘组默认 `open=false`，⑥ 理由显示「资金买 12.95亿」。
- 风险 / 限制：只改展示，不改评分与名单；`why` 在 `why_src !== 'ai'` 时不再显示，信息仍可从盘面与悬停证据核对；涨停统计与行业家数取不到时按原样留空。
- 同日修订（用户反馈）：`TURN_TONE.flushing` 由 `danger` 改 `default`，「转折：出清中（左侧）」不再红色；热榜与 ④ 的事实标签改用 `Badge` 主题徽标（涨停 / 资金买 = `info`，炸板 / 开板 = `warning`，日前炸板 / 资金卖 = `default`），与 ⑥ 聚焦 同一套配色，去掉白底红字。浏览器实测计算样式：转折 `bg-elevated/75 + text-secondary-text`，资金买与 ⑥ 聚焦同为 cyan；`npm run lint` / `npm run build` 通过。
- 同日再修订（用户反馈：界面太拥挤）：① 今日重要事件每条改 `<details>`，默认只露标题 + 类目/状态/时间，点开才看方向、盘面与原文；② 板块卡整表收进 `<details>`，摘要写「按涨停家数列出前 N 个行业」；③ 热榜人气榜把「概念 / 盘面 / 主营 / 内外销 / 为什么热」压成一行 flex 事实，`CompanyClues` 拆出 `CompanyClueFacts`（行内事实）与 `CompanyClueMore`（更多明细，默认收起），④ 涨停表继续用原 stacked 版；热榜的飙升榜改 4 列紧凑表（序号 / 股票 / 涨幅 / 跃迁），顺带修正原先 `up_rank` 为空导致序号全是「—」的问题。实测 12-04 快照：事件卡高度约 179px，热榜单行高度约 75px；新增 `CompanyClueFacts/More` 测试，`CompanyClues` 原 5 项与事件 3 项测试均通过，lint 0 error、build 通过。
- 同日第三次修订（用户反馈：从 ⑤ 返回会跳到顶部）：
  1. `WorkbenchPage` 用 `useLayoutEffect` cleanup 把 `window.scrollY` 按 `history entry`（`location.key`）写进 `sessionStorage`；必须用 layout cleanup——路由切到独立页后文档变短，浏览器会把 scrollY 夹到 0，passive cleanup 只能存到 0（实测第一次实现存了 `0`）。
  2. 返回（`navigationType === 'POP'`）且首页数据渲染完成后再 `window.scrollTo`，`pending` 占位期间不滚，避免高度不够被夹回顶部。
  3. 新增 `hooks/useWorkbenchBack.ts`：页内「返回每日复盘 / 返回工作台」在有历史记录时走 `navigate(-1)`（变成 POP），直接打开子页面或带 Ctrl/⌘/Shift 时保留原 href；已接到 ⑤ 炸板跟踪、研究跟踪、短线方法、个股页四个入口。
  4. 新增 2 项测试（POP 恢复、卸载保存），并把「热榜与涨停共用公司线索」的计数从 3 改为 2（飙升榜不再渲染公司线索）；`WorkbenchInteractions` 22 项、lint、build 通过；浏览器实测 ⑤ 返回 4989.5→4989.5、研究页 7531.5→7531.5、个股页 6385→6385。
- 回滚：撤 `workbenchDisplay.ts`、`workbenchDisplay.test.ts` 与 `WorkbenchPage.tsx` 本轮展示改动即可，无数据迁移。

## 2026-12-07 股票分组扫描脚本

- 需求：把讨论过的中谷物流/东阿阿胶/伊利股份/银行等标的固定分组，并把「有业绩、低波、跌幅小、连续阳线、股息率」的查找过程固化成脚本。
- 实现：`config/stock_watch_groups.json` 维护分组与 6 位代码；`scripts/scan_stock_groups.py` 复用本地 `stock_analysis.db`、`watch_earnings_divergence.load_earnings` 的 Q3 缓存、`stock_fhps_em` 分红缓存，计算收益/回撤/波动/振幅/成交额/连阳/股息率，输出 Markdown/JSON；`--screen steady|dividend|upstreak` 支持全市场复用同一套门槛。
- 稳健性：默认剔除金融股；`local_data_suspect`（周末行/近似直线）不参与筛选；分红缓存独立；不接入页面、不改现有工作台逻辑。
- 验证：`tests/test_scan_stock_groups.py` 3 项通过；分组输出 55 行、`steady` 23 行、`dividend` 25 行、`upstreak` 8 行；`docs/stock-group-scan.md` 已补使用口径。

## 2026-12-03 每日复盘「今日重要事件」（P0）

- 需求（用户评审结论）：「不是再建一套新闻分析，而是把本机已经识别的重要事件接进每日复盘」；历史基准率暂缓，外部评论不作为上线条件。
- 根因：每日快讯 `_market_news()` 只做去噪/排序，晚间快照只有 60 条，漏掉 12-02 15:05 的特种化工集团组建；复盘统计只来自涨停池，没有把「事件—影响链—行情观察」接起来。
- 改了什么：
  1. 新增 `src/services/market_event_service.py`：按 `review_as_of` 读同日 `news_flash`，用同日 `market_news` 补充；同标题去重、同主体合并；只留达到门槛的重大事件、最多 3 件，不因未推送或没有关联股票排除。`important=false` 的政策/产业/资金面事件只要命中事件词仍进入候选，再按重大门槛过滤。
  2. 每卡拆成事实来源、影响链（核验路径）、当天观察、待核实清单、风险；模型个股只作「待核线索」，关注池命中不升级为受益证据；没有同口径行业数据时明确写「无同口径板块数据」，不拿整个化工板块代替。
  3. 盘前/交易时段/午间休市/盘后发布按来源时间分开：全部收盘后 →「盘后发布」；混合来源标对应时段，不把盘后首发推断成「回顾」。`sources[]` 逐条带 `session`。
  4. 工作台首页组合层 `sections.important_events`，前端新增 `ImportantEvents.tsx` 放在 ① 复盘之前；`HOME_CACHE_SCHEMA` 18→22。历史日期只读当天文件，缺数据写「未覆盖」，不伪造「今日无大事」。
  5. P1 最小留存：`data/cache/workbench/events/events_<日期>.json` 保存事件、`first_seen_at` 和首次 `mapping_basis`；只对最新视图写入，历史回放不补写。
- 验证：`tests/test_market_event_service.py` 14 项、`ImportantEvents.test.tsx` 3 项通过；真实 2026-12-02 数据：特种化工卡（15:05/16:18，after_close=true，无股票）与电子布卡（13:04 交易时段 + 19:31 盘后发布，宏和科技 broken/+6.06%/13:35）同时出现；12-01/11-30 不混入 12-02 事件。首页快照 schema 21，事件留存已落盘。前端构建/类型检查通过，服务重启后页面核对。
- 复核修复（2026-12-03）：
  1. Docker：`market_event_service` 不再导入 `scripts.fetch_market_news`；缓存路径移到运行时 `src/services/market_news_cache.py`，新增无 `scripts/` 的导入测试。
  2. 事实状态：组织类事件按原文区分 `confirmed/proposed/denied/announced`，默认只给核验路径；集团是否获批与上市公司是否有关联/资产注入分开判断，补「拟组建/方案尚未获批」「否认组建」「已正式组建」「批准组建 + 否认资产注入」「不予置评」反例。
  3. 同一政策归并：优先用引号内专项名称（如「智赋万企」），其次用政策动作 + 年份/国家数（如免签延长 49 国至 2028）；12-02 智赋万企、12-01 49 国免签各合并为一张卡。
  4. 同口径行情：按 `sector_counts` 完整行业计数 + 只读板块行情缓存取精确行业，事件卡只接受精确名称/已核实别名，不再用「综合交通枢纽→综合」「物流园区→物流」这类前缀匹配；11-30 化学制药补为 +2.41%、涨停 2 / 炸板 1，备注只列缺失字段。
  5. 时段：按盘前（<09:30）/交易时段/盘后发布（≥15:00）标注，不再把盘后首发叫「回顾」，07:49 不会显示成盘中；卡片观察文案同步。
  6. 历史首见：`persist=False` 且无留档时不再填当前时间，`first_seen_at` / `mapping_basis` 只在有留档或最新视图持久化时出现。
  7. 政策归并：同一动作但没有专项名/年份/数量/政策对象时不合并；「对镓出口管制」与「对商用无人机出口管制」保留两张卡。
  8. 午休：11:30–13:00 标「午间休市」，不计入 `has_intraday`，12:45/12:46 不再显示交易时段。
  9. 坏数据：非法 URL 只让该链接置空；归档为合法 JSON `[]` 只丢首见记录；测试缓存写入/读取/回退共用同一 `CACHE_DIR`，并断言落在 `tmp_path`。
- 验证：事件服务 14 项、前端事件组件 3 项；工作台相关后端合计 177 项、前端 28 项通过；Web 构建通过，lint 仅 2 条未改动页面既有 warning；服务重启后页面/API 核对。
- 同日二次修订（用户反馈：只留很热的重大事情；必须判断利好哪些板块/利空）：
  1. 准入门槛：中央/部委正式发文或批复、行业级供需/价格冲击、重大重组/贸易管制才进入卡片；例会、征集、公示、标准、研报、逆回购/MLF、单公司日常公告和例行数据不占位。默认 3 件，宁可不显示也不凑数；`important=false` 只保留仍达到重大门槛的政策/产业事件。
  2. 方向字段：新增 `direction`（verdict / summary / positive / negative / reason / limits / horizon / confidence）。方向按事件类型和板块绑定：重组→结构性偏利好、涨价→上游偏利好/下游偏利空、降价→上游偏利空、出口管制→国产替代偏利好/出口依赖偏利空、政策→对应板块偏利好；证据不足写「方向不明确」，不硬猜。没有反向影响时明确写「暂无直接利空/利好」。
  3. 卡片减法：前端默认只保留「事件 / 方向 / 盘面」三行，原文摘要、影响链、待核清单、风险和来源收进折叠；状态标签缩短为「已确认 / 已发布 / 拟组建 / 待核」等，不再重复堆「上市关系待核」。
  4. 验收：12-02 特种化工（已确认；「特种化工、央企重组、央企改革：结构性偏利好；暂无直接利空」，注明不等于资产注入/全行业涨价）、9 部门 AI 城市治理；12-03 教育（盘前发布，盘面补教育 +1.34%、涨停 1 / 炸板 0）；12-01 机器人出口管制、钴出口暂停、49 国免签。事件服务 20 项、相关后端 94 项、前端 28 项通过，Web 构建通过，服务重启后页面/API 核对。
  5. 缓存轮换兜底：实时快讯文件有容量上限，晚间快讯可能把早间政策挤出；`_merge_archived_items` 读取当天 `events_<日期>.json`，只补回 `major_tier>=2` 且非低价值的已生成事件，按 tier/score 排序后受 limit 限制，避免 12-03 教育卡被 22:42 的晚间快讯轮换挤掉。
- 风险 / 限制：只覆盖本机已采集新闻，不代表全市场无遗漏；方向是事件影响分析，不是因果结论或买卖建议；同口径板块缺失时明确写缺口；事件留存只从上线日起，历史胜率样本不足，不输出数字；外部评论/搜索未接入。
- 回滚：撤 `market_event_service.py`、`market_news_cache.py`、`sections.important_events`、前端组件与类型、schema 21，删除 `data/cache/workbench/events/` 留存文件；不影响涨停统计、热榜和飞书推送。

## 2026-12-02 ⑦长线只留有启动痕迹的票

- 需求（用户原话）：「广汇能源 这样的就不行，几乎没有怎么涨过，25，26年都没有变化……就算业绩好，没有任何的启动痕迹 也不能用」「生益科技 这种倒是可以观察一下」。
- 根因：⑦ 只按「三个报告期净利同比连续改善」建案，没有任何价格启动条件；广汇能源三季净利连续改善（-65.9%→+49.8%→+174.0%），但近 120 日仅 +2.9%、近 20 日 -4.8%、MA20 下行，只是长期横盘里的几根小阳线，也被当成「长线新变化」；生益科技则刚从深度回撤走出连续长阳，却和它混在同一列表里。
- 改了什么：
  1. 新增 `src/services/longterm_launch.py`：读本地 `stock_daily`（优先复权收盘），判 `launch` / `extended` / `none` / `unknown`。启动 = 站上 MA20 且满足任一：近 10 日 ≥8% 且近 5 日 ≥5%；10 日 ≥10% 且 5 日 ≥0；10 日 ≥7 天上涨、累计 ≥5%、单日最大 ≤6%、单日最大回撤 ≥-3%（独立小阳线）；10 日内 ≥9.5% 长阳且近 5 日 ≥5%（涨停脉冲）。5 日 ≥30% 或 10 日 ≥50% 标 `extended`，只观察不追高。
  2. `api/v1/endpoints/workbench.py`：⑦ 每行补 `launch`，`none` 行不进主列表但保留跟踪，返回 `hidden_no_launch` / `hidden_rows`；`_longterm_fingerprint` 加入这批票的最新日线日期，收盘拿到新日线才重算，白天复用夜间缓存。首页缓存 schema 17→18。
  3. `apps/dsa-web/src/pages/WorkbenchPage.tsx`：行内加「有启动痕迹 / 启动中·已加速 / 启动待确认」徽章与启动原因；无启动票收进「已隐藏 N 只」折叠，写明「等走出独立小阳线再看」。
  4. `scripts/select_longterm_candidates.py`：自动建案同样先过启动闸门，`none` 不建案，建案理由追加启动痕迹；`config/workbench_longterm.json` 新增 `launch` 阈值段。
- 验证：`tests/test_longterm_launch.py` 5 项、`tests/test_select_longterm_candidates.py` 14 项、`tests/test_workbench_track_review.py` 21 项通过（工作台相关文件合计 177 项通过）；真实行情 2026-12-02：600256 广汇能源 `none`（近10日 +1.8%、10日仅 4 天上涨、MA20 下行、近120日长期横盘），600183 生益科技 `extended`（近10日 +27.8%、近5日 +33.2%）；首页快照 ⑦ 主列表 3 只（生益科技/风华高科/宏景科技），隐藏 2 只（广汇能源/华海药业）；页面实测 ⑦ 不再出现广汇能源，折叠里可看到隐藏原因。Web 构建通过、相关组件 25 项通过、服务已重启。
- 风险 / 限制：启动判定只看本地日线和价格，不含题材/基本面；阈值是近似的「启动」，一字板/停牌附近仍需人工看；`unknown`（缺数/行情太旧）不隐藏，避免把缺数当没启动；行情库按 `DATABASE_PATH` 读取，隔离库无数据时只标待确认。未跑全量测试、未提交。
- 回滚：撤 `longterm_launch.py`、⑩ 之外的本轮 ⑦ 增量、前端徽章/折叠与 `select_longterm_candidates.py` 的启动过滤，删 `config/workbench_longterm.json` 的 `launch` 段，重建首页缓存并重启服务；研究跟踪记录不受影响。

## 2026-12-02 ⑩急涨急跌与横盘口径收紧

- 需求（用户原话）：「急涨急跌后止跌 这个显示不对的，应该是那种快速上涨，一般都是连续涨停后，急跌那种，比如你现在显示的天下秀就不行，短期涨幅太小」「横盘跌不动 剔除一下 建筑 啥的……什么煤炭之类的；不需要那种市场百亿的」。
- 根因：①crash_stall 只要求 20 日窗口内起涨 ≥30%，没有限制上涨速度，天下秀用 8 天慢涨 31%（仅 1 个涨停、5 日最大 +19.7%）也能进；②stall 只剔除金融名，流通上限 300 亿，建筑/煤炭/钢铁/水泥/地产等低弹性行业和百亿以上大票都留在清单里。
- 改了什么：
  1. `config/triggers.json` 版本 2026-12-02.1；crash_stall 新增 `min_limit_up_streak=2`、`fast_5d_gain_pct_min=25`，起涨段至少 2 连板或 5 日涨幅 ≥25% 才算快速拉升；输出/原因行加 `max_limit_up_streak` / `max_5d_gain_pct`。
  2. stall 的 `nmc_yi_max` 300→100（`>=100` 剔除），新增 `exclude_industry_keywords`（建筑/装修/水泥/煤炭/焦炭/钢/地产/房产/园区/公路/路桥/港口/水运/水务/供气供热/公共交通/电力/发电），并从 Tushare 股票基础表读取行业；名称关键词补建筑/煤炭/煤业等作为无行业数据兜底。
  3. `scripts/scan_triggers.py` 增加行业映射、`_bar_pct`、连板/5日涨幅计算；同步模块文档、limitation 提示与原因文案。
- 验证：`tests/test_scan_triggers.py` + `tests/test_workbench_trigger_scan.py` 59 项通过；新增「天下秀慢涨 30% 拒绝 / 两连板通过」与「行业/100亿剔除」用例。实数据 2026-12-02：crash_stall 49→34（天下秀已剔除），stall 100→49（最大流通 99.2 亿，建筑/煤炭/钢铁/水泥/地产/路桥/港口为 0），首页快照已重建、服务已重启。
- 风险 / 限制：行业映射来自 `data/cache/reference/tushare_stock_basic_list.csv`，缺失时只按名称关键词兜底；5 日 25% 是「快速」的近似，极端一字板/停牌附近仍需人工看；未跑全量测试、未提交。
- 回滚：回退 `config/triggers.json` 的 crash_stall/stall 字段与 `scan_triggers.py` 的本轮增量，重跑 `scan_triggers.py --write` + `build_workbench_home.py --date <日期>`。

## 2026-12-02 工作台滚动卡顿：移除 99 个 backdrop-filter

- 需求（用户原话）：「这个 http://127.0.0.1:8000/workbench 界面，有时候滑动时候，还是感觉有点卡，能否优化一下」。
- 根因：页面约 3,867 个 DOM 节点、桌面 9,828px（展开涨停表后约 11,800px）；`getComputedStyle` 统计到 99 个元素带 `backdrop-filter`（97 个 Badge 的 `backdrop-blur-sm`、页头 `glass-panel-lg`、固定层按钮），长页面滚动时每帧重算模糊区域。box-shadow / 卡片渐变做过 A/B，影响很小；没有滚动监听或动画。
- 改了什么：`Badge` 去掉 `backdrop-blur-sm`（保留半透明底色与边框）；`glass-panel-lg` 改 `bg-card/90` 并去掉 blur / transition-all；Shell 移动菜单按钮、`DesktopUpdateIndicator` 按钮与弹层改实底、去 blur。无布局、信息、数据、排序或交互变更。
- 验证：页面 `backdrop-filter` 99→0；本机无头 Chrome 顺序滚动 90 帧，平均帧间隔约 **27.8ms→21.7ms**（约 36→46fps），>40ms 帧 12→9；空白对照约 16–18ms，说明还有内容绘制成本。移动端 390px 下页面更长（约 14,600px），仍有掉帧，后续可按分区限制预览行数。Web `CompanyClues + WorkbenchInteractions` 25 项通过；`tsc -b` 0 错、lint 仅 2 条既有 warning、`npm run build` 通过；服务已重启。
- 未验证：未在用户实际浏览器/GPU 上做 DevTools 火焰图；无头环境帧率有波动，数字只作相对参考。
- 回滚：恢复 `Badge` / `glass-panel-lg` / `Shell` / `DesktopUpdateIndicator` 的 backdrop 类即可。

## 2026-12-02 公司线索补个股新闻与最新视图业务快照

- 需求（用户原话）：「主营 休闲食品 · 截止复盘日无可用业务快照」「客户/订单 近30日本地快讯未命中」「这些是否完善一下，要怎么获取和下载」。
- 根因：①业务快照按复盘日截止，最新视图回退到上一交易日时，今天采集的资料被拒绝；②市场快讯每天固定60条，单票命中率低，客户/订单只能靠标题碰运气；③按地区分类只认「境内/境外」等词，广西区外/区内被归入其他，内外销显示 0/0。
- 改了什么：
  1. `attach_company_clues(..., business_as_of=...)`：最新视图用今天，历史视图用复盘日；API 用 `_is_latest_view` 判定，首页缓存 schema 15→16。
  2. 新增 `stock_discovery_service.load_stock_news/fetch_stock_news/refresh_stock_news`：东财 `stock_news_em` 按票滚动缓存30天（`data/cache/company_news/<code>.json`，与触发扫描的 `stock_news/<日期>/` 分开）；夜间 `refresh_company_sources` 自动补采；单票失败保留旧条目，无新闻不算错误。
  3. 客户/订单线索：标题命中优先，其次正文按句切分，公司名/简称/代码与客户、订单、中标、合同、供货、采购、签订、交付等词同句才收；异动公告模板否认（「没有任何应披露而未披露的合同/协议」）过滤掉；保留原句 `snippet` 与渠道，前端折叠区内展示原句。
  4. 内外销：`stock_business_service` 扩充海外/境内/模糊词，未标海外/合计的中文区域按境内；旧缓存读取时按名称重算。
  5. 新增 `scripts/fetch_stock_news.py`；`build_workbench_home.py --dump` 可导出含 `company_clues` 的完整 JSON。
- 验证：相关后端 63 项通过；Web `CompanyClues + WorkbenchInteractions` 25 项通过；`tsc -b` 0 错、lint 仅 2 条既有 warning。实数据：000716 业务缓存重算为境内 100%/境外 0%，页面实测主营「采集 2026-12-02」、反复出现热榜 0 日/涨停 3 日；review 12-01 + business_as_of 12-02 实测拿到 12-02 采集的业务；300502 个股新闻正文命中「在手订单充足」并生成 snippet；688636 保留负向线索「获取订单受限」；000716 个股新闻 10 条无客户/订单词，仍显示未命中（不伪造）。夜间最终 `home --refresh-companies` 跑完后：62 只票有 `company_news` 缓存，首页 17 条客户线索（16 条来自个股新闻），中威电子「与海博思创的储能合作已签署订单」、宏川智慧「签署经销商合作合同」等已在页面展示。
- 未验证 / 风险：未跑全量测试、未提交；个股新闻每票约 10 条，首日覆盖有限，靠滚动缓存逐步累积；东财公开接口可能限流；最新视图使用今天资料会在行内标采集日，历史视图不变。
- 回滚：撤本轮增量（API 的 `business_as_of` 调用、`stock_discovery_service` 新函数、`stock_business_service` 地区词表、前端 snippet、脚本与文档），业务缓存/快照无需清理。

## 2026-12-02 热榜 / 涨停共用公司线索

- 复用业务、财务、快讯和榜单快照，在原榜补主营 / 产品、截止日可知业绩、客户订单待核验原文与30自然日本地出现记录；API仅追加可选字段，首页缓存13→14。夜间最终首页显式补采，修正业务TTL绕过、部分来源失败与旧资料丢失；不改策略阈值 / 启停、不建研究案。
- 相关后端166项、Web组件 / 交互20项通过；语法 / flake8 / 确定性检查 / lint / 类型检查 / 临时构建通过（lint仅2条既有警告），未跑全量测试。浏览器用隔离响应验收排序、日期、来源键盘跳转、空态与手机滚动，截图在 `/tmp`；未跑生产采集、未改真实研究记录、未替换生产静态资源或重启 / 提交。客户线索不等于已验证关系，首轮夜间补采可能较慢；回退只撤本轮增量，补丁在 `/tmp/dsa-company-clues-20261202/changes.patch`。同步既有中文专题，无对应英文镜像。

## 2026-11-30 ⑦长线证据可信度修复

- 修正公告日期混比、仅复用旧缓存、缺数/回退误报、延后清提醒、短线挤占长线限额；复用既有采集器按7天缓存补齐本轮活跃长线，不限候选前5。API保留字段，首页缓存版本10→11；只改⑦状态文案，策略阈值/启停、定时器和布局不变。
- 相关后端209项、Web交互14项通过；语法 / flake8 / 确定性检查 / lint / 类型检查 / 临时目录构建通过（lint仅2条既有警告），未跑全量测试。回归用临时SQLite/CSV和模拟第三方端点，浏览器全部拦截API，截图在 `/tmp`。没有运行生产采集或修改真实研究记录，未重启服务、未提交；仅回退本轮增量（`/tmp/dsa-longterm-fixes-20261130.patch`）。同步现行日常说明、目录与基线，无对应英文专题镜像。

## 2026-11-30 每日复盘交互纠偏

- 修正延后误确认、研究变化数被前20行截断、无case跟踪无法复核；补单条停止原因 / 撤销并发保护、日期上下文和快讯空态重试。复用原跟踪事件与缓存，不重构页面、不改策略配置或调度。
- 临时SQLite下相关后端171项、Web交互11项通过；语法 / flake8 / lint / 类型检查 / 构建通过。全量Web套件1241项通过、4项失败已在修改前备份复现，未处理无关页面；浏览器使用隔离响应，不写真实跟踪。同步现行使用说明与策略留痕，无对应英文镜像；按本轮增量回退，未提交。

## 2026-11-30 文档入口与日期总结收敛

- 四组合并，个人策略文档43→39篇；目录改为分类 / 状态 / 入口，删除重复日期增补与旧章节导航，历史总结保留失败数字、判定与证据来源；同步全局索引和有效引用。
- 仅Markdown，保留既有单票卡精简和用户分类；不改UI、策略阈值 / 启停、调度或数据。静态路径 / 锚点 / 差异核对，Docs only, tests not run，无英文镜像；按本轮差异回退，未提交。

## 2026-11-30 单票卡文档精简

- 三份文档分工收敛，移除重复案例/逐轮评审叙事，保留规则参数、缺口与历史证据；静态说明批量脚本和严格规格的差异，不改代码/配置/UI/数据/权限。
- 同步目录、基线、个人修改记录与CHANGELOG；核对参数、路径和章节引用。Docs only, tests not run，无英文镜像；历史样本未重跑，按本轮文档差异回退，未提交。

## 2026-11-29 个人策略名称核对

- 中英对照保持两列，核实旧名并补齐遗漏的触发规则、研究方法、筛选模板及股息 / 机构资金等观察工具；区分待确认状态、模板定义和独立策略。仅文档，不改代码 / 配置 / 启停，保留工作区其它改动。
- 名称、路径、默认三线、冻结状态与本轮差异检查通过；Docs only, tests not run，无对应英文镜像。按本轮差异回退，未提交。

## 2026-11-29 个人策略文档继续收敛

- 保留用户分类，方法 / 扫描 / 快照按家族合并，业绩四合二，开源研读合为摘记；研究对象评价与历史预登记标准并入已有约定，压缩个人修改记录，删除被吸收的文档，不新增归档或跳转壳。
- 保留冻结决定、负面证据与复现线索、中长线及单票卡；核对业绩口径与代码，仅纠正文案。必要的来源路径同步，不变更 UI、配置语义、策略 / 调度、持仓或研究数据，⑦与研究案质量另议。
- 本地链接 / 锚点、12 条命令参数、14 个 Python 编译、Shell 语法、diff 与执行逻辑不变检查通过；额外业绩测试 56 过 / 10 败，修改前 Git `2171a876` 隔离版也复现这 10 项（另 1 项受本地缓存 / 限频影响）。不扩修策略，不执行生产采集、回测或产物重建。无对应英文个人专题；按文件回退本轮差异，未提交。

## 2026-11-28 保留用户分类，恢复精简正文

- 恢复七篇专题和工作台现状说明的精简版本，保留现有目录、合并专题、历史摘要与迁移后的路径修正；清理旧总纲 / 归档 / 工具融合排期的依赖，修正有效入口。
- 仅 Markdown，不改界面、代码、配置、调度或研究数据，不新增文件；核对路径 / CLI / 实现、本地链接、目录、非 Markdown 哈希、暂存区及 diff 格式。Docs only, tests not run。无对应英文个人专题；回退只撤销本轮文档差异，备份见个人修改记录，未提交。

## 2026-11-28 策略专题精简与用途分类

- 用户点名的 13 篇专题收敛为 9 篇：机构 / ETF 三合一、开源二合一、废弃波段并入小涨连绵；删六个旧文件，压缩七篇保留方法，不留跳转壳。
- 目录分清短线观察、资金证据、中长线与支撑资料；同步基线、个人修改记录、CHANGELOG 和路线图有效引用，历史记录不重写。
- 只改 Markdown，不动界面 / 折叠、配置、代码、调度、研究数据与原基金约定；⑦长线接入和研究案质量留待后续。核对路径 / 参数 / 实现，本地链接无新增断链、diff 格式通过；Docs only, tests not run。原文可从 Git 或本轮前备份恢复，不覆盖既有工作区改动，未提交。

## 2026-11-28 四份策略归档合并

- 四份旧归档合为 `个人策略文档/归档/个人策略历史摘要-2026年7月及以前.md`，删除原文件并更新有效入口；保留历史方法、关键决定与限制，去掉重复工程流水账。
- 仅改 Markdown，未改界面、策略配置、运行代码或研究数据；已核对文件与引用，Docs only, tests not run。原文可从 Git 历史恢复。

## 2026-11-28 文档收敛（不改业务行为）

- 合并每日说明，压缩策略目录 / 基线及工作台现状；删除 11 篇重复规划、手册和板块施工记录，不新增归档或跳转壳。
- 长线、机构、股息、基金、股东户数和单票卡方法保留；⑦接入与研究案质量另行讨论。不改界面、配置、阈值、开关、调度或研究数据。
- 10 个 Python 文件只更新模块 docstring 中的文档指向 / 过时只读描述；编译通过，去除 docstring 后 AST 与 HEAD 一致。核心路径核对、本地链接增量检查和 `git diff --check` 通过；Docs only, tests not run。
- 留痕：策略目录、基线、个人策略修改记录及 CHANGELOG。无英文对应文档需要同步，未提交；回退只需恢复本次文档与 docstring。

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

## 2026-11-24 复盘拆页 + 涨停主动性排序

- 文件：`src/services/market_review_service.py`、`src/services/broken_followup_service.py`、
  `src/services/amount_baseline.py`（新增，量比口径共用）、`api/v1/endpoints/workbench.py`、
  `apps/dsa-web/src/pages/BrokenFollowupPage.tsx`（新增）、`apps/dsa-web/src/pages/WorkbenchPage.tsx`、
  `apps/dsa-web/src/api/workbench.ts`、`apps/dsa-web/src/App.tsx`、
  `scripts/build_broken_followup.py`（新增）、`scripts/run_workbench_postprocess.sh`、
  `scripts/build_workbench_home.py`、`tests/test_market_review_initiative.py`（新增）、
  `tests/test_broken_followup.py`
- 触发：用户反馈「炸板后跟踪放首页太多很卡」「只到 T+1/T+2，能不能多几天；几天没触发上涨就别再观察」
  「涨停 40 只按连板排序没价值 —— 价值是首板、封板时间越早越好、量能跟前几日比、成交额占流通市值」。
- 处置：
  - 首页 `sections.broken_followup` 换成只读磁盘缓存的 `broken_followup_brief`，炸板跟踪在独立页面现算/读缓存；
    新增夜间步骤 `broken_followup`（`run_workbench_postprocess.sh`）预热 `followup_<date>_10d_8.json`。
  - `build_broken_followup` 增加 `followup.series`（逐日单日/累计）与 `followup.track`
    （`watching/triggered/expired/no_data` + 原因），`FOLLOWUP_SCHEMA` 8→11；默认回看 10 个交易日；
    `expired` = 满 5 个交易日仍无「单日 ≥5% 或累计 ≥3%」，前端默认收起。
  - 涨停池补 `turnover/float_mv`，`initiative_of()` 按 5 日量比 40% + 成交额占流通市值 30% +
    封板时间 20% + 首板 10% 打分并排序；`float_mv` 缺失时用当日本地市值快照补齐；
    缺项只从分母剔除（`missing`），不按 0 分处理；量比口径抽到 `amount_baseline.average_amount()`。
- 验证：`pytest tests/test_market_review_initiative.py tests/test_broken_followup.py tests/test_ths_fund_flow.py`
  → 15 passed；`python -m py_compile` 全部通过；`npm run lint`（仅 2 条既有 warning）与 `npm run build` 通过；
  11-24 实跑 `scripts/build_broken_followup.py`：79 个事件 / 已触发 53 / 观察中 12 / 已到期 6 / 待观察 8；
  涨停榜前 3 为安培龙、华东重机、天安新材（主动性 68/67/60），悬停可见分项。
- 未做 / 风险：观察窗口与触发阈值（5 日 / 3%）按当前口径硬编码为常量，未做参数化回放校准；
  炸板跟踪独立页首次打开若夜间预热失败仍需现算（逐只资金流，可能数十秒）。

## 2026-11-26 涨停波段（同型图形）触发

- 文件：`scripts/scan_triggers.py`、`config/triggers.json`、`apps/dsa-web/src/pages/WorkbenchPage.tsx`、
  `apps/dsa-web/src/api/workbench.ts`、`tests/test_scan_triggers.py`、
  `docs/个人策略文档/涨停波段-20261126.md`（新增）、`docs/个人策略文档/个人策略目录.md`、
  `docs/个人策略文档/个人策略修改记录.md`
- 触发：用户要求「从图形上找类似九阳股份（002242）、冰山冷热（000530）的股票」。
- 处置：
  - `detect_wave_up()`：20 日内收盘涨停 ≥3 次 + 最近 5 日仍涨停 + 20 日涨幅 ≥35% +
    20/60 日均额 ≥1.3x + 收盘 ≥20 日最高收盘 93% + 每次涨停后 5 日回撤不深于 -15%；
    涨停阈值按板块（主板 9.5 / 创业科创 19.5 / 北交所 29.5）判定；ST、事件型下跌、模板票排除。
  - `shape_correlation()` / `template_returns()`：模板票近 20 日单日收益均线，算 `shape_sim` 仅用于排序；
    `stage` 按 20 日涨幅与涨停次数标 起步/中段/高位。
  - `scan()` 加载窗口提升到 61 根（量能要 60 日均额），`TRIGGER_ORDER` 增加 `wave_up`；
    限制说明写明口头定义、模板票排除与回放结果。
  - 工作台 ⑩ 卡片新增「同型涨停波段」分组与计数，展示涨停次数、20 日涨幅、量能、距高、最深回调、阶段、相似度。
- 验证：`pytest tests/test_scan_triggers.py tests/test_workbench_trigger_scan.py` → 31 passed；
  `npm run lint`（仅 2 条既有 warning）/ `npm run build` 通过；11-26 实测扫描 5,213 只、命中 11 只，
  与手工分位统计一致（见策略文档）。
- 证据 / 风险：31 个交易日回放 166 个信号，T+1 +0.10%（基准 -0.57%）、T+3 -3.33%、T+5 -8.94%，
  追高明显跑输基准；`shape_sim` 分层无区分度（>0.4 仅 1 个样本）。因此定位为**观察池**，
  不接入任何自动交易/建案动作；「等回踩再进」尚未单独回放。

## 2026-11-26 同型回踩观察（wave_pullback）

- 触发：用户补充「我希望是观察，同时回踩也不能太深，不然就完了」。
- 处置：`config/triggers.json` 新增 `wave_pullback`；`scripts/scan_triggers.py` 新增 `_wave_peak()` /
  `detect_wave_pullback()`（峰值锚定 + 浅回踩 + 缩量 + MA10，超 -12% 或破 MA10 作废），
  `TRIGGER_ORDER`、排序、limitations 与工作台 ⑩ 卡片同步；`shape_sim` 之外新增
  `peak_date/peak_price/pullback_pct/volume_shrink/ma10/invalid_price/grade`。
- 关键实现坑：波段窗口的第一天往往就是第一个涨停，基准收盘必须取窗口**前一天**（否则少算一个板，
  合成用例与真实票都出现过）；`_wave_peak` 的涨停统计窗口也要多带一根前收。
- 验证：`pytest tests/test_scan_triggers.py` 28 passed（新增 5 条：浅回踩命中、深回踩作废、
  放量回踩作废、跌破 MA10 作废、峰值过期作废）；11-26 实测 0 只（宁波东力回踩 -11.18% 已作废）。
- 回放证据（31 日，最终口径）：回踩 2%~8% + 缩量 ≤0.8 + MA10 共 7 个信号（6 只），
  T+3 +6.55%/T+5 +2.57%（中位 +7.58%、胜 67%），离散 -22.5%~+20.7%、按票去重后接近持平；
  对照测试 8%~12% 档 13 个信号 T+5 -15.70%，故硬性收紧到 -8%。样本很小，只当观察清单。

## 2026-11-26 同型列表迷你 K 线 + 回踩确认回放（未上线）

- 触发：用户「可以，继续」，继续上一轮建议的「回踩后再放量确认」。
- 回放结论（31 个交易日，2026-10-15~11-26）：确认口径 4 种组合（涨幅 ≥1/2/3% × 量 ≥1.0/1.2/1.4 ×
  站上 MA5；另测「收阳 + MA10 + 量 ≥1.0」）全部失败：T+1 -1.9%~-6.6%、T+3 -7.6%~-14.5%、
  T+5 -12.3%~-23.1%，均差于基准（-0.57%/-1.71%/-2.98%），样本仅 3~14 个。
  **结论：不新增 `wave_restart` 触发**，只把证据写进策略文档 §3.2。
- 已交付：`wave_up` / `wave_pullback` 信号携带 `spark`（近 30 个收盘价），
  `apps/dsa-web/src/pages/WorkbenchPage.tsx` 新增 `Sparkline` 内联 SVG（上涨红/下跌绿，仅视觉参考）。
- 文件：`scripts/scan_triggers.py`、`apps/dsa-web/src/pages/WorkbenchPage.tsx`、
  `apps/dsa-web/src/api/workbench.ts`、`tests/test_scan_triggers.py`、
  `docs/个人策略文档/涨停波段-20261126.md`
- 验证：`pytest tests/test_scan_triggers.py` 29 passed；`tsc -b` / `npm run lint`（仅既有 2 warning）/
  `npm run build` 通过；11-26 快照重写后页面实测 11 条迷你 K 线（DOM 统计 11 个 SVG）。

## 2026-11-26 同型图形相似度扩样回放（回答「验证的是不是这个图形」）

- 背景：用户质疑「这次验证的是啥，是不是验证九阳那种图形」。
- 口径：240 个交易日（2026-01-22~2026-11-26）逐日重算 `shape_sim`（与九阳/冰山当日近 20 日单日收益均线的相关），
  70 个可观测日、357,694 个「票 × 日」样本；前向 5/10/20 日收益。
- 结果：
  - 全市场按 sim 分桶单调：≥0.6 的 T+20 +2.63%，<0 的 -2.95%（大概率是市场 beta 代理）；
  - 只在该规则命中的同型票（877 个信号 / 163 只）内部**不单调**：sim 0.2~0.4 T+5 +2.20%，
    sim ≥0.4 的 T+20 **-3.59%**；
  - 规则本身 877 个信号 T+5 +0.03%、T+20 +1.54%，但中位 -1.34%/-6.67%，靠少数大赢家拉均值。
- 处置：`shape_sim` 保留为**展示排序**，在 `limitations` 与策略文档 §3.4 写明「无胜率证据」；
  不据此新增任何买卖动作。
- 文件：`scripts/scan_triggers.py`（limitations）、`docs/个人策略文档/涨停波段-20261126.md`（§3.4）、`docs/CHANGELOG.md`。
- 验证：`pytest tests/test_scan_triggers.py` 29 passed；11-26 快照重写并带新限制说明。

## 2026-11-26 横盘换手改「只展示」+ 工作台数据源健康收进状态行

- 文件：`config/triggers.json`（`stall.turn20_pct_min=0`、`chips_stable_turn20_pct=1.0`）、
  `scripts/scan_triggers.py`（`stall_liquidity_gate` 换手下限可选 + `chips_stable`）、
  `apps/dsa-web/src/pages/WorkbenchPage.tsx`（删「数据源健康」卡片、顶部状态行加指示灯、横盘行加「筹码稳」）、
  `apps/dsa-web/src/api/workbench.ts`、`tests/test_scan_triggers.py`、策略目录与 CHANGELOG
- Trigger：用户反馈「20 日均换手 这种可以保留一下，这种也许就有人玩，比较筹码稳定，随便一拉就起来了」；
  「界面的数据源健康…这个需要界面展示不，感觉不需要，有个地方显示数据下载正常就行」。
- 根因：①上一轮把「20 日均换手 ≥1%」当硬门槛，会把低换手（锁筹）的中小盘直接丢掉；
  ②`数据源健康` 卡片占了整块版面，展示的是运维细节（每类能力徽标 + 降级接口名），日常复盘并不需要。
- 处置：
  - `stall_liquidity_gate()`：`turn20_pct_min` 默认 0（不设下限），只输出 `turn20_pct` 与
    `chips_stable`（低于 `chips_stable_turn20_pct`=1% 为真）；需要收紧时把配置改成正数即可。
    金融名剔除与流通 ≤300 亿的闸门保持不变。页面行内显示 `20 日均换手 X%（筹码稳）`。
  - 工作台：删除独立的「数据源健康」卡片，改为顶部状态行一个圆点 + `数据正常 / N 个接口降级 /
    数据异常（N 个核心源不可用）`，探针数、生成时间、降级接口名、各能力组状态放在 `Tooltip` 里。
- 验证：`pytest tests/test_scan_triggers.py` 44 passed（改 2 条：低换手保留并标 chips_stable、
  配置正数时才过滤）；`tsc -b` / `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；
  11-26 重扫：`stall` 25 → 61 只（36 只筹码稳，例：宏华数科 75.7 亿 / 换手 0.4%），
  slow_climb 仍 15 只；页面顶部状态行显示「数据正常（2 个接口降级）」，悬停可见 board_em、hist_em。
- 风险：61 只横盘票比之前多一倍，靠振幅排序；若嫌多，可把 `max_range_pct` 收紧或给 `turn20_pct_min` 设一个很低的底（如 0.15%）。

## 2026-11-26 触发扫描口径修正：取消涨幅上限 + 横盘剔「没弹性」

- 文件：`config/triggers.json`（`slow_climb.chg_pct_max=null` / `stage_*`、`stall.*` 新增闸门）、
  `scripts/scan_triggers.py`（`detect_slow_climb` 上限可选 + `stage`、新增 `stall_liquidity_gate`）、
  `apps/dsa-web/src/pages/WorkbenchPage.tsx`、`tests/test_scan_triggers.py`、
  `docs/个人策略文档/小涨连绵-20261126.md`、`docs/个人策略文档/个人策略目录.md`
- Trigger：用户反馈「20 日涨幅有时候会错过，可以涨没有问题，可以展示，结果是我来判断」；
  「横盘跌不动 剔除证券和中国建筑这样的，他们都是垃圾」。
- 根因：①`chg_pct_max=40` 会主动漏掉已经涨过 40% 的同型走势（例：华胜天成 20 日 +72%）；
  ②`detect_stall` 只有「振幅小 + 不创新低」，11-26 的 131 只里前 20 名全是茅台/人寿/美的/平安/银行这类
  流通 2000 亿以上、换手 0.06%~0.6% 的大票——横着不动是没有弹性，不是蓄势。
- 处置：
  - `slow_climb`：`chg_pct_max` 改为 `null`（None/0 = 不设上限），新增 `stage_mid_pct=15` / `stage_high_pct=40`，
    输出 `stage=early|mid|extended`，卡片显示「起步 / 中段 / 高位（涨多了，自己判断）」；
    波动/回撤/均线条件不变，所以「加速段大开大合」的票依然进不来（11-26 取消上限后仍是 15 只）。
  - `stall`：新增 `stall_liquidity_gate()`——名字命中 `exclude_name_keywords`（证券/银行/保险/信托/期货/基金）
    直接剔除；有市值快照时再要求流通 ≤300 亿且 20 日均换手（= 20 日均成交额 / 流通市值）≥1%；
    没有市值快照时只做关键词剔除，保证历史回填仍可跑。行内新增 `流通 X 亿 · 20 日均换手 Y%`。
- 验证：`pytest tests/test_scan_triggers.py` 44 passed（新增 5 条：涨幅不设上限、stage 分档、
  波动大的加速段仍被拒、金融/大盘市值剔除、换手不足剔除与无快照降级）；
  `tsc -b` / `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；
  重新扫描 11-26：slow_climb 仍 15 只（全部标 mid/early）、stall 131 → 25 只（无银行/证券/中国建筑），
  页面实测行内文案与计数正确。
- 证据 / 风险：取消上限后 `docs/个人策略文档/小涨连绵-20261126.md` §4 的 160 日回放（T+20 -2.19%）
  是**带上限**跑出来的，不再代表当前口径，需要按新口径重新回放；在那之前它仍然只是观察清单。

## 2026-11-26 小涨连绵「资金接力」：龙虎榜按席位性质拆解

- 文件：`scripts/scan_triggers.py`（`load_lhb_flow` / `_seat_kind` / `_short_seat` / `_finalize_flow` /
  `slow_climb_sort_key` / `detect_slow_climb` 输出字段）、`config/triggers.json`（`lhb_window_days` /
  `lhb_relay_days_min`）、`apps/dsa-web/src/pages/WorkbenchPage.tsx`（`slowClimbFlowText` + 接力/净卖标记）、
  `apps/dsa-web/src/api/workbench.ts`、`tests/test_scan_triggers.py`、
  `docs/个人策略文档/小涨连绵-20261126.md`（新增 §3.1）
- Trigger：用户反馈「你同时观察他们的龙虎榜，一直有资金来回接力玩」，以及「为什么不看好长虹美菱」
  「华胜天成也算一个方向，龙虎榜现在有人玩，不知道常山北明能否走出来」。
- 根因：原口径只有「上榜天数 + 榜单净买 + 机构净买」三个聚合值，无法回答「是不是同一批资金在接力」。
  冰山冷热 20 天里 19 天上榜（国信证券浙江互联网分公司反复 8 天净买 1.27 亿、机构合计净买 3.31 亿），
  与西陇科学（净卖 3.21 亿、港资 -1.42 亿、只剩东财席位）在旧口径里都只是「上榜 N 次」，看不出差别。
- 处置：
  - `load_lhb_flow()` 增加席位分类：机构专用 → `inst_wan`；沪/深股通 → `north_wan`；
    东方财富（拉萨系）→ `retail_days`（只记天数，不算接力）；其余营业部按「多日出现在买方」聚合，
    取出现天数最多且净买为正的作为 `seat / seat_days / seat_net_wan`，另给 `seat_short` 简称。
  - `slow_climb` 用 20 日窗口（`slow_flow_map`），`flow_dip` 仍用 10 日；缺口径互不影响。
  - 排序抽成 `slow_climb_sort_key()`：A 档 → 席位 ≥3 天（接力）→ 榜单净买为正 → 上榜天数 → 20 日涨幅。
  - 工作台每行追加 `榜 N 天 · 净买 · 机构 · 港资 · 游资 <简称> N 天/+X 万 · 东财席位 N 天`，
    席位 ≥3 天打「接力」、榜单净卖打「净卖」。
- Verification：`pytest tests/test_scan_triggers.py` 39 passed（新增 5 条：多日接力聚合、只卖席位不入选、
  席位分类与简称、slow_climb 透传字段、接力优先排序）；`tsc -b` / `npm run lint`（仅既有 2 warning）/
  `npm run build` 通过；重新扫描 11-26 并重建首页缓存，页面实测 15 行带席位与「净卖」标记。
- 限制：席位缓存仅 17 个交易日（短于 20 日窗口）；不内置知名游资名单，只按行为（多日出现）判断；
  港资/机构为榜单前 5 席位合计，不排除同一资金换马甲。

## 2026-11-26 按用户口径重做：小涨连绵（slow_climb）

- Trigger：用户纠正「这种票的运作模式就是一直小涨……回调不超过 15%、都很快收回来……流通 40~300 亿……
  龙虎榜资金来回接力……熊市、市场下跌的时候非常好」。
- 处置：
  - 新增 `config/triggers.json` → `slow_climb` 与 `scripts/scan_triggers.py` 的 `detect_slow_climb()` /
    `_pullback_cycles()`：20 日上涨占比、单日波动中位数、累计涨幅、MA10≥MA20、回撤 5 日内收回、
    A/B 档（-15% / -22%）、流通市值 40~300 亿；龙虎榜只展示；输出大盘 20 日环境与 30 日 spark。
  - 工作台 ⑩ 卡片改为「小涨连绵」分组，展示迷你 K 线、回撤/收回、市值、龙虎榜、大盘环境、A/B 档；
    `wave_up` / `wave_pullback`（「多次涨停」的错误理解）从 UI 下线。
  - 新文档 `docs/个人策略文档/小涨连绵-20261126.md`；旧 `涨停波段-20261126.md` 顶部标注口径已修正。
- Evidence（160 个交易日，2,231 个信号 / 565 只）：T+5 -1.05%、T+10 -1.79%、T+20 -2.19%
  （全市场 -0.08%/-0.32%/-2.35%）；大盘 20 日下跌时 T+20 -2.03% vs 全市场 -3.09%——
  弱市相对更好但短周期仍跑输，定位观察清单、不是买点。11-26 实测 15 只，前 3 为长虹美菱、
  常山北明、西陇科学。
- Verification：`pytest tests/test_scan_triggers.py` 34 passed（新增 5 条：小涨命中、B 档、深回撤/慢收回作废、
  市值区间、日波动过大作废）；`tsc -b` / `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；
  页面实测 15 条迷你 K 线。

## 2026-11-27 炸板名单补「首封/炸板时间/炸板时资金」+ 显示全部

- 文件：`src/services/break_window_service.py`（SCHEMA=3、首封解析、炸板起点、`_is_today` 保护、
  `load_cached_window`）、`api/v1/endpoints/workbench.py`（`_attach_break_windows`、`HOME_CACHE_SCHEMA=3`）、
  `scripts/fill_break_windows.py`（新增）、`scripts/run_workbench_postprocess.sh`（`break_windows` 步骤）、
  `apps/dsa-web/src/pages/WorkbenchPage.tsx`、`apps/dsa-web/src/api/workbench.ts`、
  `tests/test_break_window.py`（+3 条）
- Trigger：用户「③ 今天炸板的 29 只，显示不全，显示一下什么时候第一次封，什么时候炸的，炸的时候资金多少」。
- 根因：
  ① 卡片只 `slice(0, 12)`，29 只只显示 12；
  ② 炸板池（`stock_zt_pool_zbgc_em`）只有首次封板时间、炸板次数，没有炸板时间与资金；
  ③ `seal_time_str` 只认 `93527` 这类数字，复盘缓存里的 `09:35:27` 会被解析成空；
  ④ 缺首封时间时，`_analyze_ticks` 把开盘第一笔低于涨停价当成炸板（301112 实测误报 09:25:00）；
  ⑤ 腾讯分笔只给最近交易日，补历史日会串日期。
- 处置：
  - ③ 卡片改为显示全部炸板（卡片内滚动），新增「首封 / 炸板时间 / 炸板时资金 / 占全天 / 成交额」列，
    收盘仍在涨停价的标「回封」（炸板后回封是强势，未回封只观察）；
    「炸板时资金」= 首封后跌破涨停价那 5 分钟的成交额（`break_window.moment_amount`）。
  - 炸板起点改为「先摸到涨停价、之后跌破才算」；5 分钟线口径改为「封住后第一根收在涨停价下方」。
  - 分笔只在分析日=自然日当天使用，补历史日自动走 5 分钟线；窗口缓存 schema 2→3。
  - 新增 `scripts/fill_break_windows.py`（只补缺失、可 `--refresh`），夜间后处理新增 `break_windows` 步骤，
    首页接口只读窗口缓存（`_attach_break_windows`），不在请求里现算。
- 验证：`pytest tests/test_break_window.py tests/test_review_ledger.py tests/test_broken_followup.py` → 25 passed；
  `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；
  `fill_break_windows.py --date 2026-11-26` → 29/29 成功（140.9s），接口实测 29 只有 29 只带炸板时间，
  例：301112 首封 09:35:27 → 炸板 09:36:51（130 万 / 0.8%）、002149 首封 09:25:00 → 炸板 10:04:33
  （3.69 亿 / 17.0%）；页面实测新列与全部 29 行。
- 证据 / 风险：分笔为 3 秒聚合，炸板瞬间资金是「那 5 分钟成交额」而不是未成交封单；历史日只有 5 分钟精度；
  002148 这类「炸板池首封时间与分笔不一致」的票，窗口按分笔实际触板计算，卡片上的首封仍显示池子原值。

## 2026-11-27 复盘账本：明细不再截断，可看全部股票

- 文件：`src/services/review_ledger_service.py`（`detail_limit` 默认 None）、
  `api/v1/endpoints/workbench.py`（`_review_ledger` 返回全量明细）、
  `apps/dsa-web/src/pages/WorkbenchPage.tsx`（分「真实前向 / 补录回溯」+ 显示全部）、
  `apps/dsa-web/src/api/workbench.ts`、`tests/test_review_ledger.py`（+2 条）
- Trigger：用户「复盘账本（各档后来赚没赚），现在没有用起来，这个感觉还是很难，不能显示全部的股票」。
- 根因：账本构建时每档 `details` 截断到 30 条、首页接口再截到 15 条，163 只的档位只能看到 15 只。
- 处置：`build_ledger(detail_limit=None)` 默认全量；首页返回全量明细；卡片分组展示，展开先列 40 只、
  可点「显示全部 N 只」；T+3 未到期仍不计入均值。
- 验证：`pytest tests/test_review_ledger.py` 9 passed（新增 2 条：默认全量 / 可选手工截断）；
  重建 `data/strategy_review/ledger/review_ledger_20261126.json`：3 个前向档 26/8/3 条、
  6 个补录档 163/141/83/45/28/13 条全部带明细；接口实测 forward/replay 明细条数与样本数一致；
  页面实测两组标题、`看明细 163 只` 与「显示全部 163 只」按钮。
- 风险：首页载荷从 ~235KB 增到 ~325KB（多 90KB），本地使用可接受；补录档仍是「事后回溯」，不是实盘成绩。

## 2026-11-27 政策/产业快讯实时推送（飞书）

- 文件：`src/services/news_flash_service.py`（新增）、`scripts/news_flash_watch.py`（新增）、
  `src/services/feishu_contact_store.py`（新增）、`bot/platforms/feishu_stream.py`（记录最近会话）、
  `scripts/install_news_flash_service.sh`（新增）、`.env.example`、`tests/test_news_flash_service.py`、
  `tests/test_feishu_contact_store.py`、`docs/政策快讯实时推送.md`（新增）
- Trigger：用户「实时读新闻，中午的国家支持政策要能及时读出来，通过飞书发给我，并评价政策力度、
  利好什么；有时候个股或其他政策，中午或晚上发」。
- 根因：现有 `fetch_market_news.py` 只在夜间后处理抓一次，工作台只展示当天快讯，没有盘中/晚间
  轮询，也没有「力度 + 利好方向」的解读和主动推送；飞书只有 App Bot Stream，未配置 `FEISHU_CHAT_ID`，
  无法主动发消息。
- 处置：
  - 新增轮询服务：东财/同花顺快讯 → 标题归一化 sha1 去重 → `news_quality` 丢噪音 →
    LLM 批量评估（`important/strength/horizon/thesis/sectors/stocks/risk`）→ 力度 ≥3 推送飞书。
  - 推送控制：每小时 6 条 / 每天 20 条；失败进 `pending` 下一轮补发；首次启动只评估最近 90 分钟；
    状态与评估落 `data/cache/news_flash/`。
  - 防编造：LLM 给的个股代码必须在本地名称索引查得到，否则丢弃；消息末尾标注「AI 解读，不构成建议」。
  - 飞书：支持 webhook / App Bot `FEISHU_CHAT_ID`；未配置时机器人把最近一次会话写到
    `data/cache/bot/feishu_last_contact.json`，新闻进程读取作为收件人（给「栀子花」发条消息即可）。
  - 常驻：`scripts/install_news_flash_service.sh` 安装 `dsa-news-flash.service`（systemd --user）。
- 验证：`pytest tests/test_news_flash_service.py tests/test_feishu_contact_store.py` → 21 passed；
  真实 `--once --dry-run` 抓取 100 条、候选 15 条、LLM 评估 15 条（每批 10 条、约 37s），
  `--replay --dry-run --min-strength 4` 正常渲染推送卡片（国常会 5/5、工信部 6G 4/5、
  央行存贷款利率规定 4/5）；个股代码本地校验保留「中兴通讯(000063)」；
  `--test-feishu` 在绑定会话前返回「未绑定」，符合预期；本机随后配置 `FEISHU_WEBHOOK_URL`（只写 `.env`），
  实测 1 条测试消息 + 5 条补推成功（国常会 5/5、工信部 6G 4/5、央行规定 4/5 等），pending=0。
- 过程中发现：单次 30 条批量会因推理 token 占满返回空；已改为每批 10 条 + `max_tokens=8000`，
  空响应自动二分重试。
- 风险：新闻源有几十秒到几分钟延迟；LLM 的力度与「利好什么」是判断不是事实；
  推送前必须先在飞书给机器人发过消息（或配置 webhook/chat_id），否则只落库不推送。

## 2026-11-27 每日复盘重做：今日热榜 + 聚焦池，下线席位方法

- 文件：`src/services/hot_board_service.py`（新增）、`src/services/focus_pool_service.py`（新增）、
  `scripts/build_hot_board.py` / `scripts/build_focus_pool.py`（新增）、
  `api/v1/endpoints/workbench.py`（`_hot_board` / `_focus_pool`、`HOME_CACHE_SCHEMA=4`）、
  `apps/dsa-web/src/pages/WorkbenchPage.tsx`（热榜卡片 + 聚焦池替换 ⑥ + 龙虎榜卡降级）、
  `apps/dsa-web/src/api/workbench.ts`、`config/shortline_methods.json`（`lhb_seat.enabled=false`）、
  `scripts/run_workbench_postprocess.sh`（`hot_board` / `focus_pool` 步骤）、
  `tests/test_hot_board_focus.py`（新增 10 条）、`docs/每日复盘怎么玩.md`（新增）
- Trigger：用户三条反馈——①「东方财富有热榜，要显示到每日复盘并说明为啥热」；
  ②「我的短线研究（按方法）基本都是垃圾，龙虎榜席位质量也是垃圾」；
  ③「每天复盘质量不高，精力有限，观察十几个股票就行，比如最近的国产替代、华胜天成、常山北明」。
- 根因：
  ① 原首页 10 张卡片没有一张回答「今天市场在看什么」，涨停榜只覆盖封住的票；
  ② 「按方法」清单只看日线结构：11-27 给出青岛啤酒（行业分位 94%），自身 limitations 写着
   「涨的原因未接入资讯，不解释消息面」——结构好 ≠ 今天有人看；
  ③ 席位=营业部，不代表游资身份，样本少且天天有票命中，噪音大于信息；
  ④ 没有「交集」逻辑，用户要在 70+ 只票里自己筛。
- 处置：
  - 新增热榜服务：东财人气榜 + 飙升榜双榜并列，逐只抓 `stock_hot_keyword_em` 的
    概念标签与热度值（实测 5 只 0.8s），算概念集中度（两榜合计出现 ≥2 次），
    再用 LLM 归纳「主线 / 值得盯 / 风险」，AI 失败保留数据快照并标 `summary_status=missing`。
  - 新增聚焦池：六项加权（注意力 26 / 飙升 24 / 主线概念 18 / 龙虎榜净买 16 / 涨停主动性 14 /
    结构 12），归一化到 100 分，默认 12 只；结构分只给不在热榜/资金面的票兜底。
  - 首页：⑥ 改为聚焦池（原方法清单进 `<details>` 折叠并注明"仅供参考"）；
    龙虎榜卡片改标题「龙虎榜明细（只作资金参考）」；`lhb_seat` 方法 `enabled=false`。
  - 夜间流程新增 `hot_board` / `focus_pool` 两步（`review` 之后）。
- 过程中踩到的两个实现坑：
  ① 两榜合并去重会把飙升榜吃光（100 只里仅 1 只重叠，去重后剩 1 只），AI 误判「飙升榜数据缺失」；
     已改为两组分别取前 N，并在提示词里写明「两榜不重叠是正常现象」。
  ② 改了 `config/shortline_methods.json` 的 `enabled` 后首页仍显示旧清单——`_methods_index` 读的是
     落盘产物，必须重跑 `scripts/run_shortline_methods.py --date <日期>` 才生效。
- 顽主杯：比赛页公开，但持仓明细 `/blog/<id>` 需登录、`/spmatch/matchAll` 返回登录墙 → 不抓，
  改用东财人气榜作为公开代理，并在卡片口径里写明「人气榜不是持仓」。
- 验证：`pytest tests/test_hot_board_focus.py` 10 passed；相关回归
  （workbench_contracts / regressions / trigger_scan / review_ledger / break_window）合计 91 passed；
  `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；flake8 通过；
  11-27 实测热榜 12+12 只、概念集中度算力/信创/光通信 各 3、AI 归纳正常、
  聚焦池 12 只（截断 61），前四为华胜天成 53.4 / 新易盛 51.0 / 九阳股份 38.2 / 常山北明 37.6；
  页面 DOM 实测聚焦池 12 行、两组热榜标题、`龙虎榜席位质量` 文案为 0。
- 风险：热榜是注意力不是资金（榜单里混有下跌票）；飙升榜可能被单条新闻放大；
  AI 只解释概念标签不做事件归因；聚焦池是排序不是买点；席位方法历史产物保留未删。

## 2026-11-27 热榜按需刷新 + 修复 ⑦ 长线只显示茅台

- Trigger：用户两个追问——①「今日热榜这个是一直变化的吧，查看的时候是否需要几个小时更新一下」；
  ②「⑦ 长线公司有什么新变化，为啥每次现在一个茅台，是策略问题不」。
- 根因：
  ① 热榜只有夜间 `hot_board` 步骤生成一次快照，首页 `_hot_board` 只读文件，快照超过 30 分钟
     （`HOME_DISK_TTL`）后仍照旧展示，而且卡片上没有任何时间提示，用户无法判断数据有多旧；
  ② `config/workbench_longterm.json` 里写着 `watch_codes: ["600519"]`，注释是
     「示例保留 600519 便于验证页面」；同时库里 `horizon=long` 且 tracking/pending 的跟踪为 **0 条**
     （实测 `list_tracks(limit=400)` 过滤后为空）。合起来 ⑦ 永远只有 1 行茅台 —— 不是策略问题，
     是示例配置没清。
- 处置：
  - 新增 `POST /api/v1/workbench/hot-board/refresh`（抓取 + 概念集中度 + LLM 归纳 + 清首页缓存），
    卡片顶部加「数据时间 xxx」+「刷新热榜」按钮（前端 `hotRefreshing` 状态，约 30 秒）。
  - `scripts/build_hot_board.py` 新增 `--if-older-than N`：快照不到 N 分钟就跳过，避免定时刷新与夜间步骤重复抓。
  - 新增 `scripts/install_hot_board_refresh.sh`：装 `dsa-hot-board.service` + `.timer`
    （`OnCalendar=*-*-* 09..15:05:00`，交易时段每小时），oneshot 内先热榜再聚焦池。
  - `config/workbench_longterm.json` 清空示例 `watch_codes` 并改写注释（说明怎么建跟踪/加关注池）；
    `_longterm_changes` 空态文案改为「还没有长线跟踪，也没有关注池：在 ⑧ 点确认跟，或建 horizon=long 的跟踪……」。
- 验证：`pytest tests/test_hot_board_focus.py` 12 passed（新增 2 条：长线空态、热榜快照带 `generated_at`，
  均不联网）；`npm run lint`（仅既有 2 warning）/ `npm run build` 通过；flake8 / `check_ai_assets.py` 通过；
  `POST /hot-board/refresh?date=2026-11-27` 实测 200（picked=12 / up_picked=12 / summary_status=ok），
  快照 mtime 从 20:33 变为 21:45；接口实测 `longterm_changes.status=limited`、`rows=0` 且文案为新提示；
  `systemctl --user start dsa-hot-board.service` 实测 exit=0，日志正确输出「快照距今 3 分钟 < 50，跳过」并随后重建聚焦池。
- 风险：定时器只在 09~15 点的 :05 触发，收盘后（如 21:00 看盘）仍需手动点「刷新热榜」；
  手动刷新会消耗一次 LLM 调用与约 30 秒；`--if-older-than` 只判断时间不判断内容变化。

## 2026-11-27 去掉龙虎榜明细卡片 + 复盘账本拆分筛选类

- Trigger：用户两条口径——①「龙虎榜明细（15 条，只作资金参考）感觉没有价值，是否剔除掉，
  龙虎榜信息只作为热门或其他策略股票的一个证据」；②「复盘账本感觉也没有质量，比如筛选
  趋势质量都是银行，这个是策略问题还是啥」。
- 根因：
  ① 龙虎榜卡片是一份"今天谁上榜"的清单，既没有当日主线筛选，也没有和持仓/聚焦池关联，
     用户看完不知道要做什么；它的正确位置是证据（打分、交叉标注、个股页）。
  ② 账本把 `screening__*`（趋势质量/双低/缩量回踩）和短线方法混在「真实前向」一组，而
     `strategies/dual_low.yaml` 要求 PE 0~15 且 PB ≤2、`momentum_quality.yaml` 偏中大盘
     质量股，结果天然全是银行/央企（实测趋势质量前 8 只：601658/601988/601939/601398/
     601328/601318/601288/601166；双低 8 只：601818/601390/601229/601186/601077/
     601009/600016/600015）。仓库自己的 `scripts/build_workbench_preview.py:615` 也写着
     「dual_low（双低）天然偏向银行」。**结论：策略定义使然，不是账本 bug。**
- 处置：
  - 前端删除独立「龙虎榜明细」卡片（整块 JSX 移除，连带清掉只被它使用的 `money()`），
    `sections.lhb` 字段保留给聚焦池打分、触发扫描交叉标注、个股页。
  - `_review_ledger` 新增 `_is_screening`（`source.startswith('screening__')` 或
    `label.startswith('筛选·')`），把行拆成 `forward` / `other` / `replay`，并附
    `other_note` 说明价值口径与银行偏向的成因；`_compact` 增加 `source` 字段供前端判定。
  - 前端账本卡片：新增默认折叠的「其它策略（价值 / 质量口径，不是短线）」`<details>`，
    每档一行「样本 / T+3 / 样例前 6 只」；顶部覆盖率行改为「实盘前向 N 只 · 筛选类 N 只 ·
    补录回溯 N 只」（原 `coverage.samples=37` 全是筛选类，会误读成有实盘样本）。
  - 新增 `LedgerSpread`：只比 `n>=30` 且 `matured>=30` 的档位，直接算最好档 vs 最差档
    T+3 差距，差 <2 pct 明确写「别按分档做决策」；同时隐藏 `bucket` 里的英文 id。
- 验证：`pytest tests/test_review_ledger.py` 9 passed；`py_compile` 通过；
  `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；接口实测
  `forward=0 / other=3（趋势质量 26、双低 8、缩量回踩 3）/ replay=6`，`other_note` 文案正确；
  页面实测渲染「近 60 个交易日 · 实盘前向 0 只 · 筛选类 37 只 · 补录回溯 1211 只」与
  「分档差异：跌停后有人接 T+3 10.80%（45 只） vs 有资金玩(高位) -7.92%（150 只），差 18.7 pct」。
- 未验证：`matured>=30` 的过滤没有单测（纯前端展示逻辑）；未改动龙虎榜分档规则本身。
- 风险：`forward` 现在会长期为 0（原有 37 条全是筛选类），卡片会出现空态；若后续短线
  方法开始产生实盘样本，会自动落回 `forward` 组。
- 回滚：还原 `api/v1/endpoints/workbench.py` 的 `_review_ledger` 与
  `apps/dsa-web/src/pages/WorkbenchPage.tsx` 的账本卡片即可；`sections.lhb` 未删除，
  恢复卡片只需还原 JSX。

## 2026-11-27 滚动性能 + ⑧ 换成强势票 + ⑨ 只看变化

- Trigger：用户三条反馈——① 页面鼠标滚轮上下滑动有点卡，优化一下；②「⑧ 今天待处理什么」
  好像没什么用，设计上美好，实际人不可能都去复盘每个股票，观察还是应该看人气票、最近涨得好
  的票；③「⑨ 研究案跨日观察」也没什么质量，不知道在干啥。
- 根因：
  ① 性能：`.terminal-card` 每张卡都用一个 `::before` + `mask-composite: exclude` 画渐变描边，
     工作台一页 15 张大卡，滚动时持续重绘遮罩；同时吸顶头部 `backdrop-blur-xl`、侧栏
     `backdrop-blur-sm` 在 8000px 长页面上每帧重算模糊；⑩ 每组渲染 100 只 × 7 组 ≈ 1600+ 节点。
     实测（CDP long-animation-frame）：单卡 mask 版本每帧 50~80ms，blocking 为 0（不是 JS，
     是 style/paint）。
  ② ⑧ 是研究案复核待办（到期/逾期/待确认 20 条 + 12 个 跟/延后/关 按钮），信息是"系统想让你
     做作业"，不是"今天该盯谁"；用户要的是人气票 + 最近涨得好的票。
  ③ ⑨ 列 20 行跨日观察表 + 10 条在等什么，但 132 案里"本轮有变化 0 案"，等于每天展示一份
     没变化的清单。
- 处置：
  - 性能：`.terminal-card` 改用 `border: 1px solid transparent` + 双层背景（`padding-box` 填色、
    `border-box` 渐变）实现同一视觉效果，无伪元素、无 mask；`ShellHeader` 与桌面侧栏去掉
    `backdrop-blur` 改不透明底色；`WorkbenchPage` 新增 `SCAN_PREVIEW_ROWS=20`，⑩ 每组默认渲染
    20 只并给「显示全部 N 只」按钮（单组展开上限 300）。
  - ⑧：新增 `src/services/strong_watch_service.py`（本地 `stock_daily` 单条窗口函数查询，
    约 1.1 秒扫 4878 只 → 过滤后 2232 只）+ `scripts/build_strong_watch.py` +
    `sections.strong_watch`（`rows` 观察名单 / `leader_rows` 领涨参照）+ 夜间 `strong_watch` 步骤。
    口径：近 5 日涨幅排序；剔除北交所/ST/成交额<1.5 亿/日线不足 21 根；观察名单要求 20 日涨幅
    <45% 且离 20 日高点 <8%；逐只标 `stage`（起步/刚突破/中段/高位）与 `tag`（涨停/炸板）+
    热榜排名 / 热度关键词。
  - ⑨：卡面只渲染"较上轮 T+5 变动 ≥3pct"的案（`observeChanged`），无变化时一句话说明；
    全量观察表 / 在等什么 / 原 ⑧ 的待办（含跟/延后/关）全部收进 `<details>`。
- 验证：`pytest tests/test_strong_watch.py` 5 passed（新建临时 sqlite 造日线，覆盖 ST/北交所/
  成交额地板/领涨拆分/热榜与涨停打标/快照 stale 回退/缺库报错）；`tests/test_review_ledger.py`
  + `tests/test_hot_board_focus.py` 共 26 passed；`flake8` 通过；`tsc -b` / `npm run lint`
  （仅既有 2 warning）/ `npm run build` 通过；接口实测 `strong_watch.status=ok`、观察 12 只 /
  领涨 12 只 / 扫描 2232 只；页面实测 ⑧「天孚通信 57.1%（刚突破）…」、⑨「本轮没有明显变化
  （较上轮 T+5 变动都 < 3pct）」，页面高度 8130→7592px，DOM 节点 3853→2809。
- 未验证：真机 GPU 下的帧率（本机 headless 为软件渲染，设置页同样 78ms/帧，无法作为对照）；
  `strong_watch` 未接入定时器（跟随夜间后处理）。
- 风险：⑧ 只按价格排序，涨得多不等于还能涨，已写进卡片口径与 `limitations`；领涨组可能长期
  占多数（连涨行情），此时观察名单会偏少，属预期行为。
- 回滚：还原 `apps/dsa-web/src/index.css` 的 `.terminal-card`、`ShellHeader.tsx`、`Shell.tsx`、
  `WorkbenchPage.tsx` 的 ⑧⑨ 与 `SCAN_PREVIEW_ROWS`；后端删除 `sections.strong_watch` 与
  `strong_watch_service.py`、`build_strong_watch.py`、后处理步骤即可，不影响其它卡片。


## 2026-11-27 个股快讯筛选/刷新 + 研究案搬出首页

- Trigger：用户两条追问——①「⑨ 研究案跨日观察好像还不对，还需要不」（看到的结果是本轮 0 变化）；
  ②「个股快讯（和我看的 343 只相关：6 条）这个也是当时的，是否类似一个筛选按钮」。
- 根因：
  ① 研究案按复核日推进，不是日更数据；首页每天展示 132 案中 0 变化的一张表，纯占版面，
     且它和「今天盯谁」是两种节奏，混在同一页会互相稀释。
  ② 个股快讯只有多空徽标，6 条里 4 条中性，用户没法只看利好/利空；快照是夜间步骤抓的，
     收盘后（19:44 那种消息）不会自己更新，页面上也没有任何刷新入口。
- 处置：
  - ⑨ 迁出：新建 `apps/dsa-web/src/pages/WorkbenchResearchPage.tsx`（路由 `/workbench/research`），
    内有「有变化的案（≥3pct）/ 全部观察表 / 在等什么 / 还没定要不要跟（跟·延后·关）」；
    首页改为一行入口卡片「研究跟踪（已拆到独立页面）」，同时清掉 `observeChanged`、`actingCase`、
    `lastAction`、`runCaseAction`、`undoLastAction` 与 `AlertTriangle` 依赖，避免死代码。
  - 快讯筛选：`newsPolarity` 状态 + 按实际出现的标签生成 chip（全部/利好/利空/多空混杂/中性），
    显示各类条数；切换后列表与「展开全部」都基于筛选结果；标题行补「最新 MM-DD HH:MM」。
  - 快讯刷新：后端新增 `POST /api/v1/workbench/stock-news/refresh`（`build_news` + `save_news`
    + 清首页缓存），前端 `workbenchApi.refreshStockNews` + 「刷新快讯」按钮（带转圈与禁用态）。
- 验证：`tsc -b` / `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；`py_compile` +
  `flake8` 通过；接口实测 `POST stock-news/refresh` 返回 `ok=true total=60 sources={eastmoney:80,
  ths:20, sina:4}`、耗时 5.9s；页面实测 chip 为「全部 6 / 利好 2 / 中性 4」，点「利好」后只剩 2 条；
  `/workbench/research` 实测渲染「有变化的案 / 全部观察（20 案）/ 还没定要不要跟（20 条）/
  在等什么（10 条）」。
- 未验证：跟/延后/关 按钮在独立页面上的写操作未实点（复用原有 `caseAction`/`caseUndo`，
  原先在首页已验证过）；未加自动化前端测试（仓库当前无页面级测试基建）。
- 风险：`/workbench/research` 与首页共用 `workbenchApi.getHome`，首页缓存被清后首次进入较慢
  （实测约 20~30 秒，与首页一致）；刷新快讯只抓不评估，多空标签仍是关键词规则。
- 回滚：删除 `WorkbenchResearchPage.tsx` 与 App.tsx 路由、把首页入口卡片换回原 ⑨ 卡片；
  后端删除 `stock-news/refresh` 路由与前端 `refreshStockNews`、chip 相关状态即可。

## 2026-11-28 个股快讯价值分级 + 「点了没反应」根因

- Trigger：用户两条——①「先看一下为啥鼠标点击没有效果，本机」；②「个股快讯……金饰克价、
  昨日 ETF 资金净流入这种边角新闻不要看，建议东财热度板新闻或涨停板新闻，同时讨论有热度，
  不然随便的太多，展示就是为了显示有价值的」。
- 根因（点击无反应，两个叠加）：
  1. **端口被 systemd 服务占用**：8000 由 `dsa-web.service`（`main.py --webui-only`）握着，
     我此前用 `python main.py --serve-only` 重启，进程因端口占用静默退出，后端改动一直没生效
     （所以快讯过滤在页面上看不到）。正确命令是 `systemctl --user restart dsa-web.service`。
  2. **旧 JS chunk 404**：每次 `npm run build` 会清空 `static/assets`，浏览器里开着的旧页面
     再点懒加载路由（个股页/选股/回测…）时动态 `import()` 失败且被吞掉 → 「点了没反应」。
- 处置：
  - `apps/dsa-web/src/main.tsx` 监听 `vite:preloadError` → `location.reload()`，自动恢复。
  - `_stock_news` 重写为四级判定：个股事件词 → 行业盘面词 → 今日热榜/涨停 → 其余；前两类
    展示（带 `tier` 徽标），后两类进 `hidden`（折叠可查）。新增 `_STOCK_EVENT_WORDS`、
    `_NOISE_NEWS_WORDS`、`_MEDIA_NAME_CODES`（同花顺/东财这类「票即媒体」不算个股事件）。
  - 响应新增 `news_as_of / event_matched / hot_matched / hidden_count / hidden`；前端标题改
    「值得看 N 条 / 命中我的票 M 条」，正文展示事件/热度条数与「已隐藏 K 条」折叠区。
  - `scripts/fetch_market_news.load_news(..., fallback_latest=True)`：复盘日是上一交易日时
    也要读到最近一份快讯；刷新接口改为按**自然日**归档（原先会把当天新闻写进昨日文件）。
- 验证：`pytest tests/test_stock_news_filter.py` 5 passed（边角隐藏/事件展示+多空/热度票/
  媒体名降级/最新文件回退，全部离线）；`flake8` 通过；`tsc -b`、`npm run lint`（仅既有 2
  warning）、`npm run build` 通过；`systemctl --user restart dsa-web.service` 后接口实测
  `shown 2 / hidden 9`，页面实测标题「值得看 1 条 / 命中我的票 11 条」、隐藏折叠区列出
  ETF/克价/机构调研 等 10 条；点击回归：chip、显示全部、打开研究跟踪（跳转
  `/workbench/research`）全部生效。
- 未验证：真机浏览器长期开着的旧页面在 rebuild 后的表现（本地自动化每次都是全新加载）；
  `vite:preloadError` 自动刷新在用户机器上的实际触发（取决于 Vite 版本已注入该事件）。
- 风险：事件词/盘面词是关键词规则，会出现误判（例如「机构调研」类稿子被隐藏），已用
  `hidden` 折叠保留可查；`hidden` 最多返回 20 条，只作核对用。
- 回滚：删除 `_STOCK_EVENT_WORDS/_NOISE_NEWS_WORDS` 分支恢复原「标题提到我的票就展示」；
  前端还原卡片标题与 `hidden` 折叠区；`main.tsx` 的 preloadError 监听可单独移除。

## 2026-11-28 热榜「逐只为什么热」

- Trigger：用户「这个 ai 说为什么热好像不是很详细……比如今天的四川长虹我就是不知道为啥热，
  常山北明热我知道，是国产替代、华为概念」。原来只有一段总述，无法回答单只票「为什么被搜」。
- 根因：热榜数据层只有 排名 / 涨幅 / 概念标签(热度值)，没有把「今天发生了什么」逐只串起来；
  AI 提示词也只要求"3~5 只值得盯"，本质是总述，不是解释。另外一次性把 24 只喂给
  `deepseek-v4-flash` 会返回空（实测），导致 AI 句整段缺失。
- 处置：
  - `hot_board_service.collect_evidence(rows, as_of=)`：逐只攒客观证据——今日涨停/炸板（含首封
    时间与连板；盘中无复盘快照时用榜单涨幅反推：主板 ≥9.8%、创业/科创 ≥19.8%）、近 5/20 日涨幅
    （本地行情库）、龙虎榜净买 + 上榜原因（改用**个股级** `data/cache/lhb/events_<date>.json`，
    不再按席位累加——同一笔成交会同时出现在买卖两方席位，累加会翻倍）、相关快讯标题、概念标签；
    拼出 `why_fallback`（永远包含概念标签，这是用户理解「为什么热」的关键）。
  - `REASON_PROMPT` 重写：每句必须同时包含「今天的事实」+「最主要 1~2 个概念」，禁止编造；
    `generate_reasons(rows, batch=8)` 分批调用（实测 24 只一次调用返回空），单批失败只影响那一批。
  - `attach_reasons`：写回 `rows/up_rows[].why` + `why_src`（ai / evidence）+ `reason_status`；
    LLM 失败时原样显示证据串，绝不空白、不编造。
  - 脚本 `scripts/build_hot_board.py` 与接口 `POST /hot-board/refresh` 共用同一条链路；
    前端热榜表格在票名下方渲染这行原因，悬停显示完整证据（涨停/近5日/龙虎榜/快讯）。
- 验证：`pytest tests/test_hot_board_reasons.py` 5 passed（解析容错、证据拼装、复盘快照优先、
  兜底、分批 3 次调用）；`flake8` 通过；接口实测 `reason_status=ok`，24 只全部有原因，例如
  「华胜天成 | 涨停，5日涨20.67%，龙虎榜净买6887万；算力/信创」「九阳股份 | 龙虎榜净买3.63亿，
  5日涨45.55%；机器人概念」；页面实测票名下方已渲染该行。
- 未验证：盘中（无复盘快照、无当日龙虎榜）时证据只有涨幅+概念两项，实测符合预期但没有单测覆盖
  「盘中」时间窗；`why` 的 LLM 质量未做人工盲测。
- 风险：概念标签来自东财绑定，可能与真实催化不一致（已写进卡片口径「客观但不等于是涨因」）；
  龙虎榜数据要收盘后才有；LLM 单批失败会退回证据串（较长但可读）。
- 回滚：删除 `collect_evidence/generate_reasons/attach_reasons` 调用与前端 `row.why` 渲染，
  热榜回到「只出总述」。

## 2026-11-28 热榜「板块级催化」：政策 / 外部限制 / 产业景气

- Trigger：用户「你还少了一点，为啥国产最近热……要从最近国家政策上来看，是不是最近国家
  或者地区要大力发展国产替代，同时是不是外网限制算力卡。这样涨的逻辑就很通了，有时候上涨
  都是外界信息催化的」。
- 根因：上一版只做了「逐只为什么热」，解释的是**个股**当天为什么被搜（涨停+概念标签），
  没有回答**板块**层面的「这条线为什么整体在热」——即政策与外部事件这类催化。
- 处置：
  - `hot_board_service` 新增 `POLICY_WORDS / INDUSTRY_WORDS`、`collect_catalysts(as_of, days=7,
    concepts=...)`：从 `data/cache/news_flash/flash_<date>.json`（政策/产业快讯，带 evaluation）
    与 `data/cache/market_news/news_<date>.json` 近 7 天窗口里筛政策 / 外部限制 / 产业景气三类
    证据，命中今日主线概念（算力/信创…）的排最前，其次按 政策/外部 → 产业。
  - `MACRO_PROMPT` + `build_macro_prompt` + `generate_macro`：一次 LLM 调用按「主线 / 政策 /
    产业 / 外部 / 风险」分条归纳，硬规则「只能引用给定标题里的事实，没有外部限制证据必须明说
    没找到」；没有证据时**不调 LLM**（避免编政策）。
  - `attach_macro`：写 `macro_note / macro_status / macro_evidence / macro_evidence_total`；
    脚本与 `POST /hot-board/refresh` 共用同一条链路；前端在 AI 归纳下方新增一块
    「为什么这条线在热（政策 / 外部催化）」，附「依据的新闻：N 条」可展开核对（带标签与日期）。
- 验证：`pytest tests/test_hot_board_reasons.py` 9 passed（新增：政策/外部/产业分类与排序、
  无关新闻剔除、attach_macro 缺失标记、无证据时不调 LLM、有证据时用 writer）；`flake8` 通过；
  `tsc -b` / `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；接口实测
  `macro_status=ok`、`macro_evidence_total=40`，实际输出：
  「主线：算力×6、信创×5；政策：国常会通稿首用『国家队』表述；产业：东山精密在手订单+工信部
  6G；外部：近几天没有找到明确出口管制/制裁/断供催化」；页面实测该块已渲染。
- 未验证：证据只来自本地两个快讯缓存，**国际/政策类覆盖面有限**（本周没有抓到「美国限制
  算力卡」这类报道，卡片如实写了「没找到」）；未接入财联社电报/全球快讯/搜索 API。
- 风险：政策类新闻里仍有与主线无关的条目（瓦楞原纸、林业关税等），靠「相关概念优先 + LLM
  只引用事实」压制，展开证据列表时可能看到噪声；`macro_note` 的 LLM 质量未做人工盲测。
- 回滚：删除 `generate_macro/attach_macro` 调用与前端该块；热榜回到「逐只原因 + 总述」。

## 2026-11-28 热榜催化：接入新浪全球直播 + 兜底（用户选方案 2）

- Trigger：用户在「要不要加强新闻覆盖」的三选一里选 **2（东财全球直播）**，并说明
  「不需要那么及时，几分钟差距、旧的新闻可以更迟一点」。
- 处置：
  - `scripts/fetch_market_news.py`：
    - 拆出 `_fetch_sina_raw(limit)`（不做 A股相关性过滤），`_fetch_sina` 变成「raw + 相关性筛选」；
      原因：`_is_market_relevant` 只认「A股/沪指/美联储/关税」等词，会把「限制对华AI芯片出口」
      这类不带 A股字样的外部消息丢掉。
    - 新增 `load_global_items(as_of, max_age_minutes=90, limit=120)`：抓取后落盘
      `data/cache/market_news/global_<date>.json`，**90 分钟内不重抓**（用户要的「不用那么及时」），
      抓取失败时退回旧缓存。
  - `hot_board_service.collect_catalysts`：窗口 7 → **10 天**；先并入全球直播条目（避免被日循环
    截断），再并入政策快讯与市场快讯；新增相关性门：外部/产业类必须命中今日概念或科技词
    （TECH_WORDS），政策类必须是强政策（STRONG_POLICY_WORDS），过滤「央行利率/大额存单/林业
    关税」这类噪声；`kind` 判定抽出 `_catalyst_kind`，支持「出口 + 限制/管制/禁止」组合 → 外部。
  - `generate_macro`：改为返回 `(text, catalysts, src)`，**重试一次**后仍空则走
    `_fallback_macro`（确定性罗列 主线/政策/产业/外部），`macro_src` 写 `ai` / `evidence` / `missing`；
    前端在该块标题旁标「AI 这次没生成，下面是抓到的标题事实」。
- 验证：`pytest tests/test_hot_board_reasons.py` **12 passed**（新增：全球源覆盖出口管制、
  `load_global_items` 缓存命中/过期重抓、LLM 空返回走兜底且 src=evidence、无证据不调 LLM）；
  `flake8` 通过；`tsc -b` / `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；
  接口实测 `macro_status=ok`、`macro_evidence_total=40`、证据里已出现 `source=sina` 条目；
  页面实测该块显示「主线 / 政策 / 产业 / 外部：近几天没有找到明确的出口管制/制裁/断供新闻 / 提示」，
  并标明是标题事实兜底。
- 未验证：新浪全球直播只回最近一小段（实测约 20 条），历史日期的 global 文件需要每天跑一次
  才会累积，10 天窗口里的历史外部新闻目前可能缺失；`出口管制` 类新闻本周确实没有出现，
  覆盖能力只做了单测级别的模拟验证。
- 风险：`_fetch_sina_raw` 依赖 akshare `stock_info_global_sina`，接口变动会整体失效（已有旧缓存
  兜底）；噪声过滤基于词表，仍可能有漏/误。
- 回滚：删除 `load_global_items` 调用与 global 缓存读取、把窗口改回 7 天、`generate_macro` 去掉
  兜底即可。

## 2026-11-28 ⑩ 触发扫描：剔除 ST、走强只留 20、每行写清原因

- Trigger：用户「⑩ 今日触发扫描剔除掉 st」「走强（大票/有业绩）等没有什么价值，也没有说
  什么原因，就一句走强啥的」「走强待确认（次日须续强+大单）是要人工确定不？」「我感觉就是
  看热板，就观察这些不到 100 只股票就行」。
- 根因：
  ① ST 过滤只挂在 `crash_stall.exclude_st` 上，只有超跌两类生效；`stall`/`slow_climb`/
     `breakout` 仍会混进 ST（实测本次剔除 36 条命中）。
  ② 走强只输出 `volume_ratio + chg_pct + amt20_wan` 三个原始字段，页面就一句「量比/涨/均额」，
     没有 20 日涨幅、离高点距离、有没有业绩事件，等于只给了个标签。
  ③ `breakout_pending` 实测 721 只、`breakout` 148 只，清单本身就被淹掉。
  ④ 「走强待确认」语义没写清，用户以为要人工确认——其实是次日脚本自动复核。
- 处置：
  - `scripts/scan_triggers.py`：新增 `_is_st_name()`，在信号聚合阶段整组剔除 ST/退市整理股，
    计数写进 `limitations`；`evaluate()` 里 breakout 补 `chg20_pct / gap_high20_pct /
    earnings_event`；新增 `build_reason()` 统一生成每条的「为什么」（含 `_fmt_wan/_fmt_money`
    把万元转亿、涨跌幅带正负号）。
  - `config/triggers.json` 新增 `output`：`skip: ["breakout_pending"]`、`limit: {"breakout": 20}`；
    `scan()` 按配置跳过/截断，但仍统计 `counts`，并在 limitations 写「按用户口径不进清单：
    breakout_pending 721 只（次日续强+大单由脚本自动复核，不需要人工点确认）」。
  - `focus_pool_service` 同步剔除 ST（用户口径「这类不做」）。
  - 前端 ⑩：每行改为直接展示 `item.why`；slow_climb 保留阶段/档位/资金接力补充；表头加说明
    「已剔除 ST；走强只展示前 20；走强待确认是自动复核、不需要手动点；只想看十几只用 ⑥/⑧」。
- 验证：`python scripts/scan_triggers.py --as-of 2026-11-27 --write` 实测 counts
  `{slow_climb:24, breakout:148, breakout_pending:721, flow_dip:11, crash_stall:7, stall:58}`，
  输出 `breakout:20 / breakout_pending:0`，`limitations` 含「36 条命中来自 ST/退市整理股」；
  抽样 why：「量比 3.79；涨 19.99%；20 日均额 62514.0 万；20 日 +21.3%；距 20 日高点 +0.0%」、
  「起涨 +53.78% → 峰后 -35.7%（5 日）；昨 +1.06%；流通 35.0 亿」；
  `pytest tests/test_hot_board_focus.py` 13 passed（新增 ST 不进聚焦池）、
  `tests/test_hot_board_reasons.py` 12 passed；`tsc -b` / `npm run lint` / `npm run build` 通过；
  页面实测 ⑩ 显示 20 条走强且每行有原因、无 ST、待确认组不展示。
- 未验证：ST 判定依赖名称索引里的 `ST`/`退` 字样，名称缺失的票不会被剔除（已在代码注释说明）；
  `breakout` 取前 20 是按量比排序，不是按后续收益，未做回放验证。
- 风险：`output.limit` 把走强压到 20 只，可能漏掉量比不大但更优质的票（可改配置）；
  `scan_triggers.py` 存在既有 flake8 F841（`prev` 未使用，HEAD 上就有），本次未顺手改。
- 回滚：删 `config/triggers.json` 的 `output` 段即可恢复旧输出；`build_reason` 与 ST 剔除
  是独立函数，去掉调用即回退。

## 2026-11-29 单票卡 L0 接行业与财务输入 + 十大股东取数修复

- 改了什么：
  - `scripts/build_l0_cards.py` 新增「行业内超额」：读本地 `data/cache/reference/tushare_stock_basic_list.csv`
    （Tushare `stock_basic` 快照，110 类，对本地股票池覆盖 99.5%），个股 20 日收益减同行业可打分
    个股中位数，行业样本 <3 只不算；只作阅读字段，**不进排序分数**。
  - 同脚本新增「L1 财务输入」表：营收同比 / 净利同比 / ROE / 毛利率 / 报告期 / 公告日，数据取
    本地 `data/cache/earnings_divergence/yjbb_<报告期>.csv`（东财 `stock_yjbb_em` 落盘，季报优先），
    缺该票时用 `signal_fundamental_snapshot` 兜底；同时按《单票卡规格》指标 03 口径机械计算
    「净利同比连季改善/恶化季数」（相邻季比较、相等计数归零、缺值或断档即停）。
  - `data_provider/fundamental_adapter.py` 修三处 GBK 乱码关键词（`澧炲噺`/`鍙樺寲`/`鍒嗙孩`），
    新增 `_market_prefixed_symbol`（十大股东接口裸代码会 KeyError）、`_latest_disclosed_report_period`
    （接口默认报告期钉死在 2021-06-30）、`_pick_by_keywords_priority`（按关键词优先级取值，
    避免 `机构数` 与 `机构数变化` 互为子串时取错）、`_extract_top10_summary`（前十大合计占比与
    合计增减）、`_extract_shareholder_count_summary`（股东户数兜底）。
- 验证：`pytest tests/test_build_l0_cards.py` 10 passed、`tests/test_fundamental_adapter.py` 25 passed、
  `tests/test_fundamental_context.py` 40 passed；真实调用 600519 得到前十大合计 67.74%、
  2026Q3 合计增持 147.5 万股（+0.17%）、3 增 1 减、机构持股 0.39%（+0.03pp）；
  L0 实测 5251 只 → 可打分 3818 → 趋势观察 837 → 取 30 只，耗时 13.5s。
- 未验证：行业内超额用当期成分等权中位数，不是 PIT 行业指数，不能充当指标 15 的正式判据；
  L1 季报只有本地已缓存的 3 个报告期，更长序列未补；股东户数兜底依赖
  `stock_zh_a_gdhs_detail_em`，未做全市场覆盖验证。
- 风险：L0 分数权重仍未验证，行业与财务字段只增加阅读维度，不改变入选条件；
  十大股东汇总口径为「合计增减股数 / 期初合计持股」，与单个大股东变动不是同一语义。
- 回滚：`scripts/build_l0_cards.py` 与 `tests/test_build_l0_cards.py` 为新增文件，删除即回退；
  `fundamental_adapter.py` 改动集中在 top10/institution 两个块与四个新增 helper，回退该文件即可。

## 2026-11-29 复盘页接「策略精选」+ 中英对照补入口与每日列

- 改了什么：
  - `api/v1/endpoints/workbench.py` 新增 `MATRIX_RUNS_DIR`、`_matrix_snapshot()`、`_strategy_picks()`，
    `_build_home` 的 `sections` 增加 `strategy_picks`；`HOME_CACHE_SCHEMA` 6→7。
    只读 `data/manual_runs/personal_strategy_matrix/<date>/review/` 产物，复用
    `PersonalStrategyMatrixService`，不重算策略阈值。
  - 取数规则：按「不晚于复盘日」取最近一份矩阵产物，历史页面绝不读未来；缺产物返回 `pending`；
    服务异常返回 `error` 并带原因，都不阻断首页。
  - 摘要口径：各策略命中数（0 命中的不占版面，但业绩保留以说明「空窗期」）、lane 分组、
    质检档与高频风险按**全部命中票**统计（只统计前 8 只会让「全部偏弱」这类结论失真）。
  - `apps/dsa-web/src/api/workbench.ts` 增 `WorkbenchStrategyPicks`；`WorkbenchPage.tsx` 在 ⑤ 之后、
    个股快讯之前插入卡片，表格列：代码 / 命中策略 / 位置 / 质检 / 趋势分 / 风险，底部链到 `/personal-strategies`。
  - 文档：`个人策略中英对照.md` 补「入口脚本」「每日复盘」两列并把 9 个触发扫描项拆成独立一节；
    `个人策略界面接口关系图.md` 补数据流与「负责 / 不负责」；目录、修改记录、CHANGELOG 同步。
- 验证：新增 `tests/test_workbench_strategy_picks.py` 6 passed；`tests/test_workbench_trigger_scan.py`
  + `test_workbench_contracts.py` + `test_workbench_regressions.py` + 新测试共 70 passed；
  `tsc -b` / `npm run lint`（仅既有 2 warning）/ `npm run build` 通过；
  `scripts/build_workbench_home.py --date 2026-11-27` 实跑 66s，页面实测卡片显示
  「23 只（新高 22 · 趋势 2 · 业绩 0 空窗期）· 质检：偏弱 23 · 高频风险：图形质检未通过 23 / 单策略孤证 22」。
- 未验证：集成浏览器面板视口只有 227px 宽，未在真实桌面宽度下截图核对表格换行；
  卡片未覆盖「当天矩阵没跑」的真实场景（只用单测覆盖 pending 分支）。
  `vitest src/pages/__tests__/` 有 1 个既有失败（`DecisionSignalsPage` 的
  「expired signal refresh」用例，连续两次复现，该页与测试本次均未改动），与本次改动无关。
- 风险：卡片只读产物，矩阵没跑就没有候选；「趋势分」与 `/personal-strategies` 的排序键不完全一致
  （那边 lane → 质检档 → 质量分），本卡沿用同一顺序截前 8 只，未单独重排。
- 回滚：删 `sections.strategy_picks` 一行 + 前端卡片与类型即可；`HOME_CACHE_SCHEMA` 需保留 7
  （或回退到 6 并删缓存 `data/cache/workbench/home_*.json`）。

## 2026-11-29 恢复被误删的研究文档（INDEX 断链修复）

- 改了什么：从 `2171a876^` 恢复 4 篇正文——`quant-research-architecture.md`（99 行）、
  `external-capability-map-for-local-strategies.md`（777 行）、
  `external-capability-integration-decision.md`（476 行）到
  `docs/个人策略文档/研究/开源研读/`，`implementation-roadmap.md`（49 行）到
  `docs/个人策略文档/实现/`；按新层级改写恢复文档内的相对链接（12 处 + 4 处），
  2 处指向更早已删除文档的链接改成纯文字说明；`docs/INDEX.md` 5 条链接改到真实路径。
- 为什么：`docs/INDEX.md` 新增的 5 条链接全部指向不存在的路径。追因发现
  `f2aa3f1a` 把 3 篇并入 40 行的《开源研读摘记》时只保留了摘要、**正文被丢弃**
  （777+476+99 行），`implementation-roadmap.md` 在 `2171a876` 被直接删除。
  这属于文档整理时的过度删除，不是「已并入归属方」。
- 验证：4 篇恢复后本地链接逐个解析，断链 0；`docs/architecture/` 保持只含 `api_spec.json`。
- 未验证：`docs/个人策略文档/` 下仍有 50 处断链（目录/修改记录的旧相对路径），
  本次未处理；《策略收敛与回测路线图》《工作台实施规划-20261110》两篇历史文档未恢复。
- 风险：恢复的 3 篇研究文档合计约 1,350 行，会重新增加文档体量；
  它们的内容与《开源研读摘记》摘要存在口径重叠，后续若要再精简，应先确认正文要点已转移。
- 回滚：删除这 4 个恢复文件并把 `docs/INDEX.md` 的 5 条链接还原即可；无代码影响。

## 2026-11-29 个人策略文档断链清零

- 改了什么：`docs/个人策略文档/` 下 50 处相对链接全部处理——35 处按新目录改写
  （`./单票卡规格-v0.1.md` → `研究/…`、`./local_strategies/*` → `方法/*`、
  `./CHANGELOG.md` → `../CHANGELOG.md`、三份归档 → 合并后的《个人策略历史摘要》）；
  13 处改指承接方（业绩判读 → `earnings_surprise`、业绩质量 → `earnings_strategy_breakdown`、
  辨识度排序 → `board_cycle_scan`、受益扫描/快照 → `commodity_price_pass_through`、
  龙头候选/快照 → `dragon_head_strategy`、题材三篇 → `theme_core_mapper`、
  国家队与 ETF → `机构持仓与ETF资金观察`、回测路线图 → `数据与验证统一约定`、
  总纲 → `个人策略基线`）；2 篇无承接方的恢复正文（《个人每日复盘约定》→ `日常/`、
  《2026年9月优化总览》→ `归档/`）。
- 为什么：目录重排后旧相对路径全部失效。但核查发现这批删除**与前一轮研究文档不同**：
  归属方文档本身写明了「合并某某说明」，`方法/README` 也写明「旧回测路线图已删除，
  历史实验标准并入数据与验证统一约定」——属于有记录的合并，不该恢复原文。
  过程中曾恢复 10 篇方法子文档 + 4 篇其它文档，确认合并说明后全部撤回。
- 验证：脚本遍历 `docs/**` 全部 markdown 本地链接，断链 0（仅校验路径可达，
  未校验 `#锚点` 是否仍存在）。
- 未验证：恢复的 2 篇文档内容未复核是否已过时；`#锚点` 未做存在性校验。
- 风险：承接方合并文档的正文是压缩重写，逐条细节（如命令参数、字段清单）可能与原文
  不完全一致，需要时按 Git 历史回查。
- 回滚：链接改写集中在两份导航文档，`git revert` 本次提交即可。

## 2026-11-30 撤回 3 篇研究文档，统一按「已合并」口径

- 改了什么：删除 2026-11-29 恢复的 `quant-research-architecture.md`（99 行）、
  `external-capability-map-for-local-strategies.md`（777 行）、
  `external-capability-integration-decision.md`（476 行）；`docs/INDEX.md` 的 5 条链接收敛为
  3 条（《开源研读摘记》、《数据与验证统一约定》、《实施路线入口》）；
  `实现/implementation-roadmap.md` 的「评价能力详细边界」改指《数据与验证统一约定》。
- 为什么：《开源研读摘记》开头自己记着「2026-11-29 将原 11 份源码研读及重复地图、集成决策
  合为来源笔记；量化规划中的评价边界并入已有数据与验证统一约定」。也就是说这 3 篇在删除时
  已被登记为「已合并」，与上一轮判断（认为正文被丢弃）冲突。用户选择按已合并口径执行，
  避免同一份内容在仓库里留两套（摘要版 + 详细版）。
- 验证：删除后遍历 `docs/**` 全部 markdown 本地链接，断链 0。
- 未验证：未逐条比对「详细版正文 vs 摘要/约定里的表述」是否有实质缺口；
  如以后发现缺细节，可按 `2171a876^` 回查。
- 风险：摘要与约定是压缩重写，原先散落在地图/集成决策里的逐仓库结论、避坑清单在仓库内
  不再有独立载体，只能查 Git 历史。
- 回滚：`git revert` 本次提交即恢复 3 篇正文与 5 条链接。

## 2026-11-30 每日复盘 ⑩ / ⑧ 四项改进

- 改了什么：
  1. `scripts/scan_triggers.py` 新增 `load_trigger_history` / `_streak_days` /
     `_bounce_metrics` / `_apply_trigger_history`：扫描时回看最近 10 份日快照，
     `stall` 补 `on_list_days` / `streak_days` / `history_days` 与当日动静
     （`today_yang` / `today_pct` / `today_limit_up` / `today_strong` /
     `amount_ratio`），排序改为「今日涨停 → 今日异动 → 连续在榜天数」；
     `crash_stall` 补 `appear_times` / `first_seen` / `age_days` 与
     `signal_close` / `ret_since_signal_pct` / `max_bounce_pct` / `bounce_state`，
     排序改为 二波启动 → 未反弹 → 反弹中 → 已反弹 → 失效。
  2. `apps/dsa-web/src/pages/WorkbenchPage.tsx` ⑩ 列表由「单行 flex」改成
     「标题行 + 说明行」，说明行 `break-words` 独立折行；板块值 `main/gem/star`
     改为中文；新增 `涨停` / `今日异动` / `连续 N 天` / `二波启动` 徽章与底部
     「已失效 N 只」折叠；⑧ 主榜上方加一行说明「另有 N 只近 5 日也在涨但已被
     45% / -8% 规则旁路，列在领涨参照」。
  3. `apps/dsa-web/src/api/workbench.ts` 同步新增 15 个可选字段。
  4. 顺手修 `_stall_bar` 的 F841（`prev` 未使用）与一处字面 `**自动复核**`。
- 为什么：
  - 用户反馈「横盘跌不动看不到哪只今天动了」：58 只里靠肉眼找阳线不现实，需要
    每日记录 + 把今天有动静的顶到最前。
  - 用户反馈「急涨急跌后止跌要能看有没有反弹、有没有二波」：原实现只有当日快照，
    不知道进榜第几天、反弹多少、是否已失效。
  - 用户反馈「小涨连绵排版有空洞、002584 西陇科学一词一行」：根因是 `why` 说明
    作为裸字符串留在 `flex` 容器里，成了被右侧内容挤压的匿名 flex item；同批把
    ⑧ 的「为什么没选中京电子」写成可见说明（用户选 B 方案：保留分组 + 加说明行）。
- 验证：
  - `python -m pytest tests/test_scan_triggers.py -q` → 50 passed（新增 7 个用例，
    覆盖历史快照读取、连续天数断档、二波/失效/反弹中判定、字段回填）。
  - `flake8 scripts/scan_triggers.py --select=E9,F63,F7,F82,F841` → 干净。
  - 重跑 `scripts/scan_triggers.py --as-of 2026-11-27 --write`：`stall` 58 只
    （涨停 0 / 异动 19 / 普通 39）、`crash_stall` 7 只（6 只未反弹第 1 天、
    301052 果麦文化 失效 第 2 天 最大反弹 4.3%），`history_days` = 10。
  - `npx tsc -b` 0 报错；`npm run lint` 仅 2 条 `StockScreeningPage.tsx` 既有告警；
    `npm run build` 通过；`scripts/build_workbench_home.py --date 2026-11-27` 重建
    首页缓存后浏览器核对：⑩ 首行 600323 瀚蓝环境 主板 / 今日异动 / 连续 6 天 + 说明
    独立成行，002584 西陇科学 说明为完整长句不再一词一行，出现「已失效 1 只」折叠，
    ⑧ 出现「创源股份 67.5% / 克来机电 61.1% / 中京电子 57.6%」说明行。
- 未验证：`bounce_state` 的 5% / 3% / 97% / 0.99 阈值未做历史回放胜率验证，当前只
  作阅读标记；也没有历史日 `scan_*.json` 之外的数据源，10 日窗口受本地快照数量限制
  （目前 11 份，满窗）。
- 风险：`history_days` 依赖历史快照文件，若某天快照缺失或重跑覆盖，「连续在榜」会
  断档；`_bounce_metrics` 用日线 close/low 近似，日内回撤不精确。
- 回滚：`git revert` 本次提交即回到「只算当日快照」的旧行为；`data/cache/triggers/
  scan_20261127.json` 已按新 schema 重写，旧字段全部保留，前端对缺失字段有兜底。

## 2026-11-30 长线跟踪闭环（建案入口 + 披露指纹）+ 定时包装入库

- 改了什么：
  1. `config/longterm_hypotheses.json`（新）：5 个长线假设分类 + `default_review_days=90`。
  2. `api/v1/endpoints/workbench.py`：
     - `LONGTERM_HYPOTHESES_FILE` 常量、`_longterm_hypothesis_options()`、
       `_longterm_review_days()`、`_stock_name()`（走 stock_basic CSV 快照，不查库）。
     - `GET /workbench/longterm/hypotheses`、`POST /workbench/tracks/longterm`
       （`create_or_get(horizon="long", business_layer="longterm")` + `record_review(continue)`）。
     - `_longterm_changes()` 每行补 `tracked` / `disclosure`；空池返回补
       `hypothesis_options` / `default_review_days` / `tracking_count`；重写空状态文案。
     - `HOME_CACHE_SCHEMA` 7→8。
  3. `src/services/longterm_evidence.py`（新）：`evidence_fingerprint` /
     `describe_fingerprint` / `note_fingerprint`（有变化才写、`touch=False`）/
     `disclosure_state`（首次记录算基线，不算新披露）。
  4. `scripts/refresh_longterm_evidence.py`（新）：夜间刷指纹，单票失败不拖垮整批。
  5. `scripts/run_workbench_postprocess.sh`：新增 `longterm_evidence` 步骤
     （`LONGTERM_EVIDENCE_ENABLED` / `LONGTERM_EVIDENCE_LIMIT` 可关可限）。
  6. `src/services/profile_card_service.py`：新增公共 `basic_info(code)`（原来只有
     私有 `_basic_map`），供建案前校验代码。
  7. 前端：`api/workbench.ts` 新增长线类型与 `getLongtermHypotheses` /
     `createLongtermTrack`；`StockProfilePage.tsx` 新增 `LongtermTrackForm`
     卡片；`WorkbenchPage.tsx` ⑦ 改为两段式行 + `有新披露` / `关注池` /
     `最近核验 X · 无新披露` 三种状态。
  8. `scripts/daily/*.sh`（新，4 个）+ `scripts/daily/README.md`：把 cron 包装
     从 `data/runtime/` 迁入版本库（去绝对路径、解释器回落）；`data/runtime/*.sh`
     改为一行 `exec` shim，旧文件备份在 `data/runtime/backup/*.sh.20261130`。
  9. `tests/test_workbench_longterm_tracks.py`（新，15 例）。
- 为什么：`horizon="long"` 在生产代码里没有任何写入点（唯一 call site 硬编码
  `short`），所以 ⑦ 永远空、季度复核这一档没有载体；而原实现每次请求都现场
  渲染当前库值，无法区分「有新披露」和「同一份旧季报」。四个 cron 包装脚本在
  被 gitignore 的目录里，调度决定无法追溯。
- 验证：
  - `pytest tests/test_workbench_longterm_tracks.py` → 15 passed。
  - 临时库副本端到端：建案 → `created`/`tracking`/`horizon=long`；重复建案 →
    `existing`；⑦ 渲染 1 行；`refresh` 第一次 `changed=1`、第二次 `changed=0`；
    `disclosure` 首次为基线（`is_change=False`）。
  - 真实库（当前 0 条长线跟踪）：`scripts/refresh_longterm_evidence.py` →
    `scanned=0 changed=0 failed=0`。
  - `tsc -b` 0 错；`npm run lint` 仅 `StockScreeningPage.tsx` 既有 2 条告警；
    `npm run build` 通过；重启 `dsa-web.service` 后页面核对：⑦ 空状态与新指引、
    个股页建案表单 5 个选项（配置驱动）正常。
- 未验证：指纹只覆盖「披露字段变化」，调研/解禁/大宗等事件不触发；同报告期内
  的公告文字修正不会改变指纹（只改数值时无法识别）；真实库 0 条长线跟踪，端到端
  只在临时库副本验证，未替用户建案；新 crontab 未实际触发（shim 只做 `bash -n`
  语法校验，实际执行仍走原时点）。
- 风险：`data/runtime/*.sh` 变成 shim 后，若 `scripts/daily/` 被误删/改名，凌晨
  任务会静默失败（日志会出现 `No such file`）；指纹事件会让长线跟踪的
  `research_track_events` 在每次真实新披露时多一条记录（设计如此，不清理）。
- 回滚：`git revert` 本次提交；如需退回原 cron 包装，把
  `data/runtime/backup/*.sh.20261130` 覆盖回 `data/runtime/`；长线指纹事件可保留
  （只读事件，不影响判定），如需清除按 `track_pk + source_type=evidence_fingerprint`
  删除对应行。

## 2026-11-30 长线候选改为按业绩自动筛（补上一轮的人工建案缺口）

- 改了什么：
  1. `scripts/select_longterm_candidates.py`（新）：复用 `watch_earnings_divergence`
     的口径（净利≥1亿、最新净利同比 0~200%、ROE≥5%、每股经营现金流>0、**连续三季
     净利同比改善 y1<y2<y3**），再剔除 ST/退市整理与北交所（4/8/920 开头），按净利
     同比降序取前 N（默认 5），建 `horizon=long` 跟踪，状态 `pending`（系统挑、待
     人工确认），`branch=auto_screen`，下次复核 +90 天。
  2. `write_profile_cache_earnings()`：把选中票的三期业绩写进
     `data/cache/profile/fina_indicator_<code>.csv`（与 `fetch_profile_data.py
     --earnings` 同列），同 `end_date` 覆盖、历史行保留。不补的话 ⑦ 只剩机构/户数
     证据，披露指纹抓不到「业绩报告期 + 公告日」。
  3. `scripts/run_workbench_postprocess.sh`：新增 `longterm_candidates` 步骤，排在
     `longterm_evidence` 之前（先建案再算指纹）；`LONGTERM_CANDIDATES_ENABLED` /
     `LONGTERM_CANDIDATES_LIMIT` 可关可调。
  4. `_longterm_changes()` / ⑦：行里补 `status`/`branch`，前端加「待确认」徽章；
     指纹已记录但没人复核时显示「指纹记录于 X · 无新披露」，不再误写成「最近核验」；
     披露口径已含报告期时不再重复显示业绩报告期。`HOME_CACHE_SCHEMA` 8→9。
  5. `tests/test_select_longterm_candidates.py`（新，7 例）。
  6. 删 `tests/test_earnings_projection.py`（用户确认）：该测试 import 的
     `_apply_earnings_projection` 在 `data_provider/fundamental_adapter.py` 里根本
     不存在，是 HEAD 上的既有断裂，会让 `pytest tests/ -k ...` 收集阶段直接中断。
- 为什么：手工建案只能解决「有没有入口」，解决不了「谁来选」。用户口径是「根据当前
  市场的业绩自己选，一般是业绩」。复用已有业绩口径而不是新写一套规则，避免两份真源。
- 验证：
  - `pytest tests/test_select_longterm_candidates.py tests/test_workbench_longterm_tracks.py`
    → 22 passed。
  - 真实库 `--dry-run`：扫描 5797 只、命中 213 只；`--write` 建 5 条 pending
    （301396 宏景科技 / 000636 风华高科 / 600521 华海药业 / 600183 生益科技 /
    600256 广汇能源），业绩缓存补 5 只；重跑 `created=0`（幂等）。
  - `refresh_longterm_evidence` → `scanned=5 changed=5`，指纹含
    `earnings_report_period=2026-09-30|earnings_ann_date=…`。
  - 重启服务 + 重建首页缓存后浏览器核对：⑦ 显示 5 行，带「待确认」徽章、
    「指纹记录于 2026-11-30 · 无新披露」、披露口径含业绩报告期/公告日/净利同比。
  - `tsc -b` 0 错；`npm run lint` 仅 `StockScreeningPage.tsx` 既有 2 条告警；
    `npm run build` 通过。
- 未验证：价格位置（距 250 日高 / MA20）取本地行情**最新一天**，不是 `--as-of`
  当天，补历史日会前视（脚本 docstring 已写明，不要在历史日期用 `--write`）；
  该口径没有做前向收益回放，属「按业绩挑观察对象」而非已验证 alpha；北交所全剔可能
  漏掉优质标的（与 ⑧ 强势票同口径，如需保留自行改 `BSE_PREFIXES`）。
- 风险：默认开启每天最多新建 5 条 pending 跟踪，长期会让 pending 堆积（`review_sweep`
  会按 90 天复核期提醒）；`fina_indicator_<code>.csv` 被本脚本改写，若以后
  `fetch_profile_data` 写入更细字段，需确认合并逻辑仍然成立（当前按 end_date 整行覆盖）。
- 回滚：`git revert` 本次提交；已建的真实跟踪可批量 `record_review(decision="close",
  note="回滚")` 关闭，或在 `research_tracks` 按 `branch='auto_screen'` 过滤后处理；
  已补的 `fina_indicator_<code>.csv` 只是缓存，删掉即回到缺字段状态。

## 2026-11-30 单条复核补完（个股页动作 + 行级身份 + 快讯/文案）

- 改了什么：
  1. `api/v1/endpoints/workbench.py`
     - `_longterm_primary_key()`：同一代码多条长线假设时按「tracking 优先 → 复核日
       早 → 创建早」选主跟踪；`_longterm_changes` 的 `track_map` 改为
       `setdefault` 累积 `review_tracks`，行级 `track_id`/`revision` 现在
       **真正写入**（此前恒为 None），`tracking_count` 仍按全部活跃跟踪计。
     - `GET /workbench/profile/{code}` 的 `tracks[]` 补 `revision`，供个股页做
       乐观并发复核。
     - `HOME_CACHE_SCHEMA` 11→12。
  2. `apps/dsa-web`
     - `StockProfilePage`：「研究过程」每条假设接 `TrackReviewActions`（仅
       pending/tracking/quiescent 显示）与页面级 `TrackReviewFeedback`（含撤销）。
     - `api/workbench.ts`：`WorkbenchTrack` 补 `revision`。
  3. 文档：`docs/CHANGELOG.md` 补一条覆盖本轮剩余改动（个股页动作、⑦ 行级身份、
     快讯空状态与失败提示、⑥/热榜字面 `**` 清理）。
- 为什么：上一轮 ⑦ 与研究页已有单条复核，但个股页仍是只读；且 ⑦ 行上留了
  `track_id`/`revision` 却没赋值，读接口的人会以为没返回 id。
- 验证：
  - `py_compile` + `flake8`（workbench.py）干净；重启后
    `/workbench/home` 每行都能拿到 `track_id`/`revision`（实测 5 行均有值），
    `tracking_count=5`。
  - `tsc -b` 0 错；`npm run lint` 仅 `StockScreeningPage.tsx` 既有 2 条告警；
    `npm run build` 通过。
  - 早前实测过单条复核闭环：确认 → `tracking` rev3，撤销 → `pending` rev4，
    两次事件都留痕；测试产生的确认已用 `revert_action` 复原。
- 未验证：个股页动作按钮只做了类型与构建校验，未在浏览器逐一点击（⑦ 与研究页
  用的是同一 hook/组件，行为一致）。
- 风险：`expected_revision` 在夜间脚本每晚追加证据时会自增，页面停留过久再点动作
  会返回 409「跟踪已更新，请刷新」，属于预期保护；`create_or_get` 每晚对已存在的
  候选会因假设正文里的「价格位置」变化而追加一条内容更新事件（设计如此，会让
  revision 每天前进）。
- 回滚：`git revert` 本次提交；⑦ 行级字段为只读装配，回退不影响已有跟踪与事件。

## 2026-11-30 个股页字段中文化（单位以代码换算为准）

- 改了什么：`apps/dsa-web/src/pages/StockProfilePage.tsx`
  - 新增 `FIELD_META`（字段 → 中文名 + 渲染类型 + 悬停提示）与 `formatByKind`，
    `SectionBlock` 改为按元数据渲染；**未知字段仍显示原键**，不隐藏、不瞎猜。
  - 单位来源全部对齐 `src/services/profile_card_service.py` 的实现，不按常识推断：
    - `market_cap` / `float_cap` = Tushare `total_mv`/`circ_mv`（万元）÷1e4 → **亿元**
    - `turnover` = `turnover_rate` 原值 → **%**
    - `revenue_yoy` / `profit_yoy` / `roe` / `gross_margin` / `chg_pct` /
      `inst_ratio` / `inst_chg_pct` / `industry_pct` → **%**
    - `ocf_ps` / `close` → **元**；`holders`/`prev_holders` 千分位；`total_share` /
      `inst_share` → **亿股**；`avg_holder_value` 按亿/万自动进位
  - 研究过程的枚举改业务用语：状态（待确认/跟踪中/已降频/已结束/已失效）、周期
    （长线/短线）、层级（长线/复盘/热点）、事件（建案/新增证据/人工复核/撤销/
    跨日观察/披露指纹）、来源（人工/系统筛选/披露指纹）；`trackScopeLabel` 处理
    「长线｜长线」重复。
- 为什么：页面上 `market_cap`、`revenue_yoy`、`pending`、`longterm` 这些内部标识
  要人自己翻译，而且看不出是百分数还是小数——这是评审里「数据出来了但要你自己
  辨认单位」那条。
- 验证：`tsc -b` 0 错；`npm run lint` 仅 `StockScreeningPage.tsx` 既有 2 条告警；
  `npm run build` 通过；浏览器核对 600521：总市值 259.72 亿元 / 换手率 1.42% /
  营收同比 15.86% / 净利同比 178.61% / ROE 10.80% / 股东户数 81,072 / 户数变化
  -2.64%，研究过程显示「待确认 · earnings_improve · 长线 · 复核 2027-02-28」与
  「建案（系统筛选）」，页面已无 `market_cap`/`revenue_yoy`/`longterm`/
  `evidence_fingerprint` 等英文键。
- 未验证：`price` 节当前未在页面上出现（`SECTION_TITLES` 有余项），字段映射未覆盖；
  各字段单位取自代码换算，未与东财/交易所口径交叉核对。
- 风险：`holders_percentile` 按 `num` 渲染并提示「分位 0–100，越低越集中」——若后端
  改成 0–1 小数，这里会显示成 0/1，需要同步改 `kind`。
- 回滚：`git revert` 本次提交；`FIELD_META` 是纯展示层映射，回退不影响接口与数据。

## 2026-11-30 热榜空名单根因：失败快照覆盖了成功快照

- 根因（journal 可查）：`dsa-hot-board.service` 15:05 那轮东财两个接口同时
  `RemoteDisconnected`，`scripts/build_hot_board.py` 仍写出
  `status=limited picked=0 rank=0 up=0` 的 `hot_20261130.json`，**把 12:05 的成功
  快照覆盖成空**；`latest_hot_board` 又原样返回这份空快照，首页就渲染成「人气榜 0
  只 / 飙升榜 0 只」，看起来像「今天没有热榜」。
- 改了什么：
  1. `src/services/hot_board_service.py`：新增 `is_empty_payload()`；
     `save_hot_board` 在「新快照为空且当天已有非空快照」时**不覆盖**，失败写入
     `hot_<日期>.failed.json` 并 warning；`latest_hot_board` 跳过空快照，退回上一
     份非空并让调用方标 `stale`。补 `logging` 导入（该模块原先没有 logger）。
  2. `api/v1/endpoints/workbench.py::_hot_board`：新增 `grab_failed_note` /
     `grab_failed`；当天有失败尝试时说明「X 这轮热榜没抓到（failures），下面是 Y
     的快照」；完全没有可用快照时 reason 也带上失败原因而不是通用的「还没有快照」。
  3. 前端 `WorkbenchPage`：卡片顶部渲染 `grab_failed_note`（琥珀色）；两榜为空的
     分组提示从「这一组今天为空」改为显示 `failures` 原文。
  4. `tests/test_hot_board_empty_snapshot.py`（新，4 例）。
- 为什么：「抓取失败」和「今天没热点」是两件事，空快照覆盖成功快照会让用户以为
  市场没热度，也会把本来可用的注意力数据丢掉。
- 验证：`pytest tests/test_hot_board_empty_snapshot.py` 4 passed（空快照不覆盖、
  读取跳过、仅空快照时返回 None、失败留证）；`py_compile` + `flake8` 干净；
  `tsc -b` 0 错、`npm run build` 通过；重启后 `/workbench/home?refresh=true` 返回
  `status ok / rows 12 / failures [] / grab_failed_note ''`，今日热榜恢复正常显示。
- 附带修掉一处同日自相矛盾的提示（同一轮）：`calendar_note` 原本用
  `_latest_trade_date(today) != today` 判断休市，而交易日历对 2026 这类缺数据日期
  会误判，导致出现「2026-11-30 非交易日……按上一交易日 2026-11-30 解释」。现改为
  用快照自己的 `quote_date` 判断（`quote_date != today` 才提示），
  `today_is_trading` 同源对齐。
- 未验证：没有在「接口真挂」的场景下实跑端到端（用单元测试模拟空快照）；磁盘上已
  存在的其它历史空快照未清理（读取时会被跳过）。
- 风险：`hot_<日期>.failed.json` 会按失败次数累积，需要时可手工清理；若某天两榜
  确实都是 0 条（极端情况），会被判为空快照而回退到前一天，需看 `failures` 区分。
- 回滚：`git revert` 本次提交；已生成的 `.failed.json` 是诊断文件，删掉即可。

## 2026-11-30 ⑩ 触发扫描：口径说明从页面移除

- 改了什么：`apps/dsa-web/src/pages/WorkbenchPage.tsx` 去掉 ⑩ 卡片底部
  `sections.trigger_scan.limitations` 的渲染（21 条长文），原位留一行注释说明去处；
  接口与 `scripts/scan_triggers.py` 的 limitations 不改，页面顶部「数据限制」卡里的
  两条非扫描类限制照旧显示。`CHANGELOG` 记一条。
- 为什么：这些是规则与回放口径（10 日快照窗口、ST/停牌剔除数、龙虎榜窗口、
  flow_dip / slow_climb / wave_up / wave_pullback 的胜率、市值与回撤阈值），
  逐条读起来像附录，把名单本身淹没了。用户口径（2026-11-30）：页面不要这些描述。
- 验证：`tsc -b` 0 错；`npm run lint` 仅 `StockScreeningPage.tsx` 既有 2 条告警；
  `npm run build` 通过；浏览器核对 `?date=2026-11-27`：21 条文案已全部不在页面上，
  ⑩ 卡片以最后一组「显示前 20 / 共 58 只」收尾，「数据限制」卡仍可见。
- 未验证：没有做移动端/窄屏复看（本次只删文本节点，不改布局结构）。
- 风险：口径说明不再在页面可见，需要时得去 `docs/个人策略文档/盘面与资金/*` 或接口
  `limitations` 字段查。
- 回滚：`git revert` 本次提交即恢复该段渲染。

## 2026-11-30 炸板跟踪补「后来又涨停」+ ⑩ 口径说明改折叠

- 改了什么：
  1. `api/v1/endpoints/workbench.py`：新增 `_recent_breaks(as_of, days=10)`，从
     `limit_touch_event` 取「当天 `kind='seal'` × 近 N 日 `kind='break'`」的交叉，
     输出 `limit_up_total / matched / ratio_pct / rows`；接入
     `sections.recent_breaks`，`HOME_CACHE_SCHEMA` 12→13。
  2. `src/services/broken_followup_service.py`：新增 `_reseal_after_break()` 与
     逐事件 `reseal` 字段（`sealed_again / first_date / days_after / times /
     within_window`），汇总加 `resealed / resealed_within_window /
     observe_window_days`；补 `logging` 导入；`FOLLOWUP_SCHEMA` 11→12。
  3. 前端：⑤ 卡片加「炸板过又涨停」块（交叉比例 + 前 4 只例子 + 口径限制）；
     ④ 涨停榜命中交叉的名称旁标「N 日前炸板」；炸板跟踪独立页加「N 日后涨停」
     徽章与汇总行；⑩ 口径说明收进 `<details>`（默认收起）。
  4. `tests/test_broken_followup_reseal.py`（新，3 例）。
- 为什么：用户口径（2026-11-30）「炸板观察还是不够友好，不知道是否可以低吸；今天
  有些涨停的，就是以前炸板的」。原实现只有「修复/已触发/不再观察」，看不到
  「炸板→再涨停」这条链路，也没有任何比例。
- 验证：
  - 真实库交叉（2026-11-30）：今日涨停 221 只，38 只近 10 日炸过板（17.2%），
    例：威星智能（11-27 炸板 → 今天涨停，+10%）、盛合晶微（11-26 → +44%）。
  - `build_broken_followup('2026-11-30', refresh=True)`：79 个炸板事件，
    `resealed=31`、`resealed_within_window=22`；例：奥士康 11-26 炸板 → 1 个交易日
    后再涨停；凡拓数创 11-24 → 4 个交易日后（11-30）再涨停。
  - `pytest tests/test_broken_followup_reseal.py` 3 passed（排序、异常降级、空参短路）。
  - `py_compile` + `flake8` 干净；`tsc -b` 0 错、`npm run lint` 仅既有 2 条告警、
    `npm run build` 通过；重建首页与炸板跟踪缓存后浏览器核对：⑤ 显示
    「今天涨停 221 只里 38 只近 10 个交易日炸过板（17.2%）」，独立页显示
    「后来又涨停 31 个（其中 22 个在 5 个交易日内）」与 31 个「N 日后涨停」徽章，
    ⑩ 显示「口径与回放说明（21 条，点开看）」且默认收起。
- 未验证：④ 涨停榜只保留前 40 只（按主动性），交叉命中的票多数不在前 40（实测仅
  1 只重叠），所以该徽章出现频率低；没有对「炸板后低吸」做前向收益回放（只给
  「又涨停」这一事实，不给胜率）。
- 风险：`_recent_breaks` 依赖 `limit_touch_event` 的 `kind` 取值（`seal`/`break`），
  若上游改枚举会静默返回 0 命中；`reseal` 只看收盘涨停，不含盘中回封。
- 回滚：`git revert` 本次提交；两个 schema 号回退后旧缓存会被判为过期重算，不影响
  数据。

## 2026-11-30 复盘首页打开慢：定位与修复

- 现象：`/workbench` 打开要等十几到二十几秒，且会周期性复发。
- 实测（本机，11-30）：
  - 进程内 memo 命中：**0.02s**
  - 磁盘缓存新鲜：**0.02–0.6s**
  - 磁盘缓存过期（30 分钟 TTL）→ 同步重算：**5.6s**（热）/ **24.2–24.8s**（冷，
    含服务刚重启、模块级缓存为空）
  - 页面本身不慢：TTFB 16ms、DCL 186ms、JS 合计 74KB
- cProfile（冷路径 24.8s）大头：
  - `_market_snapshot` 13.2s（`shortline/base.load_bars` 全市场日线 11.2s）
  - `_longterm_changes` 9.8s（5 张单票卡），其中 `_institution_section` 7.5s
    —— `_inst_rows` 对每个代码把 `free_analyse_*.csv`（约 5.6 万行）全表扫一遍，
    5 只票 × 多个报告期 = 40 次扫描
- 改了什么：
  1. `src/services/profile_card_service.py`：新增 `_inst_index(path, mtime)`
     （`lru_cache`，把 CSV 按股票代码建索引），`_inst_rows` 改为查索引；
     文件更新（mtime 变化）自动失效。
  2. `api/v1/endpoints/workbench.py`：首页缓存改为 **stale-while-revalidate**——
     磁盘缓存过期时先返回旧结果并带 `stale/rebuilding/stale_reason`，
     `_schedule_home_rebuild()` 起后台 daemon 线程重算，
     `HOME_REBUILD_MIN_INTERVAL=60s` 防请求风暴；`HOME_DISK_STALE_TTL=24h`
     （超过 24h 才真的同步冷算）。
  3. 前端 `WorkbenchPage`：`data.stale` 时显示琥珀色提示条 + 「立即重算」按钮。
  4. `api/workbench.ts`：`WorkbenchHome` 补 `stale / rebuilding / stale_reason`。
- 效果（实测）：缓存过期时首次请求 **0.6–1.1s**（原来 5.6–24s），后台重算完成后
  回到 0.013s；同进程热算 **5.6s → 0.2s**（机构索引缓存）；冷算 24.8s → 23.1s
  （剩下的大头是全市场日线加载，本次未动）。
- 未验证：没有压测并发（后台重建只做了「每分钟一次」的节流，未做跨进程锁）；
  夜间 `build_workbench_home.py` 仍会真实冷算一次（约 23s），属预期。
- 风险：`stale` 返回的是上一轮结果，若期间有新产物（例如盘中热榜刷新），页面会
  先显示旧数据——提示条已说明，且用户可点「立即重算」；`_inst_index` 以 `mtime`
  作缓存键，同一秒内改文件理论上不失效（实际不会发生）。
- 回滚：`git revert` 本次提交；SWR 是纯读路径优化，回退后行为恢复「过期即同步重算」。

## 2026-11-30 ⑦ 长线区改为夜间预算 + 磁盘缓存

- 现象：上一轮把首页改成 stale-while-revalidate 后，打开快了，但长线区
  （业绩/机构/股东户数）仍在每次重建时现算——这部分是周更的低频数据，用户问
  「这种机构的是周显示吧，可以提前计算好，不要等我刷新界面时候才显示」。
- 实测（本机，11-30，`_inst_index` 已生效）：
  - `_longterm_changes` 单次冷算 **4.6s**
  - 全量重建：有长线缓存 **13.1s**，无长线缓存 **19.9s**（省 6.8s，约 34%）
  - 命中缓存后单次 **0.002s**
- 改了什么：
  1. `api/v1/endpoints/workbench.py`：`_longterm_changes` 拆成「缓存外壳 +
     `_build_longterm_changes`」，新增 `_longterm_fingerprint(as_of, codes,
     revisions)`——把 `as_of`、在跟踪代码、`track_id:revision`，以及
     `data/cache/gdfx/free_analyse_*.csv`、`data/cache/profile/fina_indicator_*.csv`、
     `data/cache/earnings_divergence/yjbb_*.csv`、`data/cache/profile/gdhs_detail_*.csv`、
     `data/cache/reference/tushare_stock_basic_list.csv` 的 `mtime:size` 拼成指纹。
     指纹一致直接返回缓存，否则重算并**原子写**（`tmp.replace`，后台线程与请求
     线程可能同时写）`{fingerprint, computed_at, section}` 到
     `data/cache/workbench/longterm_<YYYYMMDD>.json`。
  2. 只缓存 `status == "ok"` 的结果，缺数/异常仍每次现算，避免把坏数据固化。
  3. 返回体新增 `from_cache` / `computed_at`；前端 `api/workbench.ts` 补类型，
     `WorkbenchPage` ⑦ 说明行加一句「机构/户数证据已于 X 算好，源文件未变不重算」。
  4. 夜间预热无需新增步骤：`scripts/build_workbench_home.py` 走
     `_build_home(refresh=True)`，会顺带把长线缓存写出来。
- 验证：
  - `py_compile` + `flake8 --select=E9,F63,F7,F82,F841,F401` 干净。
  - `pytest tests/test_workbench_longterm_tracks.py tests/test_workbench_regressions.py
    tests/test_broken_followup_reseal.py tests/test_hot_board_empty_snapshot.py -q`
    → **69 passed**。
  - `tsc -b` 0 错、`npm run lint` 仅既有 2 条告警、`npm run build` 通过。
  - 对照实验（各自单独进程，先删 `home_*.json`）：有长线缓存 13.1s /
    `from_cache=True`，无长线缓存 19.9s / `from_cache=False`。
  - 重启 `dsa-web.service` + `build_workbench_home.py --date 2026-11-30` 后请求
    `/api/v1/workbench/home`：`from_cache=true computed_at=2026-11-30T22:00:05
    rows=5 tracking=5`。
- 未验证：指纹只看文件 `mtime+size`，同一秒内改文件且大小不变理论上不失效；
  缓存文件按日期分文件、未做自动清理（单文件约 10KB，可忽略）；没做多进程并发
  压测（写侧已用原子替换，读侧是整文件读）。
- 风险：若某天跟踪代码/版本与源文件都不变，长线区会一直用同一份结果——这是预期
  （低频数据）；但若机构 CSV 被重写成同样大小且 mtime 回拨，会读到旧值。
- 回滚：`git revert` 本次提交并删除 `data/cache/workbench/longterm_*.json`；回退后
  恢复「每次重建现算」，只是慢回去，不影响数据。

## 2026-12-01 热榜盘中「人气榜 0 只」：定位与加固

- 现象：`/workbench` 白天刷新热榜时，人气榜一栏显示「0 只 · 这一组这次没抓到：
  人气榜: ConnectionError: ('Connection aborted.',
  RemoteDisconnected('Remote end closed connection without response'))」。
- 定位（本机实测）：
  - `akshare.stock_hot_rank_em()` 是**两步取数**：POST `emappdata.eastmoney.com`
    拿 100 个代码+排名 → GET `push2.eastmoney.com/api/qt/ulist.np/get` 拿名称/涨跌幅。
  - 实测 `emappdata` 稳定 200；`push2` 三个主机（push2 / 82.push2 / push2delay）
    全部 `code=000`、0.09s 内被 reset，`curl` 同样失败 → **push2 域名被拦**，
    不是代码 bug，也不是永久封 IP（非高峰期曾成功）。
  - `push2.eastmoney.com` / `emappdata.eastmoney.com` 都解析到 `198.18.x.x`
    （代理 fake-IP），说明仍在 TUN 代理下；`emappdata` 过、`push2` 不过，
    是代理规则/上游节点的问题（与 11-30 SSH 那次同类）。
  - 原来的重试是 akshare 裸 requests（无 UA、无 timeout）+ 外层
    `attempts=2 / backoff 1s`，两次都落在同一个限流窗口内 → 整组归零。
  - `.env` 未开 `ENABLE_EASTMONEY_PATCH`，且该补丁只在
    `AkshareFetcher.__init__` 里生效；热榜走独立脚本 `build_hot_board.py`，
    **开了也管不到热榜**。
- 改了什么：
  1. `src/services/hot_board_service.py`：
     - 自己发请求（`_http_request`/`_request_with_retry`），统一带 App 口径
       UA + `Referer: guba.eastmoney.com/rank/`、10s 硬超时；重试 3 次、
       1s→4s 退避 + 0～0.4s 抖动。
     - 榜单改由 `_rank_entries()` 直接解析 `getAllCurrentList` /
       `getAllHisRcList`（只回 `sc`/`rk`/`hrc`），不再依赖 akshare。
     - 报价 `_push2_quotes()` **失败只回 warning 不抛**；名称缺就查本地
       `data/cache/reference/tushare_stock_basic_list.csv`（按 mtime 缓存），
       涨跌幅缺就查 `stock_daily`（只读打开），榜单本身照常出。
     - 新增 `describe_fetch_error()`，把 `RemoteDisconnected` / 超时 / TLS
       翻译成「东财主动断开连接（盘中限流或代理拦截）」这类人话；失败时才进
       `failures`（并带这句），降级进新的 `warnings`。
     - 新增 `failed_cache_path()` / `last_failed_attempt()`；成功保存时清掉旧的
       `hot_<日期>.failed.json`，避免盘中闸门误判。
  2. `scripts/build_hot_board.py`：新增 `--retry-after-failure`（默认 10 分钟）。
     快照还没到 50 分钟的常规间隔，但上一轮整组抓空且已过 10 分钟 → 补抓一次；
     没有失败记录时行为不变。
  3. `scripts/install_hot_board_refresh.sh`：`OnCalendar` 改
     `*-*-* 09..15:00/10`（盘中每 10 分钟检查，真抓与否由脚本闸门决定），
     ExecStart 加 `--retry-after-failure 10`；安装改为 `enable` + `restart`
     （原来 `enable --now` 对已存在的 timer 不重读 OnCalendar，实测改完
     `Trigger: n/a`）。
  4. `api/v1/endpoints/workbench.py` + `api/workbench.ts` + `WorkbenchPage`：
     透出并展示 `warnings`（灰色小字）。
- 验证：
  - `pytest tests/test_hot_board_fetch_retry.py tests/test_hot_board_empty_snapshot.py
    tests/test_workbench_regressions.py -q` → **51 passed**（新增 11 条：退避重试、
    人话错误、报价失败降级、报价优先、整组失败仍进 failures、失败留证记录与清理、
    10 分钟补抓闸门）。
  - 在 push2 **仍被拦**的现场实跑
    `scripts/build_hot_board.py --as-of 2026-12-01`：`status=ok picked=15
    rank=100 up=100 failures=[]`，名称全部来自本地列表，`warnings` 两条；
    改造前同样环境是「人气榜 0 只」。
  - 接口复核：`/api/v1/workbench/home` → `sections.hot_board.status=ok`、
    rows 15 / up 15、`warnings` 两条、`grab_failed` 为空。
  - `systemctl --user list-timers dsa-hot-board.timer` → NEXT 12:20 / 每 10 分钟。
  - `py_compile` + `flake8 --select=E9,F63,F7,F82,F841,F401` 干净；
    `tsc -b` 0 错、`npm run lint` 仅既有 2 条告警、`npm run build` 通过。
- 未验证：push2 恢复后的「名称/涨跌幅走接口」分支只在单测里覆盖，现场没条件
  （该域名当前不可达）；北交所 secid 按 `0.` 映射，未在真机核对（有本地兜底）。
- 风险：报价长期不可达时，盘中热榜的涨跌幅会一直是「-」（收盘后 `stock_daily`
  落库即可补上）；`warnings` 会被写进快照，页面每次重建都会多一行灰字。
- 回滚：`git revert` 本次提交 + `bash scripts/install_hot_board_refresh.sh`
  恢复到整点刷新；数据快照不受影响（`SCHEMA` 未变，`warnings` 为新增可选字段）。
- 遗留：根因在代理——`push2.eastmoney.com` 需要直连或换节点，否则涨停/资金流/
  盘中涨跌幅等所有 push2 依赖项都会一起受影响，代码层只能降级不能修好。

## 2026-12-01 新日期首次打开复盘页「加载半天后异常」

- 现象：`/workbench?date=2026-12-01` 打开很久，然后报异常。
- 排查（本机）：
  - 服务端不是全坏：`GET /api/v1/workbench/home?date=2026-12-01` 现在 0.019s、
    200、409KB；页面加载 16ms、无错误提示。
  - 但 19:30–19:40 期间日志里同时有三件事在跑：
    1. `daily_action_plan.py --update-profile --ai-review` 往 web 进程打了
       **319 次 `POST /api/v1/agent/chat`**（每只票一次，`实时行情` 单次 5s，
       还有 `get_chip_distribution`、pytdx 冷却、7 源 fallback）；
    2. `run_workbench_postprocess.sh` 的 `home` 步骤在跑
       `build_workbench_home.py --date 2026-12-01`，也就是**同一份首页缓存的另一个
       冷算**；
    3. 页面请求进来时 `data/cache/workbench/home_20261201.json` 还不存在
       → 走同步冷算。
  - 冷算本身实测 14–18s（cProfile：`_market_snapshot` 12.6s，其中
    `shortline/base.load_bars` 9.8s、SQLite 取数 3.7s —— 是 CPU/SQLite 密集，
    不是网络）。两份 15s 任务并行 + agent 抢线程 → wall time 翻倍，顶穿前端
    axios 全局 30s 超时，于是「加载半天 + 异常」。
  - 附带发现：这期间 `systemctl --user restart dsa-web.service` 连续两次
    `启动 FastAPI 服务失败: FastAPI port is not available: 127.0.0.1:8000`
    —— 老进程正在跑 agent 任务，退出慢，端口没及时释放。
- 改了什么（最终方案：**页面只读缓存，永不现算**；第一版曾用请求级 single-flight +
  前端 120s 超时，后按「不要搞复杂」废弃）：
  1. `api/v1/endpoints/workbench.py`：`_build_home` 只有三种行为——
     缓存新鲜直接返回；缓存过期先回上一轮 + 后台重算；**压根没生成过就排后台任务并
     立刻返回 `pending`**（不再在请求里冷算）。冷算逻辑收进 `_build_home_payload`，
     由 `_schedule_home_rebuild` 的后台线程调用（保留了原有的 60s 节流锁，
     不再需要按 key 的请求级锁）。
  2. 前端 `WorkbenchPage`：`data.pending` 时只渲染「正在生成…」卡片，每 3 秒自动
     重试（上限 20 次 ≈1 分钟，超过后给一个手动按钮），生成好自动切到正常页面。
     `api/workbench.ts` 只加一个 `pending?: boolean` 字段，超时保持全局 30s。
  3. `scripts/run_workbench_postprocess.sh`：在「复盘/热榜/聚焦池/强势票/快讯」
     就绪后加一步 `home_early` 预热首屏，末尾原有 `home` 步骤保留（等慢步骤跑完再
     刷新一版）。这样晚上打开页面时缓存基本已经在了。
- 验证：
  - 删掉 `data/cache/workbench/home_20261201.json` 后第一次请求：
    **0.69s** 返回 `pending=true, rebuilding=true`（改造前是同步等 15s+）。
  - 后台线程 20-30 秒内建完（日志 `首页后台重算完成`），下一次请求
    **0.0145s**、`cached=true`、`sections` 18 个，页面无需手动刷新。
  - `pytest tests/test_workbench_regressions.py tests/test_workbench_longterm_tracks.py
    -q` → **62 passed**；`py_compile` + `flake8` 干净；`bash -n` 通过；
    `tsc -b` 0 错、`npm run build` 通过。
- 未验证：`home_early` 这一步只在本地手工跑过 `build_workbench_home.py`，没有完整
  重跑整条 postprocess 观察时序；多 worker/多机部署时「只读缓存」依然成立，但
  `pending` 的重试要靠前端轮询（后端不跨进程通知）。
- 风险：如果后台重建连续失败，页面会在 1 分钟后提示手动重试（不会白屏）；缓存命中
  时行为与之前完全一致（schema 仍是 13）。
- 回滚：`git revert` 本次提交；`_build_home`/`_build_home_payload` 拆分是内部重构，
  对外签名与缓存 schema 未变，回滚后恢复「无缓存时同步冷算」。
- 遗留建议：把 `daily_action_plan.py --ai-review` 那批 `agent/chat` 调用挪出 web
  进程（独立进程或限制并发），否则夜间时段 web 服务会被自己的任务拖慢；
  `main.py --webui-only` 退出也应更快（现在跑任务时要 1 分钟才释放端口）。

## 2026-12-01 ③ 炸板表补流通市值/换手 + 全面剔除北交所

- 需求（用户原话）：
  1. 「③ 今天炸板的 38 只」里加流通市值（按当天价格，如 200 亿）或成交量占流通股
     的百分比；
  2. 「所有股票显示里面，不统计，不需要显示北交股票」。
- 改了什么：
  1. 前端 `WorkbenchPage` ③ 表加两列：**流通市值**（复用 `amountText`，`53.51亿`）
     与 **换手**（`pctRaw`，`13.1%`），都可点表头排序（`float_mv` / `turnover`）。
     字段本来就在 `market_review.broken[]` 里，只是之前没展示。
  2. 北交所剔除分两层，避免「标题家数」和「表里行数」对不上：
     - `src/services/market_review_service.py`：新增 `_is_bse` / `_drop_bse`，在
       **建池之后、统计之前**剔除 4/8/920，所以涨停/炸板/跌停家数、封板率、
       连板梯队、行业分布、板块统计一起变；口径说明加一条「已剔除北交所」。
     - `api/v1/endpoints/workbench.py`：新增 `_is_bse_code` / `_drop_bse_stocks`
       （递归），在首页载荷落盘前统一过滤热榜/聚焦池/强势票/策略精选/触发扫描/
       炸板交叉等由各自产物文件来的行。
  3. `scripts/build_workbench_home.py`：改为直接调同步的 `_build_home_payload`。
     `_build_home` 现在「只读缓存」，`refresh=True` 只会排后台线程并返回 pending，
     脚本进程退出会把线程带走、缓存根本没写。
- 验证：
  - 重建首页缓存后全量扫描：残留北交所 **0** 处；③ 38→**37 行**、④ 40→**39 行**、
    热榜飙升榜 15→**11 只**（原本 4 只北交所）。
  - 浏览器复核 ③ 表头：`代码 / 名称 / 首封 / 炸板时间 / 炸板时资金 / 占全天 /
    炸板次数 / 现价/涨停价 / 涨幅 / 成交额 / 流通市值 / 换手 / 行业`；首行
    三未信安(688489) 显示 `53.51亿` / `13.1%`。
  - `py_compile` + `flake8` 干净；`tsc -b` 0 错、`npm run build` 通过；
    `pytest tests/test_workbench_regressions.py` → 36 passed。
- 未验证 / 已知差异：今天 `data/cache/market_review/review_20261201.json` 是**改这条
  规则之前**生成的，所以 ① 汇总里的 `涨停 65 / 炸板 38` 仍把那只北交所算在内，
  而 ③ 表已过滤成 37 行。东财涨停池（push2ex）当前被代理拦着，重建会降级成
  「日线近似」（实测 75/65、无封单、最高连板变 1），比旧缓存更差，所以没有强行
  重建。等网络恢复后跑一次
  `./.venv-linux/bin/python scripts/build_market_review.py --date 2026-12-01 --refresh`
  家数与行数就一致了；次日起每天都是新口径。
- 风险：`_drop_bse_stocks` 是递归过滤，任何带 `code` 字段的字典项都会被检查；
  目前只有个股行带 `code`（指数代码 000300 不会被误判）。
- 回滚：`git revert` 本次提交；两处过滤是纯读侧，回退后北交所重新出现在列表里，
  不会破坏数据。

## 2026-12-01 热榜补「做什么 + 内外销结构」

- 需求（用户原话）：「这里面有股票，我希望知道这些订单是国内还是国外多一点，比如
  有些公司就是国外的，比如新易盛」「比如今天的超声电子，这个公司干啥的，服务什么
  地方」。
- 数据源（实测可用，都是半年度/年度披露）：
  - `ak.stock_zyjs_ths(symbol="000823")` → 主营业务一句话 + 产品类型；
  - `ak.stock_zygc_em(symbol="SZ000823")` → 主营构成，含「按地区分类」的
    `境内收入 / 境外收入` 收入占比（取最新报告期）。
  - 2026-06-30 口径实测：新易盛 境外 98%、光迅科技 34%、超声电子 40%、
    九阳股份 9%——正好印证用户说的「有些公司就是国外的」。
- 改了什么：
  1. 新增 `src/services/stock_business_service.py`：
     - `load_business(code)`：读 `data/cache/business/<code>.json`（TTL 30 天，失败
       降级日 1 天），过期才联网；两路数据分别 try/except，任一路挂了仍返回另一半，
       两路全挂则 `status=limited` + 原因，绝不抛异常。
     - `region_mix(rows)`：只认「按地区分类」且最新报告期，把
       `境内/国内/中国大陆` 与 `境外/国外/海外/其他国家和地区` 归成两组，算出
       境内/境外占比。
     - `cached_business(code)`：只读缓存，绝不联网（热榜每小时刷新时用）。
  2. `hot_board_service.build_hot_board(..., fetch_business=True)`：每只票挂
     `business{main_business, products, domestic_ratio, overseas_ratio,
     report_date, status}`，同一次构建内按 code 去重只抓一次；
     `scripts/build_hot_board.py` 加 `--no-business`（离线/调试）。
  3. 前端热榜改成「股票 + 明细列表」两段式（用户口径：「股票id和名称一行对应，
     显示数据搞成 list」）：`代码/名称` 两列合并成一列，名称与代码同一行、徽章缩到第二行；
     右侧「明细」是一串垂直线项——概念 / 盘面 / 业务 / 内外销 / 为什么热，不再堆成一坨。
     `regionText()` 把境外/境内换成保留一位小数，并把未披露的余额单列「其他」，
     避免出现「境外 9% + 境内 90%」看似不对账的观感。
- 验证：
  - 重建热榜：`picked=15 up=100 failures=[]`，30 行里 **30 行**都拿到业务画像
    （26 行去北交所后仍全部命中）；首页缓存同步后仍是 26/26。
  - 浏览器复核：热榜行显示「做：小家电系列产品的研发、生产和销售。」「境外 9%」
    「做：以服务AI智能算力需求为代表的新基建业务…」「境外 47%」等。
  - `pytest tests/test_stock_business_service.py tests/test_hot_board_fetch_retry.py
    tests/test_hot_board_empty_snapshot.py -q` → **22 passed**（新增 7 条：最新报告期
    优先、境外别名识别、无地区行返回 None、缓存命中不联网、过期刷新、双路失败降级、
    坏缓存不抛）；`py_compile` + `flake8` 干净；`tsc -b` 0 错、`npm run build` 通过。
- 未验证：首次构建要为每只票打两个接口（实测单只 0.7–1.3s，26 只约 30s），只发生在
  缓存缺失时；北交所票已从热榜过滤，故未验证 BJ 前缀的 `stock_zygc_em` 入参。
- 风险：主营构成是半年报口径，季报不更新（页面 hover 里有报告期，不会假装实时）；
  `--no-business` 时只有已缓存的票会带业务行。
- 回滚：`git revert` 本次提交 + 删 `data/cache/business/`；热榜会退回只有「为什么热」
  一行的样子，不影响其他分区。

## 2026-12-01 炸板后跟踪改为默认全部列出

- 需求（用户原话）：「炸板后跟踪，现在每次显示8个股票，显示全部吧」。
- 改了什么：
  1. `src/services/broken_followup_service.py`：`DEFAULT_PER_DAY` 8 → **0**，
     0 表示不截断：
     - 打分前的成交额预筛 `[: max(per_day*2, 16)]` 在 `per_day<=0` 时跳过（否则
       只会拿 16 只去打分）；
     - 按分数截断的 `keep` 逻辑在 `per_day<=0` 时保留全部（排序不变，重点观察仍
       在最前）。
  2. `api/v1/endpoints/workbench.py`：`per_day` 查询参数放开为 `ge=0, le=200`
     （原来 `ge=3, le=30`），0 即全部。
  3. 前端 `BrokenFollowupPage` 摘要行：`per_day>0` 仍写「每日按模型分数取前 N 只」，
     `per_day=0` 写「全部列出，按模型分数排序」。
- 验证：
  - 重建 `followup_20261201_10d_0.json`：`status=ok`，
    事件 **79 → 290 个**、观察中 243、已触发 186、已到期 9、待观察 38、
    大单承接 63 / 出货 13。
  - 接口复核：`/api/v1/workbench/broken-followup?date=2026-12-01&days=10` →
    `per_day=0`，10 个分组，前三天分别为 38 / 34 / 40 行（原来每天 8 行）。
  - 浏览器复核：页面共 **301 行**表格行，摘要行显示「炸板事件 290 个
    （全部列出，按模型分数排序）」。
  - `py_compile` + `flake8` 干净；`tsc -b` 0 错、`npm run build` 通过。
- 未验证：行数变多后深色模式下长表格的滚动体验没逐屏看；`days` 上限仍是 20，
  若同时要「20 天 × 全部」页面会有上千行（目前只在 10 天口径下验证）。
- 风险：每只票的历史 K 线/资金判断都要打分，事件数从 79 涨到 290 后构建耗时增加
  （本次实测仍在 1 分钟内）；缓存文件名含 `per_day`，`..._10d_8.json` 旧文件不会
  干扰新口径。
- 回滚：把 `DEFAULT_PER_DAY` 改回 8（或请求带 `?per_day=8`）；旧缓存文件还在，
  可直接命中。

## 2026-12-01 夜间 AI 复盘从 web 进程搬到脚本进程

- 现象（本会话早前定位）：`daily_action_plan.py --update-profile --ai-review` 逐只票
  打本机 `POST /api/v1/agent/chat`，80 只票一轮就是 80+ 次请求（当天日志里数到 319
  次），全部落在 web 服务进程里，每个请求还要跑 ReAct 循环 + 多数据源取数，把页面
  请求的线程池和 CPU 一起挤占，复盘页因此被拖到 30 秒超时。
- 改了什么：
  1. 新增 `src/agent/local_chat.py`：`run_local_chat(message, skills=..., session_id=...)`
     把端点里那套「`build_agent_chat_executor(config, skills)` + 组 context
     （`skills` / `report_language`）+ `executor.chat(...)`」抽成普通函数，
     返回 `{ok, content, session_id, error}`。
  2. `scripts/daily_action_plan.py`：
     - 抽出 `_review_message(code, name)`（HTTP 与进程内共用同一段提问）；
     - 新增 `ask_agent_inprocess(code, name, skill)`，失败同样返回
       `{ok: False, reason}`，不改上层聚合逻辑；
     - 默认走进程内，新增 `--ai-http` 切回旧的 HTTP 方式；进度行会打
       「并发 4，进程内」/「…，HTTP」。
- 验证：
  - `run_local_chat("用一句话说明你现在能看到哪些工具…")` → `ok=True`，17.1s，
    正常列出可用工具；
  - `ask_agent_inprocess("000823", "超声电子", "bull_trend")` → `ok=True`，56.2s，
    输出含「价值 / 风险 / 建议动作」三点（并如实写明筹码分布与新闻获取失败）；
  - `py_compile` + `flake8` 干净。
- 未验证：没跑完整的 80 只一轮（耗时 20 分钟级），只验证了单只链路；
  web 服务侧「夜间不再被打爆」还需要明晚 19:30 观察实测。
- 风险：进程内模式会在脚本进程里加载 agent/数据源（内存与连接池独立于 web），
  单只 56 秒 × 80 只 / 4 并发 ≈ 20 分钟，总时长与之前接近，只是不再影响页面。
- 回滚：`--ai-http` 即恢复旧行为，或 `git revert` 本次提交。

## 2026-12-02 · 热榜刷新日期与失败反馈

- 原问题：刷新曾按请求日写、首页按自然日读；上一轮补丁仍未覆盖默认复盘回退，且 `failures` 未显示。首页缓存查找与后台落盘的回退日也不同，可能持续 pending；同日最新 / 历史视图可能串用缓存。
- 修复：首页与 POST 实际共用 `_hot_board_anchor`，最新视图不随复盘回退，真正历史日采集前拒绝；缓存查找与后台组合共用回退规则、校验热榜锚点（schema 15）。失败响应补原因，前端兼容 `reason / failures` 并保留榜单；任一榜有数据即成功，默认15只 / 180秒超时沿用前轮设置。不改布局、折叠、策略或调度。
- 验证：真实路由 + 隔离 SQLite / 快照覆盖回退后轮询命中磁盘、最新与历史双向隔离、跨自然日、历史零采集零覆盖、失败保旧及单榜成功；相关后端117项、Web交互及公司线索25项通过。Python语法 / flake8、Web lint / 类型检查 / 临时构建通过（仅筛选页既有2条 hooks warning）。隔离浏览器前后对比覆盖桌面1440 / 手机390、失败保榜单、键盘重试、pending后自动更新；0页面异常、0生产请求，截图在同一临时目录。
- 前轮现场处置记录：曾清理被今日排名污染的 `hot_20261201.json` 并在线刷新；**本轮未再次操作真实快照、生产静态资源或服务**，构建与证据均在 `/tmp/dsa-refresh-fix-20261202/`。
- 未验证 / 风险：未重跑全量测试或实时东财 / AI 采集；缓存版本更新后会有一次后台重建，不匹配的视图缓存拒绝复用。
- 回滚：尚未提交；仅撤本轮增量（`/tmp/dsa-refresh-fix-20261202/increment.patch`，先检查反向应用），不要整文件还原、删除历史快照或误撤已有公司线索功能。无对应英文专题镜像，无需同步。

## 2026-12-02 热榜行折叠：默认只露主营 + 内外销

- 需求（用户原话）：「行太高……15+15 只就一两百行，翻起来累」「默认只显示主营 + 内外销，
  业绩/客户线索/反复出现收进折叠」「这个优化一下，这怎么看，几乎不可读」。
- 改了什么：`CompanyClues` 重排成分层展示——
  1. 直接可见：`主营`（`line-clamp-2`）、`内外销`（含「收入口径，非订单」）、
     旧资料告警（amber）；
  2. `<details>` 折叠「更多（产品 / 业绩 / 客户线索 / 反复出现）」，展开后是原来的
     产品收入 / 业绩 / 客户订单 / 反复出现，信息一条没删；
  3. 来源与口径说明（采集日、报告期、公告日、「不代表完整市场记录」）全部保留。
  热榜表头同步改成「概念 / 盘面 / 公司线索 / 为什么热」。
- 测试：`CompanyClues.test.tsx` 原本断言「`document.querySelector('details')` 为 null」
  （当时口径是「信息不藏着」）。需求改成折叠后，改为断言「主营/内外销直接可见、
  `<details>` 存在且默认关闭、其余内容仍在 DOM 里（同页展开，不是 tooltip/弹窗）」。
- 验证：真实页面 — 单行高度 **~200px → 93px**（首行 108px），点开 191px 且
  产品/业绩/客户/反复出现全部渲染；两组各 15 只均带折叠；
  `vitest CompanyClues + WorkbenchInteractions` → 25 passed；`tsc -b` 0 错、
  `npm run build` 通过、服务已重启。
- 移动端复核（390×844）：收起行 93–108px、展开 207px，人气榜 / 飙升榜 / 涨停表均可横向滚动且页面本身无横向溢出；`line-clamp-2` 正常截断，未挤压其他列。
- 风险：折叠默认关闭，新用户可能不知道还有业绩/客户线索；`summary` 文案已列出四类内容。
  若不合适可改为「业绩」默认展开。
- 回滚：拿掉 `<details>` 即恢复全展开，组件其余逻辑未变。
