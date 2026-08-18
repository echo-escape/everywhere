# Public Knowledge Site Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the V1.1 public static knowledge site without changing the existing private worker semantics.

**Architecture:** Keep Base as the only business data source. Add a read-only public source and a strict exporter that produces a versioned, whitelisted JSON snapshot; a separate publisher builds the Astro site, scans `web/dist/`, skips unchanged content, and deploys only successful builds to Vercel. Extend the CLI only at the orchestration boundary so the existing worker remains independently testable.

**Tech Stack:** Python 3.11+ with `uv` and pytest; Astro + TypeScript with `pnpm`; Vercel CLI invoked from the locked `web` project; static HTML output.

**Spec:** `docs/superpowers/specs/2026-08-18-公开知识站-PRD与发布工作流.md`

## Global Constraints

- Publish only exact `Completed` records with exact boolean `公开展示=true`.
- Missing or empty per-record public values mean false; missing public field schema aborts the publish.
- The public snapshot may contain only the approved item keys and must not contain Base IDs, private inputs, queue fields, credentials, or runtime metadata.
- `published_at` uses `分析时间`, falling back to `收集时间`; storage is UTC and display is `Asia/Shanghai`.
- `generated_at` must not affect `content_hash`; hash input uses deterministic sorted-key JSON.
- Build and deployment failures preserve the last successful state and never modify Base results.
- `--dry-run` never builds or deploys; `--publish-site` is mutually exclusive with `--once`.
- Python dependency work uses `uv`; Node dependency and build work uses `pnpm`; no automatic install during worker execution.
- Preserve the existing uncommitted `README.md`, `docs/OPERATIONS_MANUAL.md`, and `docs/assets/knowledge-worker-overview.svg`; do not stage them unless explicitly needed and reviewed.
- Work on the current branch; do not create a worktree from `main`, because no `main` ref exists.

---

### Task 1: Public data contracts and deterministic exporter

**Files:**
- Create: `src/knowledge_worker/public_site.py`
- Modify: `src/knowledge_worker/ports.py`
- Create: `tests/test_public_site.py`

**Interfaces:**
- Produces `PublicSourceRecord(record_id, fields)`, `PublicKnowledgeSource`, `PublicKnowledgeItem`, `PublicSnapshot`, `build_public_snapshot()`, `serialize_snapshot()`, and `PublicExportError`.
- `PublicKnowledgeSource` exposes `public_field_names()` and `iter_public_source_records()`; it is read-only.

- [ ] **Step 1: Write failing tests** for exact filtering, missing schema field, required fields, time fallback, UTC normalization, slug generation, collision detection, URL filtering, whitelist keys, deterministic hash, and generated-time independence.
- [ ] **Step 2: Run `uv run pytest tests/test_public_site.py -q`** and confirm collection fails because the public module does not exist.
- [ ] **Step 3: Implement immutable DTOs and strict snapshot construction**. Use `k-` plus the first 12 hex characters of SHA-256(record ID) for slugs; reject duplicate slugs and invalid required data; omit invalid optional URLs with an aggregate warning; serialize only the approved keys.
- [ ] **Step 4: Run the focused tests and then the existing Python suite.**

### Task 2: Lark read-only public source

**Files:**
- Modify: `src/knowledge_worker/lark_cli.py`
- Modify: `tests/test_lark_cli.py`
- Create: `tests/test_public_lark_source.py`

**Interfaces:**
- `LarkCliRepository.public_field_names() -> Sequence[str]` reads the table field schema.
- `LarkCliRepository.iter_public_source_records(page_size: int = 100) -> Iterator[PublicSourceRecord]` reads all record pages without claim or update operations.

- [ ] **Step 1: Add failing adapter tests** for field-list parsing, all-page iteration, checkbox shapes, and assurance that public reads never send a write command or token in an argument.
- [ ] **Step 2: Run the focused adapter tests and confirm failure.**
- [ ] **Step 3: Implement defensive response extraction** for the installed CLI’s raw API response variants, while keeping the adapter read-only and preserving existing queue behavior.
- [ ] **Step 4: Run adapter tests plus the full Python suite.**

### Task 3: Site state, build, scan, and deployment boundary

**Files:**
- Create: `src/knowledge_worker/site_publisher.py`
- Create: `tests/test_site_publisher.py`
- Modify: `pyproject.toml` only if a standard-library implementation needs no new dependency

**Interfaces:**
- `SiteStateStore.load() -> SiteState | None` and `save_success(content_hash, deployment_url)` use atomic replacement.
- `SitePublisher.publish(snapshot, *, dry_run=False) -> PublishResult` returns `disabled`, `dry_run`, `unchanged`, `deployed`, or `failed`.

