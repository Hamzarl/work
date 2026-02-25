"""
agent/analyzers/quality_ts.py — TypeScript quality analyzer.
Runs tsc --noEmit typecheck + ESLint + tests.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from agent.analyzers.quality_node import NodeQualityAnalyzer


class TypeScriptQualityAnalyzer(NodeQualityAnalyzer):
    """Extends Node analyzer with TypeScript-specific checks."""

    def run(self) -> dict[str, Any]:
        # Run base Node analysis first
        result = super().run()
        result["analyzer"] = "TypeScriptQualityAnalyzer"
        result["stack"] = "typescript"

        module_path = self.module.path or "."

        # Add TypeScript typecheck
        self._run_typecheck(module_path, result)

        return result

    def _run_typecheck(self, module_path: str, result: dict) -> None:
        tsconfig = Path(module_path) / "tsconfig.json"
        if not tsconfig.exists():
            result["typecheck_status"] = "no_tsconfig"
            result["recommendations"].append({
                "priority": "P1",
                "message": "No tsconfig.json found. TypeScript type checking not possible.",
                "how_to_enable": "Run: npx tsc --init",
            })
            return

        # Check if tsc is available
        tsc_bin = Path(module_path) / "node_modules/.bin/tsc"
        tsc_cmd = str(tsc_bin) if tsc_bin.exists() else "tsc"

        if tsc_cmd == "tsc" and not self._tool_available("tsc"):
            result["typecheck_status"] = "not_available"
            result["recommendations"].append({
                "priority": "P1",
                "message": "TypeScript compiler (tsc) not found.",
                "how_to_enable": "npm install --save-dev typescript",
            })
            return

        self.logger.info("Running tsc typecheck for %s", self.module.name)
        rc, stdout, stderr = self._run_cmd(
            [tsc_cmd, "-p", "tsconfig.json", "--noEmit", "--pretty", "false"],
            cwd=module_path,
            timeout=180,
        )

        output = stdout + stderr
        type_errors = _parse_tsc_output(output)

        result["typecheck_status"] = "passed" if rc == 0 else "failed"
        result["typecheck_failed"] = rc != 0
        result["type_errors"] = type_errors
        result["type_error_count"] = len(type_errors)

        if rc != 0:
            result["lint_errors"] = result.get("lint_errors", 0) + len(type_errors)

    def _run_eslint(self, module_path: str, pm: str, scripts: dict, result: dict) -> None:
        """Override to add TypeScript-specific ESLint args."""
        # Check for @typescript-eslint
        pkg_json = Path(module_path) / "package.json"
        pkg = {}
        if pkg_json.exists():
            try:
                pkg = json.loads(pkg_json.read_text())
            except Exception:
                pass

        has_ts_eslint = any(
            "@typescript-eslint" in dep
            for section in ("devDependencies", "dependencies")
            for dep in pkg.get(section, {})
        )

        if not has_ts_eslint:
            result["recommendations"].append({
                "priority": "P1",
                "message": "@typescript-eslint not configured. TypeScript-specific linting rules missing.",
                "how_to_enable": "npm install --save-dev @typescript-eslint/parser @typescript-eslint/eslint-plugin",
            })

        # Delegate to parent
        super()._run_eslint(module_path, pm, scripts, result)


def _parse_tsc_output(output: str) -> list[dict]:
    """Parse TypeScript compiler error output."""
    errors = []
    pattern = re.compile(r"^(.+\.tsx?)\((\d+),(\d+)\): (error|warning) (TS\d+): (.+)$", re.MULTILINE)
    for match in pattern.finditer(output):
        errors.append({
            "file": match.group(1),
            "line": int(match.group(2)),
            "col": int(match.group(3)),
            "severity": match.group(4),
            "code": match.group(5),
            "message": match.group(6),
        })
    return errors[:50]
