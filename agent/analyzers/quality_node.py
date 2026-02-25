"""
agent/analyzers/quality_node.py — Node.js quality analyzer.
Detects npm/pnpm/yarn, runs ESLint, tests (jest/vitest/mocha), build.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.analyzers.base import BaseAnalyzer


class NodeQualityAnalyzer(BaseAnalyzer):
    def run(self) -> dict[str, Any]:
        module_path = self.module.path or "."
        pm = self.module.package_manager or "npm"
        pkg_json_path = Path(module_path) / "package.json"

        result: dict[str, Any] = {
            "analyzer": "NodeQualityAnalyzer",
            "stack": "node",
            "module": self.module.name,
            "package_manager": pm,
            "tests_status": "not_run",
            "tests_failed": False,
            "build_failed": False,
            "lint_errors": 0,
            "lint_warnings": 0,
            "lint_output": "",
            "test_output": "",
            "warnings": [],
            "recommendations": [],
        }

        # Read package.json
        pkg = {}
        if pkg_json_path.exists():
            try:
                pkg = json.loads(pkg_json_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                result["warnings"].append("Could not parse package.json")

        scripts = pkg.get("scripts", {})
        run_prefix = [pm, "run"] if pm != "npm" else ["npm", "run"]

        # 1. ESLint
        self._run_eslint(module_path, pm, scripts, result)

        # 2. Tests
        self._run_tests(module_path, pm, run_prefix, scripts, result)

        # 3. Build (optional, non-blocking)
        if "build" in scripts:
            rc, _, stderr = self._run_cmd(
                run_prefix + ["build"],
                cwd=module_path, timeout=300,
            )
            result["build_failed"] = rc != 0
            if rc != 0:
                result["warnings"].append(f"Build failed: {stderr[:500]}")

        return result

    def _run_eslint(self, module_path: str, pm: str, scripts: dict, result: dict) -> None:
        # Check for eslint script or binary
        has_eslint_script = "lint" in scripts
        eslint_bin = Path(module_path) / "node_modules/.bin/eslint"
        has_eslint_binary = eslint_bin.exists()

        if not has_eslint_script and not has_eslint_binary:
            result["recommendations"].append({
                "priority": "P2",
                "message": "ESLint not configured. Add ESLint for code quality enforcement.",
                "how_to_enable": f"npm install --save-dev eslint && npx eslint --init",
            })
            return

        if has_eslint_script:
            run_prefix = [pm, "run"] if pm != "npm" else ["npm", "run"]
            cmd = run_prefix + ["lint", "--", "--format=json"]
        else:
            cmd = [str(eslint_bin), ".", "--ext", ".js,.jsx,.ts,.tsx", "--format", "json", "--max-warnings", "0"]

        rc, stdout, stderr = self._run_cmd(cmd, cwd=module_path, timeout=120)

        # Try to parse JSON output
        try:
            eslint_results = json.loads(stdout)
            errors = sum(r.get("errorCount", 0) for r in eslint_results)
            warnings = sum(r.get("warningCount", 0) for r in eslint_results)
            result["lint_errors"] = errors
            result["lint_warnings"] = warnings
            result["lint_output"] = _summarize_eslint(eslint_results)
        except (json.JSONDecodeError, TypeError):
            # Fallback: count lines with "error" / "warning"
            lines = (stdout + stderr).splitlines()
            result["lint_errors"] = sum(1 for l in lines if " error " in l.lower())
            result["lint_warnings"] = sum(1 for l in lines if " warning " in l.lower())
            result["lint_output"] = "\n".join(lines[:30])

    def _run_tests(self, module_path: str, pm: str, run_prefix: list, scripts: dict, result: dict) -> None:
        test_cmd = None

        # Detect test runner
        if "test" in scripts:
            test_cmd = run_prefix + ["test", "--", "--passWithNoTests", "--ci"]
        elif "vitest" in str(scripts):
            test_cmd = run_prefix + ["vitest", "run"]
        else:
            # Check for jest/vitest/mocha binaries
            for runner in ["jest", "vitest", "mocha"]:
                bin_path = Path(module_path) / f"node_modules/.bin/{runner}"
                if bin_path.exists():
                    if runner == "jest":
                        test_cmd = [str(bin_path), "--passWithNoTests", "--ci", "--json"]
                    elif runner == "vitest":
                        test_cmd = [str(bin_path), "run"]
                    else:
                        test_cmd = [str(bin_path)]
                    break

        if not test_cmd:
            result["tests_status"] = "not_configured"
            result["recommendations"].append({
                "priority": "P1",
                "message": "No test runner detected. Add Jest or Vitest for unit testing.",
                "how_to_enable": "npm install --save-dev jest && add 'test': 'jest' to package.json scripts",
            })
            return

        rc, stdout, stderr = self._run_cmd(test_cmd, cwd=module_path, timeout=300)
        result["tests_status"] = "passed" if rc == 0 else "failed"
        result["tests_failed"] = rc != 0

        # Try to parse Jest JSON output
        try:
            jest_result = json.loads(stdout)
            result["tests_run"] = jest_result.get("numTotalTests", 0)
            result["tests_passed"] = jest_result.get("numPassedTests", 0)
            result["tests_failed_count"] = jest_result.get("numFailedTests", 0)
            result["test_suites"] = jest_result.get("numTotalTestSuites", 0)
        except (json.JSONDecodeError, TypeError):
            output_lines = (stdout + stderr).splitlines()
            result["test_output"] = "\n".join(output_lines[:30])


def _summarize_eslint(results: list) -> str:
    """Summarize top ESLint errors."""
    issues = []
    for file_result in results[:10]:
        filepath = file_result.get("filePath", "")
        for msg in file_result.get("messages", [])[:5]:
            severity = "error" if msg.get("severity") == 2 else "warn"
            issues.append(
                f"  [{severity}] {filepath}:{msg.get('line')} — {msg.get('message')} ({msg.get('ruleId')})"
            )
    return "\n".join(issues)
