#!/usr/bin/env python3
"""
agent/detectors/stack_detector.py — Polyglot monorepo stack detector.

Detects Java / Node / TypeScript / React / Angular / Express modules
by scanning manifest files (pom.xml, package.json, tsconfig.json, angular.json…).
Outputs a GitHub Actions matrix JSON when called with --output-github-matrix.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Marker files per stack
_JAVA_MARKERS = {"pom.xml", "build.gradle", "settings.gradle", "build.gradle.kts"}
_ANGULAR_MARKERS = {"angular.json", "nx.json", "workspace.json"}
_NODE_MARKERS = {"package.json"}
_TS_MARKERS = {"tsconfig.json"}

_MAX_SCAN_DEPTH = 4  # Default max depth for sub-module discovery


@dataclass
class ModuleInfo:
    name: str
    path: str                   # Relative path from repo root
    stack_type: str             # java | node | typescript | react | angular | express
    build_tool: Optional[str]   # maven | gradle | npm | pnpm | yarn | ng | nx
    package_manager: Optional[str]  # npm | pnpm | yarn
    commands: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def to_matrix_entry(self) -> dict:
        return {
            "module_name": self.name,
            "module_path": self.path,
            "stack_type": self.stack_type,
            "build_tool": self.build_tool or "",
            "package_manager": self.package_manager or "npm",
        }


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _has_dep(pkg: dict, dep: str) -> bool:
    """Check if a package.json has a dependency (any section)."""
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        if dep in pkg.get(section, {}):
            return True
    return False


def _detect_package_manager(module_dir: Path) -> str:
    if (module_dir / "pnpm-lock.yaml").exists():
        return "pnpm"
    if (module_dir / "yarn.lock").exists():
        return "yarn"
    return "npm"


def _detect_java_build_tool(module_dir: Path) -> str:
    if (module_dir / "gradlew").exists() or (module_dir / "build.gradle").exists():
        return "gradle"
    return "maven"


def _classify_node_module(module_dir: Path, pkg: dict) -> str:
    """Classify a Node module: angular | react | express | typescript | node."""
    # Angular
    if (module_dir / "angular.json").exists() or (module_dir / "nx.json").exists():
        return "angular"
    if _has_dep(pkg, "@angular/core"):
        return "angular"

    # React
    if _has_dep(pkg, "react") or _has_dep(pkg, "react-dom"):
        # Could be Next.js, Vite+React, CRA…
        return "react"

    # Express
    if _has_dep(pkg, "express"):
        # Check for TypeScript
        if (module_dir / "tsconfig.json").exists() or _has_dep(pkg, "typescript"):
            return "typescript"  # typed Express → ts analyzer
        return "node"  # plain Express

    # Pure TypeScript project
    if (module_dir / "tsconfig.json").exists() or _has_dep(pkg, "typescript"):
        return "typescript"

    return "node"


def _discover_java_modules(root: Path, max_depth: int) -> list[ModuleInfo]:
    modules = []
    for marker in _JAVA_MARKERS:
        for pom in root.rglob(marker):
            # Skip nested build output directories
            parts = pom.relative_to(root).parts
            if any(p in parts for p in ["target", "build", ".gradle", "node_modules"]):
                continue
            if len(parts) - 1 > max_depth:
                continue
            module_dir = pom.parent
            rel = str(module_dir.relative_to(root)) if module_dir != root else "."
            build_tool = _detect_java_build_tool(module_dir)
            name = module_dir.name if module_dir != root else root.name
            modules.append(ModuleInfo(
                name=name,
                path=rel,
                stack_type="java",
                build_tool=build_tool,
                package_manager=None,
            ))
            break  # One module per directory
    # Deduplicate by path
    seen: set[str] = set()
    deduped = []
    for m in modules:
        if m.path not in seen:
            seen.add(m.path)
            deduped.append(m)
    return deduped


def _discover_node_modules(root: Path, max_depth: int) -> list[ModuleInfo]:
    modules = []
    for pkg_json in root.rglob("package.json"):
        parts = pkg_json.relative_to(root).parts
        # Skip known output/vendor dirs
        if any(p in parts for p in ["node_modules", "dist", "build", ".next", "out", "target"]):
            continue
        if len(parts) - 1 > max_depth:
            continue
        module_dir = pkg_json.parent
        rel = str(module_dir.relative_to(root)) if module_dir != root else "."
        pkg = _read_json(pkg_json)
        stack_type = _classify_node_module(module_dir, pkg)
        pm = _detect_package_manager(module_dir)
        name = pkg.get("name") or module_dir.name

        # Sanitize name for GitHub Actions matrix compatibility
        name = re.sub(r"[^a-zA-Z0-9_\-]", "-", name).strip("-")

        modules.append(ModuleInfo(
            name=name,
            path=rel,
            stack_type=stack_type,
            build_tool="ng" if stack_type == "angular" else "npm",
            package_manager=pm,
            extra={
                "scripts": list(pkg.get("scripts", {}).keys()),
                "has_test_script": "test" in pkg.get("scripts", {}),
                "has_build_script": "build" in pkg.get("scripts", {}),
                "has_lint_script": "lint" in pkg.get("scripts", {}),
            },
        ))

    # Deduplicate by path
    seen: set[str] = set()
    deduped = []
    for m in modules:
        if m.path not in seen:
            seen.add(m.path)
            deduped.append(m)
    return deduped


def detect_modules(
    repo_root: str = ".",
    max_depth: int = _MAX_SCAN_DEPTH,
    changed_paths: list[str] | None = None,
) -> list[ModuleInfo]:
    """
    Scan repo_root for all modules. Optionally filter to modules relevant to changed_paths.
    """
    root = Path(repo_root).resolve()
    all_modules: list[ModuleInfo] = []

    java_modules = _discover_java_modules(root, max_depth)
    node_modules = _discover_node_modules(root, max_depth)

    all_modules.extend(java_modules)
    all_modules.extend(node_modules)

    # If no modules found, create a generic root module
    if not all_modules:
        all_modules.append(ModuleInfo(
            name=root.name,
            path=".",
            stack_type="node",
            build_tool="npm",
            package_manager="npm",
        ))

    # If changed_paths provided, filter to affected modules
    if changed_paths:
        affected = _filter_affected_modules(all_modules, changed_paths)
        if affected:
            return affected

    return all_modules


def _filter_affected_modules(modules: list[ModuleInfo], changed_paths: list[str]) -> list[ModuleInfo]:
    """Return only modules that have files changed in their path subtree."""
    affected = []
    for module in modules:
        module_path = module.path.rstrip("/")
        if module_path == ".":
            # Root module — always affected
            affected.append(module)
            continue
        for cp in changed_paths:
            if cp.startswith(module_path + "/") or cp == module_path:
                affected.append(module)
                break
    return affected


def _get_changed_paths(base_sha: str, head_sha: str) -> list[str]:
    """Get list of changed file paths between two SHAs."""
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", f"{base_sha}...{head_sha}"],
            capture_output=True, text=True, check=True,
        )
        return [p.strip() for p in result.stdout.splitlines() if p.strip()]
    except subprocess.CalledProcessError as exc:
        logger.warning("Could not get changed paths: %s", exc)
        return []


def main() -> None:
    parser = argparse.ArgumentParser(description="Detect project stacks")
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--root", default=".")
    parser.add_argument("--config", default="ai-review.config.yml")
    parser.add_argument("--output-github-matrix", action="store_true",
                        help="Print GitHub Actions matrix JSON to stdout")
    parser.add_argument("--output-json", action="store_true")
    args = parser.parse_args()

    # Load scan_depth from config if available
    max_depth = _MAX_SCAN_DEPTH
    try:
        import yaml
        cfg_path = Path(args.config)
        if cfg_path.exists():
            with cfg_path.open() as f:
                cfg = yaml.safe_load(f) or {}
            max_depth = cfg.get("monorepo", {}).get("scan_depth", _MAX_SCAN_DEPTH)
            # Use explicit module definitions if provided
            explicit = cfg.get("monorepo", {}).get("modules")
            if explicit:
                modules = [
                    ModuleInfo(
                        name=m["name"],
                        path=m["path"],
                        stack_type=m["type"],
                        build_tool=None,
                        package_manager="npm" if m["type"] != "java" else None,
                    )
                    for m in explicit
                ]
                if args.output_github_matrix:
                    _emit_matrix(modules)
                return
    except Exception as exc:
        logger.warning("Could not read config for stack detection: %s", exc)

    # Get changed paths to filter modules
    changed_paths: list[str] = []
    if args.base and args.head:
        changed_paths = _get_changed_paths(args.base, args.head)

    modules = detect_modules(
        repo_root=args.root,
        max_depth=max_depth,
        changed_paths=changed_paths,
    )

    if args.output_github_matrix:
        _emit_matrix(modules)
    elif args.output_json:
        print(json.dumps([asdict(m) for m in modules], indent=2))
    else:
        for m in modules:
            print(f"  [{m.stack_type}] {m.name} @ {m.path}")


def _emit_matrix(modules: list[ModuleInfo]) -> None:
    """Emit GitHub Actions matrix to GITHUB_OUTPUT env file."""
    matrix_include = [m.to_matrix_entry() for m in modules]
    matrix = {"include": matrix_include}
    matrix_json = json.dumps(matrix)

    # Detect java/node for job conditionals
    has_java = any(m.stack_type == "java" for m in modules)
    has_node = any(m.stack_type in ("node", "typescript", "react", "angular") for m in modules)
    has_angular = any(m.stack_type == "angular" for m in modules)

    # Write to GITHUB_OUTPUT
    gh_output = os.environ.get("GITHUB_OUTPUT", "")
    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as f:
            f.write(f"matrix={matrix_json}\n")
            f.write(f"has_java={'true' if has_java else 'false'}\n")
            f.write(f"has_node={'true' if has_node else 'false'}\n")
            f.write(f"has_angular={'true' if has_angular else 'false'}\n")
    else:
        # Fallback for local testing
        print(f"matrix={matrix_json}")
        print(f"has_java={'true' if has_java else 'false'}")
        print(f"has_node={'true' if has_node else 'false'}")
        print(f"has_angular={'true' if has_angular else 'false'}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
