"""
agent/analyzers/quality_angular.py — Angular / Nx quality analyzer.
Runs ng lint, ng test, ng build (or nx equivalents).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.analyzers.base import BaseAnalyzer


class AngularQualityAnalyzer(BaseAnalyzer):
    def run(self) -> dict[str, Any]:
        module_path = self.module.path or "."
        pm = self.module.package_manager or "npm"
        run_prefix = [pm, "run"] if pm != "npm" else ["npm", "run"]

        result: dict[str, Any] = {
            "analyzer": "AngularQualityAnalyzer",
            "stack": "angular",
            "module": self.module.name,
            "package_manager": pm,
            "tests_status": "not_run",
            "tests_failed": False,
            "build_failed": False,
            "lint_errors": 0,
            "lint_warnings": 0,
            "warnings": [],
            "recommendations": [],
        }

        # Detect Nx or Angular CLI
        is_nx = (Path(module_path) / "nx.json").exists()
        result["build_framework"] = "nx" if is_nx else "angular-cli"

        pkg = {}
        pkg_json = Path(module_path) / "package.json"
        if pkg_json.exists():
            try:
                pkg = json.loads(pkg_json.read_text())
            except Exception:
                pass
        scripts = pkg.get("scripts", {})

        # 1. TypeScript typecheck via tsconfig
        self._run_typecheck(module_path, result)

        # 2. ESLint
        self._run_lint(module_path, pm, run_prefix, scripts, is_nx, result)

        # 3. Build
        self._run_build(module_path, pm, run_prefix, scripts, is_nx, result)

        # 4. Tests (optional based on config)
        if self.config.tool_enabled("ng_test"):
            self._run_tests(module_path, pm, run_prefix, scripts, is_nx, result)

        return result

    def _run_typecheck(self, module_path: str, result: dict) -> None:
        tsconfig = Path(module_path) / "tsconfig.json"
        if not tsconfig.exists():
            return

        tsc_bin = Path(module_path) / "node_modules/.bin/tsc"
        tsc_cmd = str(tsc_bin) if tsc_bin.exists() else "tsc"

        rc, stdout, stderr = self._run_cmd(
            [tsc_cmd, "--noEmit", "--project", "tsconfig.json"],
            cwd=module_path, timeout=180,
        )
        result["typecheck_status"] = "passed" if rc == 0 else "failed"
        result["typecheck_failed"] = rc != 0
        if rc != 0:
            result["lint_errors"] += (stdout + stderr).count(": error TS")

    def _run_lint(self, module_path: str, pm: str, run_prefix: list, scripts: dict, is_nx: bool, result: dict) -> None:
        lint_cmd = None

        if "lint" in scripts:
            lint_cmd = run_prefix + ["lint"]
        elif is_nx:
            lint_cmd = ["npx", "nx", "lint", "--skip-nx-cache"]
        else:
            ng_bin = Path(module_path) / "node_modules/.bin/ng"
            if ng_bin.exists():
                lint_cmd = [str(ng_bin), "lint"]

        if not lint_cmd:
            result["recommendations"].append({
                "priority": "P1",
                "message": "Angular lint not configured.",
                "how_to_enable": "ng add @angular-eslint/schematics",
            })
            return

        rc, stdout, stderr = self._run_cmd(lint_cmd, cwd=module_path, timeout=180)
        output = stdout + stderr
        result["lint_errors"] = output.lower().count("error:")
        result["lint_warnings"] = output.lower().count("warning:")
        result["lint_output"] = "\n".join(output.splitlines()[:30])

    def _run_build(self, module_path: str, pm: str, run_prefix: list, scripts: dict, is_nx: bool, result: dict) -> None:
        build_cmd = None

        if "build" in scripts:
            build_cmd = run_prefix + ["build", "--configuration=production"]
        elif is_nx:
            build_cmd = ["npx", "nx", "build", "--skip-nx-cache"]
        else:
            ng_bin = Path(module_path) / "node_modules/.bin/ng"
            if ng_bin.exists():
                build_cmd = [str(ng_bin), "build", "--configuration=production"]

        if not build_cmd:
            result["warnings"].append("No build command found for Angular module")
            return

        self.logger.info("Running Angular build for %s", self.module.name)
        rc, stdout, stderr = self._run_cmd(build_cmd, cwd=module_path, timeout=600)
        result["build_failed"] = rc != 0
        if rc != 0:
            result["warnings"].append(f"Angular build failed: {(stdout + stderr)[:500]}")

    def _run_tests(self, module_path: str, pm: str, run_prefix: list, scripts: dict, is_nx: bool, result: dict) -> None:
        if "test" in scripts:
            test_cmd = run_prefix + ["test", "--", "--watch=false", "--no-progress", "--browsers=ChromeHeadless"]
        elif is_nx:
            test_cmd = ["npx", "nx", "test", "--skip-nx-cache", "--watch=false"]
        else:
            ng_bin = Path(module_path) / "node_modules/.bin/ng"
            if ng_bin.exists():
                test_cmd = [str(ng_bin), "test", "--watch=false", "--no-progress", "--browsers=ChromeHeadless"]
            else:
                result["tests_status"] = "not_configured"
                return

        rc, stdout, stderr = self._run_cmd(test_cmd, cwd=module_path, timeout=300)
        result["tests_status"] = "passed" if rc == 0 else "failed"
        result["tests_failed"] = rc != 0
        output = stdout + stderr
        result["test_output"] = "\n".join(output.splitlines()[:30])
