# Codex Handoff

更新时间：2026-08-19

工作目录：`/home/escape/Code/everywhere`

## OCR 整理正文迭代（未提交，2026-08-19）

本工作区新增了图片 OCR 的 LLM 保真重建合同：`ModelClient.analyze_ocr(raw_text)` 在一次 DeepSeek 请求中返回 `reconstructed_text` 与既有六字段分析。图片短正文写入整理正文；原始 OCR 始终用于内容哈希、提取字符数和 1500 字阈值。长 OCR、AI 关闭或模型失败都不会把原始 OCR 写入 `正文` 或公开快照；模型失败沿用 `Retry waiting`/`Failed`。

默认 `WORKER_ANALYSIS_SCHEMA_VERSION` 已提升为 `v2`，使采用旧合同完成的图片可重新处理。定向回归覆盖严格七键 JSON、单请求、原始长度与整理正文分离、长 OCR、AI 关闭、重试和旧版幂等重处理。

已对唯一获授权图片记录 `recvsDghPUn3sE` 完成受控真实验收：使用 typed Base 附件下载、Tesseract OCR、一次 DeepSeek 图片请求和 Base 写回/读回。最终记录为 `Completed`、`内容保留模式=full_text`、`分析结构版本=v2`，附件仍在，`正文` 149 字而原始提取字符数为 146，摘要、3 个关键观点、3 个主题标签和 3 个后续项均存在；未公开原始 OCR，未提交、未推送。初次直接处理器调用因漏传附件下载适配器短暂写入 `Needs input`，已使用同一条记录清除错误并按正式适配器组合重跑成功。

## V1.2 Base 附件与真实 OCR/AI 验收（2026-08-19）

当前规范分支为 `codex/v1.2-content-retention`，最新提交已将 Base 记录读写和附件下载统一到 typed `lark-cli base` 命令：附件使用 `+record-download-attachment`，记录使用 `+record-list`、`+record-get`、`+record-upsert`。普通记录更新会省略 `附件` 字段，避免把附件错误当作普通 CellValue 回写。

真实记录 `recvsDghPUn3sE` 已完成一次受控端到端运行：附件下载、中文 OCR、DeepSeek 分析和 Base 写回均成功，运行摘要为 `completed=1`、`failed=0`；读回状态为 `Completed`，附件仍保留，摘要、3 个关键观点、5 个主题标签和 3 个后续项存在。

此前完整流程未通的根因是运行时依赖不完整：默认 `uv run` 未安装项目 `ocr` extra，系统 Tesseract 也只有 `afr/osd`，缺少 `eng` 与 `chi_sim` traineddata。当前用户环境已准备 `~/.local/share/tessdata/eng.traineddata`、`chi_sim.traineddata`，并使用 `TESSDATA_PREFIX` 与 `TESSERACT_LANG=chi_sim+eng`；后续运行需先 `uv sync --all-extras` 并加载这两个环境变量。

## 当前状态

任务 1 至任务 10 已完成并经过当前环境验证；当前实现已包含单次运行 CLI、fake adapter 集成测试、启动脚本、systemd 示例，以及 GitHub 到 Vercel 的公开快照发布链路。

当前工作区在 `main` 分支，已推送至 `git@github.com:echo-escape/everywhere.git`，工作区干净。Vercel 项目已连接该仓库，生产分支为 `main`，根目录为 `web/`，并已验证 GitHub push 自动触发生产部署。

当前公开地址：<https://dist-echo-escape-6072s-projects.vercel.app/>。Vercel 项目显示名称仍为 `dist`，后续如需可在 Vercel 控制台改名；这不影响部署。

## V1.1 公开知识站实现更新（2026-08-18）

用户已批准进入实现。实现均已提交到 `main`，并保留用户已有的工作区变更。

已实现：

