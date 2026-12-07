# Repo360

Platform governance, compliance, engineering intelligence, infrastructure metrics, and Copilot-powered ChatOps for **GitHub Enterprise Cloud** and **GitHub** organizations.

Repo360 evaluates repositories against security baselines, analyzes contributor activity, monitors Actions runner fleets, profiles storage and artifact costs (FinOps), tracks cross-organization DORA delivery metrics, audits security and ruleset bypasses, generates multi-tab Excel workbooks, and—via **Repo360 ChatOps**—delivers Copilot executive summaries, autonomous `/go` PR remediation, and caller-gated `/admin` governance actions directly from GitHub Issues.

> [!WARNING]
> **Advisory & Governance Guardrails:** Audit recommendations and `/go` PRs should be reviewed before merging. `/admin` settings changes enforce a per-target `admin` permission check on the commenter and support `dry run` preview mode.

---

## Prerequisites

Choose the prerequisites matching how you run Repo360:

- **All Modes:**
  - A **GitHub App** installed on your target organization(s) or repositories (read-only for audits; optional write scopes only if enabling `/go` PRs, `/admin` settings, or org-level rulesets).
  - **Organization Owner / Repository Admin access** to install the GitHub App and configure repository secrets/variables.
- **For ChatOps (`issue_comment` + GitHub Copilot):**
  - **GitHub Copilot** enabled for the repository/organization (`copilot-requests: write` workflow permission — no external AI API key or local Python setup required).
