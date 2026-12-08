# Repo360

Platform governance, compliance, engineering intelligence, FinOps, and Copilot-powered ChatOps for **GitHub** and **GitHub Enterprise Cloud** organizations — with built-in support for AI-powered executive insights and remediation via GitHub Copilot or BYOK providers.

> [!WARNING]
> **Advisory Only:** Review generated recommendations, `/go` Pull Requests, and `/admin` dry-run previews before applying changes in production.

---

## Prerequisites

- **GitHub App:** Installed on your target organization(s) or repositories.
- **Admin Access:** Required to install the GitHub App and add repository secrets/variables.
- **GitHub Copilot** *(for ChatOps)*: Enabled on the hub repository/organization (`copilot-requests: write`).
- **Python 3.10+ & [pipx](https://pypa.github.io/pipx/)** *(for Local CLI only)*.
- **External AI Key** *(optional, CLI & GitHub Actions)*: Google Gemini, OpenAI, or Anthropic key when enabling AI insights.

---

## Capabilities

### Audits & Analytics
| Command | Description |
| :--- | :--- |
| `audit` | Security, governance, and CI/CD compliance audit across repositories and organizations. |
| `activity` | Contributor activity — commits, pull requests, code reviews, and issue engagement. |
| `runners` | Self-hosted Actions runner fleet availability, compute hours, and queue latency. |
| `finops` | Storage quotas, Actions artifact retention waste, caches, and package registries. |
| `dora` | Cross-org DORA metrics — Deployment Frequency, Lead Time, Change Failure Rate, and MTTR. |
| `bypass` | Push-protection and ruleset bypass audit ledger (actor, secret type, and timestamp). |

### ChatOps Slash Commands (GitHub Issues)
| Command | Description |
| :--- | :--- |
| `/audit`, `/activity`, `/runners`, `/finops`, `/dora`, `/bypass`, `/all` | Run audits, upload `.xlsx` workbooks, and post a Copilot Executive Summary on the Issue. Supports `--org OrgA,OrgB`. |
| `/go <instruction>` | Open Pull Requests for governance files (`CODEOWNERS`, `dependabot.yml`, Copilot instructions, templates, `devcontainer.json`, `.pre-commit-config.yaml`) and workflow hardening (`sha_pinning`, `concurrency`, `workflow_retention`). |
| `/admin <instruction>` | Caller-gated admin actions across repos/orgs (`retention`, `token_permissions`, `push_protection`, `archive` with `confirm`, and governance PRs) with a Current vs. Proposed/After table. Supports `dry run`. |

### CLI Lifecycle
| Command | Description |
| :--- | :--- |
| `setup` | Configure GitHub App credentials (`--mode auto` or `--mode manual`) under `~/.repo360/`. |
| `upgrade` | Upgrade to the latest release or a specific tag (`--tag TAG`). |
| `health` | Verify GitHub App auth, installations, and AI engine status. |
| `version` | Show installed version. |
| `uninstall` | Remove the package and `~/.repo360/` config while keeping `./repo360-output/`. |

---

## Required GitHub App Permissions

Create a **GitHub App** in your organization or account settings with the permissions below, install it on your target organization(s) or repositories, and save its **App ID** (`REPO360_APP_ID`) and generated **RSA private key `.pem`** (`REPO360_APP_PRIVATE_KEY`) for use during setup.

Core audit permissions are **read-only**. Add write permissions only if using `/go`, `/admin`, or organization ruleset auditing.

### Read-Only Permissions
| Permission | Scope | Feature |
| :--- | :--- | :--- |
| `actions: read` | Repository | `audit`, `runners`, `finops`, `dora` |
| `administration: read` | Repository | `audit`, `runners`, `bypass` |
| `contents: read` | Repository | `audit`, `activity`, `dora` |
| `deployments: read` | Repository | `dora` |
| `issues: read` | Repository | `activity`, `dora` |
| `metadata: read` | Repository | All modules |
| `packages: read` | Repository | `finops` |
| `pull_requests: read` | Repository | `activity`, `dora` |
| `secret_scanning_alerts: read` | Repository | `bypass` |
| `administration: read` | Organization | `audit` |
| `members: read` | Organization | `audit`, `activity`, `/admin` org check |
| `plan: read` | Organization | `finops` (billing & compute metrics) |
| `self_hosted_runners: read` | Organization | `audit`, `runners` |

### Optional Write Permissions
| Permission | Scope | Required For |
| :--- | :--- | :--- |
| `administration: write` | Organization | Organization ruleset auditing and `/admin` org settings |
| `contents: write`, `pull_requests: write` | Repository | ChatOps `/go` and `/admin` governance PRs |
| `workflows: write` | Repository | ChatOps `/go` and `/admin` workflow hardening PRs |
| `administration: write` | Repository | ChatOps `/admin` repo settings (`retention`, `token_permissions`, `push_protection`, `archive`) |

---

## How to Use

| Method | Use Case |
| :--- | :--- |
| **[Method 1: Repo360 ChatOps](#method-1-repo360-chatops-github-copilot--issue-slash-commands)** | Issue slash commands with Copilot |
| **[Method 2: GitHub Actions](#method-2-github-actions-scheduled--manual-cicd)** | Scheduled or manual CI/CD audits |
| **[Method 3: Local CLI](#method-3-local-cli)** | Ad-hoc local scans & Excel reports |

### Method 1: Repo360 ChatOps (GitHub Copilot + Issue Slash Commands)

1. In your hub repository **Settings &rarr; Secrets and variables &rarr; Actions**, add:
   - `REPO360_APP_ID` *(Variable)*
   - `REPO360_APP_PRIVATE_KEY` *(Secret)*
   - `REPO360_ORG` *(Variable, optional — omit to auto-discover all installed orgs)*
   - `COPILOT_MODEL` *(Variable, optional — uses Copilot default if omitted)*
2. Add `.github/workflows/chatops.yml`:

```yaml
name: "Repo360 ChatOps"

on:
  issue_comment:
    types: [created]

permissions:
  contents: read
  issues: write
  copilot-requests: write

jobs:
  chatops:
    runs-on: ubuntu-latest
    steps:
      - uses: Adithya-Meda/repo360@main
        with:
          app_id: ${{ vars.REPO360_APP_ID }}
          private_key: ${{ secrets.REPO360_APP_PRIVATE_KEY }}
          org: ${{ vars.REPO360_ORG }}
          copilot_model: ${{ vars.COPILOT_MODEL }}
```

3. Comment on any Issue in that repository (available to `OWNER`, `MEMBER`, and `COLLABORATOR`; `/admin` additionally verifies per-target `admin` rights):

```text
/all --org MyOrg
/go add codeowners for my-repo with * @org-admin, /scripts/ @platform-team
/admin set actions retention to 90 days on my-repo and add dependabot config on my-repo dry run
```

---

### Method 2: GitHub Actions (Scheduled / Manual CI/CD)

1. In **Settings &rarr; Secrets and variables &rarr; Actions**, add:
   - `REPO360_APP_ID` *(Variable)*
   - `REPO360_APP_PRIVATE_KEY` *(Secret)*
   - `AI_API_KEY` *(Secret, optional — for BYOK external AI)*
2. Add `.github/workflows/audit.yml`:

```yaml
name: "Repo360 Platform Audit"

on:
  workflow_dispatch:

permissions:
  contents: read
  copilot-requests: write

jobs:
  governance-audit:
    runs-on: ubuntu-latest
    steps:
      - uses: Adithya-Meda/repo360@main
        with:
          app_id: ${{ vars.REPO360_APP_ID }}
          private_key: ${{ secrets.REPO360_APP_PRIVATE_KEY }}
          collect_audit: "true"
          collect_activity: "true"
          collect_runners: "true"
          collect_finops: "true"
          collect_dora: "true"
          collect_bypass: "true"
          copilot_summary: "true" # GitHub Copilot Executive Summary (or set require_ai: "yes" + ai_api_key for BYOK)
```

> [!TIP]
> To expose dropdowns in GitHub's **Run workflow** UI (`ai_mode`: `Copilot` / `BYOK` / `None`, `org`, and `features`: `All` / `Audit` / `Activity` / `Runners` / `FinOps` / `DORA` / `Bypass`), copy [.github/workflows/audit.yml](.github/workflows/audit.yml).

<details>
<summary>Action Inputs Reference (with:)</summary>

| Input Key | Description | Default |
| :--- | :--- | :--- |
| `app_id`, `private_key` | GitHub App ID and RSA private key | *Required* |
| `org` | Comma-separated org filter (`""` = all installed orgs) | `""` |
| `collect_audit`, `collect_activity`, `collect_runners`, `collect_finops`, `collect_dora`, `collect_bypass` | Enable modules (`"true"` / `"false"`) | `"false"` |
| `lookback_days` | Lookback window in days (`"1"`-`"400"`) | `"90"` |
| `include_archived` | Include archived repos (`"true"` / `"false"`) | `"false"` |
| `workers` | Concurrent worker threads (`"0"`-`"32"`) | `"0"` |
| `copilot_summary`, `copilot_model` | Post GitHub Copilot Executive Summary to workflow summary (`"true"` / `"false"`) | `"false"` |
| `require_ai`, `ai_api_key`, `ai_model` | Optional BYOK external AI insights (`"yes"` / `"no"`) | `"no"` |
| `output_dir`, `upload_artifact`, `artifact_name`, `artifact_retention_days` | Excel output and artifact upload settings | `./repo360-output` / `"true"` |

</details>

---

### Method 3: Local CLI

1. **Install:**
   ```bash
   pipx install git+https://github.com/Adithya-Meda/repo360.git
   ```
2. **Configure (one-time):**
   ```bash
   repo360 setup --org <your-org>
   ```
3. **Run:**
   ```bash
   repo360 audit
   repo360 dora --org OrgAlpha,OrgBeta
   repo360 audit --require-ai yes # Optional external AI insights
   ```

---

## Audited Checks & Platform Coverage

- **Org Governance:** Organization rulesets, secret scanning push protection, runner group isolation, default workflow token permissions.
- **Repository Security:** Branch protection review gates, `CODEOWNERS`, Actions SHA pinning, workflow concurrency groups, Dependabot.
- **Developer Enablement:** Dev containers, Copilot instructions, PR/Issue templates, pre-commit hooks.
- **Activity, Runners & FinOps:** Contributor metrics, runner compute/queue SLAs, storage quotas, 90-day artifact retention waste, stale caches.
- **DORA & Bypass Ledger:** Cross-org Deployment Frequency, Lead Time, Change Failure Rate, MTTR, and push-protection/ruleset bypass history.

---

## Legal Disclaimers

### Trademarks & Non-Affiliation
* **GitHub**: GitHub and the GitHub logo are registered trademarks of GitHub, Inc. or Microsoft Corporation. Repo360 is an independent open-source project and is not affiliated with, endorsed by, sponsored by, or supported by GitHub, Inc. or Microsoft Corporation.
* **AI Providers**: Google, OpenAI, Anthropic, and other third-party trademarks referenced in documentation or configuration are the property of their respective trademark holders. Repo360 is an independent project and is not affiliated with, endorsed by, or sponsored by any AI model provider.

### Advisory & Informational Purpose
Repo360 and its generated audit reports, metrics, DORA classifications, and AI-assisted insights are provided for informational, diagnostic, and governance analysis purposes only. They do not constitute formal legal, regulatory, or compliance certification. Users are solely responsible for evaluating, testing, and applying security configurations and changes within their environments.

---

## License

[MIT License](LICENSE) — Copyright (c) 2026 Adithya Meda