- `public_site.py`：只读公开源协议、真实字段结构校验、`状态=Completed` 且 `公开展示 is True` 过滤、字段白名单、UTC 时间、稳定 slug、碰撞检测、URL 校验和不含 `generated_at` 的确定性内容哈希。
- `lark_cli.py`：通过 typed `+field-list` / `+record-list` 只读命令读取公开 schema 与分页记录；`LARK_APP_TOKEN` 只进入子进程环境，不进入 argv。
- 已针对当前 lark-cli 的真实 `+record-list --format json` 矩阵响应补充解码：`data.fields` + `data.record_id_list` + `data.data`，并将单选 `状态=["Completed"]` 归一化为 `Completed`。
- `site_publisher.py`：快照临时文件、Astro 构建、构建产物隐私/字段扫描、Vercel 部署、原子成功状态保存、未变化跳过和失败保留旧状态。
- 构建环境会剔除常见凭据变量；Vercel CLI `58.4.4` 已锁定在 `web/package.json` / `pnpm-lock.yaml`；`SITE_PUBLIC_URL` 会注入构建并生成 canonical URL。
- `cli.py` / `config.py`：`--publish-site`、`--skip-publish`、发布摘要、退出码 1/2、发布配置和 dry-run 语义；发布默认关闭。
- `web/`：Astro 静态站、首页月份时间流、分页、详情页、404、响应式样式和 fixture 构建测试。
- `src/knowledge_worker/export_public_snapshot.py`：从真实飞书 Base 读取公开记录，生成脱敏且可追踪的 `web/data/public-snapshot.json`；内容未变化时不改写文件。
- `scripts/publish-public-snapshot.sh`：加载本地 `.env`，导出快照、运行定向测试和 Astro build，随后只提交快照并 push 当前分支；支持 `--dry-run`。
- `web/data/public-snapshot.json`：当前包含 4 条公开记录，仅保留站点白名单字段。
- `web/src/data.ts`：无环境变量时默认读取仓库内快照，因此 Vercel Git 构建不依赖飞书凭据。

主工作区已补充 `tests/integration/test_public_publish.py`，覆盖公开过滤、成功部署、dry-run、失败构建保留旧状态和 token 环境隔离；Lark 异常响应、真实矩阵响应、发布告警摘要和项目锁定 CLI 也有回归测试。

## 真实 Base 演练结果（2026-08-18）

- 用户身份认证有效，目标 Base/表可读写；真实表原先缺少 `公开展示`。
- 首次按 PRD 请求创建 `checkbox + default_value=true` 时，dry-run 通过但真实 API 返回 `800010701: Unrecognized key(s) in object: default_value`。
- 已创建不带默认值的 `公开展示` checkbox 字段；读回确认字段存在，但平台没有返回默认值。现有两条记录的公开值均为 `null`，未擅自勾选任何真实内容。
- 正常执行 `knowledge-worker --once`：空白记录正确写回 `Needs input`，错误为 `record has no excerpt, attachment, or link`；已完成记录未被修改。
- `--publish-site --dry-run` 成功读取真实 schema/记录，结果为 `public_records=0`、`changed=true`、`status=dry_run`。
- 真实 `--publish-site` 安全停止于配置校验：当前 `.env` 没有 `VERCEL_TOKEN`，退出码 1，未构建、未部署。

因此当前真实阻塞是：飞书 Base API/CLI 无法为 checkbox 设置默认 true；需要在飞书 UI 或其他受支持的 Base 配置路径中确认新记录默认勾选，或者调整产品规则为“新记录默认不公开、用户显式勾选”。Vercel token、项目和域名也尚未提供，真实生产部署未执行。

当前环境：

- `uv 0.11.32`
- `pnpm 11.3.0`
- 当前运行 Python 为 3.14；项目要求为 Python `>=3.11`
- 已创建 `web/` Astro 工程，使用 `pnpm` 管理前端依赖和 fixture 构建测试
- 当前发布工作不使用额外 Git worktree；`main` 工作区和远端均已同步
- 当前存在由测试/编译生成的 `.pytest_cache/`、`src/knowledge_worker/__pycache__/` 和 `tests/__pycache__/`；这些目录已被 `.gitignore` 忽略，不属于功能源码。

## PRD 对照

### 已完成

