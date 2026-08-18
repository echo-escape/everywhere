# GitHub → Vercel 公开知识快照发布设计

## 目标

将飞书多维表格中的公开记录同步为仓库内的安全静态快照；每次快照发生变化时提交并推送到 GitHub，由连接的 Vercel 项目自动构建和发布。

## 当前问题

当前公开站构建依赖临时环境变量 `KNOWLEDGE_SITE_DATA_FILE`，worker 直接调用 Vercel CLI 部署。飞书 Base 的公开状态变化不会自动触发部署，因此 Base 已勾选公开时，网站仍可能保留旧快照。

## 设计

### 数据流

```text
Lark Base
  → LarkCliRepository
  → build_public_snapshot()
  → web/data/public-snapshot.json
  → git commit + git push
  → Vercel Git integration
  → Astro static build
```

### 快照合同

- 快照路径固定为 `web/data/public-snapshot.json`，位于 `web/public/` 之外，不会作为原始静态文件直接复制到网站。
- 只允许现有 `public_site.py` 定义的公开字段：标题、来源、发布时间、摘要、关键观点、主题标签、后续研究、局限性说明和合法的原始 URL。
- 不写入 Base record ID、摘录、附件、备注、错误、锁信息、凭据或内部字段。
- 使用现有确定性 `content_hash` 判断内容是否变化；内容未变化时不改文件、不提交、不推送。
- `generated_at` 只在内容变化时更新，避免重复运行制造无意义提交。

### 本地发布命令

新增 `scripts/publish-public-snapshot.sh`：

1. 定位仓库根目录并加载 `.env`。
2. 通过现有 Lark CLI adapter 读取 Base 并生成快照。
3. 执行 Python 和 Astro 定向检查。
4. 只有快照变化时才提交 `web/data/public-snapshot.json`。
5. 将当前分支推送到其对应的 GitHub remote；不强制覆盖远程历史。

脚本不会提交 `.env`、`web/dist/` 或临时文件。

### Astro 构建

`web/src/data.ts` 保留 `KNOWLEDGE_SITE_DATA_FILE` 覆盖能力，用于测试和临时构建；未设置时默认读取 `web/data/public-snapshot.json`。这样 Vercel Git 构建不需要访问飞书，也不需要 Lark 或 Vercel secret。

### GitHub 与 Vercel

- GitHub remote 使用 `git@github.com:echo-escape/everywhere.git`。
- 当前实现分支整理为 `main` 并推送。
- Vercel 项目根目录使用 `web/`，构建命令为 `pnpm build`。
- Vercel 生产分支使用 `main`；其余分支作为预览部署。
- Vercel 的生产域名通过 `SITE_PUBLIC_URL` 配置，必须与实际绑定域名一致。

## 安全与失败策略

- GitHub 中只保存已过滤的公开快照，不保存任何 Base 原始导出或凭据。
- 快照字段结构和构建产物继续使用现有 schema 校验与隐私扫描。
- Lark 读取失败、快照校验失败、测试失败或 Git push 失败时，脚本立即退出，不提交半成品。
- Vercel 构建失败时，Vercel 保留上一版成功部署；本地脚本不删除上一版快照。

## 验收标准

1. 空快照和多条公开记录都能通过 Astro 构建。
2. 非公开、非 Completed 记录不会出现在快照中。
3. 私有字段不会出现在快照或 `web/dist/`。
4. 内容未变化时重复执行不会产生 Git diff。
5. 内容变化时生成一个可审查的快照提交。
6. 推送 `main` 后 Vercel 能从 GitHub 构建并生成生产部署。
