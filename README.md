# Knowledge Worker

[![Python Version](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![Dependency Manager](https://img.shields.io/badge/uv-managed-violet)](https://github.com/astral-sh/uv)
[![Test Suite](https://img.shields.io/badge/tests-438%20passed-green)](tests/)

Knowledge Worker 是一个面向个人知识收集的 Python worker：把飞书多维表格（Lark Base）作为低门槛收集入口，在 Linux 上按需批量处理网页、文本摘录、PDF、Office 文件和图片，再调用 DeepSeek 生成结构化中文结果并写回原表格。

![Knowledge Worker 处理流程](docs/assets/knowledge-worker-overview.svg)

## 项目解决什么问题

日常收集知识时，真正困难的往往不是“记下来”，而是让资料之后仍然可查、可读、可复用：

- **信息来源碎片化**：链接、剪贴板摘录、PDF、Office 文档和截图分散在不同位置，格式也不统一。
- **保存不等于消化**：只把资料放进表格容易形成“只存不看”的信息堆积，人工摘要、提炼观点和整理后续行动的成本很高。
- **收集入口与处理流程脱节**：飞书表单适合快速提交，但不会自动完成下载、解析、内容规范化和 AI 结果回写。
- **批量运行容易出现状态问题**：定时任务或重复启动可能造成重复处理、锁未释放、网络超时和模型限流，需要明确的状态机、幂等判断和重试策略。

Knowledge Worker 将这些步骤串成一条可恢复的处理流水线：飞书负责收集和检索，本地 worker 负责处理，DeepSeek 只负责对已提取的文本做结构化理解。

## 一次运行会发生什么

1. 从 Base 读取 `Pending` 或已到重试时间的记录。
2. 以运行 ID 和锁定时间 claim 记录，避免多个 worker 同时处理同一条资料。
3. 按“文本摘录 → 有效附件 → 原始链接”的优先级选择输入，并提取可分析文本。
4. 规范化空白、计算内容哈希，必要时将长文本分块。
5. 对普通输入调用 DeepSeek，严格校验六个结果字段：中文标题、摘要、关键观点、主题标签、后续研究和局限性说明；对图片则在一次请求中同时取得整理正文和这六个字段。
6. 将结果、内容元数据和最终状态写回 Base，并清理本地临时文件。
7. 遇到暂时性错误时按 `5 分钟 / 30 分钟 / 2 小时` 退避；无法处理的输入进入 `Needs input` 或 `Failed`。

关闭 `允许 AI 分析` 时，worker 仍可完成提取和自动标题，但会进入 `AI skipped`，不会调用 DeepSeek。

## 能力范围

| 输入 | 处理方式 | 主要结果 |
| --- | --- | --- |
| 网页链接 | 下载 HTML，提取标题和正文 | 标题、摘要、观点、标签 |
| 文本摘录 | 直接规范化和分析 | 内容哈希、结构化分析 |
| PDF / DOCX / XLSX | 下载附件并使用可选解析器提取文本 | 内容类型、字符数、结构化分析 |
| 图片 / 截图 | 下载附件、Tesseract OCR，再以一次 DeepSeek 请求保真重建 | 整理正文、结构化分析 |

### 图片 OCR 的保留边界

Tesseract 的原始 OCR 文本只用于内容哈希、提取字符数与 1500 字阈值判断。短图片会将 DeepSeek 返回的**整理正文**写入 `正文`；它只能恢复排版或修复明显 OCR 错误，不能总结、翻译、补写或猜测。长 OCR 不保存 `正文`，即使整理后变短也只保留摘要。整理请求或其 JSON 合同失败时，记录进入 `Retry waiting`/`Failed`，不会以原始 OCR 作为公开降级内容。关闭 `允许 AI 分析` 时不调用模型，也不保存 OCR 正文。

### 普通文件的 V1 保留边界

普通文件（PDF、Office 等）只在 worker 当前进程内读取，供 AI 生成中文标题、摘要和结构化分析。V1 最终写回 `summary_only`、`body_text=null`、`file_drive_url=null`，原始飞书 Base `附件` 字段保持不变；网站不展示附件字段或文件链接。V1 不调用 `FileArchive.ensure_drive_url`，也不把 Base attachment 的 `file_token` 拼成 `/file/{token}`。

`文件云盘链接`、`ContentMode.FILE_LINK_ONLY` 和 `LarkDriveArchive` 保留为 V2 contract。V2 必须真实上传到飞书云空间，并使用上传响应返回的 `file_token`/真实链接，不能直接复用 Base attachment token。

## 技术设计

- **Python `>=3.11` + `uv`**：统一管理环境、锁文件、可选文档/OCR 依赖和测试。
- **Ports & Adapters**：领域模型和处理器不依赖飞书或 DeepSeek，外部服务通过 repository/model 协议接入，测试可以使用 fake adapter。
- **可靠性边界**：状态机、过期锁回收、结构化幂等键、指数退避和临时文件清理都在处理器边界内完成。
- **安全边界**：密钥只通过环境变量传给 `lark-cli` 和 DeepSeek；日志使用统一脱敏逻辑，不记录完整原文。

核心实现位于 `src/knowledge_worker/`：

| 模块 | 职责 |
| --- | --- |
| `domain.py` | 记录、状态、输入选择、锁和幂等契约 |
| `processor.py` | 单条记录状态机和结果写回编排 |
| `extractors.py` / `content.py` | 内容提取、规范化、哈希和分块 |
| `lark_cli.py` | 飞书 Base 的读取、claim、更新和附件下载适配器 |
| `deepseek.py` | DeepSeek 请求，以及普通输入六键 / 图片七键 JSON 合同校验 |

## 快速开始

要求 Python 3.11 或更高版本，并准备好本机已授权的 `lark-cli`。

完整的“安装 → 授权 → dry-run → 真实处理 → Base 读回验收 → 发布”流程见[操作手册第 6 节](docs/OPERATIONS_MANUAL.md#6-运行与部署操作流程)。

```bash
uv sync --all-extras
cp .env.example .env
# 编辑 .env，填入 Lark 和 DeepSeek 配置
```

确认 CLI 已安装并已授权：

```bash
lark-cli --version
lark-cli auth status --json --verify
```

先执行只读预览，不会 claim、调用模型或写回 Base：

```bash
set -a
source .env
set +a
uv run --all-extras knowledge-worker --once --dry-run --skip-publish
```

确认配置和待处理记录无误后，执行一批真实任务：

```bash
set -a
source .env
set +a
./scripts/knowledge-worker-once.sh --batch-limit 10
```

V1.1 可选公开知识站默认关闭。设置 `SITE_PUBLISH_ENABLED=true`、`SITE_PUBLIC_URL` 和 Vercel 凭据后，正常 `--once` 会在批处理成功后发布 `Completed` 且 `公开展示=true` 的记录；也可以单独运行：

```bash
uv run knowledge-worker --publish-site --dry-run  # 只读过滤与校验
uv run knowledge-worker --publish-site            # 构建并部署
uv run knowledge-worker --once --skip-publish      # 只处理队列
```

公开导出使用字段白名单，构建后会扫描 `web/dist/`；发布失败保留最近一次成功状态。站点本地回归测试使用 `pnpm`：

```bash
pnpm --dir web test
```

如果 Vercel 已连接 GitHub，可使用仓库快照发布脚本：它从 Base 读取公开记录，只更新 `web/data/public-snapshot.json`，内容未变化时不会提交；内容变化时提交并推送当前分支，由 Vercel 自动部署。

发布链路是：`Base → 公开字段白名单 → web/data/public-snapshot.json → GitHub main → Vercel 构建 web/ → 生产站`。功能分支上的快照只适合预览；要更新生产站，必须合并到 `main`。

```bash
set -a; source .env; set +a
./scripts/publish-public-snapshot.sh --dry-run
./scripts/publish-public-snapshot.sh
```

脚本不会提交 `.env`、原始 Base 数据或 `web/dist/`。

本地回归测试：

```bash
uv run pytest -q
```

## 文档

- [操作手册与架构说明书](docs/OPERATIONS_MANUAL.md)：完整配置、Base 字段、DeepSeek、部署、运维和故障排查。
- [产品工作流与 PRD](docs/superpowers/specs/2026-08-17-个人知识收集-工作流与PRD.md)：产品目标、输入规则和状态设计。
- [Codex Handoff](docs/CODEX_HANDOFF.md)：当前实现状态、已知限制和后续验证事项。

## 当前边界

- 飞书 Base / Drive 的实际 API 能力依赖本机 `lark-cli` 版本和授权范围；适配器保留 provisional 属性。
- 当前 V1 普通文件不要求 Drive archive；`LARK_DRIVE_BASE_URL` 等 Drive 配置只服务于后续 V2 contract，不会触发普通文件上传或链接写回。
- 真实外部链路已经用文本摘录完成过单批验证，但生产环境仍应先用 `--dry-run`，再逐步扩大 `--batch-limit`。
- PDF、Office 和 OCR 解析依赖需要通过 `uv sync --all-extras` 安装；图片 OCR 还需要系统中的 `tesseract` 可执行文件。
- 项目只做个人知识收集与批处理，不提供实时抓取、绕过登录、向量检索或多用户协作。

## 安全提示

不要提交 `.env`，也不要把 `LARK_APP_TOKEN`、`DEEPSEEK_API_KEY` 或完整摘录写入日志。提交前请检查：

```bash
git diff --check
git status --short
```
