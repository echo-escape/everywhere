# V1 普通文件附件可见性实施报告

日期：2026-08-19
分支：`codex/v1.2-content-retention`
范围：仅离线测试与代码/文档修改；未调用真实飞书写入、worker、push 或 deploy。

## 状态

已完成 V1 普通文件保留边界：

- 非图片 attachment 的 retention policy 为 `summary_only`，`requires_drive_link=False`。
- processor 仍可临时下载/解析文件并调用 AI，但最终记录写入 AI 标题、摘要和结构化分析，`body_text=None`、`file_drive_url=None`、`content_mode=summary_only`。
- 原始 Base `attachment` 对象保持不变；注入会失败的 archive 在有/无 `LARK_DRIVE_BASE_URL` 时均未被调用。
- Lark public adapter 在构造 `PublicSourceRecord` 前只投影 `_REQUIRED_PUBLIC_FIELDS`；真实 Base 的 `附件`、文本摘录和备注不会进入 public exporter，strict `public_site` 对 direct fake source 的未知字段拒绝仍保留。
- `KnowledgeRecord` 保留 primary `attachment` 并新增冻结的 `attachments` tuple；parse/serialize roundtrip 保留全部有效附件，首项作为处理 primary，旧的单附件构造自动归一化。
- `ContentMode.FILE_LINK_ONLY`、`FileArchive`、`LarkDriveArchive` 和合法 V2 public schema/渲染兼容测试保留。
- `LarkDriveArchive` 的 V2 路径不再把 Base attachment `file_token` 直拼为 URL；没有既有合法 Drive URL 时统一要求真实 upload runner，并使用上传响应 token。
- public snapshot/export/website 对 V1 summary-only 文件不渲染文件链接或 Base 附件字段；V2 合法 `file_link_only` 链接渲染仍保留。
- PRD、README、操作手册已明确：V2 必须真实上传并使用上传返回 token/真实链接，禁止复用 Base attachment token 拼接 `/file/{token}`。

## TDD 证据

RED：

```text
uv run pytest -q tests/test_retention.py::test_regular_attachment_is_summary_only_without_drive_archive tests/test_processor.py::test_regular_file_is_summary_only_and_never_calls_archive
3 failed
```

失败原因分别是旧策略返回 `FILE_LINK_ONLY`，以及 processor 因旧 archive 约束进入 `Failed`。

GREEN：

```text
uv run pytest -q tests/test_retention.py::test_regular_attachment_is_summary_only_without_drive_archive tests/test_processor.py::test_regular_file_is_summary_only_and_never_calls_archive
3 passed
```

## Fix round：幂等迁移与 serializer 回归（2026-08-19）

本轮先按 TDD 写回归测试并确认 RED：

```text
uv run pytest -q tests/test_processor.py::test_duplicate_old_file_link_record_is_migrated_to_v1_summary_only tests/test_processor.py::test_duplicate_v1_summary_only_file_still_short_circuits tests/test_lark_cli.py::test_serialize_record_writes_and_clears_v12_managed_fields
F..
```

失败点是旧的 `FILE_LINK_ONLY` 文件记录在相同 hash/schema 下被 duplicate 短路，未清理旧 `file_drive_url`。随后采用最小修复：duplicate 短路新增 V1 retention 字段一致性条件；旧文件记录会重处理并迁移为 `summary_only`，已符合 V1 的 summary-only duplicate 仍安全短路。GREEN：

```text
uv run pytest -q tests/test_processor.py::test_duplicate_old_file_link_record_is_migrated_to_v1_summary_only tests/test_processor.py::test_duplicate_v1_summary_only_file_still_short_circuits tests/test_lark_cli.py::test_serialize_record_writes_and_clears_v12_managed_fields
3 passed
```

serializer 回归测试通过实际 `_serialize_record_fields()` 断言：普通文件写回保留原 Base 附件 payload，`正文=None`、`文件云盘链接=None`、`内容保留模式=summary_only`。本轮同时同步 PRD 和旧实施计划 Task 5/6/7/8，明确 V1 Base-only attachment 与 V2 真实 Drive upload 边界。

## 最后 fix round：附件 retention 幂等门禁（2026-08-19）

先补充同 hash/schema、`file_drive_url=None`、`content_mode=None` 的 PDF/image 完成附件回归测试并确认 RED：

