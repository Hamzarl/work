"""
agent/git.py — Git diff extraction, stats, and file classification.
Produces a structured DiffContext object used by all analyzers.
"""
from __future__ import annotations

import fnmatch
import logging
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# File type classification by extension / name pattern
_BACKEND_EXTS = {".java", ".kt", ".groovy", ".scala", ".py", ".go", ".rb", ".php", ".cs"}
_FRONTEND_EXTS = {".ts", ".tsx", ".js", ".jsx", ".vue", ".svelte", ".html", ".css", ".scss", ".sass", ".less"}
_CONFIG_NAMES = {
    "pom.xml", "build.gradle", "settings.gradle", "package.json", "tsconfig.json",
    "angular.json", "nx.json", "workspace.json", ".eslintrc", ".eslintrc.js",
    ".eslintrc.json", ".eslintrc.yml", "eslint.config.js", "jest.config.js",
    "jest.config.ts", "vite.config.ts", "webpack.config.js", ".babelrc",
    "Dockerfile", "docker-compose.yml", "docker-compose.yaml",
}
_INFRA_GLOBS = ["*.tf", "*.tfvars", "k8s/**", "helm/**", "*.yml", "*.yaml", ".github/**"]
_LOCK_FILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Pipfile.lock", "poetry.lock"}


@dataclass
class FileDiff:
    path: str
    status: str              # A=added, M=modified, D=deleted, R=renamed
    additions: int = 0
    deletions: int = 0
    old_path: Optional[str] = None   # For renames
    patch: str = ""          # The actual diff content (may be truncated)
    file_type: str = "other" # backend / frontend / config / infra / lock / test / other

    @property
    def net_loc(self) -> int:
        return self.additions - self.deletions

    @property
    def total_changes(self) -> int:
        return self.additions + self.deletions

    @property
    def is_test(self) -> bool:
        p = self.path.lower()
        return any(seg in p for seg in ["/test/", "/tests/", "/spec/", "__tests__", ".spec.", ".test."])


@dataclass
class DiffContext:
    base_sha: str
    head_sha: str
    files: list[FileDiff] = field(default_factory=list)
    total_additions: int = 0
    total_deletions: int = 0
    commit_messages: list[str] = field(default_factory=list)

    @property
    def changed_paths(self) -> list[str]:
        return [f.path for f in self.files]

    @property
    def has_dependency_changes(self) -> bool:
        dep_files = {"pom.xml", "build.gradle", "settings.gradle"} | _LOCK_FILES | {"requirements.txt", "go.mod", "go.sum"}
        return any(Path(f.path).name in dep_files for f in self.files)

    @property
    def has_config_changes(self) -> bool:
        return any(f.file_type in ("config", "infra") for f in self.files)

    @property
    def backend_files(self) -> list[FileDiff]:
        return [f for f in self.files if f.file_type == "backend"]

    @property
    def frontend_files(self) -> list[FileDiff]:
        return [f for f in self.files if f.file_type == "frontend"]

    @property
    def test_files(self) -> list[FileDiff]:
        return [f for f in self.files if f.is_test]

    def summary_stats(self) -> dict:
        return {
            "total_files_changed": len(self.files),
            "total_additions": self.total_additions,
            "total_deletions": self.total_deletions,
            "net_loc": self.total_additions - self.total_deletions,
            "backend_files": len(self.backend_files),
            "frontend_files": len(self.frontend_files),
            "test_files": len(self.test_files),
            "has_dependency_changes": self.has_dependency_changes,
            "has_config_changes": self.has_config_changes,
        }


def _classify_file(path: str) -> str:
    p = Path(path)
    name = p.name
    suffix = p.suffix.lower()

    if name in _LOCK_FILES:
        return "lock"
    if name in _CONFIG_NAMES:
        return "config"
    if any(fnmatch.fnmatch(path, pat) for pat in _INFRA_GLOBS):
        return "infra"
    if suffix in _BACKEND_EXTS:
        return "backend"
    if suffix in _FRONTEND_EXTS:
        return "frontend"
    return "other"


