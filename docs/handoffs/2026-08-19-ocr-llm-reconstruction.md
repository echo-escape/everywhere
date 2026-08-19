# OCR 整理正文迭代交接

## 目标

为图片输入增加 LLM 保真文本重建：Tesseract 继续产生原始 OCR 文本，DeepSeek 在一次请求中同时返回整理正文和现有六字段 AI 分析结果。图片短正文保存并展示整理正文，不再直接展示原始 OCR 文本。

## 开始前

1. 阅读根目录 `CONTEXT.md`、最新相关 PRD `docs/superpowers/specs/2026-08-18-内容保留与AI标题-PRD.md` 和 `docs/CODEX_HANDOFF.md`。
2. 检查 `git status`、当前分支、实际 diff 和相关测试；保留所有已有未提交文件。
3. 本项目使用 Matt Skills，不使用 Superpowers。实现采用 Matt `tdd`，逐个 vertical slice 执行 red → green；不要在实现阶段做顺手重构。

## 已批准的领域规则

- **原始 OCR 文本**是 Tesseract 的直接输出，是内容哈希、提取字符数和 1500 字隐私边界的依据。
- **整理正文**是 LLM 对原始 OCR 文本的保真重建。允许恢复段落、标题、列表、换行、空格，并修复非常明显的 OCR 错误。
- 整理正文不得总结、翻译、改写、补写或猜测。无法确认的内容保留原状或标记 `[无法辨认]`。
- **AI 分析结果**仍包括标题、摘要、关键观点、主题标签、后续研究和局限性说明，与整理正文是不同概念。
- 原始 OCR 不超过 1500 字时，`正文` 保存整理正文；原始 OCR 超过 1500 字时，即使整理后变短，也只保留摘要。
- LLM 整理失败时沿用模型失败的重试/失败状态，不以 `Completed` 公开原始 OCR 作为降级结果。
- 用户关闭 AI 时保持 `AI skipped`，不调用 LLM，也不进入公开站。
- 原图继续保留在私人 Base 附件中；原始 OCR 不进入公开快照、Git 或日志。
- 图片整理和六字段分析必须合并为一次模型请求，不能把调用次数翻倍。
- 升级分析结构版本，使相同原图能按新合同重新处理。

## 已确认的测试 seam

1. **模型 seam**：`analyze_ocr(raw_text)` 返回整理正文和 AI 分析结果；严格校验 JSON 合同，并验证一次模型请求。
2. **内容保留 seam**：原始 OCR 长度决定 `full_text` / `summary_only`；只有短内容使用整理正文作为 `body_text`。
3. **处理流程 seam**：`process_record()` 对图片保存整理正文，内容哈希和提取字符数仍来自原始 OCR；整理失败进入重试。

现有 Tesseract、普通文本/PDF 提取和公开站读取 `正文` 的接口保持不变。优先通过上述 seam 验证行为，不测试私有实现细节。

## 建议接口形状

- 保持现有 `ModelClient.analyze(text) -> AnalysisResult` 处理非图片内容。
- 为图片增加 `analyze_ocr(raw_text) -> OcrProcessingResult`。
- `OcrProcessingResult` 聚合 `reconstructed_text` 与 `AnalysisResult`，不要把整理正文伪装成 AI 分析字段。
- `DeepSeekClient` 和测试 fake adapter 实现同一接口；处理器只依赖接口。

接口形状是建议而非既成代码。若实际代码表明更小、更深的接口更合适，可以调整，但必须保持三个已确认 seam 和领域规则。

## 相关代码

- `src/knowledge_worker/extractors.py`：Tesseract 原始 OCR。
- `src/knowledge_worker/processor.py`：提取、保留、模型调用和写回编排。
- `src/knowledge_worker/deepseek.py`：DeepSeek JSON 合同和适配器。
- `src/knowledge_worker/analysis.py`：分块分析。
- `src/knowledge_worker/ports.py`：模型接口。
- `src/knowledge_worker/domain.py`：不可变领域结果。
- `src/knowledge_worker/retention.py`：1500 字正文保留决策。
- `tests/test_deepseek.py`、`tests/test_processor.py`、`tests/test_retention.py`：主要测试位置。

## 实施顺序

每个步骤单独完成 red → green，再进入下一步：

1. 定义并严格解析 OCR 整理结果合同。
2. 让 DeepSeek 图片路径在一次请求中返回整理正文和六字段分析。
3. 让正文保留决策使用原始 OCR 长度和整理正文。
4. 将图片处理器接入新接口，保持非图片路径不变。
5. 覆盖失败、AI 关闭、长 OCR、幂等重处理和不泄露原文的情况。
6. 更新 `.env.example`、README、运维手册和 handoff 中受影响的合同；仅记录必要的新配置或行为。

## 完成条件

- 新测试能在实现前因缺失行为而失败，并在实现后通过。
- 图片路径只发起一次 DeepSeek 请求。
- 短图片保存整理正文；长图片没有 `body_text`。
- 哈希、提取字符数和阈值判断仍基于原始 OCR。
- 非图片行为和公开白名单保持不变。
- 运行相关定向测试及完整 `uv run pytest -q`、`uv run python -m compileall -q src tests`、`git diff --check`。
- 若执行真实验收，只使用一条明确授权的图片记录，完成后按 Base 读回确认，不依据进程退出码推断成功。
- 在提交前检查完整 diff 和真实敏感值；明确报告是否提交、是否推送、是否做过真实账号验收。

## 当前状态

- 产品边界和三个测试 seam 已由用户确认。
- 尚未编写功能测试或实现代码。
- 根目录新增 `CONTEXT.md`，记录已批准术语。
- Matt Skills 位于项目 `.agents/skills/`，锁文件为 `skills-lock.json`；这些文件目前与本次交接文件一起处于未提交状态，接手时以实际 `git status` 为准。
