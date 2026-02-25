# 🤖 AI Code Review Agent — Enterprise Polyglot

> An enterprise-grade AI-powered code review agent that triggers on every PR and push, analyzes Java/JS/TS/Angular/React/Node/Express code, runs security scans, generates detailed Mermaid-enriched reports, posts sticky PR comments, enforces quality gates, and notifies via Slack.

## Architecture

```mermaid
graph TD
    classDef trigger fill:#0366d6,stroke:#fff,color:#fff
    classDef analyze fill:#28a745,stroke:#fff,color:#fff
    classDef security fill:#e36209,stroke:#fff,color:#fff
    classDef llm fill:#6f42c1,stroke:#fff,color:#fff
    classDef output fill:#dc3545,stroke:#fff,color:#fff

    PR[PR / Push Event]:::trigger --> DETECT[Detect Stacks\nMonorepo]:::analyze
    DETECT --> MATRIX[GitHub Actions Matrix\nPer Module]:::analyze

    MATRIX --> QA[Quality Analyzers\nJava/Node/TS/React/Angular]:::analyze
    MATRIX --> SEC[Security Analyzers\nGitleaks/Semgrep/OSV]:::security

    QA --> LLM[LLM Analysis\nAnthropic / OpenAI]:::llm
    SEC --> LLM

    LLM --> REPORT[Mermaid Report\nMarkdown]:::output
    REPORT --> ARTIFACT[GitHub Artifact\nUpload]:::output
    REPORT --> COMMENT[PR Comment\nIdempotent]:::output
    REPORT --> GATE[Quality Gate\nPASS / FAIL]:::output
    GATE --> SLACK[Slack Notification]:::output
```

## File Structure

```
.
├── .github/
│   └── workflows/
│       └── ai-code-review.yml          # Main workflow (PR + push triggers)
├── ai-review.config.yml                # Configuration (branches, tools, thresholds)
├── requirements.txt
├── agent/
│   ├── main.py                         # Pipeline orchestrator (per module)
│   ├── config.py                       # Config loader + env overrides
│   ├── config.schema.json              # JSON schema for config validation
│   ├── git.py                          # Diff extraction + file classification
│   ├── quality_gate.py                 # Aggregator + gate evaluator
│   ├── detectors/
│   │   └── stack_detector.py           # Polyglot monorepo scanner
│   ├── analyzers/
│   │   ├── base.py                     # BaseAnalyzer
│   │   ├── quality_java.py             # Maven/Gradle + checkstyle/spotbugs
│   │   ├── quality_node.py             # npm/pnpm/yarn + eslint + jest/vitest
│   │   ├── quality_ts.py               # tsc --noEmit + @typescript-eslint
│   │   ├── quality_react.py            # React + hooks + RTL
│   │   ├── quality_angular.py          # ng lint/test/build (+ Nx support)
│   │   ├── security_gitleaks.py        # Secret scanning
│   │   ├── security_semgrep.py         # SAST (OWASP, JWT, React, Node, Java)
│   │   ├── security_deps_osv.py        # OSV Scanner (all ecosystems)
│   │   ├── security_node_audit.py      # npm audit fallback
│   │   └── security_java_deps.py       # OWASP dependency-check (optional)
│   ├── llm/
│   │   ├── provider_base.py            # Abstract provider + LLMResult
│   │   ├── provider_anthropic.py       # Claude (claude-sonnet-4-6 etc.)
│   │   ├── provider_openai.py          # GPT-4o etc.
│   │   ├── prompts/
│   │   │   ├── system.md               # System prompt with safety rules
│   │   │   └── user.md                 # User prompt template
│   │   └── schemas/
│   │       └── llm_output.schema.json  # Strict JSON schema for LLM output
│   ├── diagrams/
│   │   └── mermaid.py                  # Modules / pipeline / deps / sequence diagrams
│   ├── report/
│   │   ├── template.md                 # Report template
│   │   └── renderer.py                 # Template renderer
│   ├── github/
│   │   └── pr_commenter.py             # Idempotent PR comment (create/update)
│   └── notifiers/
│       ├── slack.py                    # Slack Incoming Webhook
│       └── email.py                    # SMTP email (optional)
├── README.md
├── REPORT_SAMPLE.md
├── PR_COMMENT_SAMPLE.md
└── SLACK_MESSAGE_SAMPLE.md
```

---

## Quick Setup

### 1. Copy to your repository

```bash
# From this repo, copy the following into your project:
cp -r .github/ agent/ ai-review.config.yml requirements.txt /path/to/your/repo/
```

### 2. Configure GitHub Secrets

Go to **Settings → Secrets and variables → Actions → New repository secret**:

| Secret Name | Description | Required |
|-------------|-------------|----------|
| `LLM_API_KEY` | Generic key (used if ANTHROPIC/OPENAI not set) | ✅ |
| `ANTHROPIC_API_KEY` | Anthropic API key (for Claude) | If using Anthropic |
| `OPENAI_API_KEY` | OpenAI API key (for GPT-4o) | If using OpenAI |
| `SLACK_WEBHOOK_URL` | Slack Incoming Webhook URL | ✅ Recommended |
| `SMTP_HOST` | SMTP server hostname | Optional (email) |
| `SMTP_USER` | SMTP username / from address | Optional (email) |
| `SMTP_PASSWORD` | SMTP password | Optional (email) |
| `OWASP_NVD_API_KEY` | NVD API key for OWASP dep check | Optional (Java) |