- [ ] **Step 1: Write failing tests** for unchanged skip, deterministic snapshot temp-file cleanup, build command environment, dist privacy scanning, successful state update, failed build/deploy state preservation, and token non-disclosure.
- [ ] **Step 2: Run focused tests and confirm failure.**
- [ ] **Step 3: Implement state storage, `pnpm --dir web build`, post-build scanning, and `pnpm --dir web exec vercel deploy ... --prod` through an injectable command runner.** Never put `VERCEL_TOKEN` in argv; update state only after deployment succeeds.
- [ ] **Step 4: Run focused tests and the full Python suite.**

### Task 4: Astro static site

**Files:**
- Create: `web/package.json`
- Create: `web/pnpm-lock.yaml`
- Create: `web/astro.config.mjs`
- Create: `web/tsconfig.json`
- Create: `web/src/` pages, layouts, styles, and snapshot loader
- Create: `web/tests/` fixture/build checks as supported by the selected Astro setup

**Interfaces:**
- Build reads the JSON file named by `KNOWLEDGE_SITE_DATA_FILE`; it does not query Base or expose the source snapshot as a public asset.
- Generates `/`, `/page/<n>/`, `/notes/<slug>/`, and `/404.html` as static output.

- [ ] **Step 1: Create the minimal Astro project and locked dependencies with `pnpm`; do not add client-side data fetching.**
- [ ] **Step 2: Add fixture-driven page generation** for month-grouped reverse chronology, 20-item pagination, complete detail pages, empty optional sections, legal original links, empty state, and 404.
- [ ] **Step 3: Add responsive editorial styling** with wrapping constraints for long titles, tags, and URLs.
- [ ] **Step 4: Run `pnpm --dir web install --frozen-lockfile` and `pnpm --dir web build` using a fake snapshot; inspect generated files and ensure no snapshot path is copied.**

### Task 5: CLI/config publishing orchestration

**Files:**
- Modify: `src/knowledge_worker/config.py`
- Modify: `src/knowledge_worker/cli.py`
- Modify: `tests/test_config_and_retry.py`
- Modify: `tests/test_cli.py`

**Interfaces:**
- Add site settings for `SITE_PUBLISH_ENABLED`, `SITE_PUBLIC_URL`, `SITE_STATE_DIR`, `VERCEL_TOKEN`, `VERCEL_ORG_ID`, and `VERCEL_PROJECT_ID` with publish-time validation.
- Preserve `run_once()` behavior and add a separate `publish_site()` orchestration function.

- [ ] **Step 1: Write failing tests** for flag mutual exclusion, disabled publishing, `--skip-publish`, normal `--once` post-batch publishing even with zero processed records, `--publish-site --dry-run`, nested publish summaries, and exit codes 1 versus 2.
- [ ] **Step 2: Run focused tests and confirm failure.**
- [ ] **Step 3: Implement CLI wiring** so batch errors stop before publishing, publish errors do not roll back Base results, and explicit publish retry does not process the queue.
- [ ] **Step 4: Run CLI/config tests and the full Python suite.**

### Task 6: Offline end-to-end, security scan, documentation, and browser acceptance

**Files:**
- Create: `tests/integration/test_public_publish.py`
- Modify: `README.md` only for reviewed V1.1 commands and boundaries
- Modify: `.env.example`
- Modify: `docs/CODEX_HANDOFF.md`
- Create or modify: `docs/OPERATIONS_MANUAL.md` only after preserving the existing user content

- [ ] **Step 1: Add a fake Base-to-static-build integration fixture** covering public filtering, cancellation, unchanged skip, build failure, deployment failure, and private sentinel scanning.
- [ ] **Step 2: Run the full Python and frontend test/build suites.**
- [ ] **Step 3: Use the in-app browser for desktop, tablet, and mobile checks** of `/`, pagination, detail, empty state, and 404; record concrete results.
- [ ] **Step 4: Update handoff with actual files, test counts, external validation gaps, and exact next operational steps.**

## Verification Matrix

- `WEB-FR-01` to `WEB-FR-03`: Tasks 1-2.
- `WEB-FR-04` to `WEB-FR-07`: Task 4.
- `WEB-FR-08`: Tasks 1, 3, and 6.
- `WEB-FR-09` to `WEB-FR-13`: Tasks 3, 5, and 6.
- Security and privacy requirements: Tasks 1, 3, 4, and 6.
- Real Base field/default verification and Preview/Production deployment remain staged external acceptance after offline implementation.
