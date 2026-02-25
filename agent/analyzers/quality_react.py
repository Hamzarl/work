"""
agent/analyzers/quality_react.py — React quality analyzer.
Extends TypeScript analyzer with React-specific checks (hooks, accessibility, build).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.analyzers.quality_ts import TypeScriptQualityAnalyzer


class ReactQualityAnalyzer(TypeScriptQualityAnalyzer):
    def run(self) -> dict[str, Any]:
        result = super().run()
        result["analyzer"] = "ReactQualityAnalyzer"
        result["stack"] = "react"

        module_path = self.module.path or "."
        self._check_react_specifics(module_path, result)

        return result

    def _check_react_specifics(self, module_path: str, result: dict) -> None:
        pkg_json = Path(module_path) / "package.json"
        pkg = {}
        if pkg_json.exists():
            try:
                pkg = json.loads(pkg_json.read_text())
            except Exception:
                pass

        all_deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        scripts = pkg.get("scripts", {})

        # React-specific recommendations
        checks = [
            ("eslint-plugin-react-hooks", "P1",
             "eslint-plugin-react-hooks missing — React hooks rules not enforced",
             "npm install --save-dev eslint-plugin-react-hooks"),
            ("eslint-plugin-react", "P1",
             "eslint-plugin-react missing — React-specific lint rules not active",
             "npm install --save-dev eslint-plugin-react"),
            ("@testing-library/react", "P1",
             "@testing-library/react missing — component testing not set up",
             "npm install --save-dev @testing-library/react @testing-library/jest-dom"),
        ]
        for dep, priority, message, cmd in checks:
            if dep not in all_deps:
                result["recommendations"].append({
                    "priority": priority,
                    "message": message,
                    "how_to_enable": cmd,
                })

        # Next.js specific: check for build issues
        if "next" in all_deps:
            result["framework"] = "nextjs"
            if "build" in scripts:
                pm = self.module.package_manager or "npm"
                run_prefix = [pm, "run"] if pm != "npm" else ["npm", "run"]
                rc, _, stderr = self._run_cmd(
                    run_prefix + ["build"],
                    cwd=module_path, timeout=300,
                )
                result["build_failed"] = rc != 0
                if rc != 0:
                    result["warnings"].append(f"Next.js build failed: {stderr[:500]}")
        elif "vite" in all_deps:
            result["framework"] = "vite"
