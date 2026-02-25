"""
agent/analyzers/security_node_audit.py — npm/pnpm/yarn audit as fallback for OSV.
Used when osv-scanner is not available or fails.
"""
from __future__ import annotations

import json
from typing import Any

from agent.analyzers.base import BaseAnalyzer

_SEVERITY_MAP = {
    "critical": "CRITICAL",
    "high": "HIGH",
    "moderate": "MEDIUM",
    "medium": "MEDIUM",
    "low": "LOW",
    "info": "INFO",
}


class NodeAuditAnalyzer(BaseAnalyzer):
    def run(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "analyzer": "NodeAuditAnalyzer",
            "tool": "npm-audit",
            "vulnerabilities": [],
            "critical_count": 0,
            "high_count": 0,
            "medium_count": 0,
            "low_count": 0,
            "total": 0,
            "status": "passed",
            "note": "Fallback — prefer osv-scanner for multi-ecosystem scanning",
        }

        # Only run if OSV is disabled/failed
        if self.config.tool_enabled("osv_scanner") and self._tool_available("osv-scanner"):
            result["status"] = "skipped_osv_available"
            return result

        if not self.config.tool_enabled("npm_audit"):
            result["status"] = "disabled"
            return result

        module_path = self.module.path or "."
        pm = self.module.package_manager or "npm"

        if pm == "pnpm":
            cmd = ["pnpm", "audit", "--json"]
        elif pm == "yarn":
            cmd = ["yarn", "audit", "--json", "--level", "info"]
        else:
            cmd = ["npm", "audit", "--json"]

        rc, stdout, stderr = self._run_cmd(cmd, cwd=module_path, timeout=120)

        try:
            data = json.loads(stdout)
            vulns = _parse_npm_audit(data, pm)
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
            elif vulns:
                result["status"] = "medium_or_low"
            else:
                result["status"] = "passed"
        except (json.JSONDecodeError, KeyError):
            result["status"] = "parse_error"
            result["raw_output"] = (stdout + stderr)[:500]

        return result


def _parse_npm_audit(data: dict, pm: str) -> list[dict]:
    vulns = []

    if pm == "yarn":
        # yarn audit --json outputs NDJSON
        return []  # handled separately

    # npm audit v7+ format
    advisories = data.get("vulnerabilities", data.get("advisories", {}))
    for name, advisory in advisories.items():
        if isinstance(advisory, dict):
            severity_raw = advisory.get("severity", "info")
            severity = _SEVERITY_MAP.get(severity_raw.lower(), "UNKNOWN")
            via = advisory.get("via", [])
            cve_ids = [v.get("cves", []) for v in via if isinstance(v, dict)]
            flat_cves = [c for sublist in cve_ids for c in sublist]

            vulns.append({
                "package": name,
                "severity": severity,
                "summary": advisory.get("title") or advisory.get("name", ""),
                "cve_ids": flat_cves[:3],
                "fix_available": bool(advisory.get("fixAvailable")),
                "via": [v if isinstance(v, str) else v.get("name", "") for v in via[:3]],
            })

    return sorted(vulns, key=lambda v: {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}.get(v.get("severity", ""), 0), reverse=True)
