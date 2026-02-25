"""
agent/analyzers/quality_java.py — Java quality analyzer.
Runs Maven or Gradle tests, checkstyle, spotbugs if configured.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from agent.analyzers.base import BaseAnalyzer


class JavaQualityAnalyzer(BaseAnalyzer):
    def run(self) -> dict[str, Any]:
        build_tool = self.module.build_tool or "maven"
        module_path = self.module.path or "."
        result: dict[str, Any] = {
            "analyzer": "JavaQualityAnalyzer",
            "stack": "java",
            "module": self.module.name,
            "build_tool": build_tool,
            "tests_status": "not_run",
            "tests_failed": False,
            "build_failed": False,
            "lint_errors": 0,
            "checkstyle_issues": [],
            "spotbugs_issues": [],
            "warnings": [],
            "recommendations": [],
        }

        if build_tool == "gradle":
            self._run_gradle(module_path, result)
        else:
            self._run_maven(module_path, result)

        return result

    # ── Maven ────────────────────────────────────────────────────────────────
    def _run_maven(self, module_path: str, result: dict) -> None:
        mvn_cmd = "./mvnw" if Path(module_path + "/mvnw").exists() else "mvn"

        # Check if mvn is available
        if not self._tool_available(mvn_cmd.lstrip("./")) and mvn_cmd == "mvn":
            result["status"] = "not_available"
            result["warnings"].append("Maven not found — install Maven or use mvnw wrapper")
            return

        # Compile + test
        self.logger.info("Running Maven test for %s", self.module.name)
        rc, stdout, stderr = self._run_cmd(
            [mvn_cmd, "-q", "-B", "--no-transfer-progress", "test", "-DfailIfNoTests=false"],
            cwd=module_path,
            timeout=600,
        )
        result["tests_status"] = "passed" if rc == 0 else "failed"
        result["tests_failed"] = rc != 0
        if rc != 0:
            result["build_failed"] = "BUILD FAILURE" in stdout + stderr
            result["test_error_summary"] = _extract_maven_failures(stdout + stderr)

        # Parse surefire XML if present
        surefire_stats = _parse_surefire_reports(Path(module_path) / "target/surefire-reports")
        result.update(surefire_stats)

        # Checkstyle (if plugin present in pom.xml)
        pom = Path(module_path) / "pom.xml"
        if pom.exists() and "checkstyle" in pom.read_text(encoding="utf-8", errors="ignore").lower():
            cs_rc, cs_out, _ = self._run_cmd(
                [mvn_cmd, "-q", "-B", "checkstyle:checkstyle", "-Dcheckstyle.failOnViolation=false"],
                cwd=module_path, timeout=300,
            )
            result["checkstyle_issues"] = _parse_checkstyle_xml(
                Path(module_path) / "target/site/checkstyle-result.xml"
            )
            result["lint_errors"] = len(result["checkstyle_issues"])
        else:
            result["recommendations"].append({
                "priority": "P2",
                "message": "Checkstyle not configured. Add maven-checkstyle-plugin to pom.xml for code style enforcement.",
                "how_to_enable": "Add <plugin>maven-checkstyle-plugin</plugin> to <build><plugins> in pom.xml",
            })

        # SpotBugs
        if pom.exists() and "spotbugs" in pom.read_text(encoding="utf-8", errors="ignore").lower():
            sb_rc, sb_out, _ = self._run_cmd(
                [mvn_cmd, "-q", "-B", "spotbugs:spotbugs"],
                cwd=module_path, timeout=300,
            )
            result["spotbugs_issues"] = _parse_spotbugs_xml(
                Path(module_path) / "target/spotbugsXml.xml"
            )
        else:
            result["recommendations"].append({
                "priority": "P2",
                "message": "SpotBugs not configured. Add spotbugs-maven-plugin for static bug detection.",
                "how_to_enable": "Add <plugin>spotbugs-maven-plugin</plugin> with <goal>check</goal> to pom.xml",
            })

    # ── Gradle ───────────────────────────────────────────────────────────────
    def _run_gradle(self, module_path: str, result: dict) -> None:
        gradle_cmd = "./gradlew" if Path(module_path + "/gradlew").exists() else "gradle"

        self.logger.info("Running Gradle test for %s", self.module.name)
        rc, stdout, stderr = self._run_cmd(
            [gradle_cmd, "test", "--no-daemon", "-q"],
            cwd=module_path,
            timeout=600,
        )
        result["tests_status"] = "passed" if rc == 0 else "failed"
        result["tests_failed"] = rc != 0
        if rc != 0:
            result["build_failed"] = "BUILD FAILED" in stdout + stderr
            result["test_error_summary"] = _extract_gradle_failures(stdout + stderr)

        # Parse test XML reports
        reports_dir = Path(module_path) / "build/test-results"
        if reports_dir.exists():
            stats = _parse_surefire_reports(reports_dir)
            result.update(stats)

        # Check for checkstyle task
        build_gradle = Path(module_path) / "build.gradle"
        build_gradle_kts = Path(module_path) / "build.gradle.kts"
        build_file_content = ""
        for bf in [build_gradle, build_gradle_kts]:
            if bf.exists():
                build_file_content = bf.read_text(encoding="utf-8", errors="ignore")
                break

        if "checkstyle" in build_file_content.lower():
            cs_rc, _, _ = self._run_cmd(
                [gradle_cmd, "checkstyleMain", "--no-daemon", "-q"],
                cwd=module_path, timeout=300,
            )
        else:
            result["recommendations"].append({
                "priority": "P2",
                "message": "Checkstyle not configured in Gradle.",
                "how_to_enable": "Apply 'checkstyle' plugin in build.gradle",
            })


# ── Helpers ──────────────────────────────────────────────────────────────────
def _extract_maven_failures(output: str) -> str:
    lines = output.splitlines()
    failures = [l for l in lines if any(k in l for k in ["FAILED", "ERROR", "Tests run:", "BUILD FAILURE"])]
    return "\n".join(failures[:20])


def _extract_gradle_failures(output: str) -> str:
    lines = output.splitlines()
    failures = [l for l in lines if any(k in l for k in ["FAILED", "Exception", "Error:", "BUILD FAILED"])]
    return "\n".join(failures[:20])


def _parse_surefire_reports(reports_dir: Path) -> dict:
    """Parse JUnit XML test reports."""
    stats = {"tests_run": 0, "tests_passed": 0, "tests_failed_count": 0, "tests_errors": 0, "tests_skipped": 0}
    if not reports_dir.exists():
        return stats
    try:
        import xml.etree.ElementTree as ET
        for xml_file in reports_dir.rglob("TEST-*.xml"):
            tree = ET.parse(xml_file)
            root = tree.getroot()
            stats["tests_run"] += int(root.get("tests", 0))
            stats["tests_failed_count"] += int(root.get("failures", 0))
            stats["tests_errors"] += int(root.get("errors", 0))
            stats["tests_skipped"] += int(root.get("skipped", 0))
        stats["tests_passed"] = stats["tests_run"] - stats["tests_failed_count"] - stats["tests_errors"]
    except Exception:
        pass
    return stats


def _parse_checkstyle_xml(xml_path: Path) -> list[dict]:
    issues = []
    if not xml_path.exists():
        return issues
    try:
        import xml.etree.ElementTree as ET
        tree = ET.parse(xml_path)
        for file_elem in tree.getroot().findall("file"):
            fname = file_elem.get("name", "")
            for err in file_elem.findall("error"):
                issues.append({
                    "file": fname,
                    "line": err.get("line"),
                    "severity": err.get("severity"),
                    "message": err.get("message"),
                    "rule": err.get("source", "").split(".")[-1],
                })
    except Exception:
        pass
    return issues[:50]


def _parse_spotbugs_xml(xml_path: Path) -> list[dict]:
    issues = []
    if not xml_path.exists():
        return issues
    try:
        import xml.etree.ElementTree as ET
        tree = ET.parse(xml_path)
        for bug in tree.getroot().findall("BugInstance"):
            location = bug.find("SourceLine")
            issues.append({
                "type": bug.get("type"),
                "priority": bug.get("priority"),
                "category": bug.get("category"),
                "class": bug.find("Class").get("classname") if bug.find("Class") is not None else "",
                "line": location.get("start") if location is not None else "",
                "message": bug.findtext("LongMessage", ""),
            })
    except Exception:
        pass
    return issues[:30]
