# Profile Automation & Maintenance Guide

This repository powers the automated GitHub profile README for **rokith-dev**. Every dynamic section is generated from real GitHub API data by Python scripts running in GitHub Actions and committed back to `main` only when the rendered SVG output changes.

## How Automation Works

| Section | Generator | Workflow | Schedule (UTC) | Output Assets |
|---|---|---|---|---|
| **Dynamic Projects** | `scripts/generate_projects.py` | `.github/workflows/update-projects.yml` | Hourly at `:05` (`5 * * * *`) | `assets/projects/*.svg`, `README.md` markers |
| **GitHub Core & Languages** | `scripts/generate_github_core.py` | `.github/workflows/update-github-core.yml` | Hourly at `:15` (`15 * * * *`) | `assets/github-core.svg` |
| **Contribution Snake** | `scripts/generate_contributions.py` | `.github/workflows/snake.yml` | Daily at `00:25` (`25 0 * * *`) | `assets/contributions.svg` |
| **Hero, Tech Stack, Connect, Footer** | Static / manual generators | None | On design edit only | `assets/hero.svg`, `assets/stack.svg`, `assets/connect/*.svg`, `assets/connect-footer.svg` |

Schedules are staggered so workflows do not compete to push to `main` at the same minute. Every workflow also includes:

- `concurrency` protection (prevents overlapping runs of the same workflow).
- Bounded retry/backoff on transient HTTP `429`/`5xx` and network failures (`generate_projects.py`, `generate_github_core.py`, `generate_contributions.py`).
- Automatic rebase-and-retry push loop (3 attempts, aborting cleanly on conflict, never force-pushing).
- Atomic transactional file replacement and XML validation before publishing.
- Last-known-good asset preservation when an API outage, rate limit, or token expiration occurs.
- `[skip ci]` commit messages and no `push:` triggers to prevent infinite workflow loops.

## Timezone & Calculation Policies

- **Contribution Dates & Streaks:** All dates and day boundaries use **UTC**.
  - History is queried from `user.createdAt` to today in chunks of up to 365 days (respecting GitHub GraphQL's 1-year `contributionsCollection` window limit).
  - Duplicate boundary dates are deduplicated and strictly validated against the expected calendar range.
  - Leap years and year boundaries use Python's standard `datetime.date` arithmetic.
  - If UTC today currently has `0` contributions, the current streak remains active if yesterday had contributions (avoiding premature streak reset mid-day).
- **Most Used Languages:**
  - Queries all owned **public, non-fork** repositories via GraphQL pagination, excluding the profile repository (`rokith-dev/rokith-dev`).
  - Sums exact source **bytes** per language across all eligible repositories.
  - Denominator is the **total bytes of all detected languages** across eligible repositories (not only the top five).
  - Displays the top 5 languages with GitHub's native language colors; percentages use largest-remainder rounding over the total byte pool.
- **Projects Auto Sync:**
  - Queries `GET /users/rokith-dev/repos` with full `Link` header pagination.
  - Excludes private repositories, forks, archived repositories, and `rokith-dev/rokith-dev`.
  - Sorts by `pushed_at` descending and renders up to 6 clickable cards plus the `View all repositories` footer SVG.
  - Updates only the content between `<!-- DYNAMIC-PROJECTS:START -->` and `<!-- DYNAMIC-PROJECTS:END -->` in `README.md`.

## Authentication & Required Permissions

All three workflows use least-privilege `permissions: contents: write` (to commit updated SVGs to `main`).

| Workflow | Built-in `GITHUB_TOKEN` | Optional `GH_CORE_TOKEN` secret |
|---|---|---|
| `update-projects.yml` | Sufficient (public repos) | Not needed |
| `update-github-core.yml` | Sufficient for public-only profiles | Required **only if** GitHub reports `hasAnyRestrictedContributions: true` (private contribution counts enabled on profile) |
| `snake.yml` | Sufficient for public-only profiles | Required **only if** GitHub reports `hasAnyRestrictedContributions: true` |

### Setting Up or Renewing `GH_CORE_TOKEN`

If a workflow fails with *restricted contribution activity* or *rejected authentication (HTTP 401)*:

1. Go to GitHub → **Settings** → **Developer settings** → **Personal access tokens**.
2. Create a token with the **minimum required scope**:
   - **Classic PAT:** check only `read:user` (no `repo`, no `admin`, no `workflow`).
3. Copy the token immediately (never commit it or paste it into code/logs).
4. Open this repository → **Settings** → **Secrets and variables** → **Actions**.
5. Create or update the repository secret named **`GH_CORE_TOKEN`** with the token value.
6. Manually re-run both workflows from the **Actions** tab.

Also confirm **GitHub Profile → Settings → Public profile → Contributions & activity → "Include private contributions on my profile"** is configured as you want.

## Manual Triggering

1. Open https://github.com/rokith-dev/rokith-dev/actions.
2. Select **Update Dynamic GitHub Projects**, **Update Dynamic GitHub Core**, or **Update Contribution Snake**.
3. Click **Run workflow** → branch `main` → **Run workflow**.

## Troubleshooting

- **GitHub Core / Snake shows `N/A` or `PREVIEW`:** Check the latest run in **Actions**. The scripts never fabricate data and intentionally leave the previous SVG untouched if live retrieval fails.
- **HTTP 401:** `GH_CORE_TOKEN` is invalid or expired. Renew it using the steps above.
- **HTTP 403 / 429:** GitHub API rate limit reached. Wait until the reset window reported in the workflow log and re-run.
- **Restricted contribution error:** Add or renew `GH_CORE_TOKEN` with `read:user`.
- **Rebase conflict:** Another commit landed on `main` while the workflow pushed. Re-run the workflow manually.
- **Public profile shows old image after a successful run:** GitHub caches README images via `camo.githubusercontent.com`. Hard-refresh the profile page or wait a few minutes for the cache to refresh.

## Local Testing

Unit tests run completely offline without credentials:

```bash
python -m unittest discover -s tests -v
```

To verify connect button geometry:

```bash
python scripts/generate_connect.py
```

When modifying `README.md`, always keep the `<!-- DYNAMIC-PROJECTS:START -->` and `<!-- DYNAMIC-PROJECTS:END -->` markers intact and keep every section inside the centered `<div align="center">...</div>` container.
