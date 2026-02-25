"""
agent/analyzers/base.py — Base class for all quality and security analyzers.
"""
from __future__ import annotations

import logging
import os
import subprocess
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agent.config import Config
    from agent.detectors.stack_detector import ModuleInfo
    from agent.git import DiffContext


class BaseAnalyzer(ABC):
    def __init__(self, config: "Config", module: "ModuleInfo", diff_ctx: "DiffContext") -> None:
        self.config = config
        self.module = module
        self.diff_ctx = diff_ctx
        self.logger = logging.getLogger(f"ai-review.{self.__class__.__name__}")

    @abstractmethod
    def run(self) -> dict[str, Any]:
        ...

    def _run_cmd(
        self,
        cmd: list[str],
        cwd: str | None = None,
        timeout: int = 300,
        capture: bool = True,
        env_extra: dict | None = None,
    ) -> tuple[int, str, str]:
        """Run a shell command. Returns (returncode, stdout, stderr)."""
        env = os.environ.copy()
        if env_extra:
            env.update(env_extra)

        work_dir = cwd or self.module.path or "."
        self.logger.debug("Running: %s in %s", " ".join(cmd), work_dir)

        try:
            result = subprocess.run(
                cmd,
                capture_output=capture,
                text=True,
                cwd=work_dir,
                timeout=timeout,
                env=env,
            )
            return result.returncode, result.stdout or "", result.stderr or ""
        except subprocess.TimeoutExpired:
            self.logger.warning("Command timed out after %ss: %s", timeout, " ".join(cmd))
            return -1, "", f"TIMEOUT after {timeout}s"
        except FileNotFoundError:
            self.logger.warning("Command not found: %s", cmd[0])
            return -1, "", f"NOT_FOUND: {cmd[0]}"
        except Exception as exc:
            self.logger.error("Command error %s: %s", " ".join(cmd), exc)
            return -1, "", str(exc)

    def _tool_available(self, tool: str) -> bool:
        rc, _, _ = self._run_cmd(["which", tool])
        return rc == 0

    def _not_available_result(self, tool: str, how_to_enable: str = "") -> dict:
        return {
            "analyzer": self.__class__.__name__,
            "tool": tool,
            "status": "not_available",
            "message": f"{tool} is not installed or not found in PATH",
            "how_to_enable": how_to_enable,
            "findings": [],
        }
