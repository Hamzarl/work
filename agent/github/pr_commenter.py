"""
agent/github/pr_commenter.py — Idempotent PR comment management.
Creates or updates a single "sticky" comment per PR per module.
Uses the GitHub REST API via the GITHUB_TOKEN.
"""
from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING, Optional

import requests

if TYPE_CHECKING:
    from agent.config import Config
    from agent.llm.provider_base import LLMResult

logger = logging.getLogger(__name__)

# Marker embedded in the comment body to identify it as ours
_COMMENT_MARKER_PREFIX = "<!-- AI-REVIEW-AGENT:"
_COMMENT_MARKER_SUFFIX = "-->"
_API_BASE = "https://api.github.com"


def _score_emoji(score: int) -> str:
    if score >= 80:
        return "🟢"
    elif score >= 60:
        return "🟡"
    return "🔴"


def _gate_badge(gate_status: str) -> str:
    if gate_status == "PASS":
        return "✅ **PASS**"
    elif gate_status == "FAIL":
        return "❌ **FAIL**"
    return "⏳ Pending"


class PRCommenter:
    def __init__(self, token: str, repo: str) -> None:
        self.token = token
        self.repo = repo
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def post_or_update(
        self,
        pr_number: int,
        module_name: str,
        scores: dict,
        quality_results: list[dict],
        security_results: list[dict],
        llm_result: Optional["LLMResult"],
        run_url: str,
        artifact_name: str,
        config: "Config",
    ) -> None:
        """Create or update the sticky AI review comment on a PR."""
        comment_body = self._build_comment(
            module_name=module_name,
            scores=scores,
            quality_results=quality_results,
            security_results=security_results,
            llm_result=llm_result,
            run_url=run_url,
            artifact_name=artifact_name,
            config=config,
        )

        marker = f"{_COMMENT_MARKER_PREFIX}module={module_name}{_COMMENT_MARKER_SUFFIX}"

        # Check for existing comment
        existing_id = self._find_existing_comment(pr_number, marker)

        if existing_id:
            logger.info("Updating existing PR comment %d", existing_id)
            self._update_comment(existing_id, comment_body)
        else:
            logger.info("Creating new PR comment for PR #%d", pr_number)
            self._create_comment(pr_number, comment_body)

    def _build_comment(
        self,
        module_name: str,
        scores: dict,
        quality_results: list[dict],
        security_results: list[dict],
        llm_result: Optional["LLMResult"],
        run_url: str,
        artifact_name: str,
        config: "Config",
    ) -> str:
        q = scores.get("quality", 0)
        s = scores.get("security", 0)
        t = scores.get("tests", 0)
        overall = scores.get("overall", 0)

        marker = f"{_COMMENT_MARKER_PREFIX}module={module_name}{_COMMENT_MARKER_SUFFIX}"

        # Top 5 risks
        risks = []
        if llm_result:
            risks = llm_result.risks[:config.get("report.max_pr_risks", 5)]

        # Top 5 recommendations
        recs = []
        if llm_result:
            recs = llm_result.recommendations[:config.get("report.max_pr_recommendations", 5)]

        # Security summary
        secret_count = sum(r.get("secret_count", 0) for r in security_results)
        critical_vulns = sum(r.get("critical_count", 0) for r in security_results)
        high_vulns = sum(r.get("high_count", 0) for r in security_results)

        # Quality Gate status
        thresholds = config.thresholds
        gate_fails = []
        if secret_count > 0 and thresholds.get("fail_on_secrets"):
            gate_fails.append(f"🚨 {secret_count} secret(s) detected")
        if critical_vulns > 0 and thresholds.get("fail_on_critical_vulns"):
            gate_fails.append(f"🔴 {critical_vulns} CRITICAL vulnerability(ies)")
        if overall < thresholds.get("min_overall_score", 65):
            gate_fails.append(f"📉 Overall score {overall} < minimum {thresholds.get('min_overall_score', 65)}")

        gate_status = "FAIL" if gate_fails else "PASS"

        lines = [
            marker,
            "",
            "## 🤖 AI Code Review — `" + module_name + "`",
            "",
            "### 📊 Scores",
            "",
            "| Dimension | Score | Status |",
            "|-----------|-------|--------|",
            f"| Quality | {q}/100 | {_score_emoji(q)} |",
            f"| Security | {s}/100 | {_score_emoji(s)} |",
            f"| Tests | {t}/100 | {_score_emoji(t)} |",
            f"| **Overall** | **{overall}/100** | **{_score_emoji(overall)}** |",
            "",
            f"### 🏁 Quality Gate: {_gate_badge(gate_status)}",
            "",
        ]

        if gate_fails:
            lines.append("**Gate violations:**")
            for fail in gate_fails:
                lines.append(f"- {fail}")
            lines.append("")

        # Executive summary
        if llm_result and llm_result.executive_summary:
            lines += ["### 📝 Summary", "", llm_result.executive_summary, ""]

        # Top risks
        if risks:
            lines.append("### ⚠️ Top Risks")
            lines.append("")
            for r in risks:
                priority = r.get("priority", "P2")
                icon = {"P0": "🚨", "P1": "⚠️", "P2": "💡"}.get(priority, "💡")
                file_ref = f" (`{r['file']}`)" if r.get("file") else ""
                lines.append(f"- **[{priority}]** {icon} {r.get('message')}{file_ref}")
            lines.append("")

        # Top recommendations
        if recs:
            lines.append("### 💡 Top Recommendations")
            lines.append("")
            for rec in recs:
                priority = rec.get("priority", "P2")
                icon = {"P0": "🚨", "P1": "⚠️", "P2": "💡"}.get(priority, "💡")
                file_ref = f" (`{rec['file']}`)" if rec.get("file") else ""
                lines.append(f"- **[{priority}]** {icon} {rec.get('message')}{file_ref}")
            lines.append("")

        # Security summary
        lines += [
            "### 🔒 Security Summary",
            "",
            f"- Secrets: {'🚨 ' + str(secret_count) + ' found' if secret_count else '✅ None'}",
            f"- Critical CVEs: {'🔴 ' + str(critical_vulns) if critical_vulns else '✅ None'}",
            f"- High CVEs: {'🟠 ' + str(high_vulns) if high_vulns else '✅ None'}",
            "",
        ]

        # PR Checklist (collapsible)
        checklist_items = (llm_result.pr_checklist if llm_result else []) or [
            "Code reviewed for security issues",
            "Tests added/updated for changed code",
            "No secrets or credentials in code",
            "Documentation updated if needed",
        ]
        lines += [
            "<details>",
            "<summary>📋 PR Review Checklist</summary>",
            "",
        ]
        for item in checklist_items:
            lines.append(f"- [ ] {item}")
        lines.append("</details>")
        lines.append("")

        # Links
        lines += [
            "### 🔗 Links",
            "",
            f"- [📄 Full Report (Artifact)]({run_url}) → Download `{artifact_name}`",
            f"- [⚙️ Workflow Run]({run_url})",
            "",
            "---",
            "_Generated by AI Code Review Agent_",
        ]

        return "\n".join(lines)

    def _find_existing_comment(self, pr_number: int, marker: str) -> Optional[int]:
        """Search for an existing comment with our marker."""
        url = f"{_API_BASE}/repos/{self.repo}/issues/{pr_number}/comments"
        params = {"per_page": 100}
        try:
            resp = requests.get(url, headers=self.headers, params=params, timeout=30)
            resp.raise_for_status()
            for comment in resp.json():
                if marker in comment.get("body", ""):
                    return comment["id"]
        except Exception as exc:
            logger.warning("Could not fetch PR comments: %s", exc)
        return None

    def _create_comment(self, pr_number: int, body: str) -> None:
        url = f"{_API_BASE}/repos/{self.repo}/issues/{pr_number}/comments"
        try:
            resp = requests.post(
                url,
                headers=self.headers,
                json={"body": body},
                timeout=30,
            )
            resp.raise_for_status()
            logger.info("PR comment created: %s", resp.json().get("html_url"))
        except Exception as exc:
            logger.error("Failed to create PR comment: %s", exc)

    def _update_comment(self, comment_id: int, body: str) -> None:
        url = f"{_API_BASE}/repos/{self.repo}/issues/comments/{comment_id}"
        try:
            resp = requests.patch(
                url,
                headers=self.headers,
                json={"body": body},
                timeout=30,
            )
            resp.raise_for_status()
            logger.info("PR comment updated: %s", resp.json().get("html_url"))
        except Exception as exc:
            logger.error("Failed to update PR comment: %s", exc)
