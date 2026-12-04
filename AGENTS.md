# AGENTS.md

本文件是仓库 AI 协作与默认开发流程的唯一规则来源。若与脚本、工作流、代码现状不一致，以可执行现状为准，并在相关改动中顺手修正文档。

## 1. 硬规则

- 目录边界：后端 `src/`、`data_provider/`、`api/`、`bot/`；Web `apps/dsa-web/`；桌面端 `apps/dsa-desktop/`；部署与流水线 `scripts/`、`.github/workflows/`、`docker/`。
- 未经明确确认，不执行 `git commit`、`git tag`、`git push`；commit message 用英文，不加 `Co-Authored-By`。
- 不写死密钥、账号、路径、模型名、端口或环境差异逻辑；不新增平行实现，优先复用现有模块、配置入口、脚本和测试。
- 稳定性优先于“顺手优化”：与当前任务无直接关系的重构、抽象和基础设施迁移一律克制。
- 新增配置项必须同步 `.env.example` 与相关文档；配置语义变化时评估本地运行、Docker、GitHub Actions、API、Web、Desktop 的影响。
- 用户可见能力、CLI/API 行为、部署方式、通知方式、报告结构变化，必须同步相关文档与 `docs/CHANGELOG.md`。
- `docs/CHANGELOG.md` 的 `[Unreleased]` 用扁平格式：每条一行 `- [类型] 描述`，类型为 `新功能`/`改进`/`修复`/`文档`/`测试`/`chore`；禁止新增 `### 类目标题`（减少并发 PR merge 冲突），发版时由 maintainer 汇总成正式格式。
- `README.md` 只放项目定位、核心能力总览、快速开始、主要入口、赞助/合作等首页级信息，非必要不更新；模块行为、页面交互、专题配置、排障说明、字段契约、实现语义和边界条件写入对应 `docs/*.md`。
- 改动报告格式、报告渲染或 Web UI 时，PR 描述必须附受影响报告/页面截图，优先前后对比；无法截图时说明原因与替代可视证据。
- Issue/PR 过程截图、审查截图、一次性验收截图不得入库，放 PR 描述/评论、GitHub 附件、Actions artifact 或外部链接；产品长期文档确需保留的示意图，文件名与语义必须脱离具体 issue/PR 编号。
- 改动中英双语文档之一时，评估另一份是否同步；未同步须在交付说明写明原因。
- 注释、docstring、日志文案以清晰准确为准，不强制英文，但应与文件语境一致。

### 1.1 PR 标题与贡献质量

- PR 标题推荐 `<类型>: <修改内容>`（如 `fix: 修复大盘分析历史记录丢失`），类型优先 `fix`/`feat`/`refactor`/`docs`/`chore`/`test`/`ci`；不加 `[codex]`、`codex`、`autocode`、`copilot` 等工具/agent 前缀。仅作可读性建议，不作为 review 阻断项。
- 贡献质量看是否解决明确问题、是否最小化影响面、是否保持现有契约、是否覆盖真实风险路径；不看新增行数、文件数量或功能宣传。不接受堆叠代码量、扩大 diff、补丁式响应 review 的 PR；多轮 review 后仍出现同类契约漂移、重复 fallback、测试绕过真实风险层、PR body 与 diff 不一致时，维护者可要求关闭重做。
- 本仓库不是低成本试验场、简历展示场或 contribution farming 场所；PR 必须体现对现有契约的理解，并完成基本自审、集成与验证。AI 辅助开发本身不是问题，但未经人工语义审查、未验证、未收敛的 AI 生成代码按低质量提交处理。
- 处理 review 反馈时：先逐条列出原问题与根因，再排查同一语义涉及的所有入口、配置、测试、文档、workflow 和用户可见路径，修复完整契约后再补回归测试或说明无法验证的原因，并同步更新 PR body；禁止只在被点名位置追加局部 patch。无法收敛时应说明需要拆分、关闭重做或确认新的最小范围，不得声称 ready for merge。
- 用 broad fallback、静默降级或 `return False/None/[]` 掩盖不清晰契约，以及 mock 掉真实风险层只证明局部实现，均视为低质量改动。CI 通过只说明自动检查通过，不能替代人工语义收敛。

## 2. AI 协作资产治理

