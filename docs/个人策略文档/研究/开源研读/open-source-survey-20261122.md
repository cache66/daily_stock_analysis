# 开源研读摘记

2026-11-29 将原11份源码研读及重复地图、集成决策合为来源笔记；量化规划中的评价边界并入已有数据与验证约定。
材料来自原2026-04-27研读与2026-11-22调研，**本轮未联网复核上游版本、维护状态、许可证或可用性**；不是最新产品推荐、选股策略或实施排期。
本地取舍仍只在上一级《开源工具参考与取舍》维护，不因保留来源就安装或集成。

## 1. 已研读项目：仅留可复查线索

| 对象 / 原来源 | 可借鉴的问题 | 不采用的边界 | 原研读定位（上游模块 / 章节，可能已变） |
| --- | --- | --- | --- |
| OpenBB：<https://github.com/OpenBB-finance/OpenBB>、<https://docs.openbb.co/odp/python/developer/architecture_overview> | Provider、标准输入/输出、Fetcher 分步取数 | 不搬平台或所有 provider，不让上游决定本地策略语义 | `openbb_platform/README.md`、`openbb_platform/core/README.md`、`openbb_platform/providers/README.md` |
| Qlib：<https://github.com/microsoft/qlib>、<https://qlib.readthedocs.io/en/latest/> | 数据集、workflow、实验管理与排序研究 | 仅候选；不承诺迁移，不用示例因子绩效证明本地有效 | `docs/component/workflow.rst`、`docs/advanced/task_management.rst`、`examples/benchmarks/LightGBM/workflow_config_lightgbm_Alpha158.yaml` |
| QUANTAXIS：<https://github.com/yutiansut/QUANTAXIS> | 本地行情组织、账户/交易层分界 | 不替换数据底座或引入整套本地生态 | `QIFI / QAMarket`、`QARSBridge / QADataBridge` |
| RQAlpha：<https://github.com/ricequant/rqalpha>、<https://rqalpha.readthedocs.io/zh-cn/latest/> | 事件驱动回测、成交与费用契约 | 不重写现有评估器；依赖与授权接入前复核 | `sys_accounts`、`sys_simulation`、`sys_transaction_cost`、`sys_analyser` |
| vn.py：<https://github.com/vnpy/vnpy>、<https://www.vnpy.com/docs/> | 研究、评估、运行分层与插件边界 | 不提前建设交易终端或搬连接器生态 | `vnpy.alpha` 的 dataset / model / strategy / lab |
| WonderTrader：<https://github.com/wondertrader/wondertrader>、<https://wtdocs.readthedocs.io/> | 扫描/策略/执行分层与数据服务 | 不为性能迁移底层，不引入高频执行栈 | `docs/`、`wtpy`、`CTA / SEL / HFT / UFT` |
| RD-Agent：<https://github.com/microsoft/RD-Agent>、<https://rdagent.readthedocs.io/en/latest/scens/quant_agent_fin.html> | baseline、增量实验、结果反馈 | 实验不是生产策略；不自动调参后上线 | `rdagent/app/cli.py`、`rdagent/app/qlib_rd_loop/quant.py`、`rdagent/app/qlib_rd_loop/conf.py` |
| FinGenius：<https://github.com/HuaYaoAI/FinGenius> | Research/Battle 分工，筹码/大单/风险解释 | 多角色投票不作信号；在线抓取不塞全市场重扫 | `src/environment/base.py`、`src/environment/research.py`、`src/environment/battle.py` |
| TradingAgents-CN：<https://github.com/hsliuping/TradingAgents-CN> | 图式编排与多视角解释 | 不搬产品壳；公开仓库不代表所有产品部分可复用 | `docs/README.md`、`docs/STRUCTURE.md`、`tradingagents/` |
| myhhub/stock：<https://github.com/myhhub/stock> | 可读形态规则与筹码算法 | 硬规则需重新验证，不搬数据库/任务系统或把筛选当有效 | `instock/core/tablestructure.py`、`instock/core/strategy/`、`instock/core/kline/cyq.py` |
| ai-hedge-fund：<https://github.com/virattt/ai-hedge-fund> | 原始数据、观点、风险、组合输出分工 | 概念演示不证明实盘能力，多 agent 输出不能作事实真源 | `src/main.py`、`src/backtester.py`、`src/web_app.py` |

## 2. 后续调研只留问题，不维护排行榜

| 若确有缺口 | 原调研中的候选 | 当前处理 |
| --- | --- | --- |
| 本地数据增量、复权、PIT、退市与溯源 | rootSunc/CNEquity、hello245m/free-stockdb、simonlin1212/a-stock-data | 先验证框架缺口；不再造数据链，项目宣称不等于已对拍 |
| 多市场字段或前端 SDK | xang1234/stock-screener、chengzuopeng/stock-sdk | 只参考符号 / 字段契约；不用 Node 绕开现有 provider |
| 形态、指标、筛选实现 | myhhub/stock、mpquant/MyTT、cedricporter/funcat、waditu/czsc、Vespa314/chan.py、yijixiuxin/chanlun-pro | 按需核单一规则、许可与样本；不批量堆算法 |
| 工作台或批量选股组织 | shy3130/tick-stock-panel、sngyai/Sequoia-X、khscience/OSkhQuant、akfamily/akquant | 仅工程参考；原调研含无授权或非商用限制，不能按星数复制 |
| 因子实验与组合风险 | Miasyster/QuantGPT、skfolio、alphalens-reloaded、mlfinlab | 先复用现有统计；不引第二套账本、自动优化或实盘系统 |
| 报告复现与研究纪律 | Barca0412/Introduction-to-Quantitative-Finance、hugo2046/QuantsPlaybook、stefan-jansen/machine-learning-for-trading | 只按具体问题选读，不设必读顺序或课程排期 |

其余长尾候选、星数、活跃时间、上游 DSA 星数归因和重复“映射到四条主策略”表不再维护，完整原记录见 Git 历史。

## 3. 真要引入时

先说明一个明确缺口，再核所选版本的许可证、授权数据、依赖与资源成本；隔离小样本对照，记录失败与未知。
对齐本地时点、复权、成本、基准和不可成交协议；未经独立验证不接管研究状态、启停、晋级或资金权限。
无具体缺口时到此为止，不因这份来源表启动融合工程。
