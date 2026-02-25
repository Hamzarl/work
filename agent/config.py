"""
agent/config.py — Configuration loader with schema validation and env overrides.
All secrets are sourced from environment variables only — never from config files.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import jsonschema
import yaml

logger = logging.getLogger(__name__)

# Paths relative to repo root
_SCHEMA_PATH = Path(__file__).parent / "config.schema.json"
_DEFAULT_CONFIG_PATH = Path("ai-review.config.yml")

# Environment variable overrides map: env_var → (dotted config key, type)
_ENV_OVERRIDES: dict[str, tuple[str, type]] = {
    "AI_REVIEW_STRICT_MODE": ("strict_mode", bool),
    "AI_REVIEW_LLM_PROVIDER": ("llm.provider", str),
    "AI_REVIEW_LLM_MODEL": ("llm.model", str),
    "AI_REVIEW_MAX_FILES": ("llm.max_files_to_analyze", int),
    "AI_REVIEW_MIN_QUALITY_SCORE": ("thresholds.min_quality_score", int),
    "AI_REVIEW_MIN_SECURITY_SCORE": ("thresholds.min_security_score", int),
    "AI_REVIEW_MIN_OVERALL_SCORE": ("thresholds.min_overall_score", int),
    "AI_REVIEW_FAIL_ON_SECRETS": ("thresholds.fail_on_secrets", bool),
    "AI_REVIEW_FAIL_ON_CRITICAL_VULNS": ("thresholds.fail_on_critical_vulns", bool),
    "AI_REVIEW_SLACK_ENABLED": ("notifications.slack.enabled", bool),
    "AI_REVIEW_EMAIL_ENABLED": ("notifications.email.enabled", bool),
}


def _deep_set(d: dict, dotted_key: str, value: Any) -> None:
    keys = dotted_key.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


def _deep_get(d: dict, dotted_key: str, default: Any = None) -> Any:
    keys = dotted_key.split(".")
    for k in keys:
        if not isinstance(d, dict):
            return default
        d = d.get(k, {})
    return d if d != {} else default


def _coerce(value: str, typ: type) -> Any:
    if typ is bool:
        return value.lower() in ("1", "true", "yes", "on")
    return typ(value)


class Config:
    """Validated, merged configuration object."""

    def __init__(self, data: dict) -> None:
        self._data = data

    def get(self, dotted_key: str, default: Any = None) -> Any:
        return _deep_get(self._data, dotted_key, default)

    # Convenience accessors ---------------------------------------------------
    @property
    def llm_provider(self) -> str:
        return self.get("llm.provider", "none")

    @property
    def llm_model(self) -> str:
        return self.get("llm.model", "claude-sonnet-4-6")

    @property
    def llm_api_key(self) -> str:
        """Read API key from env only — never from config file."""
        key = (
            os.environ.get("LLM_API_KEY")
            or os.environ.get("ANTHROPIC_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or ""
        )
        return key

    @property
    def tools_enabled(self) -> dict[str, bool]:
        return self.get("tools_enabled", {})

    @property
    def ignore_paths(self) -> list[str]:
        return self.get("ignore_paths", [])

    @property
    def thresholds(self) -> dict:
        return self.get("thresholds", {})

    @property
    def slack_enabled(self) -> bool:
        return bool(self.get("notifications.slack.enabled", False))

    @property
    def slack_webhook_url(self) -> str:
        """Read Slack URL from env only."""
        return os.environ.get("SLACK_WEBHOOK_URL", "")

    @property
    def email_enabled(self) -> bool:
        return bool(self.get("notifications.email.enabled", False))

    @property
    def strict_mode(self) -> bool:
        return bool(self.get("strict_mode", False))

    @property
    def max_files_to_analyze(self) -> int:
        return int(self.get("llm.max_files_to_analyze", 30))

    @property
    def max_diff_chars_per_file(self) -> int:
        return int(self.get("llm.max_diff_chars_per_file", 3000))

    @property
    def max_total_diff_chars(self) -> int:
        return int(self.get("llm.max_total_diff_chars", 50000))

    @property
    def include_mermaid(self) -> bool:
        return bool(self.get("report.include_mermaid", True))

    def tool_enabled(self, tool: str) -> bool:
        return self.tools_enabled.get(tool, True)

    def raw(self) -> dict:
        return self._data


def load_config(config_path: str | Path = _DEFAULT_CONFIG_PATH) -> Config:
    """Load YAML config, validate against schema, apply env overrides."""
    path = Path(config_path)
    if not path.exists():
        logger.warning("Config file %s not found — using defaults", path)
        raw: dict = {}
    else:
        with path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

    # Apply environment variable overrides (non-secret only)
    for env_var, (dotted_key, typ) in _ENV_OVERRIDES.items():
        val = os.environ.get(env_var)
        if val is not None:
            try:
                _deep_set(raw, dotted_key, _coerce(val, typ))
                logger.debug("Config override via %s: %s = %s", env_var, dotted_key, val)
            except (ValueError, TypeError) as exc:
                logger.warning("Bad env override %s=%s: %s", env_var, val, exc)

    # Validate against JSON schema
    if _SCHEMA_PATH.exists():
        with _SCHEMA_PATH.open("r", encoding="utf-8") as f:
            schema = json.load(f)
        try:
            jsonschema.validate(instance=raw, schema=schema)
        except jsonschema.ValidationError as exc:
            logger.error("Config validation error: %s", exc.message)
            if raw.get("strict_mode"):
                raise

    return Config(raw)