- `AGENTS.md` 是 AI 协作规则的唯一真源；与其他文件冲突时以本文件为准。
- `CLAUDE.md` 指向 `AGENTS.md`：优先软链接，无权限时退化为内容仅为 `AGENTS.md` 的指针文件。
- `.github/copilot-instructions.md` 与 `.github/instructions/*.instructions.md` 是 Copilot 的摘要或分层补充，不得与 `AGENTS.md` 冲突。
- 协作 skill 在 `.claude/skills/`（可入库），分析产物在 `.claude/reviews/`（本地产物）。根目录 `SKILL.md` 与 `docs/openclaw-skill-integration.md` 属产品或外部集成说明，不是治理真源。
- 新增 `.agents/skills/` 等 agent 专项目录前，先确定单一真源，再用脚本或镜像同步，禁止手工长期维护多份同义内容。
- 修改 AI 协作治理资产后执行 `python scripts/check_ai_assets.py`。

## 3. 仓库速览

- 定位：A 股/港股/美股智能分析。主流程：抓取数据 → 技术分析/新闻检索 → LLM 分析 → 生成报告 → 通知推送。
- 入口：`main.py`（分析任务）、`server.py`（FastAPI）、`apps/dsa-web/`、`apps/dsa-desktop/`、`.github/workflows/`。
- 职责：`src/core/` 编排、`src/services/` 业务、`src/repositories/` 数据访问、`src/reports/` 报告、`src/schemas/` Schema、`data_provider/` 数据源与 fallback、`api/`、`bot/`、`scripts/`、`.github/scripts/`、`tests/`、`docs/`。

## 4. 常用命令

```bash
# 运行（main.py 支持 --debug / --dry-run / --market-review / --schedule / --serve / --serve-only）
python main.py
python main.py --stocks 600519,hk00700,AAPL
uvicorn server:app --reload --host 0.0.0.0 --port 8000

# 后端验证
pip install -r requirements.txt && pip install flake8 pytest
./scripts/ci_gate.sh
python -m pytest -m "not network"
python -m py_compile <changed_python_files>

# Web / Desktop（Desktop 需先构建 Web）
cd apps/dsa-web && npm ci && npm run lint && npm run build
cd apps/dsa-desktop && npm install && npm run build

# PR / CI 证据
gh pr view <pr_number> && gh pr checks <pr_number>
gh run view <run_id> --log-failed
```

## 5. 默认工作流

1. 判定任务类型：`fix / feat / refactor / docs / chore / test / review`。
2. 先读现有实现、配置、测试、脚本、工作流和文档，再动手修改。
3. 识别改动边界（后端/API/Web/Desktop/Workflow/Docs/AI 资产）与高风险区域：配置语义、API/Schema、数据源 fallback、报告结构、认证、调度、发布流程、桌面端启动链路。
4. 只做与当前任务直接相关的最小改动，不夹带无关重构。
5. 命中本地策略资产改动时，按 `docs/个人策略文档/个人策略目录.md` §7“维护约定”逐项补齐记录，再执行验证。
6. 按 §6 验证矩阵检查。
7. 交付说明包含：改了什么、为什么这么改、验证情况、未验证项、风险点、回滚方式。

## 6. 验证矩阵

CI（`.github/workflows/`）中 `ai-governance`（校验 `AGENTS.md`/`CLAUDE.md`/`.github` 指令/`.claude/skills` 关系）、`backend-gate`（`./scripts/ci_gate.sh`）、`docker-build`（Docker 构建与关键模块导入 smoke）、`web-gate`（前端改动时 `npm run lint` + `npm run build`）为阻断项；`network-smoke`（`pytest -m network` + `scripts/test.sh quick`）与 `pr-review` 为观测/辅助项。PR 已有 CI 结果可直接引用；CI 未覆盖或本地与 CI 差异较大时，补充说明本地验证与缺口。

| 改动面 | 覆盖范围 | 验证与交付要求 |
| --- | --- | --- |
| Python 后端 | `main.py`、`src/`、`data_provider/`、`api/`、`bot/`、`tests/` | 优先 `./scripts/ci_gate.sh`，最低 `python -m py_compile <changed files>`；影响 API、任务编排、报告生成、通知发送、数据源 fallback、认证、调度时说明覆盖路径 |
| Web | `apps/dsa-web/` | `npm ci && npm run lint && npm run build`；涉及 API 联调、路由、状态管理、Markdown/图表渲染、认证状态时说明联动面与未覆盖风险 |
| 桌面端 | `apps/dsa-desktop/`、`scripts/run-desktop.ps1`、`scripts/build-desktop*.ps1`、`scripts/build-*.sh`、`docs/desktop-package.md` | 先构建 Web 再构建桌面端；受平台限制时说明是否验证了 Web 产物、Electron 构建与 Release 工作流影响 |
| API/Schema/认证 | `api/**`、`src/schemas/**`、`src/services/**`、`apps/dsa-web/**`、`apps/dsa-desktop/**` | 后端验证 + 受影响客户端构建；涉及登录、Cookie、会话、轮询状态、字段增删或枚举变化时写明兼容性影响 |
| 文档与治理 | `README.md`、`docs/**`、`AGENTS.md`、`.github/copilot-instructions.md`、`.github/instructions/**`、`.claude/skills/**` | 不强制代码测试，但需核对命令、配置项、文件名、工作流名与实际一致；治理资产执行 `python scripts/check_ai_assets.py` |
| 工作流/脚本/Docker | `.github/**`、`scripts/**`、`docker/**` | 运行最接近改动面的本地验证；说明影响的流水线、发布或部署路径；未验证时说明原因与风险 |
| 网络/三方依赖 | 相关模块 | 先跑离线确定性检查；确认 timeout、retry、fallback、异常文案、降级路径成立；未在线验证须说明原因 |

