"""
agent/report/renderer.py — Render the full Markdown report from all analysis results.
"""
from __future__ import annotations

import datetime
import os
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from agent.config import Config
    from agent.detectors.stack_detector import ModuleInfo
    from agent.git import DiffContext
    from agent.llm.provider_base import LLMResult

_BADGE_COLORS = {
    "passed": "brightgreen",
    "failed": "red",
    "warning": "yellow",
    "critical": "red",
    "high": "orange",
    "medium": "yellow",
    "low": "blue",
    "skipped": "lightgrey",
    "not_configured": "lightgrey",
}


def _score_badge(score: int) -> str:
    if score >= 80:
        return f"🟢 {score}/100"
    elif score >= 60:
        return f"🟡 {score}/100"
    else:
        return f"🔴 {score}/100"


def _risk_badge(risk_level: str) -> str:
    mapping = {
        "CRITICAL": "🔴 **CRITICAL**",
        "HIGH": "🟠 **HIGH**",
        "MEDIUM": "🟡 **MEDIUM**",
        "LOW": "🟢 **LOW**",
    }
    return mapping.get(risk_level.upper(), f"⚪ {risk_level}")


def _status_badge(status: str) -> str:
    mapping = {
        "passed": "✅ Passed",
        "failed": "❌ Failed",
        "warning": "⚠️ Warning",
        "critical": "🚨 Critical",
        "high": "🔴 High",
        "medium": "🟡 Medium",
        "low": "🔵 Low",
        "not_available": "⚙️ Not Available",
        "disabled": "⏭ Disabled",
        "not_configured": "📋 Not Configured",
        "skipped": "⏭ Skipped",
        "no_diff": "✅ No Changes",
        "not_run": "⏭ Not Run",
        "error": "💥 Error",
    }
    return mapping.get(status.lower(), f"❓ {status}")