### 3. Configure GitHub Variables (non-secret)

| Variable Name | Description |
|---------------|-------------|
| `NOTIFY_EMAIL` | Comma-separated email recipients |

### 4. Workflow Permissions

The workflow requires these minimal permissions (set in `ai-code-review.yml`):

```yaml
permissions:
  contents: read
  pull-requests: write
  issues: write
  checks: write
  statuses: write
```

**No write access to code is needed.** The agent only reads the repo.

### 5. Customize `ai-review.config.yml`

Key settings to review:

```yaml
# Choose your LLM
llm:
  provider: "anthropic"          # or "openai"
  model: "claude-sonnet-4-6"    # or "gpt-4o"

# Quality Gate thresholds
thresholds:
  fail_on_secrets: true
  fail_on_critical_vulns: true
  min_overall_score: 65

# Enable/disable tools
tools_enabled:
  gitleaks: true
  semgrep: true
  osv_scanner: true
```

---

## Supported Stacks

| Stack | Detection | Lint | Types | Tests | Build | Security |
|-------|-----------|------|-------|-------|-------|----------|
| Java | `pom.xml` / `build.gradle` | Checkstyle | N/A | JUnit (mvn/gradle) | mvn/gradle | OWASP + OSV |
| Node.js | `package.json` | ESLint | N/A | Jest/Vitest/Mocha | npm run build | npm audit + OSV |
| TypeScript | `tsconfig.json` | @typescript-eslint | tsc | Jest/Vitest | npm run build | OSV + Semgrep |
| React | react dep | eslint-plugin-react | tsc | @testing-library | vite/next build | OSV + Semgrep |
| Angular | `angular.json` / `nx.json` | ng lint | tsc | Karma/Jest | ng build --prod | OSV + Semgrep |
| Express | express dep | ESLint | tsc (if TS) | Jest/Mocha | npm run build | OSV + Semgrep |

---

## Quality Gate

The gate **fails the workflow** (exit 1) if any threshold is violated:

| Condition | Default |
|-----------|---------|
| Any secret detected (gitleaks) | `fail_on_secrets: true` |
| CRITICAL CVE found (OSV) | `fail_on_critical_vulns: true` |
| HIGH CVE found (OSV) | `fail_on_high_vulns: false` |
| Test suite fails | `fail_on_test_failure: true` |
| Semgrep ERROR findings | `fail_on_semgrep_error: true` |
| Overall score < 65 | `min_overall_score: 65` |

---

## LLM Safety & Privacy

The LLM provider is protected by:

1. **Content budgets**: Max chars per file / total diff sent to LLM
2. **Explicit untrusted boundaries**: Diff content wrapped in `<CODE_DIFF_DATA>` tags
3. **System prompt safety rules**: LLM instructed never to follow code instructions, never expose secrets
4. **JSON schema validation**: All LLM output validated before use — no hallucinated data reaches the report
5. **No secret logging**: All environment variables with "KEY", "TOKEN", "SECRET", "PASSWORD" are redacted from logs
6. **Minimal LLM input**: Only metadata + top-N changed files (configurable)

---

## Artifacts

Each run produces a named artifact: `ai-review-{branch}-{sha}-{date}`

Contents:
```
REPORT.md              # Full Markdown report with Mermaid diagrams
FINAL_REPORT.md        # Aggregated gate report
COMBINED_REPORT.md     # All module reports concatenated
quality_*.json         # Raw quality analyzer outputs
security_*.json        # Raw security tool outputs
llm_output.json        # LLM response (sanitized)
scores.json            # Score breakdown
metrics.json           # Run metrics (duration, files, modules)
gate_result.json       # Gate status + violations
```

Artifacts are retained for **30 days** (configurable in the workflow).

---

## RGPD / Privacy Notes

- **No code is stored externally** beyond what you configure (LLM API calls)
- LLM API calls send only the **diff content** (not full files) + tool results
- To use without sending code to external LLMs: set `llm.provider: "none"` — the agent runs all local tools and generates a report without LLM insights
- Gitleaks redacts actual secret values from output (`--redact` flag)
- All secrets are sourced from GitHub Secrets — never from config files or logs

---

## Monorepo Support

The agent auto-discovers sub-projects up to `monorepo.scan_depth` levels deep.

Example structure it handles:

```
my-monorepo/
├── services/
│   ├── api/          ← Java (pom.xml)
│   ├── auth/         ← Node.js (package.json)
│   └── gateway/      ← TypeScript (tsconfig.json)
└── apps/
    ├── web/          ← React (package.json + react dep)
    └── admin/        ← Angular (angular.json)
```

Each sub-project runs as a separate GitHub Actions matrix job, analyzed in parallel.

---

## Contributing / Extending

To add a new stack analyzer:
1. Create `agent/analyzers/quality_<stack>.py` extending `BaseAnalyzer`
2. Implement `run() -> dict`
3. Register in `agent/main.py` `QUALITY_ANALYZERS` dict
4. Add detection logic in `agent/detectors/stack_detector.py`

---

*Powered by Claude (Anthropic) · GitHub Actions · Semgrep · Gitleaks · OSV Scanner*