## 7. 稳定性护栏

- **配置与运行入口**：改 `.env` 语义、默认值、CLI 参数、启动方式、调度语义时，同时评估本地、Docker、GitHub Actions、API、Web、Desktop；新配置做到“不配置也可运行，配置后增强能力”，避免叠加开关与互斥模式。
- **数据源与 fallback**：改 `data_provider/` 时保持数据源优先级、失败降级、字段标准化、缓存与超时策略；单一数据源失败不得拖垮整个分析流程，除非需求明确要求 fail-fast。
- **API/Web/Desktop 兼容**：改 API、Schema、认证、报告载荷时检查三端兼容；优先追加字段、保留旧字段或提供兼容层，避免无提示破坏现有客户端。
- **报告/Prompt/通知**：改报告结构、Prompt、提取器、通知模板、机器人链路时检查上下游兼容；单一通知渠道失败不得拖垮主流程，除非明确要求 fail-fast；修改 `src/services/image_stock_extractor.py` 的 `EXTRACT_PROMPT` 时，PR 描述附完整最新 prompt。
- **工作流/发布/打包**：改自动 tag、Release、Docker 发布、日常分析、桌面端打包流程时，评估触发条件、产物路径、权限边界与回滚方式；自动 tag 保持 opt-in，仅 commit title 含 `#patch`/`#minor`/`#major` 时更新版本号。

## 8. Issue / PR / Skill 工作流

- 优先复用 `.claude/skills/` 下的 `analyze-issue`、`analyze-pr`、`fix-issue`；产物存 `.claude/reviews/`；skill 中的命令、模板、验证顺序、交付结构必须与 `AGENTS.md` 一致。
- 同步基线：PR 创建/更新、PR 审查、issue 分析前先执行 `git fetch --all --prune`；工作区干净且可 fast-forward 时执行 `git pull --ff-only`。存在本地改动、冲突、缺少 upstream 或不可 fast-forward 时，不得切换分支、stash、reset 或覆盖本地状态；改用已 fetch 的远端 refs/PR head 分析，并记录未更新工作树的原因、本地 HEAD 与使用的远端基线；PR 创建/更新先说明分支与目标基线差异，必要时请用户确认 rebase、merge 或继续基于当前分支。
- skill 默认先读 CI/工作流证据，再决定是否补本地验证。
- 除上述安全 fast-forward 同步外，skill 不得默认执行 `git pull`、`git push`、`git tag`、`gh pr create` 等改变远端或分支状态的操作，必须要求用户确认。
- PR 审查顺序：必要性 → 关联性 → 标题建议（非阻断）→ 描述完整性（对照 `.github/PULL_REQUEST_TEMPLATE.md`）→ 验证证据 → 实现正确性 → 合入判定。
- `fix` 类 PR 必须说明：原问题、根因、修复点、回归风险。
- 合入阻断条件：正确性或安全性问题；阻断型 CI 未通过；PR 描述与实际改动实质性矛盾；缺少回滚方案；反复出现未收敛的契约漂移、补丁堆叠或验证证据失真。

## 9. 交付与发布

- 交付说明默认结构：改了什么、为什么这么改、验证情况、未验证项、风险点、回滚方式。
- `docs` 任务可写 `Docs only, tests not run`，但仍需核对命令与文件名。
- 涉及本地策略资产时，说明留痕落点：`docs/个人策略文档/个人策略目录.md`、`docs/AI_MODIFICATION_LOG.md`、`docs/CHANGELOG.md`。
- 自动 tag 默认不触发，仅 commit title 含 `#patch`/`#minor`/`#major` 时更新版本号；手动打 tag 必须使用 annotated tag。
- 用户可见变更优先通过 PR 合入，并补齐 label 与验证说明。