class ReportRenderer:
    def __init__(self, config: "Config") -> None:
        self.config = config
        self._template = self._load_template()

    def _load_template(self) -> str:
        tpl_path = Path(__file__).parent / "template.md"
        if tpl_path.exists():
            return tpl_path.read_text(encoding="utf-8")
        return ""

    def render(
        self,
        module: "ModuleInfo",
        diff_ctx: "DiffContext",
        quality_results: list[dict],
        security_results: list[dict],
        llm_result: Optional["LLMResult"],
        diagrams: dict[str, str],
        run_label: str,
    ) -> str:
        scores = _extract_scores_from_quality_and_security(quality_results, security_results, llm_result)
        stats = diff_ctx.summary_stats()
        ts = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")

        replacements = {
            "{{run_label}}": run_label,
            "{{module_name}}": module.name,
            "{{stack_type}}": module.stack_type,
            "{{module_path}}": module.path,
            "{{base_sha}}": diff_ctx.base_sha[:8],
            "{{head_sha}}": diff_ctx.head_sha[:8],
            "{{timestamp}}": ts,
            "{{executive_summary}}": (llm_result.executive_summary if llm_result else "_LLM analysis not available._"),
            "{{risk_badge}}": _risk_badge(llm_result.risk_level if llm_result else "UNKNOWN"),
            "{{total_files_changed}}": str(stats["total_files_changed"]),
            "{{total_additions}}": str(stats["total_additions"]),
            "{{total_deletions}}": str(stats["total_deletions"]),
            "{{net_loc}}": str(stats["net_loc"]),
            "{{backend_files}}": str(stats["backend_files"]),
            "{{frontend_files}}": str(stats["frontend_files"]),
            "{{test_files}}": str(stats["test_files"]),
            "{{has_dependency_changes}}": "✅ Yes" if stats["has_dependency_changes"] else "No",
            "{{has_config_changes}}": "✅ Yes" if stats["has_config_changes"] else "No",
            "{{changed_files_table}}": self._render_changed_files(diff_ctx),
            "{{quality_score}}": str(scores["quality"]),
            "{{security_score}}": str(scores["security"]),
            "{{test_score}}": str(scores["tests"]),
            "{{overall_score}}": str(scores["overall"]),
            "{{quality_badge}}": _score_badge(scores["quality"]),
            "{{security_badge}}": _score_badge(scores["security"]),
            "{{test_badge}}": _score_badge(scores["tests"]),
            "{{overall_badge}}": _score_badge(scores["overall"]),
            "{{breaking_changes_section}}": self._render_breaking_changes(llm_result),
            "{{lint_section}}": self._render_lint(quality_results),
            "{{tests_section}}": self._render_tests(quality_results),
            "{{build_section}}": self._render_build(quality_results),
            "{{gitleaks_section}}": self._render_gitleaks(security_results),
            "{{osv_section}}": self._render_osv(security_results),
            "{{semgrep_section}}": self._render_semgrep(security_results),
            "{{performance_section}}": self._render_performance(llm_result),
            "{{observability_section}}": self._render_observability(llm_result),
            "{{recommendations_section}}": self._render_recommendations(quality_results, llm_result),
            "{{missing_tests_section}}": self._render_missing_tests(llm_result),
            "{{modules_diagram}}": diagrams.get("modules", "graph TD\n    A[No diagram]"),
            "{{pipeline_diagram}}": diagrams.get("pipeline", "graph LR\n    A[No diagram]"),
            "{{dependency_diagram_section}}": self._render_dep_diagram(diagrams),
            "{{pr_checklist_section}}": self._render_pr_checklist(llm_result),
            "{{quality_gate_section}}": self._render_gate_placeholder(scores),
            "{{llm_model}}": (llm_result.model_used if llm_result else "N/A"),
            "{{run_id}}": os.environ.get("GH_RUN_ID", "local"),
        }

        report = self._template
        for placeholder, value in replacements.items():
            report = report.replace(placeholder, value)

        return report

    def _render_changed_files(self, diff_ctx: "DiffContext") -> str:
        if not diff_ctx.files:
            return "_No files changed._"
        rows = ["| File | Status | +Added | -Deleted | Type |",
                "|------|--------|--------|----------|------|"]
        status_map = {"A": "Added ✅", "M": "Modified 📝", "D": "Deleted 🗑", "R": "Renamed 🔀"}
        for f in diff_ctx.files[:30]:
            status = status_map.get(f.status, f.status)
            rows.append(f"| `{f.path}` | {status} | +{f.additions} | -{f.deletions} | {f.file_type} |")
        if len(diff_ctx.files) > 30:
            rows.append(f"| _... and {len(diff_ctx.files) - 30} more files_ | | | | |")
        return "\n".join(rows)

    def _render_breaking_changes(self, llm: Optional["LLMResult"]) -> str:
        if not llm or not llm.breaking_changes:
            return "_No breaking changes detected._"
        return "\n".join(f"- ⚠️ {bc}" for bc in llm.breaking_changes)

    def _render_lint(self, results: list[dict]) -> str:
        parts = []
        for r in results:
            errors = r.get("lint_errors", 0)
            warnings = r.get("lint_warnings", 0)
            typecheck = r.get("typecheck_status", "")
            status = "✅ Clean" if errors == 0 else f"❌ {errors} errors, {warnings} warnings"
            parts.append(f"**{r.get('module', r.get('analyzer', ''))}**: {status}")
            if typecheck:
                tc_icon = "✅" if typecheck == "passed" else ("❌" if typecheck == "failed" else "⏭")
                parts.append(f"  - TypeScript: {tc_icon} {typecheck}")
            lint_out = r.get("lint_output", "")
            if lint_out:
                parts.append(f"  ```\n{lint_out[:800]}\n  ```")
            type_errs = r.get("type_errors", [])
            if type_errs:
                parts.append("  **Type Errors (top 5):**")
                for te in type_errs[:5]:
                    parts.append(f"  - `{te.get('file')}:{te.get('line')}` [{te.get('code')}] {te.get('message')}")
        return "\n".join(parts) or "_No lint data available._"

    def _render_tests(self, results: list[dict]) -> str:
        parts = []
        for r in results:
            status = r.get("tests_status", "not_run")
            icon = _status_badge(status)
            parts.append(f"**{r.get('module', r.get('analyzer', ''))}**: {icon}")
            if r.get("tests_run"):
                parts.append(
                    f"  - Run: {r['tests_run']} | Passed: {r.get('tests_passed', 0)} | "
                    f"Failed: {r.get('tests_failed_count', 0)} | Skipped: {r.get('tests_skipped', 0)}"
                )
            err_summary = r.get("test_error_summary", "")
            if err_summary and r.get("tests_failed"):
                parts.append(f"  ```\n{err_summary[:600]}\n  ```")
        return "\n".join(parts) or "_No test data available._"

    def _render_build(self, results: list[dict]) -> str:
        parts = []
        for r in results:
            failed = r.get("build_failed", False)
            icon = "❌ Failed" if failed else "✅ Passed"
            if failed or r.get("build_failed") is not None:
                parts.append(f"**{r.get('module', r.get('analyzer', ''))}**: {icon}")
        return "\n".join(parts) or "_No build data available._"

    def _render_gitleaks(self, security_results: list[dict]) -> str:
        for r in security_results:
            if r.get("tool") == "gitleaks":
                count = r.get("secret_count", 0)
                status = r.get("status", "")
                if count > 0:
                    lines = [f"🚨 **{count} secret(s) detected!** Immediate action required.\n"]
                    for f in r.get("findings", [])[:5]:
                        lines.append(f"- Rule: `{f.get('rule')}` | File: `{f.get('file')}` | Line: {f.get('line')}")
                    return "\n".join(lines)
                return f"✅ No secrets detected. ({_status_badge(status)})"
        return "_Gitleaks not run._"

    def _render_osv(self, security_results: list[dict]) -> str:
        for r in security_results:
            if r.get("tool") in ("osv-scanner", "npm-audit"):
                total = r.get("total", 0)
                critical = r.get("critical_count", 0)
                high = r.get("high_count", 0)
                medium = r.get("medium_count", 0)

                if total == 0:
                    return "✅ No known vulnerabilities found."

                lines = [
                    f"⚠️ **{total} vulnerabilities found** — "
                    f"🔴 Critical: {critical} | 🟠 High: {high} | 🟡 Medium: {medium}\n",
                    "| Package | Version | Severity | CVE | Fixed In |",
                    "|---------|---------|----------|-----|---------|",
                ]
                for v in r.get("vulnerabilities", [])[:10]:
                    lines.append(
                        f"| `{v.get('package')}` | {v.get('version', '?')} | "
                        f"{v.get('severity')} | {v.get('id', v.get('cve_ids', ['?'])[0] if v.get('cve_ids') else '?')} | "
                        f"{v.get('fixed_in', v.get('fix_available', '?'))} |"
                    )
                return "\n".join(lines)
        return "_Dependency scan not run._"

    def _render_semgrep(self, security_results: list[dict]) -> str:
        for r in security_results:
            if r.get("tool") == "semgrep":
                total = r.get("total", 0)
                errors = r.get("error_count", 0)
                warnings = r.get("warning_count", 0)

                if total == 0:
                    return "✅ No Semgrep findings."

                lines = [
                    f"⚠️ **{total} Semgrep findings** — ❌ Errors: {errors} | ⚠️ Warnings: {warnings}\n",
                    "| Rule | File | Line | Severity | Message |",
                    "|------|------|------|----------|---------|",
                ]
                for f in r.get("findings", [])[:10]:
                    msg = f.get("message", "")[:60]
                    lines.append(
                        f"| `{f.get('rule_id', '').split('.')[-1]}` | "
                        f"`{f.get('file')}` | {f.get('line')} | "
                        f"{f.get('severity')} | {msg} |"
                    )
                return "\n".join(lines)
        return "_Semgrep not run._"

    def _render_performance(self, llm: Optional["LLMResult"]) -> str:
        if not llm or not llm.performance_concerns:
            return "_No performance concerns identified._"
        return "\n".join(f"- ⚡ {p}" for p in llm.performance_concerns)

    def _render_observability(self, llm: Optional["LLMResult"]) -> str:
        if not llm or not llm.observability_notes:
            return "_No observability notes._"
        return "\n".join(f"- 📊 {o}" for o in llm.observability_notes)

    def _render_recommendations(self, quality_results: list[dict], llm: Optional["LLMResult"]) -> str:
        lines = []
        # Quality tool recommendations
        for r in quality_results:
            for rec in r.get("recommendations", []):
                priority = rec.get("priority", "P2")
                icon = {"P0": "🚨", "P1": "⚠️", "P2": "💡"}.get(priority, "💡")
                lines.append(f"**[{priority}]** {icon} {rec.get('message')}")
                if rec.get("how_to_enable"):
                    lines.append(f"  > How to enable: `{rec['how_to_enable']}`")

        # LLM recommendations
        if llm:
            for rec in llm.recommendations:
                priority = rec.get("priority", "P2")
                icon = {"P0": "🚨", "P1": "⚠️", "P2": "💡"}.get(priority, "💡")
                file_ref = f" (`{rec['file']}`)" if rec.get("file") else ""
                lines.append(f"**[{priority}]** {icon} {rec.get('message')}{file_ref}")

        return "\n".join(lines) or "_No recommendations._"

    def _render_missing_tests(self, llm: Optional["LLMResult"]) -> str:
        if not llm or not llm.missing_tests:
            return "_No missing tests identified._"
        return "\n".join(f"- 🧪 {t}" for t in llm.missing_tests)

    def _render_dep_diagram(self, diagrams: dict) -> str:
        dep = diagrams.get("dependencies", "")
        if not dep:
            return ""
        return f"\n### 11.3 Dependency Changes\n\n```mermaid\n{dep}\n```\n"

    def _render_pr_checklist(self, llm: Optional["LLMResult"]) -> str:
        items = []
        if llm and llm.pr_checklist:
            items = [f"- [ ] {item}" for item in llm.pr_checklist]
        else:
            items = [
                "- [ ] Code reviewed for security issues",
                "- [ ] Tests added/updated for changed code",
                "- [ ] No secrets or credentials in code",
                "- [ ] Documentation updated if needed",
                "- [ ] Breaking changes documented",
                "- [ ] Performance impact assessed",
            ]
        return "\n".join(items)

    def _render_gate_placeholder(self, scores: dict) -> str:
        return f"> Quality Gate result will be determined in the aggregation job.\n> Current scores: Quality={scores['quality']}, Security={scores['security']}, Tests={scores['tests']}, Overall={scores['overall']}"