- **For Local CLI (`repo360 ...`):**
  - **Python 3.10+** and **[pipx](https://pypa.github.io/pipx/)**.
  - **Optional External AI API Key:** Google Gemini, OpenAI, or Anthropic key when running CLI/scheduled audits with `--require-ai yes` (defaults to `--require-ai no` deterministic policy rules).

---

## Tool Features

### Analytics & Intelligence Commands

| Command | Description |
| :--- | :--- |
| `audit` | Security, governance, and CI/CD compliance audit across repositories and organizations. |
| `activity` | Contributor activity metrics — commits, pull requests, code reviews, and issue engagement. |
| `runners` | Self-hosted Actions runner fleet analytics — availability, compute hours, and queue latency. |
| `finops` | Storage and cost profiling — repository quotas, artifact retention, and package registries. |
| `dora` | DORA delivery metrics — Deployment Frequency, Lead Time, Change Failure Rate, and MTTR. |
| `bypass` | Push-protection and ruleset bypass audit ledger — actor, secret type, and timestamp records. |

### ChatOps Slash Commands (GitHub Issues + Copilot)

| Slash Command | Mode | Description |
| :--- | :--- | :--- |
| `/audit`, `/activity`, `/runners`, `/finops`, `/dora`, `/bypass`, `/all` | Audit + Copilot Summary | Runs the requested scan(s), uploads `.xlsx` artifacts, and posts a grounded Copilot Executive Summary on the Issue. Supports `--org OrgA,OrgB`. |
| `/go <natural language>` | Autonomous PR Remediation | Resolves target repos and governance/workflow checks (`codeowners`, `dependabot`, `copilot_instructions`, `pull_request_template`, `issue_template`, `devcontainer`, `pre_commit`, `sha_pinning`, `concurrency`, `workflow_retention`) and opens PRs for review (max 3 repos/run). |
| `/admin <natural language>` | Caller-Gated Admin Actions | Verifies the commenter has `admin` permission on each exact target repo/org, then applies direct GitHub settings (`retention`, `token_permissions`, `push_protection`, `archive` with `confirm`) and/or `remediate` PRs with a Current vs. Proposed/After table. Supports `dry run`. |

### CLI Configuration & Lifecycle Commands

| Command | Description |
| :--- | :--- |
| `setup` | Configure GitHub App credentials via auto-browser setup or manual config (`--mode auto` or `--mode manual`), and store keys under `~/.repo360/`. |
| `upgrade` | Upgrade Repo360 to the latest published release, or install a specific tag with `--tag TAG`. |
| `health` | Check GitHub App authentication, organization installations, and AI engine status. |
| `version` | Show the installed Repo360 version. |
| `uninstall` | Remove the package, virtual environment, and config while preserving generated reports. |

---

## Required GitHub App Permissions

Core audit permissions are **read-only**. Write permissions are only needed if you opt into organization-level ruleset auditing, `/go` PR creation, or `/admin` settings mutations.

### Core Read-Only Permissions (Audits & CLI)

| Permission | Scope | Feature |
| :--- | :--- | :--- |
| `actions: read` | Repository | `audit`, `runners`, `finops`, `dora` |
| `administration: read` | Repository | `audit`, `runners`, `bypass` |
| `contents: read` | Repository | `audit`, `activity`, `dora` |
| `deployments: read` | Repository | `dora` |
| `issues: read` | Repository | `activity`, `dora` |
| `metadata: read` | Repository | `audit`, `activity`, `runners`, `finops`, `dora`, `bypass` |
| `packages: read` | Repository | `finops` |
| `pull_requests: read` | Repository | `activity`, `dora` |
| `secret_scanning_alerts: read` | Repository | `bypass` |
| `administration: read` | Organization | `audit` |
| `members: read` | Organization | `audit`, `activity`, `/admin` org check |
| `plan: read` | Organization | `finops` (Enhanced Billing Platform usage & compute metrics) |
| `self_hosted_runners: read` | Organization | `audit`, `runners` |

### Optional Write Permissions

| Permission | Scope | Required For |
| :--- | :--- | :--- |
| `administration: write` | Organization | Auditing organization-level rulesets (`GET /orgs/{org}/rulesets`) and `/admin` org-level settings (`retention`, `token_permissions`) |
| `contents: write`, `pull_requests: write` | Repository | ChatOps `/go` and `/admin` governance PR remediation |
| `workflows: write` | Repository | ChatOps `/go` and `/admin` workflow hardening PRs (`sha_pinning`, `concurrency`, `workflow_retention`) |
| `administration: write` | Repository | ChatOps `/admin` repo settings (`retention`, `token_permissions`, `push_protection`, `archive`) |

---

## How to Use

| Method | Best For | Trigger / Runtime |
| :--- | :--- | :--- |
| **[Method 1: Local CLI](#method-1-local-cli)** | Ad-hoc local scans & offline Excel workbooks | `repo360 <command>` |
| **[Method 2: GitHub Actions (Scheduled / Manual)](#method-2-github-actions-scheduled--manual-cicd)** | Recurring org-wide Excel reports & CI/CD artifacts | `schedule` / `workflow_dispatch` (`execution_mode: "auto"`) |
| **[Method 3: Repo360 ChatOps (GitHub Copilot)](#method-3-repo360-chatops-github-copilot--issue-slash-commands)** | Interactive Issue slash commands, Copilot summaries, `/go` PRs, and `/admin` changes | `issue_comment` (`execution_mode: "auto"`) |

Repo360's root `action.yml` uses smart routing (`execution_mode: "auto"` by default): `issue_comment` triggers automatically run **ChatOps mode** with GitHub Copilot, while `schedule` and `workflow_dispatch` triggers run **classic audit mode** without installing Node.js or Copilot CLI.

---

### Method 1: Local CLI

#### 1. Install
```bash
pipx install git+https://github.com/Adithya-Meda/repo360.git
```

#### 2. Setup (One-Time)
```bash
repo360 setup --org <your-org>
```
Prompts to choose between **auto-configuring** a read-only GitHub App in the browser or **manually configuring** credentials (entering an existing App's details or generating a `~/.repo360/config.json` template to edit directly). Pass `--mode auto` or `--mode manual` to skip the mode prompt.

#### 3. Run Commands

Repositories are automatically discovered directly from GitHub App installations across your organizations:

```bash
# Governance Audit
repo360 audit

# User Activity & Contributor Metrics
repo360 activity

# Actions Self-Hosted Runners Analytics
repo360 runners

# Per-Repository Storage Quota & Artifact Profiler
repo360 finops

# Cross-Organization DORA & Delivery Flow Metrics
repo360 dora

# Consolidated Push Protection & Ruleset Bypass Ledger
repo360 bypass

# Verify Installed Version
repo360 version

# Verify GitHub App Auth, Installations & AI Engine Health
repo360 health
```

#### 4. Upgrade or Switch Versions
```bash
# Upgrade to the latest published release
repo360 upgrade

# Install or switch to a specific release tag (upgrades or downgrades)
repo360 upgrade --tag v1.4.0
```
Release upgrades install the exact commit the release tag resolves to, so a re-pointed tag cannot change the code you install. Stored credentials and GitHub App private keys in `~/.repo360/` are automatically preserved across upgrades.

#### 5. Uninstall
```bash
repo360 uninstall
```
Removes the installed `repo360` package, isolated virtual environment, and `~/.repo360/` configuration and secrets while preserving generated reports in `./repo360-output/`. If `REPO360_CONFIG_DIR` points to a custom directory, only the files Repo360 created there (`config.json` and `secrets/*.private-key.pem`) are removed — the directory itself is never deleted.

#### 6. Configuration Reference
| Variable | Purpose |
| --- | --- |
| `REPO360_APP_ID`, `REPO360_APP_PRIVATE_KEY` (PEM or base64 PEM), `REPO360_APP_PRIVATE_KEY_PATH`, `REPO360_APP_INSTALLATION_ID` | GitHub App credentials (override `~/.repo360/config.json`) |
| `REPO360_API_BASE_URL` | GitHub API endpoint (HTTPS required) |
| `REPO360_CONFIG_DIR` | Alternate location for `config.json` and `secrets/` |
| `REPO360_TIMEZONE` / `TZ` | IANA timezone (e.g. `Asia/Kolkata`, `America/New_York`) for report timestamps |
| `REPO360_DEBUG=1` | Show full tracebacks instead of the concise failure banner |

A `.env` file in the current working directory is also loaded; real environment variables always take precedence.

#### Multi-Organization Support
Install the registered GitHub App across multiple organizations in your enterprise using the same App ID and private key:
- **Automatic Multi-Org Discovery:** Running `repo360 <Command>` automatically discovers every organization where the app is installed, provisions scoped tokens per organization, and aggregates findings into a single executive workbook.
- **Targeted Organization Filtering:** Restrict scans to specific organizations on demand using `--org`:
  ```bash
  repo360 <Command> --org OrgAlpha,OrgBeta
  ```

---

### Method 2: GitHub Actions (Scheduled / Manual CI/CD)

Use this method for automated scheduled or manually dispatched scans that publish `.xlsx` report artifacts.

#### 1. Configure Secrets & Variables
In repository **Settings** &rarr; **Secrets and variables** &rarr; **Actions**:
- `REPO360_APP_ID`: Numeric GitHub App ID (Variable or Secret)
- `REPO360_APP_PRIVATE_KEY`: RSA private key `.pem` string (Secret)
- `AI_API_KEY`: API key for Google Gemini, OpenAI, or Anthropic (Secret, optional — used only when `require_ai: "yes"`)

#### 2. Workflow Example (`.github/workflows/audit.yml`)

```yaml
name: "Repo360 Platform Audit"

on:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  governance-audit:
    name: "Execute Advisory Audit"
    runs-on: ubuntu-latest

    steps:
      - name: "Run Repo360 Action"
        uses: Adithya-Meda/repo360@main # Pin to a release tag or commit SHA in production
        with:
          app_id: ${{ vars.REPO360_APP_ID }}
          private_key: ${{ secrets.REPO360_APP_PRIVATE_KEY }}
          collect_audit: "true"
          collect_activity: "true"
          collect_runners: "true"
          collect_finops: "true"
          collect_dora: "true"
          collect_bypass: "true"
          require_ai: "no"
          ai_api_key: ${{ secrets.AI_API_KEY }}
```

#### 3. Action Inputs Reference (`with:`)

##### Command & Feature Flags (Audit Mode)

| Input Key | Description | Supported Values | Default |
| :--- | :--- | :--- | :--- |
| `collect_audit` | Audit platform governance policies | `"true"`, `"false"` | `"false"` |
| `collect_activity` | Collect contributor activity telemetry | `"true"`, `"false"` | `"false"` |
| `collect_runners` | Profile runner fleet metrics | `"true"`, `"false"` | `"false"` |
| `collect_finops` | Profile storage artifact quotas | `"true"`, `"false"` | `"false"` |
| `collect_dora` | Calculate DORA flow metrics | `"true"`, `"false"` | `"false"` |
| `collect_bypass` | Audit security policy bypasses | `"true"`, `"false"` | `"false"` |

##### Configuration Parameters

| Input Key | Description | Supported Values | Default |
| :--- | :--- | :--- | :--- |
| `app_id` | Numeric GitHub App ID | String (numeric) | *Required* |
| `private_key` | App RSA private key | String (`.pem`) | *Required* |
| `execution_mode` | Smart routing mode (`"auto"` runs ChatOps on `issue_comment` and classic audit on `schedule`/`workflow_dispatch`) | `"auto"`, `"chatops"`, `"audit"` | `"auto"` |
| `github_token` | Token with `issues:write` and `copilot-requests:write` (ChatOps mode) | String | `${{ github.token }}` |
| `copilot_model` | Optional GitHub Copilot model ID (ChatOps mode) | String | `""` *(Copilot default)* |
| `org` | Target organization filter list | String (`"org1,org2"`) | `""` *(All orgs)* |
| `lookback_days` | Telemetry lookback window days | Integer (`"1"`-`"400"`) | `"90"` |
| `include_archived` | Scan archived repository targets | `"true"`, `"false"` | `"false"` |
| `workers` | Worker thread concurrency limit | Integer (`"0"`-`"32"`) | `"0"` *(Auto)* |
| `require_ai` | Enable external AI advisory insights (Audit mode) | `"yes"`, `"no"` | `"no"` |
| `ai_api_key` | Unified AI API key (Audit mode) | String | `""` |
| `ai_model` | Target AI model identifier (Audit mode) | String | `""` *(User selected)* |
| `output_dir` | Report output directory path | String | `"./repo360-output"` |
| `upload_artifact` | Upload workflow report artifact | `"true"`, `"false"` | `"true"` |
| `artifact_name` | Workflow artifact bundle name | String | `"repo360-audit-reports"` |
| `artifact_retention_days` | Artifact retention window days | Integer (`"1"`-`"90"`) | `"60"` |

---

### Method 3: Repo360 ChatOps (GitHub Copilot + Issue Slash Commands)

Use this method to run audits, generate Copilot executive summaries, open remediation PRs (`/go`), and apply caller-gated admin changes (`/admin`) directly from GitHub Issues — using GitHub Copilot (`copilot-requests: write`) with no external AI API key required.

#### 1. Configure Secrets & Variables
In your hub repository **Settings** &rarr; **Secrets and variables** &rarr; **Actions**:
- `REPO360_APP_ID`: Numeric GitHub App ID (Variable or Secret)
- `REPO360_APP_PRIVATE_KEY`: RSA private key `.pem` string (Secret)
- `REPO360_ORG`: Optional comma-separated organization filter (Variable; omit to auto-discover all installed orgs)
- `COPILOT_MODEL`: Optional GitHub Copilot model ID (Variable; uses Copilot default if omitted)

#### 2. Workflow Example (`.github/workflows/chatops-audit.yml`)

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
    name: "Run Repo360 ChatOps"
    runs-on: ubuntu-latest
    steps:
      - name: "Execute Repo360 ChatOps"
        uses: Adithya-Meda/repo360@main # Pin to a release tag or commit SHA in production
        with:
          app_id: ${{ vars.REPO360_APP_ID }}
          private_key: ${{ secrets.REPO360_APP_PRIVATE_KEY }}
          org: ${{ vars.REPO360_ORG }}
          copilot_model: ${{ vars.COPILOT_MODEL }}
```

#### 3. Authorization & Example Issue Comments
Only `OWNER`, `MEMBER`, and `COLLABORATOR` comments on Issues (not Pull Requests) trigger ChatOps. Every `/admin` action additionally verifies that the commenting user (`User`) holds `admin` permission on each exact target repository or organization before applying changes.

```text
/all --org MyOrg
/go add codeowners for my-repo with * @org-admin, /scripts/ @platform-team
/admin set actions retention to 90 days on my-repo and add dependabot config on my-repo dry run
```

---

## Audited Checks & Platform Coverage

- **Org Governance:** Organization rulesets, secret scanning push protection, runner group least privilege isolation, default workflow token permissions.
- **Repository Security:** Branch protection review gates, `CODEOWNERS` validation, GitHub Actions commit SHA pinning, workflow concurrency groups, Dependabot.
- **Developer Enablement:** Dev containers (`devcontainer.json`), GitHub Copilot instructions, standardized issue & PR templates, pre-commit hooks.
- **User Activity Collection:** Contributor commit cadence, pull requests opened/merged, code review participation, issue discussions, active days, and adoption metrics.
- **Runner Fleet Intelligence:** Actions runner availability, ephemeral provisioning, execution compute hours, queue latency, and SLA breach tracking (>60s).
- **FinOps & Storage Profiling:** Per-repository Git storage quotas, GitHub Actions workflow artifacts, default 90-day retention waste detection, stale Actions caches, and container/package registries.
- **DORA & Flow Metrics:** Cross-organization Deployment Frequency (DF), Lead Time for Changes (LTTC), Change Failure Rate (CFR), and Mean Time to Recovery (MTTR) with Google DORA performance tier classification (Elite, High, Medium, Low).
- **Security & Policy Bypass Ledger:** Consolidated push protection bypass records (with secret type, bypassing actor, timestamp, and justification reason) and branch ruleset override audit history.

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
