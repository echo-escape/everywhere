# Knowledge Worker 操作手册与架构说明书

本手册为 **Knowledge Worker**（个人知识收集与智能分析 Worker）提供完整的配置文件说明、架构设计解构、Lark CLI 飞书表格配置流程、DeepSeek API 密钥获取指南以及日常运维操作步骤。

---

## 目录

1. [项目背景与核心痛点](#1-项目背景与核心痛点)
2. [总体架构与框架设计](#2-总体架构与框架设计)
3. [配置文件全量说明](#3-配置文件全量说明)
4. [Lark CLI (`lark-cli`) 配置与操作流程](#4-lark-cli-lark-cli-配置与操作流程)
5. [DeepSeek API 密钥创建与配置指南](#5-deepseek-api-密钥创建与配置指南)
6. [运行与部署操作流程](#6-运行与部署操作流程)
7. [常见问题排查与维护](#7-常见问题排查与维护)

---

## 1. 项目背景与核心痛点

### 1.1 痛点分析

在现代知识管理和个人信息收集过程中，知识工作者通常面临以下突出痛点：

1. **信息来源碎片化与格式多样化**：
   - 知识素材分散在网页链接、剪贴板文本摘录、PDF 文件、Word 文档、Excel 表格以及图片截图等多种介质中。
   - 传统工具往往只能存文本或存文件，缺乏统一的内容提取与归一化机制。
2. **飞书多维表格（Base）缺乏后台自动化处理能力**：
   - 飞书多维表格作为前台收集入口非常便捷（支持表单提交、手机端录入、附件上传），但其原生机制不支持自动对记录进行后台解析、调用大模型生成摘要、写回结构化结果。
3. **人工阅读与整理耗时巨大**：
   - 海量收集的素材容易沦为“只存不看”的“数字垃圾”。缺少自动生成的**中文摘要**、**核心观点**、**主题标签**和**后续待办**，导致检索和复用成本极高。
4. **分布式/定时运行下的并发与容错难题**：
   - 在多进程或定时任务（Cron/systemd）环境中，可能出现重复处理、状态冲突、网络异常超时或模型限流等问题，需要可靠的锁机制、重试策略与状态机。

### 1.2 项目定位与解决方案

**Knowledge Worker** 作为一个轻量级、无状态、高度可靠的后台 Worker 服务：
- **前台收集**：使用飞书多维表格（Base）作为前台 UI 与数据存储库。
- **中间传输**：利用 `lark-cli` 命令行适配层，与飞书开放平台 OpenAPI 通信。
- **解析引擎**：内置 Web 抓取、文档解析（PDF/Office）及图片 OCR 引擎。
- **AI 智能分析**：对接 DeepSeek 大语言模型，执行严格 JSON 结构化分析。
- **数据回显**：将提炼后的摘要、观点、标签写回飞书多维表格，实现全自动化知识提炼闭环。

---

## 2. 总体架构与框架设计

项目遵循 **整洁架构（Clean Architecture / Ports & Adapters）** 设计原则，各模块职责清晰，依赖单向向内收敛。

### 2.1 架构分层图

```text
+-----------------------------------------------------------------------+
|                              CLI 入口                                  |
|         (knowledge_worker.cli / scripts/knowledge-worker-once.sh)    |
+-----------------------------------------------------------------------+
                                   |
                                   v
+-----------------------------------------------------------------------+
|                          Processor 状态机                             |
|          (声明式处理流、CAS Claim 锁、幂等判定、重试退避)                    |
+-----------------------------------------------------------------------+
            /                      |                      \
           v                       v                       v
+-----------------------+  +---------------+  +-------------------------+
| LarkCliRepository 适配 |  | Extractor 管道 |  | DeepSeekClient 模型适配  |
|  (lark-cli OpenAPI)   |  | (Web/PDF/OCR) |  | (Strict JSON Schema)    |
+-----------------------+  +---------------+  +-------------------------+
           |                       |                       |
           v                       v                       v
+-----------------------+  +---------------+  +-------------------------+
|     飞书多维表格 Base   |  | 本地临时解析文件 |  |  DeepSeek API 开放平台  |
+-----------------------+  +---------------+  +-------------------------+
```

### 2.2 核心模块职责

| 模块文件 | 职责说明 |
| --- | --- |
| `src/knowledge_worker/domain.py` | 核心领域模型（`KnowledgeRecord`、`Status` 枚举、`AttachmentRef`、`AnalysisResult`）、输入优先级判定、锁过期计算、内容哈希计算。 |
| `src/knowledge_worker/ports.py` | 抽象端口协议（`KnowledgeRepository` 存储库接口、`ModelClient` 模型接口、`Clock` 时间接口）。 |
| `src/knowledge_worker/config.py` | 环境配置加载与严格类型校验（`WorkerConfig`），确保启动前凭据与参数合法。 |
| `src/knowledge_worker/lark_cli.py` | `lark-cli` 命令行适配器实现，负责 Base 记录的拉取、Claim 锁定、更新写回与 Base 附件下载。 |
| `src/knowledge_worker/extractors.py` & `content.py` | 统一内容提取管道：文本规范化、SHA-256 哈希、网页 HTML 抓取解析、PDF/DOCX/XLSX 解析及 Tesseract OCR 引擎。 |
| `src/knowledge_worker/deepseek.py` | DeepSeek API 适配器，封装 JSON Mode 请求，严格校验 6 键 JSON 响应输出。 |
| `src/knowledge_worker/processor.py` | 状态机核心编排器：调度存储库拉取、CAS 抢占锁、执行内容提取、调用模型分析、结果更新回写与异常退避处理。 |
| `src/knowledge_worker/logging_utils.py` | 密钥脱敏与日志格式化安全层，防止 API Token、Key 或明文数据泄漏到日志。 |
| `src/knowledge_worker/cli.py` | 命令行 CLI 编排层，支持 `--once`、`--dry-run`、`--batch-limit`、`--skip-publish` 和 `--publish-site`。 |
| `src/knowledge_worker/public_site.py` | 公开字段白名单、`Completed + 公开展示=true` 过滤、快照 schema、稳定 slug 和内容哈希。 |
| `src/knowledge_worker/site_publisher.py` | 静态站构建、`web/dist` 隐私扫描、Vercel 部署和成功状态持久化。 |

### 2.3 状态机与队列流向

记录状态（`Status`）流向如下：

```text
[新记录/手动重置] ----> Pending
                           |
                           v  (Worker 抢占锁)
                       Processing
                           |
          +----------------+----------------+----------------+
          | (提取成功+AI分析) | (关闭AI分析)    | (临时错误)      | (缺少输入/文件损坏)
          v                v                v                v
      Completed        AI skipped      Retry waiting      Needs input
                                            | (达到重试上限/永久错误)
                                            v
                                         Failed
```

---

## 3. 配置文件全量说明

项目配置文件主要包含环境变量配置文件（`.env` / `.env.example`）、Python 项目构建文件（`pyproject.toml`）以及后台自动化部署配置文件（`systemd/knowledge-worker.service.example`）。

### 3.1 环境变量配置 (`.env` & `.env.example`)

环境配置文件 `.env` 位于项目根目录，存放所有的敏感凭据与运行参数。

| 环境变量名 | 默认值 / 示例 | 是否必填 | 参数说明 |
| --- | --- | --- | --- |
| `LARK_APP_ID` | `app_xxx` | 是 | 飞书多维表格（Bitable）的应用标识 Token（即 Bitable URL `https://feishu.cn/base/app_xxx` 中的 `app_xxx`）。 |
| `LARK_APP_TOKEN` | `tenant_access_token_xxx` / `app_xxx` | 是 | 注入给 `lark-cli` 进行飞书 API 鉴权的 Token 凭据。 |
| `LARK_TABLE_ID` | `tbl_xxx` | 是 | 飞书多维表格中目标数据表的 ID（以 `tbl` 开头）。 |
| `DEEPSEEK_API_KEY` | `sk-xxxxxxxxx` | 是 (AI开启时) | DeepSeek 开放平台的 API Key 密钥。 |
| `DEEPSEEK_MODEL` | `deepseek-chat` | 否 | 使用的 DeepSeek 大语言模型名称（例如 `deepseek-chat` 或 `deepseek-v4-flash`）。 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | 否 | DeepSeek API 的 Base 服务地址。 |
| `WORKER_BATCH_LIMIT` | `20` | 否 | 单次运行允许处理的最大记录条数（正整数）。 |
| `WORKER_MAX_RETRIES` | `3` | 否 | 遇到临时错误时的最大重试次数。 |
| `WORKER_STALE_LOCK_MINUTES` | `30` | 否 | 判定超时死锁的时间阈值（分钟）。若处于 `Processing` 状态超过该时间，会被重新抢占。 |
| `WORKER_MAX_TEXT_CHARS` | `30000` | 否 | 输入文本发送给 AI 之前的硬切分最大字符数上限。 |
| `WORKER_ANALYSIS_SCHEMA_VERSION` | `v2` | 否 | 分析结果的结构版本号，用于幂等变更判断。`v2` 为图片增加整理正文合同，因此旧版已完成图片会重处理一次。 |
| `WORKER_TEMP_DIR` | `.tmp/knowledge-worker` | 否 | 临时下载附件与提取解压文件的本地缓存目录。 |
| `WORKER_REQUEST_TIMEOUT_SECONDS` | `60` | 否 | HTTP 请求（如 DeepSeek API 或网页抓取）的超时秒数。 |
| `SITE_PUBLISH_ENABLED` | `false` | 否 | 是否在正常 `--once` 后自动发布公开知识站；默认关闭。 |
| `SITE_PUBLIC_URL` | `https://everywhere.example` | 启用发布时必填 | 公开站点的绝对 `http`/`https` 地址。 |
| `SITE_STATE_DIR` | `~/.local/state/knowledge-worker/site` | 否 | 保存最近一次成功发布的内容哈希和部署 URL；也可使用 `XDG_STATE_HOME` 默认目录。 |
| `VERCEL_TOKEN` | 空 | 真实发布时必填 | 仅通过部署子进程环境变量传递，不写入命令参数或站点快照。 |
| `VERCEL_ORG_ID` | 空 | 否 | Vercel 组织 ID，按 Vercel CLI 环境变量使用。 |
| `VERCEL_PROJECT_ID` | 空 | 否 | Vercel 项目 ID，按 Vercel CLI 环境变量使用。 |

> ⚠️ **安全警告**：不要把包含真实 `LARK_APP_TOKEN` 或 `DEEPSEEK_API_KEY` 的 `.env` 文件提交到任何 Git 远程仓库！项目中 `.gitignore` 已配置忽略 `.env`。

---

### 3.2 项目依赖与构建配置 (`pyproject.toml`)

`pyproject.toml` 是 Python 标准规范文件，定义了项目元数据、打包配置及可选依赖分组：

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "knowledge-worker"
version = "0.1.0"
description = "Personal knowledge capture worker"
readme = "README.md"
requires-python = ">=3.11"
dependencies = []

[project.optional-dependencies]
# 扩展依赖组：文档解析（PDF, DOCX, XLSX）
documents = [
    "openpyxl>=3.1",
    "pypdf>=5.0",
    "python-docx>=1.1",
]
# 扩展依赖组：图片 OCR 识别
ocr = [
    "Pillow>=10.0",
    "pytesseract>=0.3.10",
]

[project.scripts]
# 可执行 CLI 快捷命令注册
knowledge-worker = "knowledge_worker.cli:main"

[dependency-groups]
# 开发与测试依赖
dev = [
    "pytest>=8.0",
]

[tool.pytest.ini_options]
testpaths = ["tests"]

[tool.setuptools.packages.find]
where = ["src"]
```

#### 安装示例命令：
- **基础环境**：`uv sync`
- **带文档解析支持**：`uv sync --extra documents`
- **带完整文档与 OCR 支持**：`uv sync --extra documents --extra ocr`

图片 OCR 还需要 Tesseract 的语言数据。中文图片至少准备 `eng.traineddata` 和 `chi_sim.traineddata`，并在 `.env` 中设置：

```dotenv
TESSDATA_PREFIX=/home/escape/.local/share/tessdata
TESSERACT_LANG=chi_sim+eng
```

可用语言检查：`TESSDATA_PREFIX=/home/escape/.local/share/tessdata tesseract --list-langs`。如果输出中没有 `chi_sim` 或 `eng`，OCR 会在解析阶段失败。

---

### 3.3 Systemd 后台服务配置 (`systemd/knowledge-worker.service.example`)

文件路径：`systemd/knowledge-worker.service.example`

该文件用于在 Linux 系统中配置后台定时任务或守护进程服务。

```ini
[Unit]
Description=Knowledge Worker Processing Service
After=network.target

[Service]
Type=oneshot
WorkingDirectory=/home/escape/Code/everywhere
ExecStart=/home/escape/Code/everywhere/scripts/knowledge-worker-once.sh --batch-limit 20
EnvironmentFile=/home/escape/Code/everywhere/.env
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
```

#### 关键字段解析：
- `Type=oneshot`：单次触发即退出形态，非常适合搭配 Linux Timer 做定时拉取。
- `EnvironmentFile`：直接读取项目根目录的 `.env` 环境变量文件，无需在 service 文件中明文硬编码密钥。
- `ExecStart`：执行项目提供的快捷包装脚本 `./scripts/knowledge-worker-once.sh`。

---

## 4. Lark CLI (`lark-cli`) 配置与操作流程

Knowledge Worker 使用飞书官方/自定义的 `lark-cli` 命令行适配器与飞书多维表格（Bitable）打交道。

### 4.1 前置条件与 `lark-cli` 安装登录

1. **环境检查**：
   ```bash
   command -v lark-cli
   lark-cli --version
   ```
2. **检查当前身份和授权**：
   ```bash
   lark-cli auth status --json --verify
   ```
3. **首次配置**：如果本机还没有 CLI 配置，先运行：
   ```bash
   lark-cli config init --new
   ```
4. **用户授权**：如果 `auth status` 显示未授权，按业务域发起用户授权：
   ```bash
   lark-cli auth login --domain all --no-wait --json
   ```
   在浏览器完成授权后，再次运行 `lark-cli auth status --json --verify` 确认 `user` 身份为已验证。

本项目的真实 Base 操作固定使用 `--as user`。不要因为权限错误擅自切换成 bot；如果缺少 scope，应按 CLI 错误中的 `missing_scopes` 或 `console_url` 处理。

---

### 4.2 获取飞书 Base 关键参数

打开浏览器访问你的飞书多维表格页面：

1. **获取 `LARK_APP_ID` (即 Base Token)**：
   查看浏览器地址栏 URL：
   `https://feishu.cn/base/<base-token>?table=tbl_xxx`
   - `base/` 后面到 `?` 之前的这一串字符串（例：`<base-token>`）即为 **`LARK_APP_ID`**。

2. **获取 `LARK_TABLE_ID`**：
   URL 参数中 `table=` 后面的字符串（例：`tblOFbRZDYjHDgcr`）即为目标数据表的 **`LARK_TABLE_ID`**。

3. **配置 `LARK_APP_TOKEN`**：
   在 `.env` 中填入项目使用的访问凭据 Token。该值只通过环境变量注入给 `lark-cli`，不要写进命令行参数、日志或 Git：
   ```env
   LARK_APP_ID=replace-with-lark-app-id
   LARK_APP_TOKEN=replace-with-lark-app-token
   LARK_TABLE_ID=tblOFbRZDYjHDgcr
   ```

---

### 4.3 飞书多维表格（Base）字段列建立指南

在飞书多维表格中创建一张表，并建立以下列（列名需与适配器完全一致）：

| 分组 | 字段名 (列名) | 飞书字段类型 | 说明 |
| --- | --- | --- | --- |
| **标识** | `资料标题` | 文本 | Worker 自动生成，录入时可为空 |
| **输入** | `原始链接` | 超链接 / 文本 | 网页 URL 链接 |
| **输入** | `附件` | 附件 | PDF/Docx/Xlsx/图片附件 |
| **输入** | `文本摘录` | 多行文本 | 用户复制黏贴的剪贴板原文 |
| **输入** | `来源` | 文本 | 例如 "Web", "微信", "手动" |
| **输入** | `备注` | 文本 | 用户补充说明 |
| **同意** | `允许 AI 分析` | 单选 / 复选框 / 布尔 | 默认 `True`。设为 `False` 时只提取文本不做 AI 分析 |
| **队列** | `状态` | 单选 / 文本 | 选项: `Pending`, `Processing`, `Completed`, `AI skipped`, `Needs input`, `Retry waiting`, `Failed` |
| **队列** | `重试次数` | 数字 | 记录重试次数（默认 0） |
| **队列** | `下次重试时间` | 日期/时间 | ISO 时间戳，计算重试间隔 |
| **队列** | `运行 ID` | 文本 | Worker 抢占并发锁标记 |
| **队列** | `锁定时间` | 日期/时间 | 抢占锁的 UTC 时间 |
| **队列** | `错误信息` | 多行文本 | 异常或失败提示 |
| **提取** | `内容哈希` | 文本 | SHA-256 内容哈希（去重/幂等） |
| **提取** | `内容类型` | 文本 | 例如 `text/html`, `application/pdf` |
| **提取** | `提取字符数` | 数字 | 提取出的文本字符长度 |
| **保留** | `正文` | 多行文本 | V1 普通文件必须为空；短文本/图片/链接按 1500 字规则写入 |
| **保留** | `文件云盘链接` | URL / 文本 | V2 预留字段；V1 不写入，不由 Base attachment token 拼接 |
| **保留** | `内容保留模式` | 单选 | `full_text`、`summary_only`、`file_link_only`；普通文件 V1 固定为 `summary_only` |
| **结果** | `中文摘要` | 多行文本 | AI 生成的简要总结 |
| **结果** | `关键观点` | 多行文本 | AI 生成的核心要点 |
| **结果** | `主题标签` | 多行文本 | AI 生成的标签 |
| **结果** | `待办/后续研究` | 多行文本 | AI 提取的后续行动点 |
| **结果** | `局限性说明` | 多行文本 | 文章观点局限性评估 |
| **系统** | `收集时间` | 日期/时间 | 收集时间戳 |

> 📌 **输入三选一原则**：用户提交记录时，`文本摘录`、`附件`、`原始链接` **至少需要填写其中一项**。优先级顺序为：`文本摘录` > `附件` > `原始链接`。

### 4.4 V1/V2 文件保留边界

普通文件由 worker 在临时目录中下载和解析，解析文本只用于当前进程的内容哈希、AI 中文标题、摘要和结构化分析。V1 完成后保留飞书 Base 原 `附件`，写入 `summary_only`、空的 `正文` 和空的 `文件云盘链接`；网站只展示标题、摘要和结构化分析，不展示附件字段或文件链接。无论是否配置 `LARK_DRIVE_BASE_URL`，V1 都不调用 `FileArchive.ensure_drive_url`。

`文件云盘链接`、`file_link_only` 和 `LarkDriveArchive` 是 V2 contract 的兼容能力。V2 必须真实上传到飞书云空间，并使用上传响应的 `file_token` 或真实 canonical URL；禁止直接把 Base attachment `file_token` 拼为 `/file/{token}`。当前不要为 V1 普通文件手工补写链接，也不要把临时下载 URL 当作云盘链接。

---

### 4.5 `lark-cli` 底层调用机制

Worker 适配器内部将映射执行以下命令形态：

1. **获取待处理列表**：
   ```bash
   lark-cli base +record-list --base-token {app_id} --table-id {table_id} --format json --limit 20 --as user
   ```
2. **更新/抢占记录 (CAS Lock & Update)**：
   ```bash
   lark-cli base +record-upsert --base-token {app_id} --table-id {table_id} --record-id {record_id} --json '{"状态":["Processing"],"运行 ID":"run_xxx","锁定时间":"2026-08-19 10:00"}' --format json --as user
   ```
3. **下载 Base 附件**：
   ```bash
   lark-cli base +record-download-attachment --base-token {app_id} --table-id {table_id} --record-id {record_id} --file-token {file_token} --output .tmp/attachment.bin --overwrite --format json --as user
   ```

`附件` 必须通过 `+record-download-attachment` 下载；不要把 Base 的 `file_token` 拼成云盘 URL，也不要使用通用 Drive media 下载接口。记录更新时省略 `附件` 字段，保留 Base 中原有附件。

---

## 5. DeepSeek API 密钥创建与配置指南

Knowledge Worker 使用 DeepSeek 大语言模型提取核心观点和生成摘要。

### 5.1 获取 DeepSeek API Key 步骤

1. **注册/登录平台**：
   访问 DeepSeek 开放平台官网：[https://platform.deepseek.com/](https://platform.deepseek.com/) 并完成登录。

2. **进入 API Keys 页面**：
   在左侧导航栏中选择 **"API Keys"** (API 密钥)。

3. **创建新密钥**：
   点击 **"Create new secret key"** (创建新的 API 密钥)，输入描述名称（例如 `knowledge-worker`），然后点击生成。

4. **复制并保存 API Key**：
   生成的密钥形如：`<deepseek-api-key>`。
   > ⚠️ **注意**：密钥只会在创建时完整显示一次，请立即复制并妥善保管。

---

### 5.2 在项目中配置 DeepSeek 密钥

打开 `.env` 文件，更新以下几项：

```env
# 填入创建好的 DeepSeek API Key
DEEPSEEK_API_KEY=replace-with-deepseek-api-key

# 模型配置：推荐 deepseek-chat 或 deepseek-v4-flash
DEEPSEEK_MODEL=deepseek-chat

# API Base URL
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

---

### 5.3 DeepSeek 输出规范与防错

Worker 内置严格的 JSON Schema 响应校验器 (`deepseek.py`)，强制模型输出以下 5 个 JSON 字段：

```json
{
  "summary_zh": "本篇文章主要介绍了...",
  "key_points_zh": [
    "要点 1：...",
    "要点 2：..."
  ],
  "topic_tags_zh": [
    "人工智能",
    "架构设计"
  ],
  "follow_up_items_zh": [
    "跟进事项 1：深入研究适配器模式"
  ],
  "limitations_zh": "文中未提供大规模高并发场景下的基准测试数据。"
}
```

若 API 返回格式不规范，Worker 会自动触发捕获并标记为可重试错误。

---

## 6. 运行与部署操作流程

### 6.1 本地安装与环境准备

首先确保系统已安装 Python >= 3.11 及 `uv` 依赖管理工具。

```bash
# 1. 克隆代码仓库并进入目录
cd /home/escape/Code/everywhere

# 2. 复制环境配置模板
cp .env.example .env

# 3. 编辑 .env，配置 LARK_* 及 DEEPSEEK_* 环境变量
nano .env

# 4. 检查官方 lark-cli
command -v lark-cli
lark-cli --version

# 5. 安装完整处理依赖（包含 PDF/Office/OCR）
uv sync --all-extras
```

如果尚未完成 CLI 授权，按[第 4.1 节](#41-前置条件与-lark-cli-安装登录)完成 `config init` 和用户授权。图片 OCR 还需要 `eng.traineddata` 与 `chi_sim.traineddata`；检查：

```bash
TESSDATA_PREFIX=/home/escape/.local/share/tessdata tesseract --list-langs
```

---

### 6.2 单元测试与端到端冒烟测试

运行自动化测试套件验证环境功能正常：

```bash
# 运行全部 240+ 项离线单元测试与伪适配器端到端测试
uv run pytest -q
```

---

### 6.3 运行 CLI 处理任务

#### 1) 只读预览模式（Dry-Run）
只读取飞书表格中待处理的记录，计算到期情况并输出预览统计，不修改 Base 状态也不调用 DeepSeek API：

```bash
uv run knowledge-worker --once --dry-run
```

#### 2) 执行单次批处理
处理一批到期的待处理记录并退出：

```bash
uv run knowledge-worker --once
```

#### 3) 限制单次批处理条数
```bash
uv run knowledge-worker --once --batch-limit 10
```

#### 4) 使用快捷脚本运行
可以使用仓库提供的 Bash 快捷包装脚本（自动定位项目根目录）：

```bash
./scripts/knowledge-worker-once.sh --dry-run --batch-limit 5
```

#### 5) 完整端到端运行流程（推荐）

按以下顺序执行，可以把“配置正确”和“真实写回成功”区分开：

```bash
# 1. 进入规范分支工作区
cd /home/escape/Code/everywhere/.worktrees/codex-v1-2-content-retention

# 2. 安装完整依赖并加载环境变量
uv sync --all-extras
set -a
source .env
set +a

# 3. 检查 CLI 身份
lark-cli auth status --json --verify

# 4. 离线回归测试
uv run --all-extras pytest -q

# 5. 只读 dry-run：不 claim、不调用 DeepSeek、不写回 Base
uv run --all-extras knowledge-worker --once --dry-run --skip-publish

# 6. 真实处理一条记录，但暂不发布网站
./scripts/knowledge-worker-once.sh --skip-publish --batch-limit 1
```

真实处理的单条记录会经历：读取 `Pending`/到期重试记录 → claim → 下载附件或读取链接/摘录 → PDF/Office 解析或中文 OCR → DeepSeek 结构化分析 → typed `record-upsert` 写回 → typed `record-get` 读回确认 → 清理临时文件。图片路径会在**一次** DeepSeek 请求中同时获得整理正文和六字段分析；Tesseract 原始 OCR 仅用于哈希、字符数和 1500 字阈值。原始 OCR 不写入公开快照、Git 或日志。

对图片记录，读回时还应确认：原始 OCR 不超过 1500 字才有 `正文`，且该字段是整理正文而非 Tesseract 直接输出；原始 OCR 超过 1500 字时 `正文` 必须为空。整理失败会进入 `Retry waiting` 或 `Failed`，不得以原始 OCR 作为降级公开内容。关闭 `允许 AI 分析` 的图片保持 `AI skipped`，不调用模型且不进入公开站。

运行摘要中的 `completed=1`、`failed=0` 只表示 worker 这一批成功；还应在 Base 中确认目标记录的 `状态=Completed`、`错误信息` 为空、附件仍存在，并检查 `中文摘要`、`关键观点`、`主题标签` 和 `待办/后续研究` 已写入。不要把进程退出码 0 当作唯一验收证据。

如果只想验证附件通道，可使用相对路径做临时下载探针：

```bash
mkdir -p .tmp/attachment-probe
lark-cli base +record-download-attachment \
  --base-token "$LARK_APP_ID" \
  --table-id "$LARK_TABLE_ID" \
  --record-id <record_id> \
  --file-token <file_token> \
  --output .tmp/attachment-probe/input.bin \
  --overwrite --format json --as user
file .tmp/attachment-probe/input.bin
```

探针只用于诊断，确认后应删除 `.tmp/attachment-probe`，不要把下载文件提交到 Git。

#### 6) 公开知识站发布

公开发布只读取 Base 的真实字段结构和记录，不参与 claim、AI 分析或 Base 写回。只有 `状态=Completed` 且 `公开展示` 的精确值为布尔 `true` 的记录会进入快照；缺少 `公开展示` 字段、候选记录缺少标题/摘要/时间或构建隐私扫描失败时，整次发布失败并保留最近一次成功状态。

注意：当前飞书 Base API 会拒绝 checkbox 字段的 `default_value=true`（错误 `800010701`）。创建字段后必须在飞书界面或其他受支持的配置路径中确认新记录默认勾选；在确认前，旧记录和新记录都按未公开处理，不能为了验证流程而批量勾选真实记录。

```bash
# 只读取、过滤和校验，不构建、不部署、不写发布状态
uv run knowledge-worker --publish-site --dry-run

# 单独执行一次真实构建和 Vercel 生产部署
uv run knowledge-worker --publish-site

# 正常处理一批记录，但跳过发布
uv run knowledge-worker --once --skip-publish
```

正常 `--once` 在批处理成功（即使本批为空）后会自动发布，除非显式指定 `--skip-publish`。`--once` 与 `--publish-site` 互斥。批处理/配置错误返回 1；批处理成功但公开导出、构建或部署失败返回 2。内容哈希未变化时跳过构建和部署。

#### 发布的具体流程

发布不是把整个 Base 直接暴露给 Vercel，而是经过一条脱敏链路：

```text
飞书 Base
  → 只筛选 状态=Completed 且 公开展示=true
  → 字段白名单与 URL/隐私校验
  → 生成 web/data/public-snapshot.json
  → Astro 构建 web/dist/
  → 隐私扫描构建产物
  → Vercel 部署
```

有两种发布方式：

1. **直接部署**：`knowledge-worker --publish-site` 会读取 Base、生成快照、构建 `web/` 并直接调用 Vercel CLI 生产部署；适合已经确认配置且需要立即发布。
2. **GitHub 驱动部署**：`scripts/publish-public-snapshot.sh` 只生成公开快照、运行测试和构建，然后提交 `web/data/public-snapshot.json` 并推送当前分支；Vercel 监听 GitHub 的 `main` 分支后自动构建。功能分支上的推送通常只产生预览，不会更新生产站，生产发布必须合并到 `main`。

推荐的生产发布顺序：

```bash
# 在待发布分支先做只读检查
uv run --all-extras knowledge-worker --publish-site --dry-run

# 确认 public_records、changed 和字段校验结果
# 合并到 main 后，再由 main 触发生产发布
git switch main
git pull --ff-only origin main
./scripts/publish-public-snapshot.sh
```

发布完成后检查：

- `web/data/public-snapshot.json` 的内容哈希是否变化；
- Vercel 构建是否成功；
- 站点匿名访问是否正常；
- 公开页面中没有摘录、附件、Base 记录 ID、错误信息或凭据。

如果 `changed=false`，说明公开内容没有变化，不会产生新的快照提交，也不需要重复部署。

站点源码位于 `web/`，本地使用 fixture 构建可执行：

```bash
KNOWLEDGE_SITE_DATA_FILE="$PWD/web/tests/fixtures/snapshot.json" pnpm --dir web test
```

#### 7) GitHub 快照发布（推荐）

当 Vercel 项目已连接 GitHub 后，使用仓库脚本同步 Base 的公开数据。脚本只保存公开字段白名单生成的快照，不保存原始摘录、附件、记录 ID 或凭据。

```bash
set -a; source .env; set +a

# 读取 Base、构建并检查，但不提交或推送
./scripts/publish-public-snapshot.sh --dry-run

# 读取 Base、构建、提交快照并推送当前分支
./scripts/publish-public-snapshot.sh
```

只有 `content_hash` 变化时才会产生提交。脚本拒绝 detached HEAD，并使用普通 `git push origin <current-branch>`，不会强制覆盖远程历史。Vercel 项目应将 `web/` 设为 Root Directory，并将生产分支设为 GitHub 仓库的 `main`。

---

### 6.4 部署为定时任务 (Linux Cron / Systemd Timer)

#### 方式 A：Systemd User Service（推荐）

1. 创建用户级 service 目录：
   ```bash
   mkdir -p ~/.config/systemd/user/
   ```

2. 复制示例服务配置：
   ```bash
   cp systemd/knowledge-worker.service.example ~/.config/systemd/user/knowledge-worker.service
   ```

3. 重新加载系统配置并启动服务：
   ```bash
   systemctl --user daemon-reload
   systemctl --user start knowledge-worker.service
   ```

4. 配置 Systemd Timer 每 5 分钟自动执行一次：
   创建文件 `~/.config/systemd/user/knowledge-worker.timer`：
   ```ini
   [Unit]
   Description=Run Knowledge Worker Every 5 Minutes

   [Timer]
   OnCalendar=*:0/5
   Persistent=true

   [Install]
   WantedBy=timers.target
   ```
   启用定时器：
   ```bash
   systemctl --user enable --now knowledge-worker.timer
   ```

#### 方式 B：Linux Crontab

在终端运行 `crontab -e`，添加如下配置（每 5 分钟运行一次）：

```cron
*/5 * * * * /home/escape/Code/everywhere/scripts/knowledge-worker-once.sh --batch-limit 20 >> /tmp/knowledge-worker.log 2>&1
```

---

## 7. 常见问题排查与维护

### 7.1 记录一直处于 `Needs input` 状态？
- **原因**：该记录的 `文本摘录`、`附件` 和 `原始链接` 全部为空，或者附件链接已失效。
- **解决**：在飞书表格中补充至少一项有效输入，然后将 `状态` 改回 `Pending`，Worker 会在下一次运行中自动重新处理。

### 7.2 记录处于 `Retry waiting` 状态？
- **原因**：提取网页超时或 DeepSeek API 发生临时限流/网络波动。
- **解决**：检查 `下次重试时间` 字段。到了指定时间后 Worker 会自动重试（退避策略：5分钟 -> 30分钟 -> 2小时）。若需立即重试，可人工清空 `下次重试时间` 并将 `状态` 设为 `Pending`。

### 7.3 `lark-cli` 报错 `lark-cli command failed`？
- **原因**：`LARK_APP_TOKEN` 或 `LARK_APP_ID` 配置错误，或者 `lark-cli` 本地登录态过期。
- **解决**：检查 `.env` 中的凭据配置，并用 `lark-cli base +record-list --base-token YOUR_APP_ID --table-id YOUR_TABLE_ID --format json --as user` 验证通道联通性。

### 7.4 公开站发布失败？

- 先执行 `uv run knowledge-worker --publish-site --dry-run`，确认 `public_records` 和 `changed`，此模式不会构建、部署或写状态。
- 若提示字段缺失，确认 Base 中存在名称完全匹配的 `公开展示` 复选框；旧记录的空值不会默认公开。
- 若构建或隐私扫描失败，线上旧版本不会被覆盖；修复字段或站点代码后重新执行 `--publish-site`。
- 若仅需重试部署，使用显式 `--publish-site`，不要通过修改队列记录来触发发布。
