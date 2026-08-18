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

单次运行处理一批到期记录并退出。真实环境需要先配置 `.env` 中的
`LARK_APP_ID`、`LARK_APP_TOKEN`、`LARK_TABLE_ID` 和 `DEEPSEEK_API_KEY`：

```bash
uv run python -m knowledge_worker.cli --once
# 或：
uv run knowledge-worker --once
```

限制批次大小：

```bash
uv run python -m knowledge_worker.cli --once --batch-limit 10
```

只读取并统计到期批次，不 claim、不调用模型、不写回 Base：

```bash
uv run python -m knowledge_worker.cli --once --dry-run
```

也可以使用仓库内的可执行包装脚本；它会从脚本位置定位仓库根目录，并把额外
参数传给 CLI：

```bash
./scripts/knowledge-worker-once.sh
./scripts/knowledge-worker-once.sh --dry-run --batch-limit 10
```

查看入口帮助和版本：

```bash
uv run python -m knowledge_worker.cli --help
uv run python -m knowledge_worker.cli --version
```

## Lark CLI 适配器（Task 7）

当前仓库新增了一个临时的 `LarkCliRepository` 适配器，负责把 Base 记录映射到
`KnowledgeRecord`，并把队列字段写回飞书；`--once` 负责调用它和 processor 完成
单次批处理。适配器仍是 provisional，生产使用前要用本机 `lark-cli --help` 核对
命令和权限。

适配器使用的敏感环境变量是这两个；另外还需要显式提供非敏感的
`LARK_APP_ID`：

- `LARK_APP_TOKEN`：Base app token。只通过环境变量注入给 `lark-cli`，不会作为命令行参数传递。
- `LARK_TABLE_ID`：目标数据表 ID。

构造适配器时还必须显式提供非敏感的 `app_id` 配置；它是 API 路径中的应用标识，
不能从 `LARK_APP_TOKEN` 推导或替代。调用方应在进程环境中设置 `LARK_APP_TOKEN`，
由 runner 将其传给子进程；不要把 token 写入路径、payload、日志或错误信息。

`lark-cli` 本身可能还需要你先完成自己的本地登录或其他认证配置；这属于
`lark-cli` 运行前提，不由本仓库注入。

已安装 `lark-cli` 的顶层帮助目前只明确展示了通用形式：

```bash
lark-cli api GET /path [--params <json>] [--data <json>]
```

它没有声明 stdin JSON 协议，所以当前适配器把下面这组命令映射当作“已记录的临时契约”：

- 拉取待处理记录：

  ```bash
  lark-cli api GET /open-apis/bitable/v1/apps/app_xxx/tables/tbl_xxx/records --params '{"page_size":20}'
  ```

- 更新或 claim 单条记录：

  ```bash
  lark-cli api PATCH /open-apis/bitable/v1/apps/app_xxx/tables/tbl_xxx/records/rec_xxx --data '{"fields":{"状态":"Processing","运行 ID":"run_1","锁定时间":"2026-08-17T12:00:00Z"}}'
  ```

  其中 `app_xxx` 是显式配置的非敏感 `app_id`，`tbl_xxx` 是目标表 ID；这些路径
  不包含 `LARK_APP_TOKEN`。

- 下载附件（优先使用 `file_token`，否则退回记录里的 `download_url` 路径）：

  ```bash
  lark-cli api GET /open-apis/drive/v1/medias/file_tok_xxx/download
  ```

在生产使用前，请先用本机的 `lark-cli --help` / `lark-cli api --help` 再核对一次命令和参数形态；当前实现只是把已知帮助输出与任务要求隔离在一个可替换的适配层里，不应宣称为生产就绪。

适配器目前约定并防御性解析以下 JSON 形状：

- 列表响应：

  ```json
  {
    "items": [
      {
        "record_id": "rec_1",
        "fields": {
          "资料标题": "Sample",
          "状态": "Pending",
          "文本摘录": "copy"
        }
      }
    ]
  }
  ```

  也接受 `{"data":{"items":[...]}}` 或 `{"data":{"records":[...]}}`。

- 单条更新响应：

  ```json
  {
    "record": {
      "record_id": "rec_1",
      "fields": {
        "状态": "Processing"
      }
    }
  }
  ```

  也接受 `{"data":{"record":{...}}}`。