- 已完成产品设计评审，PRD 和实现设计文档已存在。
- 已建立 Python 包骨架，使用 `uv` 管理依赖、锁文件和测试。
- 已建立 `knowledge-worker` 包级 CLI bootstrap，支持 `--help` 和 `--version`。
- 已建立领域模型：状态枚举、Base 记录、附件引用、输入选择、分析结果、锁判断和幂等键。
- 已实现输入优先级：文本摘录、附件、原始链接；空输入和空附件引用会被拒绝。
- 已实现 UTC 统一的重试时间和过期锁判断。
- 已实现错误分类：缺少输入、需要补充、可重试处理错误、永久处理错误。
- 已实现配置读取和校验：批次上限、重试次数、文本上限、锁超时、分析版本、临时目录和请求超时。
- 已实现重试间隔：5 分钟、30 分钟、2 小时，第三档封顶。
- 已实现统一日志/异常脱敏：API key、JSON/Python 字典、Bearer/Basic/Digest/自定义 Authorization、嵌入式 JSON、循环结构和超长结构化内容均有测试覆盖。
- 已实现错误消息最大长度控制，避免日志写入完整原文。
- 已补充 `.env.example`、`.gitignore`、README 和 `uv.lock`。

### 未完成

- 飞书 Base 表单、字段、视图和“三选一至少填一项”规则尚未配置或验证。
- Lark CLI 真实命令、授权范围、Base 记录读写和附件下载尚未接入。
- 真实 PDF/Office/OCR 运行时分支尚未在当前环境安装依赖并实测。
- 飞书真实 Base/Drive 命令形状和附件下载响应尚未在生产账号上验证；当前适配器是 provisional。
- 当前 lark-cli 只能支持 GET 快照校验后 PATCH，无法提供真正原子 CAS；该限制已记录在任务 8 审查中。
- `knowledge-worker --once` 已实现，但真实 Lark/DeepSeek 账号链路尚未在当前环境验证。
- fake repository/model 集成测试、启动脚本和 systemd oneshot 示例已实现。
- PRD 的 AC-01 至 AC-10 已完成离线行为覆盖；真实 Base 表单、权限和外部服务验证仍待生产环境执行。
- 尚未选择并验证实际 Linux 环境中的文档解析器、OCR 引擎、DeepSeek 模型和 Base 附件下载方案。

## 当前正在处理

任务 4 至任务 10 已完成：

- 任务 4：内容规范化、哈希、标题和分块。
- 任务 5：网页、文本摘录、PDF/Office/OCR 可选提取器和临时文件清理。
- 任务 6：严格五字段 DeepSeek JSON 校验、HTTP 客户端和 NullModelClient。
- 任务 7：provisional lark-cli repository、记录映射、claim/update 和附件下载。
- 任务 8：processor 状态机、锁/幂等、重试、AI skip、错误状态和清理。
- 任务 9：`--once`、批次限制、dry-run、JSON 运行摘要和退出码。
- 任务 10：离线端到端 fixture、启动脚本、systemd 示例和运维 README。

任务 4 的测试已经覆盖：

- 普通空白、Unicode 空白和 CRLF 规范化
- 非字符串输入拒绝
- SHA-256 内容哈希
- 网页标题、文件名、来源+时间的标题优先级
- 标题 120 字符上限
- 长 token 硬切
- 优先在空白边界切分
- Unicode、CRLF 和所有字符不丢失
- 非法 `max_chars` 拒绝

任务 5 至任务 8 均经过实现代理、任务级审查和必要的修复复审；用户明确要求子智能体不要使用急速模式，后续如需派发只使用正常速度模型并在主工作区独立复核。

## 已修改或创建的文件

### 项目与配置

- `pyproject.toml`：Python 项目元数据、src 布局、`uv` 开发依赖、文档/OCR 可选依赖和 `knowledge-worker` 入口。
- `uv.lock`：由 `uv` 生成的依赖锁文件。
- `.env.example`：Lark、DeepSeek、批处理、锁和临时目录配置占位符。
- `.gitignore`：忽略 `.env`、`.venv`、缓存、临时目录、构建产物和 egg-info。
- `README.md`：安装、测试、安全说明、Base 字段、队列规则、CLI、公开站和运维说明。
- `.env.example`：新增公开站开关、站点 URL、状态目录和 Vercel 配置占位符。