def _extract_scores_from_quality_and_security(quality_results, security_results, llm_result):
    """Recompute scores for display."""
    quality_score = 100
    security_score = 100
    test_score = 100

    for q in quality_results:
        if q.get("build_failed"):
            quality_score -= 25
        quality_score -= min(30, q.get("lint_errors", 0) * 2)
        if q.get("typecheck_failed"):
            quality_score -= 15
        if q.get("tests_failed"):
            test_score -= 40
        elif q.get("tests_status") in ("not_configured", "not_run", "skipped"):
            test_score -= 10

    for s in security_results:
        if s.get("secret_count", 0) > 0:
            security_score -= 50
        security_score -= min(40, s.get("critical_count", 0) * 15)
        security_score -= min(20, s.get("high_count", 0) * 5)
        security_score -= min(20, s.get("error_count", 0) * 3)

    if llm_result:
        adj = llm_result.score_adjustments or {}
        quality_score += adj.get("quality", 0)
        security_score += adj.get("security", 0)
        test_score += adj.get("tests", 0)

    quality_score = max(0, min(100, quality_score))
    security_score = max(0, min(100, security_score))
    test_score = max(0, min(100, test_score))
    overall = round(quality_score * 0.4 + security_score * 0.4 + test_score * 0.2)

    return {"quality": quality_score, "security": security_score, "tests": test_score, "overall": overall}