- 附件下载响应：

  ```json
  {
    "content": "base64-encoded-bytes"
  }
  ```

  也接受 `{"data":{"content":"..."}}`。

`parse_record()` 读取的单条记录 JSON 至少应包含：

```json
{
  "record_id": "rec_1",
  "fields": {
    "资料标题": "Sample",
    "原始链接": "https://example.com",
    "附件": [
      {
        "name": "notes.pdf",
        "url": "https://files.example/notes.pdf",
        "type": "application/pdf",
        "file_token": "file_tok_1",
        "size": 1234
      }
    ],
    "文本摘录": "copy",
    "来源": "Web",
    "备注": "note",
    "允许 AI 分析": true,
    "收集时间": "2026-08-17T10:00:00Z",
    "状态": "Pending",
    "重试次数": 0,
    "下次重试时间": "2026-08-17T10:05:00Z",
    "运行 ID": "run_1",
    "锁定时间": "2026-08-17T10:06:00Z",
    "错误信息": "bounded redacted message",
    "内容哈希": "sha256:...",
    "内容类型": "text/html",
    "提取字符数": 1200,
    "分析时间": "2026-08-17T10:07:00Z",
    "分析结构版本": "v1",
    "中文摘要": "摘要",
    "关键观点": ["观点 1"],
    "主题标签": ["标签 1"],
    "待办/后续研究": ["跟进 1"],
    "局限性说明": "局限"
  }
}
```

解析逻辑是防御性的：未知状态会保留原始字符串；坏时间、坏整数、坏列表和无效附件会被安全忽略；适配器不会主动记录原始 payload、token 或全文内容。

## 配置与安全

不要把真实密钥提交到仓库，也不要在日志中输出 `LARK_APP_TOKEN`、
`DEEPSEEK_API_KEY` 或完整原文。密钥只应通过本地环境变量或操作系统密钥链提供。

## Base 字段与队列规则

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

状态值固定为：

| 状态 | 含义 |
| --- | --- |
| `Pending` | 新记录或人工重新入队，等待处理 |
| `Processing` | 已被某次运行 claim，正在处理 |
| `Retry waiting` | 临时错误，等待 `下次重试时间` 到期 |
| `Completed` | 已完成提取和 AI 分析 |
| `AI skipped` | 已完成提取，但关闭了 AI 分析 |
| `Needs input` | 缺少输入、输入为空或类型不支持，需要人工补充 |
| `Failed` | 永久错误，或重试次数达到上限 |

输入选择优先级是：非空 `文本摘录`，其次是有效 `附件`，最后是非空
`原始链接`。因此三项同时存在时不会访问附件或链接；三项都为空会直接进入
`Needs input`，不会调用外部服务。

人工修复记录后可重新入队：补全至少一个输入，将 `状态` 改回 `Pending`，并清空
`错误信息`、`下次重试时间`、`运行 ID` 和 `锁定时间`。worker 会重新计算内容哈希；
同一记录、内容哈希和分析结构版本都未变化且已经 `Completed` 时会跳过重复分析。

如果进程在 `Processing` 状态中退出，下一次运行会在锁定时间超过
`WORKER_STALE_LOCK_MINUTES`（默认 30 分钟）后回收过期锁并重新处理；活动锁不会被
抢占。`Retry waiting` 只会在 `下次重试时间` 到期后进入批次。

## 可选依赖与自动运行

PDF、DOCX、XLSX 解析依赖：

```bash
uv sync --extra documents
```

图片 OCR 还需要 Python 的 Pillow/pytesseract 和系统中的 Tesseract：

```bash
uv sync --extra ocr
```

仓库提供了不含密钥的 systemd oneshot 示例：
`systemd/knowledge-worker.service.example`。复制到用户 service 目录后，确认
`EnvironmentFile` 指向用户拥有的 `.env`，再按需要手动启动或由外部 timer 调用：

```bash
systemctl --user daemon-reload
systemctl --user start knowledge-worker.service
```

## Fake adapter 冒烟测试

集成测试使用内存 fake repository、fake model 和固定时钟，不访问真实网络，覆盖文本
输入完成、关闭 AI、缺少输入、可重试错误、永久错误和 dry-run 不变更：

```bash
uv run pytest tests/integration/test_end_to_end.py -q
```