### 源码

- `src/knowledge_worker/__init__.py`：包版本 `0.1.0`。
- `src/knowledge_worker/cli.py`：单次批处理编排、运行摘要、dry-run 和 CLI 入口。
- `src/knowledge_worker/domain.py`：状态、记录、附件、分析结果、输入选择、锁判断和幂等键。
- `src/knowledge_worker/errors.py`：领域异常，并复用统一脱敏入口。
- `src/knowledge_worker/config.py`：环境配置读取、直接构造校验和按需凭据校验。
- `src/knowledge_worker/retry.py`：重试退避策略。
- `src/knowledge_worker/logging_utils.py`：统一日志/异常脱敏与长度限制；当前文件较复杂，后续接入真实日志场景时应继续保持安全回归测试。
- `src/knowledge_worker/content.py`：文本规范化、SHA-256 内容哈希、标题回退和无损文本分块。
- `src/knowledge_worker/extractors.py`：文本/HTML/可选文档/OCR 提取与清理路径。
- `src/knowledge_worker/ports.py`：repository、model、clock 和 claim 边界协议。
- `src/knowledge_worker/deepseek.py`：严格分析结果校验和 DeepSeek 客户端。
- `src/knowledge_worker/lark_cli.py`：provisional lark-cli repository 适配器，包含候选状态分页、stale-lock 候选读取和公开只读分页读取。
- `src/knowledge_worker/public_site.py`：公开快照合同和导出器。
- `src/knowledge_worker/site_publisher.py`：构建、隐私扫描、部署和成功状态。
- `web/`：Astro 静态站和 fixture 构建测试。
- `src/knowledge_worker/processor.py`：单记录状态机和结果写回流程。

### 测试

- `tests/conftest.py`：测试配置占位。
- `tests/test_smoke.py`：包版本、发行版元数据和 CLI bootstrap 测试。
- `tests/test_domain.py`：领域状态、输入、锁、幂等和异常脱敏测试。
- `tests/test_config_and_retry.py`：配置、重试和脱敏测试；目前包含大量安全边界回归用例。
- `tests/test_content.py`：任务 4 的规范化、哈希、标题和分块测试。
- `tests/test_extractors.py`、`tests/test_deepseek.py`、`tests/test_lark_cli.py`、`tests/test_processor.py`：任务 5 至任务 8 的定向测试。
- `tests/test_cli.py`：任务 9 的批处理、dry-run、摘要和退出行为测试。
- `tests/integration/test_end_to_end.py`：任务 10 的 fake adapter 离线端到端测试。
- `tests/integration/test_public_publish.py`：公开过滤、构建/部署、dry-run、失败保留旧状态和密钥环境隔离。
- `scripts/knowledge-worker-once.sh`：仓库根目录定位和单次 CLI 包装脚本。
- `systemd/knowledge-worker.service.example`：不含密钥的 oneshot 服务示例。

### 文档

- `docs/superpowers/specs/2026-08-17-个人知识收集-工作流与PRD.md`：中文 PRD。
- `docs/superpowers/specs/2026-08-17-personal-knowledge-capture-design.md`：英文设计规格。
- `docs/superpowers/plans/2026-08-17-个人知识收集-V1-实现计划.md`：中文实现计划。
- `docs/superpowers/plans/2026-08-17-personal-knowledge-capture-implementation.md`：英文实现计划。
- `docs/CODEX_HANDOFF.md`：本次交接文档。

## GitHub 与 Vercel 验证结果

- GitHub `origin`：`git@github.com:echo-escape/everywhere.git`。
- `main` 已成功推送；最新远端提交为 `d4953c3`。
- Vercel 已通过 Git 连接 GitHub 仓库 `echo-escape/everywhere`。
- Vercel 构建配置：root `web`、framework `astro`、install `pnpm install --frozen-lockfile`、build `pnpm build`、output `dist`。
- 生产环境已设置 `SITE_PUBLIC_URL=https://dist-echo-escape-6072s-projects.vercel.app`，并完成重新部署。
- 已关闭该项目的 deployment SSO 保护；普通匿名 `curl` 可以读取首页。
- 线上首页已确认包含 `Example Domain`、`Knowledge Worker`、`Web · 2026`、`Python 提供` 四条记录，canonical URL 正确。

