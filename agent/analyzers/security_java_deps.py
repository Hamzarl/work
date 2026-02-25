"""
agent/analyzers/security_java_deps.py — Java dependency security checks.
Uses OWASP Dependency Check if configured, otherwise signals it's not available
with clear setup instructions.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from agent.analyzers.base import BaseAnalyzer


class JavaDepsAnalyzer(BaseAnalyzer):
    def run(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "analyzer": "JavaDepsAnalyzer",
            "tool": "owasp-dependency-check",
            "vulnerabilities": [],
            "critical_count": 0,
            "high_count": 0,
            "medium_count": 0,
            "low_count": 0,
            "total": 0,
            "status": "not_configured",
        }

        cfg = self.config.get("owasp_dependency_check", {})
        if not cfg.get("enabled", False) and not self.config.tool_enabled("owasp_dependency_check"):
            result["status"] = "not_configured"
            result["message"] = (
                "OWASP Dependency Check not enabled. "
                "Set owasp_dependency_check.enabled: true in ai-review.config.yml "
                "and provide NVD_API_KEY secret."
            )
            result["how_to_enable"] = (
                "1. Add owasp_dependency_check.enabled: true to ai-review.config.yml\n"
                "2. Add OWASP_NVD_API_KEY to GitHub secrets (get key: https://nvd.nist.gov/developers/request-an-api-key)\n"
                "3. Add dependency-check Maven/Gradle plugin to your build"
            )

            # Still scan pom.xml / build.gradle for known vulnerable patterns
            self._heuristic_scan(result)
            return result

        # Try running dependency-check CLI
        if not self._tool_available("dependency-check"):
            result["status"] = "not_installed"
            result["how_to_install"] = (
                "Download OWASP Dependency Check CLI: "
                "https://github.com/jeremylong/DependencyCheck/releases"
            )
            return result

        module_path = self.module.path or "."
        build_tool = self.module.build_tool or "maven"
        nvd_api_key = self.config.get("owasp_dependency_check.nvd_api_key") or ""
        fail_cvss = self.config.get("owasp_dependency_check.fail_on_cvss", 7)

        output_dir = tempfile.mkdtemp()
        cmd = [
            "dependency-check",
            "--project", self.module.name,
            "--scan", module_path,
            "--format", "JSON",
            "--out", output_dir,
            "--failOnCVSS", str(fail_cvss),
        ]
        if nvd_api_key:
            cmd += ["--nvdApiKey", nvd_api_key]

        rc, stdout, stderr = self._run_cmd(cmd, cwd=".", timeout=900)
        vulns = _parse_dependency_check_json(Path(output_dir) / "dependency-check-report.json")

        result["vulnerabilities"] = vulns[:50]
        result["critical_count"] = sum(1 for v in vulns if v.get("severity") == "CRITICAL")
        result["high_count"] = sum(1 for v in vulns if v.get("severity") == "HIGH")
        result["medium_count"] = sum(1 for v in vulns if v.get("severity") == "MEDIUM")
        result["total"] = len(vulns)
        result["status"] = "failed" if (result["critical_count"] + result["high_count"]) > 0 else "passed"

        return result

    def _heuristic_scan(self, result: dict) -> None:
        """Quick scan of pom.xml / build.gradle for obviously outdated versions."""
        module_path = self.module.path or "."
        recommendations = []

        pom = Path(module_path) / "pom.xml"
        if pom.exists():
            content = pom.read_text(encoding="utf-8", errors="ignore")
            # Detect log4j < 2.17
            if re.search(r"log4j.*2\.(0|1[0-6])\.", content):
                recommendations.append({
                    "severity": "CRITICAL",
                    "message": "Possible vulnerable Log4j version detected in pom.xml — upgrade to 2.17.2+",
                    "cve": "CVE-2021-44228",
                })
            # Detect spring < 5.3.x
            if re.search(r"spring.*5\.(0|1|2)\.", content):
                recommendations.append({
                    "severity": "HIGH",
                    "message": "Spring Framework < 5.3 detected — upgrade recommended",
                })

        result["heuristic_findings"] = recommendations
        if recommendations:
            result["status"] = "heuristic_findings"
            result["high_count"] += sum(1 for r in recommendations if r["severity"] in ("CRITICAL", "HIGH"))


def _parse_dependency_check_json(json_path: Path) -> list[dict]:
    if not json_path.exists():
        return []
    import json
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        vulns = []
        for dep in data.get("dependencies", []):
            for vuln in dep.get("vulnerabilities", []):
                cvss_v3 = vuln.get("cvssv3", {})
                cvss_v2 = vuln.get("cvssv2", {})
                base_score = cvss_v3.get("baseScore") or cvss_v2.get("score", 0)
                severity = _score_to_severity(float(base_score or 0))
                vulns.append({
                    "cve": vuln.get("name", ""),
                    "package": dep.get("fileName", ""),
                    "severity": severity,
                    "cvss_score": base_score,
                    "summary": vuln.get("description", "")[:200],
                })
        return sorted(vulns, key=lambda v: {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}.get(v["severity"], 0), reverse=True)
    except Exception:
        return []


def _score_to_severity(score: float) -> str:
    if score >= 9.0:
        return "CRITICAL"
    elif score >= 7.0:
        return "HIGH"
    elif score >= 4.0:
        return "MEDIUM"
    else:
        return "LOW"
