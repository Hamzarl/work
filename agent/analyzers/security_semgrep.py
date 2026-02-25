"""
agent/analyzers/security_semgrep.py — SAST analysis with Semgrep.
Runs configured rulesets focused on changed files only.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from agent.analyzers.base import BaseAnalyzer


class SemgrepAnalyzer(BaseAnalyzer):
    def run(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "analyzer": "SemgrepAnalyzer",
            "tool": "semgrep",
            "findings": [],
            "error_count": 0,
            "warning_count": 0,
            "info_count": 0,
            "status": "passed",
        }

        if not self.config.tool_enabled("semgrep"):
            result["status"] = "disabled"
            return result

        if not self._tool_available("semgrep"):
            return self._not_available_result(
                "semgrep",
                "pip install semgrep",
            )

        # Build list of changed files to target
        changed_files = [
            f.path for f in self.diff_ctx.files
            if f.file_type in ("backend", "frontend", "config")
               and not f.path.endswith((".min.js", ".min.css"))
        ]

        if not changed_files:
            result["status"] = "no_relevant_files"
            return result

        # Prepare Semgrep config from ai-review.config.yml
        rulesets = self.config.get("semgrep.rulesets", ["p/default", "p/owasp-top-ten"])
        max_findings = self.config.get("semgrep.max_findings", 50)

        # Write target file list
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8"
        ) as f:
            for path in changed_files:
                f.write(path + "\n")
            targets_file = f.name

        output_file = tempfile.mktemp(suffix=".json")

        try:
            # Build ruleset args
            ruleset_args = []
            for rs in rulesets:
                ruleset_args += ["--config", rs]

            cmd = (
                ["semgrep", "scan"]
                + ruleset_args
                + [
                    "--json",
                    "--output", output_file,
                    "--no-rewrite-rule-ids",
                    "--quiet",
                    "--timeout", "60",
                    "--max-target-bytes", "1000000",
                ]
                + changed_files[:50]  # Semgrep accepts file list directly
            )

            rc, stdout, stderr = self._run_cmd(
                cmd,
                cwd=self.module.path or ".",
                timeout=300,
            )

            # Parse output
            findings = _parse_semgrep_output(output_file)
            findings = findings[:max_findings]

            result["findings"] = findings
            result["error_count"] = sum(1 for f in findings if f.get("severity") in ("ERROR", "CRITICAL"))
            result["warning_count"] = sum(1 for f in findings if f.get("severity") == "WARNING")
            result["info_count"] = sum(1 for f in findings if f.get("severity") == "INFO")
            result["total"] = len(findings)

            if result["error_count"] > 0:
                result["status"] = "failed"
            elif result["warning_count"] > 0:
                result["status"] = "warning"
            else:
                result["status"] = "passed"

        finally:
            for tmp in [targets_file, output_file]:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

        return result


def _parse_semgrep_output(output_file: str) -> list[dict]:
    path = Path(output_file)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        results = data.get("results", [])
        findings = []
        for r in results:
            findings.append({
                "rule_id": r.get("check_id", ""),
                "file": r.get("path", ""),
                "line": r.get("start", {}).get("line", 0),
                "severity": r.get("extra", {}).get("severity", "INFO").upper(),
                "message": r.get("extra", {}).get("message", ""),
                "cwe": r.get("extra", {}).get("metadata", {}).get("cwe", []),
                "owasp": r.get("extra", {}).get("metadata", {}).get("owasp", []),
                "fix": r.get("extra", {}).get("fix", ""),
            })
        return findings
    except Exception:
        return []