发布命令：

```bash
./scripts/publish-public-snapshot.sh --dry-run
./scripts/publish-public-snapshot.sh
```

脚本默认读取仓库根目录 `.env`；也可以通过 `KNOWLEDGE_WORKER_ENV_FILE` 指定环境文件。`.env`、Vercel 本地配置和部署凭据不会提交到 GitHub。

## 测试与验证结果

### 已通过

V1 原任务 10 和 stale-lock/pagination 修复后的历史验证结果：

```text
uv run pytest -q
240 passed
```

V1.1 当前实现的最终 Python 全套结果为 `311 passed`；前端 fixture 测试、默认真实快照 Astro build、快照发布脚本和线上匿名访问均通过。

任务 3 最终定向结果为：

```text
uv run pytest tests/test_config_and_retry.py -q
109 passed

uv run pytest tests/test_domain.py -q
43 passed

uv run python -m compileall src
passed
```

此前还验证过：

- `uv sync --locked`：通过
- `uv lock --check`：通过
- `uv run knowledge-worker --help`：通过，包含 `--once`、`--batch-limit` 和 `--dry-run`
- `uv run knowledge-worker --version`：输出 `0.1.0`
- `bash -n scripts/knowledge-worker-once.sh` 和可执行位检查：通过
- systemd 示例结构检查：通过；`systemd-analyze verify` 不接受 `.service.example` 文件名
- 密钥扫描：仅命中测试/计划中的故意占位字符串，未发现真实密钥

其他当前验证：

```text
uv lock --check
通过，退出码 0

uv run python -m compileall -q src
通过，退出码 0

uv run knowledge-worker --help
通过

uv run knowledge-worker --version
输出 0.1.0

git diff --check
通过
```

## 已知问题与阻塞点

1. 飞书 CLI 的实际 Base/Drive 命令、分页响应、授权范围和附件下载响应尚未在生产账号验证，当前适配器仍是 provisional。
2. 当前 claim 是 GET+PATCH+回读验证，不是真正原子 CAS；需要后续基于实际 API 能力补强。
3. 可选 PDF/Office/OCR 运行时和 DeepSeek 网络调用尚未在当前环境做真实服务验证。
4. `logging_utils.py` 的安全边界测试很多，后续任何缩短或重构脱敏逻辑的改动都必须先保留这些回归测试。
5. Python 包要求 `>=3.11`，当前验证环境是 Python 3.14；尚未在 Python 3.11/3.12/3.13 上验证。

## 重要决策

- Python 包和测试统一使用 `uv`；站点工程和前端测试统一使用 `pnpm`。
- 任务按子代理串行执行，每个任务经过实现、规格审查和代码质量审查；任务 5 起按该流程继续。
- 当前目录已初始化 Git，发布分支为 `main`，远端为用户提供的 GitHub 仓库；Vercel 生产部署跟随 `main`。
- `require_lark` 与 `require_ai` 是独立配置开关；调用方可只测试模型配置，也可同时要求两类凭据。
- 领域数据类内部的分析列表使用不可变 tuple；未来回写 JSON 或 Base 时显式转换为 list。
- `errors.py` 直接复用 `logging_utils.redact_message()`，避免两套脱敏实现发生漂移。
- 任何重要事实仍以原文件或原始链接为准，AI 输出只作为辅助元数据。

## 下一步可直接执行

1. Base 内容更新后，在本地执行 `./scripts/publish-public-snapshot.sh`，脚本会提交快照并 push `main`，Vercel 自动重新部署。
2. 如需正式品牌地址，可在 Vercel 项目中绑定自定义域名，并同步更新 `SITE_PUBLIC_URL`。
3. 在具备可选依赖和真实 DeepSeek 凭据的环境中完成 PDF/Office/OCR/模型链路验证，并补齐 Python 3.11-3.13 矩阵。
