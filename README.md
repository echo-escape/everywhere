# Knowledge Worker

个人知识收集 worker 的 Python 包和测试基础。Python 环境、依赖和测试统一由
`uv` 管理；未来如果增加 Node.js 工具，统一使用 `pnpm`，本项目当前不需要
Node.js 包。

## 安装与测试

要求 Python 3.11 或更高版本。安装项目及默认开发依赖：

```bash
uv sync
```

运行测试：

```bash
uv run pytest
```

可选解析依赖可以按需安装：

```bash
uv sync --extra documents
uv sync --extra ocr
```

先复制配置模板，再编辑本地 `.env` 文件；不要直接修改 `.env.example`：

```bash
cp .env.example .env
# 编辑 .env，不要直接修改 .env.example
```

后续 CLI 任务完成并接入完整 worker 处理流程后，单次运行命令为：

```bash
knowledge-worker --once
```

当前任务提供 CLI 的包级 bootstrap，可用以下命令检查入口：

```bash
knowledge-worker --help
knowledge-worker --version
```

在后续 CLI 任务完成前，`--once` 仅是产品要求中的目标运行方式，不是当前
bootstrap 可执行的处理命令；当前 CLI 只提供包级的 `--help` 和 `--version`。

## 配置与安全

不要把真实密钥提交到仓库，也不要在日志中输出 `LARK_APP_TOKEN`、
`DEEPSEEK_API_KEY` 或完整原文。密钥只应通过本地环境变量或操作系统密钥链提供。

## Base 字段

主表建议使用以下字段名，字段名需与适配器映射保持一致：

| 分组 | 字段名 |
| --- | --- |
| 标识 | 资料标题 |
| 输入 | 原始链接、附件、文本摘录、来源、备注 |
| 同意 | 允许 AI 分析 |
| 系统 | 收集时间 |
| 队列 | 状态、重试次数、下次重试时间、运行 ID、锁定时间、错误信息 |
| 提取 | 内容哈希、内容类型、提取字符数 |
| 结果 | 中文摘要、关键观点、主题标签、待办/后续研究、分析时间、分析结构版本 |

表单提交时，`原始链接`、`附件`、`文本摘录` 至少填写一项；`资料标题` 由
worker 根据来源生成，不要求用户填写。
