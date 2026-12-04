# Repository Instructions

Canonical source: [`AGENTS.md`](../AGENTS.md). If anything in this file conflicts with `AGENTS.md`, follow `AGENTS.md`. `CLAUDE.md` points to the same document; repository collaboration skills live in `.claude/skills/`.

## Hard Rules

- Directory boundaries: backend `src/`, `data_provider/`, `api/`, `bot/`; web `apps/dsa-web/`; desktop `apps/dsa-desktop/`; deployment and workflows `scripts/`, `.github/workflows/`, `docker/`.
- Never run `git commit`, `git tag`, or `git push` without explicit user confirmation. Commit messages in English, no `Co-Authored-By`.
- No hardcoded secrets, accounts, ports, model names, absolute environment-specific paths, or environment-specific branches. Reuse existing modules, config entrypoints, scripts, and tests instead of parallel implementations.
- Before PR creation/update, PR review, or issue analysis: run `git fetch --all --prune`, and `git pull --ff-only` only when the worktree is clean and fast-forward is possible. Never stash/reset/overwrite local state; analyze against fetched remote refs and record the baseline gap instead.
- Config changes sync `.env.example`. User-visible, CLI/API, deployment, notification, or report-structure changes update the relevant docs and `docs/CHANGELOG.md`; `[Unreleased]` entries stay flat as `- [类型] 描述` with no `###` category headers.
- `README.md` stays homepage-level; detailed behavior, configuration, and troubleshooting belong in `docs/*.md`.
- Never commit issue/PR screenshots or one-off visual evidence; keep them in the PR description or comments, GitHub attachments, Actions artifacts, or external links.
- PR titles use `<type>: <change summary>` without tool/agent prefixes (non-blocking guidance).

## Validation

- Backend: prefer `./scripts/ci_gate.sh`; at minimum `python -m py_compile` on changed files plus the closest deterministic tests.
- Web: `cd apps/dsa-web && npm ci && npm run lint && npm run build`.
- Desktop: build web first, then desktop.
- AI governance assets: `python scripts/check_ai_assets.py`.
- Prefer CI evidence (`gh pr checks`, workflow logs) before re-running local validation.
