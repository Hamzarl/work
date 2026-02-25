"""
agent/analyzers/security_deps_osv.py — Dependency vulnerability scan via OSV Scanner.
Covers npm, pnpm, yarn, Maven, Gradle, pip, Go, and more.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from agent.analyzers.base import BaseAnalyzer

_SEVERITY_ORDER = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1, "UNKNOWN": 0}


class OSVAnalyzer(BaseAnalyzer):
    def run(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "analyzer": "OSVAnalyzer",
            "tool": "osv-scanner",
            "vulnerabilities": [],
            "critical_count": 0,
            "high_count": 0,
            "medium_count": 0,
            "low_count": 0,
            "total": 0,
            "status": "passed",
        }

        if not self.config.tool_enabled("osv_scanner"):
            result["status"] = "disabled"
            return result

        if not self._tool_available("osv-scanner"):
            return self._not_available_result(
                "osv-scanner",
                "Install: https://google.github.io/osv-scanner/installation/",
            )

        module_path = self.module.path or "."
        output_file = tempfile.mktemp(suffix=".json")

        try:
            rc, stdout, stderr = self._run_cmd(
                [
                    "osv-scanner",
                    "--format", "json",
                    "--output", output_file,
                    "--recursive",
                    module_path,
                ],
                cwd=".",
                timeout=300,
            )

            vulns = _parse_osv_output(output_file)
            result["vulnerabilities"] = vulns[:50]
            result["critical_count"] = sum(1 for v in vulns if v.get("severity") == "CRITICAL")
            result["high_count"] = sum(1 for v in vulns if v.get("severity") == "HIGH")
            result["medium_count"] = sum(1 for v in vulns if v.get("severity") == "MEDIUM")
            result["low_count"] = sum(1 for v in vulns if v.get("severity") == "LOW")
            result["total"] = len(vulns)

            if result["critical_count"] > 0:
                result["status"] = "critical"
            elif result["high_count"] > 0:
                result["status"] = "high"
            elif result["medium_count"] > 0:
                result["status"] = "medium"
            elif vulns:
                result["status"] = "low"
            else:
                result["status"] = "passed"

        finally:
            try:
                os.unlink(output_file)
            except OSError:
                pass

        return result


def _parse_osv_output(output_file: str) -> list[dict]:
    path = Path(output_file)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        results = data.get("results", [])
        vulns = []

        for result in results:
            source = result.get("source", {})
            pkg_path = source.get("path", "")
            for pkg in result.get("packages", []):
                pkg_name = pkg.get("package", {}).get("name", "")
                pkg_version = pkg.get("package", {}).get("version", "")
                for vuln in pkg.get("vulnerabilities", []):
                    severity = _highest_severity(vuln.get("severity", []))
                    vulns.append({
                        "id": vuln.get("id", ""),
                        "package": pkg_name,
                        "version": pkg_version,
                        "source_file": pkg_path,
                        "severity": severity,
                        "summary": vuln.get("summary", ""),
                        "aliases": vuln.get("aliases", [])[:3],
                        "cvss_score": _extract_cvss_score(vuln.get("severity", [])),
                        "fixed_in": _extract_fix(vuln, pkg_name),
                    })

        # Sort by severity descending
        vulns.sort(key=lambda v: _SEVERITY_ORDER.get(v.get("severity", ""), 0), reverse=True)
        return vulns

    except Exception:
        return []


def _highest_severity(severities: list) -> str:
    best = "UNKNOWN"
    best_score = -1
    for s in severities:
        stype = s.get("type", "")
        score_str = s.get("score", "")
        # CVSS_V3 format: "CVSS:3.1/AV:N/..."
        if stype == "CVSS_V3" and score_str:
            try:
                # Extract base score from vector if possible
                pass
            except Exception:
                pass
        # Use database-specific severity
        rating = s.get("type", "")
        if rating == "CVSS_V3":
            val = _cvss_to_severity(score_str)
            if _SEVERITY_ORDER.get(val, 0) > best_score:
                best = val
                best_score = _SEVERITY_ORDER.get(val, 0)
    # Fallback based on OSV ecosystem severity
    if best == "UNKNOWN" and severities:
        for s in severities:
            rating = (s.get("score") or "").upper()
            for sev in ["CRITICAL", "HIGH", "MEDIUM", "LOW"]:
                if sev in rating:
                    best = sev
                    break
    return best


def _cvss_to_severity(score_str: str) -> str:
    """Map CVSS score string to severity label."""
    try:
        score = float(score_str.split("/")[0]) if "/" in score_str else float(score_str)
        if score >= 9.0:
            return "CRITICAL"
        elif score >= 7.0:
            return "HIGH"
        elif score >= 4.0:
            return "MEDIUM"
        else:
            return "LOW"
    except (ValueError, IndexError):
        return "UNKNOWN"


def _extract_cvss_score(severities: list) -> str:
    for s in severities:
        if s.get("type") in ("CVSS_V3", "CVSS_V2"):
            return s.get("score", "")
    return ""


def _extract_fix(vuln: dict, pkg_name: str) -> str:
    for affected in vuln.get("affected", []):
        if affected.get("package", {}).get("name") == pkg_name:
            ranges = affected.get("ranges", [])
            for r in ranges:
                for event in r.get("events", []):
                    fixed = event.get("fixed")
                    if fixed:
                        return fixed
    return ""
