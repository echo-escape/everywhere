# Task 6：严格公开快照 schema v2 报告

## Status

完成。公开快照已升级到 schema v2，严格输出 `body_text`、`file_drive_url`、`content_mode`，并拒绝缺失字段、非法内容组合和不安全 Drive URL。

## Implementation / files

- `src/knowledge_worker/public_site.py`
  - schema version 从 1 升级为 2。
  - 要求公开源声明完整 public schema，包括 `内容保留模式`、`正文`、`文件云盘链接`。
  - `PublicKnowledgeItem` 与序列化 payload 增加三个 v2 字段。
  - 新增严格 mode 校验：`full_text` 正文 1..1500 字且无文件 URL；`summary_only` 两者均为 null；`file_link_only` 仅接受 HTTPS、允许域名及 `/file/` 路径。
  - 非法输入统一抛出 `PublicExportError`；只保留 `Completed` 且 `公开展示 is True` 的记录。
- `src/knowledge_worker/site_publisher.py`
  - 同步 dist 隐私扫描白名单，允许 v2 的三个公开字段；否则合法 v2 快照会被发布前扫描错误拒绝。
- `tests/test_public_site.py`
  - 扩展真实字段 schema fixture，覆盖三种合法 mode、非法组合、Drive 域名边界、schema 缺失、私密字段不泄漏。
- `tests/integration/test_public_publish.py`
  - 扩展 v2 fixture，验证 schema_version=2、发布链路过滤 `AI skipped` 等非 Completed 状态。
- `tests/test_export_public_snapshot.py`
  - 扩展 v2 fixture，验证导出快照 schema_version=2。

## RED / GREEN evidence

RED（实现前）：

```text
uv run pytest tests/test_public_site.py tests/integration/test_public_publish.py tests/test_export_public_snapshot.py -q
26 failed, 16 passed
```

GREEN（实现后）：

```text
uv run pytest tests/test_public_site.py tests/integration/test_public_publish.py tests/test_export_public_snapshot.py -q
42 passed in 0.05s
```

## Full Python suite

```text
uv run pytest -q
397 passed in 0.26s
```

## Self-review / concerns

- 已检查 `git diff --check`，无空白错误；公开序列化只生成固定白名单字段，不包含原始摘录、附件、token、临时 URL 或错误信息。
- Drive URL 校验拒绝非 HTTPS、非允许域名、带端口或凭据、非 `/file/` 路径；允许三个根域及其子域。
- 未使用实时 Feishu 访问。
- 既有 `原始链接` 的无效值告警并省略行为保持不变；本任务新增的内容保留字段不做静默清洗，非法组合直接失败。
