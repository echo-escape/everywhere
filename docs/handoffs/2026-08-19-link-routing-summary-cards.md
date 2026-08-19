# 链接分类与摘要卡片迭代交接

## 目标

按来源类型处理链接：X / 微信内容继续沿用现有采集行为；GitHub 链接生成项目摘要；其他网站链接生成网站摘要。GitHub 和普通网站只把页面信息作为**摘要依据**临时读取，不把抓取内容作为**正文保留**。

## 开始前

1. 阅读根目录 `CONTEXT.md`、当前 PRD 和 `docs/CODEX_HANDOFF.md`。
2. 检查当前分支、`git status`、实际 diff、相关实现与测试；以代码现状为准并保留所有已有未提交文件。
3. 本项目使用 Matt Skills，不使用 Superpowers。先用 Matt `domain-modeling` / `codebase-design` 收紧模型与接口，再用 Matt `tdd` 按 vertical slice 执行 red → green。
4. 本迭代只处理链接路由与摘要保留策略；不要顺手修改 OCR 整理正文功能。

## 已批准的产品规则

### X 与微信公众号

- 保持当前已经可用的采集行为，不因新增路由而退化。
- 仍作为内容型链接处理，正文保留继续遵守现有 1500 字规则。
- 必须为现有 X / 微信路径补回归保护，但不要借本迭代重写其抓取器。

### GitHub

- 任意 `github.com/{owner}/{repo}/...` 链接都按仓库项目处理，并归一到 `{owner}/{repo}`；仓库内的文件、commit、issue、PR 等子路径不单独总结。
- 为准确摘要，可以临时读取仓库元数据和 README；默认不遍历源码、issue、PR 或完整目录树。
- 生成项目卡片，至少表达：项目用途、核心能力、技术栈或实现线索、适用场景、用户提交的原始链接。
- 抓取到的 README、页面文本和元数据不写入 `正文`，内容模式固定为 `summary_only`。
- GitHub 用户页、组织页或其他不能解析为仓库的 URL 不得伪装成项目；应进入普通网站路径或明确的输入不足状态。

### 其他网站

- 为准确摘要，可以临时读取页面标题、描述和必要的有限正文作为摘要依据。
- 生成网站卡片，至少表达：网站是什么、主要服务或内容、适合谁、主要特点、原始链接。
- 页面抓取内容不写入 `正文`，内容模式固定为 `summary_only`。
- 证据不足时应明确局限或进入可重试 / 需要输入状态，不得补写不存在的事实。

### 共同规则

- 短链接和重定向按最终 URL 分类，但知识记录保留用户最初提交的原始链接。
- “不需要正文读取”指不持久保存或公开抓取正文，不是禁止为生成可靠摘要而临时读取来源。
- GitHub 和普通网站即使抓取文本少于 1500 字，也不能变成 `full_text`。
- 私人 Base、公开快照和网页都不得暴露 GitHub README 或普通网站抓取正文；公开白名单规则保持不变。

## 当前代码缺口

- `src/knowledge_worker/extractors.py` 中所有链接都直接进入通用 `_extract_link()`，没有来源分类或规范化。
- 通用路径会读取 HTML 可见文本，并把它作为普通提取文本返回。
- `src/knowledge_worker/retention.py` 没有链接来源策略；链接文本不超过 1500 字时目前可能被保存为 `full_text`。
- 目前没有 GitHub 项目卡片、普通网站卡片或对应的防正文泄露测试。

## 先确认的测试 seam

产品规则已经确认；下面的接口 seam 只是建议。接手对话必须先结合实际代码给出精简 seam，并得到用户确认，之后才能写测试：

1. **分类 seam**：链接分类返回来源类型、用户原始 URL 和跟随重定向后的规范目标；GitHub 仓库链接额外返回 `{owner}/{repo}`。
2. **摘要依据 seam**：来源适配器返回模型所需的有限证据和标题提示；证据是瞬时处理数据，不等同于可保留正文。
3. **保留 seam**：GitHub / 普通网站无条件 `summary_only` 且 `body_text=None`；X / 微信保持现有阈值行为。
4. **处理与导出 seam**：处理器保存原始链接和分析结果，Base 写回与公开快照中都没有 GitHub / 普通网站正文。

测试公开行为和边界，不锁死私有函数名。每个 seam 单独完成 red → green，再进入下一片。

## 相关代码

- `src/knowledge_worker/extractors.py`：当前通用链接抓取。
- `src/knowledge_worker/processor.py`：提取、模型调用、保留与写回编排。
- `src/knowledge_worker/retention.py`：正文保留策略。
- `src/knowledge_worker/deepseek.py`、`src/knowledge_worker/analysis.py`：摘要合同与模型调用。
- `src/knowledge_worker/domain.py`、`src/knowledge_worker/ports.py`：领域类型与端口。
- `src/knowledge_worker/public_site.py`：公开快照和正文防泄露边界。
- `tests/test_extractors.py`、`tests/test_retention.py`、`tests/test_processor.py`、`tests/test_public_site.py`：主要测试位置。

## 建议实施顺序

1. 确认领域名称、链接分类结果和四个测试 seam。
2. 为 URL 分类、重定向与 GitHub 仓库规范化建立最小 red 测试并实现。
3. 增加 GitHub 有限证据读取和项目摘要路径，证明正文不会持久化。
4. 增加普通网站有限证据读取和网站摘要路径，证明正文不会持久化。
5. 为 X / 微信现有行为增加回归覆盖，并保持原路径不变。
6. 覆盖错误、证据不足、非仓库 GitHub URL、重定向和公开快照边界。
7. 仅更新受影响的 README、运维手册、PRD / handoff 合同。

## 完成条件

- GitHub 仓库链接产生项目摘要，普通网站产生网站摘要，X / 微信现有采集不退化。
- GitHub / 普通网站始终为 `summary_only`，Base 和公开快照中 `body_text` 均为空。
- 摘要能追溯到有限来源证据；证据不足时不编造。
- 原始 URL 被保留，重定向后的 URL 仅用于分类与抓取。
- 定向测试、完整 `uv run pytest -q`、`uv run python -m compileall -q src tests` 和 `git diff --check` 全部通过。
- 若做真实验收，只处理用户明确授权的测试记录，并完成 Base 写回后的读取确认；不能只依据退出码报告成功。
- 提交前检查完整 diff 和真实敏感值；除非用户明确要求，否则不提交、不推送、不发布。

## 当前状态

- 产品分类和“摘要依据 / 正文保留”边界已经由用户确认。
- 功能尚未实现，也没有对应测试；新对话不得把本文件当成完成证明。
- 根目录 `CONTEXT.md` 已记录领域术语。
- Matt Skills 位于项目 `.agents/skills/`，锁文件为 `skills-lock.json`。这些文件及本交接文件当前可能未提交，接手时以实际 `git status` 为准。
