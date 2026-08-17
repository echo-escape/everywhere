# Codex Handoff

更新时间：2026-08-18

工作目录：`/home/escape/Code/everywhere`

## 当前状态

任务 1 至任务 8 已完成并经过当前环境验证，下一步从任务 9 的单次运行 CLI 和运行摘要开始。

当前工作区已初始化 Git，当前分支为 `codex/knowledge-capture-v1`，尚未创建提交。初始化前 `git status` 和 `git diff` 均因缺少 `.git` 报错；初始化后所有项目文件首次显示为未跟踪，`git diff` 在没有已跟踪文件时为空。`.superpowers/` 是技能运行产生的临时目录，已加入 `.gitignore`。

当前环境：

- `uv 0.11.32`
- `pnpm 11.3.0`
- 当前运行 Python 为 3.14；项目要求为 Python `>=3.11`
- 未创建 Node.js 工程，也没有 `package.json`
- 没有创建 Git worktree，也没有提交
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
- `knowledge-worker --once` 的完整处理逻辑尚未实现；当前命令入口只是 bootstrap。
- 集成测试、fake repository/model、启动脚本和 systemd oneshot 示例尚未实现。
- PRD 的 AC-01 至 AC-10 尚未完成端到端验证。
- 尚未选择并验证实际 Linux 环境中的文档解析器、OCR 引擎、DeepSeek 模型和 Base 附件下载方案。

## 当前正在处理

任务 4 至任务 8 已完成：

- 任务 4：内容规范化、哈希、标题和分块。
- 任务 5：网页、文本摘录、PDF/Office/OCR 可选提取器和临时文件清理。
- 任务 6：严格五字段 DeepSeek JSON 校验、HTTP 客户端和 NullModelClient。
- 任务 7：provisional lark-cli repository、记录映射、claim/update 和附件下载。
- 任务 8：processor 状态机、锁/幂等、重试、AI skip、错误状态和清理。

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

任务 5 至任务 8 均经过实现代理、任务级审查和必要的修复复审；后续新派发代理统一使用 `gpt-5.6-luna`。

## 已修改或创建的文件

### 项目与配置

- `pyproject.toml`：Python 项目元数据、src 布局、`uv` 开发依赖、文档/OCR 可选依赖和 `knowledge-worker` 入口。
- `uv.lock`：由 `uv` 生成的依赖锁文件。
- `.env.example`：Lark、DeepSeek、批处理、锁和临时目录配置占位符。
- `.gitignore`：忽略 `.env`、`.venv`、缓存、临时目录、构建产物和 egg-info。
- `README.md`：安装、测试、安全说明、Base 字段和当前 CLI bootstrap 状态。

### 源码

- `src/knowledge_worker/__init__.py`：包版本 `0.1.0`。
- `src/knowledge_worker/cli.py`：当前只支持 `--help` 和 `--version` 的最小入口；尚未实现 `--once`。
- `src/knowledge_worker/domain.py`：状态、记录、附件、分析结果、输入选择、锁判断和幂等键。
- `src/knowledge_worker/errors.py`：领域异常，并复用统一脱敏入口。
- `src/knowledge_worker/config.py`：环境配置读取、直接构造校验和按需凭据校验。
- `src/knowledge_worker/retry.py`：重试退避策略。
- `src/knowledge_worker/logging_utils.py`：统一日志/异常脱敏与长度限制；当前文件较复杂，后续接入真实日志场景时应继续保持安全回归测试。
- `src/knowledge_worker/content.py`：文本规范化、SHA-256 内容哈希、标题回退和无损文本分块。
- `src/knowledge_worker/extractors.py`：文本/HTML/可选文档/OCR 提取与清理路径。
- `src/knowledge_worker/ports.py`：repository、model、clock 和 claim 边界协议。
- `src/knowledge_worker/deepseek.py`：严格分析结果校验和 DeepSeek 客户端。
- `src/knowledge_worker/lark_cli.py`：provisional lark-cli repository 适配器。
- `src/knowledge_worker/processor.py`：单记录状态机和结果写回流程。

### 测试

- `tests/conftest.py`：测试配置占位。
- `tests/test_smoke.py`：包版本、发行版元数据和 CLI bootstrap 测试。
- `tests/test_domain.py`：领域状态、输入、锁、幂等和异常脱敏测试。
- `tests/test_config_and_retry.py`：配置、重试和脱敏测试；目前包含大量安全边界回归用例。
- `tests/test_content.py`：任务 4 的规范化、哈希、标题和分块测试。
- `tests/test_extractors.py`、`tests/test_deepseek.py`、`tests/test_lark_cli.py`、`tests/test_processor.py`：任务 5 至任务 8 的定向测试。

### 文档

- `docs/superpowers/specs/2026-08-17-个人知识收集-工作流与PRD.md`：中文 PRD。
- `docs/superpowers/specs/2026-08-17-personal-knowledge-capture-design.md`：英文设计规格。
- `docs/superpowers/plans/2026-08-17-个人知识收集-V1-实现计划.md`：中文实现计划。
- `docs/superpowers/plans/2026-08-17-personal-knowledge-capture-implementation.md`：英文实现计划。
- `docs/CODEX_HANDOFF.md`：本次交接文档。

## 测试与验证结果

### 已通过

任务 8 修复后的当前代理验证结果：

```text
uv run pytest -q
225 passed
```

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
- `uv run knowledge-worker --help`：通过
- `uv run knowledge-worker --version`：输出 `0.1.0`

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

1. `knowledge-worker --once` 虽然已经声明为产品目标和 console script 入口，但当前 bootstrap 不接受 `--once`，这是预期的未完成状态。
2. 飞书 CLI 的实际 Base/Drive 命令和附件下载响应尚未在生产账号验证，不能直接假设 README 的 provisional 契约可生产使用。
3. 当前 claim 是 GET+PATCH+回读验证，不是真正原子 CAS；需要后续基于实际 API 能力补强。
4. `logging_utils.py` 的安全边界测试很多，后续任何缩短或重构脱敏逻辑的改动都必须先保留这些回归测试。
5. Python 包要求 `>=3.11`，当前验证环境是 Python 3.14；尚未在 Python 3.11/3.12/3.13 上验证。

## 重要决策

- Python 包和测试统一使用 `uv`；没有 Node 依赖。未来若增加 Node 工具，使用 `pnpm`。
- 任务按子代理串行执行，每个任务经过实现、规格审查和代码质量审查；任务 5 起按该流程继续。
- 当前目录已初始化 Git，工作分支为 `codex/knowledge-capture-v1`，基线提交和后续任务提交由本次执行维护。
- `require_lark` 与 `require_ai` 是独立配置开关；调用方可只测试模型配置，也可同时要求两类凭据。
- 领域数据类内部的分析列表使用不可变 tuple；未来回写 JSON 或 Base 时显式转换为 list。
- `errors.py` 直接复用 `logging_utils.redact_message()`，避免两套脱敏实现发生漂移。
- 任何重要事实仍以原文件或原始链接为准，AI 输出只作为辅助元数据。

## 下一步可直接执行

1. 实现任务 9 完整 `--once` CLI，输出运行摘要并保留 bootstrap 的 `--help`/`--version` 行为。
2. 实现任务 10 的端到端 fake adapter 测试、shell 启动脚本、systemd 示例和 README 运维说明。
3. 最后执行全量测试、锁检查、编译检查、`--help`/`--version`，以及密钥/完整原文扫描，再根据实际 Linux 和飞书环境完成 PRD 的实施前验证项。
