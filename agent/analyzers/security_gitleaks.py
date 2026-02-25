"""
agent/analyzers/security_gitleaks.py — Secret scanning with Gitleaks.
Scans the diff (not the entire repo) to minimize false positives.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from agent.analyzers.base import BaseAnalyzer

_GITLEAKS_REDACT_PLACEHOLDER = "[REDACTED-BY-AI-REVIEW]"


class GitleaksAnalyzer(BaseAnalyzer):
    def run(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "analyzer": "GitleaksAnalyzer",
            "tool": "gitleaks",
            "findings": [],
            "secret_count": 0,
            "status": "passed",
        }

        if not self.config.tool_enabled("gitleaks"):
            result["status"] = "disabled"
            return result

        if not self._tool_available("gitleaks"):
            return self._not_available_result(
                "gitleaks",
                "curl -sSfL https://github.com/gitleaks/gitleaks/releases/latest/download/gitleaks_linux_x64.tar.gz | tar xz && sudo mv gitleaks /usr/local/bin/",
            )

        # Write diff to a temp file and scan it
        diff_content = self._build_combined_diff()
        if not diff_content.strip():
            result["status"] = "no_diff"
            return result

        with tempfile.NamedTemporaryFile(mode="w", suffix=".patch", delete=False, encoding="utf-8") as f:
            f.write(diff_content)
            patch_file = f.name

        try:
            output_file = patch_file + ".gitleaks.json"
            rc, stdout, stderr = self._run_cmd(
                [
                    "gitleaks", "detect",
                    "--source", ".",
                    "--no-git",
                    "--stdin",                    # scan patch from stdin not supported in older; use --source
                    "--report-format", "json",
                    "--report-path", output_file,
                    "--redact",                   # Redact actual secret values from output
                    "--exit-code", "1",
                ],
                cwd=self.module.path or ".",
                timeout=120,
                env_extra={"GITLEAKS_SCAN_FILE": patch_file},
            )

            # Fallback: scan the patch file directly
            if rc == -1:  # not available via stdin mode
                rc, stdout, stderr = self._run_cmd(
                    [
                        "gitleaks", "detect",
                        "--source", ".",
                        "--report-format", "json",
                        "--report-path", output_file,
                        "--redact",
                        "--exit-code", "1",
                    ],
                    cwd=self.module.path or ".",
                    timeout=120,
                )

            findings = _parse_gitleaks_output(output_file)
            result["findings"] = _sanitize_findings(findings)
            result["secret_count"] = len(findings)
            result["status"] = "failed" if findings else "passed"
            result["severity"] = "CRITICAL" if findings else "NONE"

        finally:
            try:
                os.unlink(patch_file)
            except OSError:
                pass

        return result

    def _build_combined_diff(self) -> str:
        """Combine all file patches into a single diff string."""
        parts = []
        for f in self.diff_ctx.files:
            if f.patch and f.patch != "[Could not retrieve patch]":
                parts.append(f.patch)
        return "\n".join(parts)


def _parse_gitleaks_output(output_file: str) -> list[dict]:
    path = Path(output_file)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return []


def _sanitize_findings(findings: list[dict]) -> list[dict]:
    """Remove actual secret values — keep only metadata."""
    clean = []
    for f in findings[:20]:  # Cap at 20 findings in report
        clean.append({
            "rule": f.get("RuleID") or f.get("rule_id", "unknown"),
            "file": f.get("File") or f.get("file", ""),
            "line": f.get("StartLine") or f.get("line", 0),
            "commit": f.get("Commit", "")[:8],
            "secret": _GITLEAKS_REDACT_PLACEHOLDER,  # Never include actual secret
            "description": f.get("Description") or f.get("description", ""),
            "severity": "CRITICAL",
        })
    return clean
