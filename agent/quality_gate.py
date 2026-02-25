#!/usr/bin/env python3
"""
agent/quality_gate.py — Aggregate results from all module analyses and apply Quality Gate.

Reads per-module JSON artifacts, merges scores, applies configured thresholds,
generates a final combined report, posts a final PR comment, and writes
GITHUB_OUTPUT with gate_status=PASS|FAIL.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
from typing import Any

from agent.config import load_config
from agent.github.pr_commenter import PRCommenter
from agent.notifiers.slack import SlackNotifier

logging.basicConfig(
    level=logging.INFO,
    format='{"time":"%(asctime)s","level":"%(levelname)s","msg":%(message)s}',
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
logger = logging.getLogger("ai-review.quality-gate")


def aggregate_reviews(reviews_dir: str) -> dict[str, Any]:
    """Scan all per-module artifact directories and merge results."""
    reviews_path = Path(reviews_dir)
    modules: list[dict] = []

    for artifact_dir in sorted(reviews_path.iterdir()):
        if not artifact_dir.is_dir():
            continue

        metrics_file = artifact_dir / "metrics.json"
        scores_file = artifact_dir / "scores.json"
        report_file = artifact_dir / "REPORT.md"

        if not metrics_file.exists() or not scores_file.exists():
            logger.warning("Skipping %s — missing metrics or scores", artifact_dir.name)
            continue

        metrics = json.loads(metrics_file.read_text())
        scores = json.loads(scores_file.read_text())

        # Load all security results for aggregated gate check
        security_results = []
        for sec_file in artifact_dir.glob("security_*.json"):
            try:
                security_results.append(json.loads(sec_file.read_text()))
            except Exception:
                pass

        modules.append({
            "artifact_dir": str(artifact_dir),
            "module": metrics.get("module", artifact_dir.name),
            "stack": metrics.get("stack", "unknown"),
            "scores": scores,
            "metrics": metrics,
            "security_results": security_results,
            "report_path": str(report_file) if report_file.exists() else None,
        })

    if not modules:
        return {"modules": [], "aggregate_scores": {}, "violations": []}

    # Aggregate scores
    agg_quality = round(sum(m["scores"].get("quality", 0) for m in modules) / len(modules))
    agg_security = round(sum(m["scores"].get("security", 0) for m in modules) / len(modules))
    agg_tests = round(sum(m["scores"].get("tests", 0) for m in modules) / len(modules))
    agg_overall = round(agg_quality * 0.4 + agg_security * 0.4 + agg_tests * 0.2)

    return {
        "modules": modules,
        "aggregate_scores": {
            "quality": agg_quality,
            "security": agg_security,
            "tests": agg_tests,
            "overall": agg_overall,
        },
    }


def evaluate_gate(aggregated: dict, config) -> tuple[str, list[str]]:
    """Apply threshold rules and return (PASS|FAIL, [violation_messages])."""
    thresholds = config.thresholds
    violations = []
    scores = aggregated.get("aggregate_scores", {})

    # Per-module security checks
    for mod in aggregated.get("modules", []):
        for sec in mod.get("security_results", []):
            # Secrets
            if sec.get("secret_count", 0) > 0 and thresholds.get("fail_on_secrets", True):
                violations.append(
                    f"🚨 Secrets detected in `{mod['module']}`: "
                    f"{sec['secret_count']} finding(s) — REMOVE IMMEDIATELY"
                )

            # Critical vulns
            if sec.get("critical_count", 0) > 0 and thresholds.get("fail_on_critical_vulns", True):
                violations.append(
                    f"🔴 CRITICAL vulnerabilities in `{mod['module']}`: "
                    f"{sec['critical_count']} CVE(s) — update dependencies"
                )

            # High vulns
            if sec.get("high_count", 0) > 0 and thresholds.get("fail_on_high_vulns", False):
                violations.append(
                    f"🟠 HIGH vulnerabilities in `{mod['module']}`: "
                    f"{sec['high_count']} CVE(s)"
                )

            # Semgrep errors
            if sec.get("error_count", 0) > 0 and thresholds.get("fail_on_semgrep_error", True):
                violations.append(
                    f"⚠️ Semgrep ERROR findings in `{mod['module']}`: "
                    f"{sec['error_count']} issue(s)"
                )

        # Test failures
        module_quality = [
            m.get("metrics", {}) for m in [mod] if m["scores"].get("tests", 100) < 50
        ]
        if mod["scores"].get("tests", 100) < 50 and thresholds.get("fail_on_test_failure", True):
            violations.append(
                f"❌ Tests failing in `{mod['module']}` (score: {mod['scores'].get('tests', 0)}/100)"
            )

    # Score thresholds
    if scores.get("quality", 100) < thresholds.get("min_quality_score", 60):
        violations.append(
            f"📉 Quality score {scores['quality']}/100 < minimum {thresholds.get('min_quality_score', 60)}"
        )

    if scores.get("security", 100) < thresholds.get("min_security_score", 70):
        violations.append(
            f"📉 Security score {scores['security']}/100 < minimum {thresholds.get('min_security_score', 70)}"
        )

    if scores.get("tests", 100) < thresholds.get("min_test_score", 50):
        violations.append(
            f"📉 Test score {scores['tests']}/100 < minimum {thresholds.get('min_test_score', 50)}"
        )

    if scores.get("overall", 100) < thresholds.get("min_overall_score", 65):
        violations.append(
            f"📉 Overall score {scores['overall']}/100 < minimum {thresholds.get('min_overall_score', 65)}"
        )

    gate_status = "FAIL" if violations else "PASS"
    return gate_status, violations


def _build_final_report(aggregated: dict, gate_status: str, violations: list[str], run_label: str) -> str:
    scores = aggregated.get("aggregate_scores", {})
    modules = aggregated.get("modules", [])

    lines = [
        f"# AI Code Review — Final Aggregated Report",
        f"",
        f"**Run:** `{run_label}`",
        f"**Gate Status:** {'✅ PASS' if gate_status == 'PASS' else '❌ FAIL'}",
        f"",
        f"## Aggregate Scores",
        f"",
        f"| Dimension | Score |",
        f"|-----------|-------|",
        f"| Quality | {scores.get('quality', 0)}/100 |",
        f"| Security | {scores.get('security', 0)}/100 |",
        f"| Tests | {scores.get('tests', 0)}/100 |",
        f"| **Overall** | **{scores.get('overall', 0)}/100** |",
        f"",
    ]

    if violations:
        lines += ["## ❌ Quality Gate Violations", ""]
        for v in violations:
            lines.append(f"- {v}")
        lines.append("")
        lines += [
            "## How to Fix",
            "",
            "1. **Secrets**: Rotate all exposed credentials immediately. Use `git-filter-repo` to purge from history.",
            "2. **Critical CVEs**: Run `npm audit fix` (Node) or update `pom.xml` version (Java).",
            "3. **Failed tests**: Fix failing tests before merging.",
            "4. **Low scores**: Address P0/P1 recommendations in per-module reports.",
            "",
        ]

    lines += ["## Per-Module Summary", ""]
    for m in modules:
        s = m["scores"]
        lines.append(
            f"- **{m['module']}** [{m['stack']}]: "
            f"Q={s.get('quality', 0)} / S={s.get('security', 0)} / T={s.get('tests', 0)} / Overall={s.get('overall', 0)}"
        )

    lines += ["", "---", "_AI Code Review Agent — Final Report_"]
    return "\n".join(lines)


def run_quality_gate(
    config_path: str,
    reviews_dir: str,
    output_dir: str,
    run_label: str,
) -> str:
    config = load_config(config_path)
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    # Aggregate all module reviews
    logger.info('"Aggregating reviews from %s"', reviews_dir)
    aggregated = aggregate_reviews(reviews_dir)

    if not aggregated["modules"]:
        logger.warning('"No module reviews found — gate PASS (no data)"')
        gate_status = "PASS"
        violations = []
    else:
        gate_status, violations = evaluate_gate(aggregated, config)

    logger.info('"Quality Gate: %s (%d violations)"', gate_status, len(violations))

    # Write gate result
    gate_result = {
        "gate_status": gate_status,
        "violations": violations,
        "aggregate_scores": aggregated.get("aggregate_scores", {}),
        "modules_analyzed": len(aggregated["modules"]),
        "run_label": run_label,
    }
    (out_path / "gate_result.json").write_text(
        json.dumps(gate_result, indent=2), encoding="utf-8"
    )

    # Generate final report
    final_report = _build_final_report(aggregated, gate_status, violations, run_label)
    (out_path / "FINAL_REPORT.md").write_text(final_report, encoding="utf-8")

    # Combine all per-module reports into one
    combined_parts = [final_report, "\n\n---\n\n"]
    for mod in aggregated["modules"]:
        if mod.get("report_path"):
            rp = Path(mod["report_path"])
            if rp.exists():
                combined_parts.append(f"# Module: {mod['module']}\n\n")
                combined_parts.append(rp.read_text(encoding="utf-8"))
                combined_parts.append("\n\n---\n\n")
    (out_path / "COMBINED_REPORT.md").write_text("\n".join(combined_parts), encoding="utf-8")

    # Post PR comment with final gate result
    pr_number = os.environ.get("GH_PR_NUMBER", "")
    repo = os.environ.get("GH_REPO", "")
    github_token = os.environ.get("GITHUB_TOKEN", "")
    run_url = os.environ.get("GH_RUN_URL", "")

    if pr_number and repo and github_token:
        scores = aggregated.get("aggregate_scores", {})
        # Collect all security results
        all_security = []
        for mod in aggregated["modules"]:
            all_security.extend(mod.get("security_results", []))

        commenter = PRCommenter(token=github_token, repo=repo)
        commenter.post_or_update(
            pr_number=int(pr_number),
            module_name="FINAL",
            scores=scores,
            quality_results=[],
            security_results=all_security,
            llm_result=None,
            run_url=run_url,
            artifact_name=run_label + "-FINAL",
            config=config,
        )

    # Slack notification
    if config.slack_enabled and config.slack_webhook_url:
        all_security = []
        for mod in aggregated["modules"]:
            all_security.extend(mod.get("security_results", []))
        notifier = SlackNotifier(webhook_url=config.slack_webhook_url)
        notifier.notify(
            module_name="ALL MODULES",
            stack="multi",
            scores=aggregated.get("aggregate_scores", {}),
            security_results=all_security,
            run_url=run_url,
            pr_number=pr_number or None,
            repo=repo,
            config=config,
        )

    # Write GitHub Actions output
    gh_output = os.environ.get("GITHUB_OUTPUT", "")
    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as f:
            f.write(f"gate_status={gate_status}\n")
            f.write(f"overall_score={aggregated.get('aggregate_scores', {}).get('overall', 0)}\n")
    else:
        print(f"gate_status={gate_status}")

    return gate_status


def main() -> None:
    parser = argparse.ArgumentParser(description="Quality Gate Aggregator")
    parser.add_argument("--config", default="ai-review.config.yml")
    parser.add_argument("--reviews-dir", required=True)
    parser.add_argument("--output-dir", default="/tmp/final-report")
    parser.add_argument("--run-label", default="ai-review")
    args = parser.parse_args()

    gate_status = run_quality_gate(
        config_path=args.config,
        reviews_dir=args.reviews_dir,
        output_dir=args.output_dir,
        run_label=args.run_label,
    )

    if gate_status == "FAIL":
        import sys
        sys.exit(1)


if __name__ == "__main__":
    main()
