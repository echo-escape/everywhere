# GitHub → Vercel Public Snapshot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the public knowledge site publish through a sanitized Git-tracked snapshot pushed to GitHub and automatically built by Vercel.

**Architecture:** Reuse `build_public_snapshot()` and the existing Lark CLI adapter to write only `web/data/public-snapshot.json`. Astro keeps the test override but defaults to that tracked file, while a guarded shell command commits and pushes only when the snapshot content hash changes. Vercel is configured with `web/` as the root and `main` as the production branch.

**Tech Stack:** Python 3.11+, `uv`, pytest, Lark CLI, Bash, Astro, pnpm, GitHub, Vercel Git integration.

**Spec:** `docs/superpowers/specs/2026-08-18-github-vercel-public-snapshot-design.md`

## Global Constraints

- Use `uv` for Python and `pnpm` for Node work.
- Use the existing public snapshot whitelist; never commit raw Base records or credentials.
- Keep `KNOWLEDGE_SITE_DATA_FILE` as an explicit test/build override.
- Do not force-push or overwrite an existing remote branch.
- Run focused tests and the full suite before GitHub or Vercel mutations.

### Task 1: Add the tracked snapshot exporter

**Files:**
- Create: `src/knowledge_worker/export_public_snapshot.py`
- Create: `tests/test_export_public_snapshot.py`
- Create: `web/data/public-snapshot.json`

**Interfaces:**
- Produces `export_snapshot(source, output_path, generated_at=None) -> bool`, returning whether the content hash changed.
- The module accepts an injected `PublicKnowledgeSource` in tests and uses `LarkCliRepository` only in its CLI entry point.

- [ ] **Step 1: Write failing tests** for writing a new snapshot, retaining the existing file when the content hash is unchanged, replacing it when public items change, and rejecting invalid output paths.
- [ ] **Step 2: Run `uv run pytest tests/test_export_public_snapshot.py -q` and confirm the new module is missing.
- [ ] **Step 3: Implement deterministic compare-before-write behavior using `build_public_snapshot()` and `serialize_snapshot()`; load the existing JSON only to compare its `content_hash`, and write via a temporary file plus atomic replacement.
- [ ] **Step 4: Run the focused exporter tests and confirm they pass.
- [ ] **Step 5: Generate the initial snapshot from the current Base with the real adapter, verify the public record count, and inspect the JSON keys for the approved contract.

### Task 2: Make Astro build from the tracked snapshot

**Files:**
- Modify: `web/src/data.ts`
- Modify: `web/tests/build-site.mjs`
- Modify: `web/package.json` only if the build command needs a documented environment default.

**Interfaces:**
- `loadSnapshot()` continues to honor `KNOWLEDGE_SITE_DATA_FILE`; without it, it reads `data/public-snapshot.json` relative to the `web/` project root.

- [ ] **Step 1: Add a fixture-free build assertion** that runs `pnpm --dir web build` with no `KNOWLEDGE_SITE_DATA_FILE` and verifies the tracked snapshot is used.
- [ ] **Step 2: Run the frontend test/build command and confirm the new default behavior fails before implementation.
- [ ] **Step 3: Implement the fallback path while preserving the fixture override and exact schema validation.
- [ ] **Step 4: Run `pnpm --dir web test` and the no-override build; verify the generated pages contain only the tracked public items.

### Task 3: Add the safe GitHub publishing wrapper

**Files:**
- Create: `scripts/publish-public-snapshot.sh`
- Create: `tests/test_publish_script_contract.py`
- Modify: `README.md`
- Modify: `docs/OPERATIONS_MANUAL.md`

**Interfaces:**
- The command is run from any directory as `scripts/publish-public-snapshot.sh`.
- It loads `.env`, calls the exporter, runs focused checks, commits only `web/data/public-snapshot.json` when changed, and pushes the current branch without force.

- [ ] **Step 1: Write shell-contract tests** for repository-root discovery, missing `.env` failure, clean no-change exit, and refusal to push a detached HEAD.
- [ ] **Step 2: Run the shell-contract tests and confirm the script is absent.
- [ ] **Step 3: Implement strict shell behavior, explicit `git diff --quiet` gating, and `git push origin <current-branch>` without force flags.
- [ ] **Step 4: Run shell syntax checks and the contract tests.
- [ ] **Step 5: Document the one-command workflow, dry-run workflow, and the rule that only the sanitized snapshot is committed.

### Task 4: Verify the end-to-end local Git flow

**Files:**
- Modify: `tests/integration/test_public_publish.py` if a regression belongs there.
- Modify: `docs/CODEX_HANDOFF.md` with final verification evidence.

- [ ] **Step 1: Run `uv run pytest -q`, `pnpm --dir web test`, `pnpm --dir web build`, `uv run python -m compileall -q src`, and `git diff --check`.
- [ ] **Step 2: Run the exporter against the real Base and execute the privacy scan against the built `web/dist/`.
- [ ] **Step 3: Confirm repeated exporter execution produces no snapshot diff when the Base content hash is unchanged.
- [ ] **Step 4: Review `git status`, the snapshot diff, and the secret scan before any remote mutation.

### Task 5: Push GitHub and connect Vercel

**Files:**
- Git remote: `origin = git@github.com:echo-escape/everywhere.git`
- Branch: `main`
- Vercel project: connect the GitHub repository with root directory `web/` and production branch `main`.

- [ ] **Step 1: Create or update the local `main` branch from the verified current commit without deleting the existing branch.
- [ ] **Step 2: Add the GitHub remote and push `main` without force.
- [ ] **Step 3: Connect the Vercel project to `echo-escape/everywhere`, set root directory `web/`, set production branch `main`, and configure the public URL.
- [ ] **Step 4: Trigger or wait for the Git deployment, then inspect its ready state and fetch the production page.
- [ ] **Step 5: Verify the deployed page contains the public records and no private-field markers.

### Task 6: Final handoff

- [ ] **Step 1: Record the GitHub branch, Vercel project, deployment URL, snapshot count, and verification commands.
- [ ] **Step 2: Report any remaining limitation, especially GitHub authentication or Vercel project-connection permissions.