def _run_git(*args: str, cwd: Optional[str] = None) -> str:
    """Run a git command and return stdout. Raises on non-zero exit."""
    cmd = ["git"] + list(args)
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=cwd or os.getcwd(),
    )
    if result.returncode != 0:
        logger.debug("git %s stderr: %s", " ".join(args), result.stderr.strip())
        result.check_returncode()
    return result.stdout


def get_diff_context(
    base_sha: str,
    head_sha: str,
    ignore_paths: list[str] | None = None,
    max_diff_chars_per_file: int = 3000,
    max_files: int = 100,
    repo_root: str | None = None,
) -> DiffContext:
    """
    Build a DiffContext by running git diff between base_sha and head_sha.
    Patches are truncated to max_diff_chars_per_file to stay within LLM budget.
    """
    ignore_paths = ignore_paths or []
    ctx = DiffContext(base_sha=base_sha, head_sha=head_sha)

    # 1. Get summary stats (numstat)
    try:
        numstat_out = _run_git(
            "diff", "--numstat", f"{base_sha}...{head_sha}",
            cwd=repo_root,
        )
    except subprocess.CalledProcessError as exc:
        logger.error("git diff --numstat failed: %s", exc)
        return ctx

    # 2. Get file statuses (name-status)
    try:
        namestatus_out = _run_git(
            "diff", "--name-status", f"{base_sha}...{head_sha}",
            cwd=repo_root,
        )
    except subprocess.CalledProcessError as exc:
        logger.error("git diff --name-status failed: %s", exc)
        return ctx

    # Parse name-status → {path: (status, old_path)}
    status_map: dict[str, tuple[str, Optional[str]]] = {}
    for line in namestatus_out.splitlines():
        parts = line.strip().split("\t")
        if not parts:
            continue
        status_code = parts[0][0]  # First char: A, M, D, R...
        if status_code == "R" and len(parts) == 3:
            old_path, new_path = parts[1], parts[2]
            status_map[new_path] = ("R", old_path)
        elif len(parts) >= 2:
            status_map[parts[1]] = (status_code, None)

    # Parse numstat
    file_stats: dict[str, tuple[int, int]] = {}
    for line in numstat_out.splitlines():
        parts = line.strip().split("\t")
        if len(parts) == 3:
            add_s, del_s, path = parts
            # Binary files show "-" for additions/deletions
            add = int(add_s) if add_s.isdigit() else 0
            delete = int(del_s) if del_s.isdigit() else 0
            file_stats[path] = (add, delete)
            ctx.total_additions += add
            ctx.total_deletions += delete

    # 3. Get patch (diff) for each file (limited)
    def should_ignore(path: str) -> bool:
        for pattern in ignore_paths:
            if fnmatch.fnmatch(path, pattern):
                return True
        return False

    all_paths = list(status_map.keys())[:max_files]
    for path in all_paths:
        if should_ignore(path):
            logger.debug("Ignoring path: %s", path)
            continue

        status_code, old_path = status_map.get(path, ("M", None))
        add, delete = file_stats.get(path, (0, 0))

        # Fetch patch for this file
        patch = ""
        try:
            raw_patch = _run_git(
                "diff", f"{base_sha}...{head_sha}", "--", path,
                cwd=repo_root,
            )
            patch = raw_patch[:max_diff_chars_per_file]
            if len(raw_patch) > max_diff_chars_per_file:
                patch += f"\n[... truncated — {len(raw_patch) - max_diff_chars_per_file} chars omitted ...]"
        except subprocess.CalledProcessError:
            patch = "[Could not retrieve patch]"

        ctx.files.append(FileDiff(
            path=path,
            status=status_code,
            additions=add,
            deletions=delete,
            old_path=old_path,
            patch=patch,
            file_type=_classify_file(path),
        ))

    # 4. Collect recent commit messages
    try:
        log_out = _run_git(
            "log", "--oneline", f"{base_sha}..{head_sha}",
            cwd=repo_root,
        )
        ctx.commit_messages = [line.strip() for line in log_out.splitlines() if line.strip()]
    except subprocess.CalledProcessError:
        ctx.commit_messages = []

    logger.info(
        "DiffContext: %d files changed, +%d/-%d LOC, %d commits",
        len(ctx.files), ctx.total_additions, ctx.total_deletions, len(ctx.commit_messages),
    )
    return ctx