```text
uv run pytest -q tests/test_processor.py::test_attachment_without_content_mode_is_not_duplicate_short_circuited tests/test_processor.py::test_duplicate_old_file_link_record_is_migrated_to_v1_summary_only
FF.  (2 failed, 1 passed)
```

最小修复后，attachment 只有在 `file_drive_url is None`、`content_mode == decision.mode`、`body_text == decision.body_text` 三项均满足时才允许 duplicate 短路；因此 PDF 最终写回 `summary_only`/空正文，image 按 decision 写回 `full_text`/正文。非 attachment 仍保留历史 `content_mode=None` 幂等兼容。回归 GREEN：

```text
uv run pytest -q tests/test_processor.py::test_attachment_without_content_mode_is_not_duplicate_short_circuited tests/test_processor.py::test_duplicate_old_file_link_record_is_migrated_to_v1_summary_only tests/test_processor.py::test_duplicate_v1_summary_only_file_still_short_circuits tests/test_processor.py::test_same_content_and_schema_is_idempotent
5 passed
```

实施计划的四类输入验收已同步为 V1 Base 原附件、AI 标题/摘要/结构化分析且正文和 Drive URL 为空，V2 才验证真实 Drive 上传链接。

## Whole-branch review fix：public projection 与多附件保留（2026-08-19）

先补测试并确认 RED：

```text
uv run pytest -q tests/test_public_lark_source.py::test_iter_public_source_records_projects_private_attachment_fields tests/test_lark_cli.py::test_parse_and_serialize_preserve_all_attachments_with_first_as_primary tests/test_domain.py::test_manual_attachment_is_normalized_as_primary_attachment_tuple
FFF
```

失败分别覆盖了 public adapter 泄漏私有字段、`KnowledgeRecord` 缺失 `attachments`，以及多附件 parse/serialize 丢失后项。GREEN 后将回归断言合并到既有 adapter/domain 测试，避免无意义增加测试计数；受影响 focused suite 为 `130 passed`。direct `FakePublicSource` 的未知字段拒绝测试继续通过。

## Follow-up fix：单附件兼容与 primary 规范化（2026-08-19）

本轮先补单 Mapping、invalid-first 和显式字段不一致测试并确认 RED：

```text
uv run pytest -q tests/test_lark_cli.py::test_parse_record_maps_attachment_fields_to_attachment_ref tests/test_domain.py::test_attachment_and_link_are_selected_as_references_not_full_text
FF
```

GREEN 后，`_parse_attachments` 同时支持单个 Mapping 和 list，并过滤无效项；`KnowledgeRecord.__post_init__` 过滤无效 `AttachmentRef`，始终从规范化集合首项派生 primary，显式 primary 不再覆盖集合首项。无有效集合但显式附件有效时仍自动归一化为单元素 tuple。定向回归：`3 passed`。

## 主要变更

- `src/knowledge_worker/retention.py`
- `src/knowledge_worker/processor.py`
- `tests/test_retention.py`
- `tests/test_processor.py`
- `tests/test_public_site.py`
- `tests/test_export_public_snapshot.py`
- `web/tests/fixtures/snapshot.json`
- `web/tests/build-site.mjs`
- `docs/superpowers/specs/2026-08-18-内容保留与AI标题-PRD.md`
- `README.md`
- `docs/OPERATIONS_MANUAL.md`

## 验证记录

- 基线 Python：`431 passed`。
- retention + processor：`46 passed`。
- retention + processor + LarkDrive + public/export：`116 passed`。
- Python 全量：`438 passed`。
- public site + export：`51 passed`。
- web `pnpm test`：通过，含 fixture 和默认快照 Astro build。
- web `pnpm build`：通过。
- `uv run python -m compileall -q src tests`：通过。
- `uv lock --check`：通过。
- `git diff --check`：通过。

## Concerns

- 当前环境 Python 为 3.14；项目声明支持 Python 3.11+，未在其他 Python 小版本做矩阵验证。
- V2 Drive adapter 仍是 provisional，真实上传/权限/返回 token 未在本任务验证。
- public schema 为兼容 V2 仍包含 `file_drive_url` 字段，但 V1 普通文件值必须为 `null`，网站不渲染该字段。
