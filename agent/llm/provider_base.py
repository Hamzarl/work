"""
agent/llm/provider_base.py — Abstract LLM provider interface and LLMResult dataclass.
"""
from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import jsonschema

logger = logging.getLogger(__name__)

_SCHEMA_PATH = Path(__file__).parent / "schemas" / "llm_output.schema.json"


@dataclass
class LLMResult:
    executive_summary: str = ""
    risk_level: str = "UNKNOWN"          # LOW | MEDIUM | HIGH | CRITICAL
    breaking_changes: list[str] = field(default_factory=list)
    risks: list[dict] = field(default_factory=list)            # [{priority, message, file}]
    recommendations: list[dict] = field(default_factory=list)  # [{priority, message}]
    missing_tests: list[str] = field(default_factory=list)
    performance_concerns: list[str] = field(default_factory=list)
    observability_notes: list[str] = field(default_factory=list)
    score_adjustments: dict = field(default_factory=dict)      # {quality, security, tests}
    pr_checklist: list[str] = field(default_factory=list)
    slack_summary: str = ""
    raw_output: str = ""
    model_used: str = ""
    tokens_used: int = 0
    validation_errors: list[str] = field(default_factory=list)


class BaseLLMProvider(ABC):
    def __init__(self, api_key: str, model: str, temperature: float = 0.1, max_tokens: int = 4096):
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.logger = logging.getLogger(f"ai-review.llm.{self.__class__.__name__}")

    @abstractmethod
    def _call_api(self, system_prompt: str, user_prompt: str) -> tuple[str, int]:
        """Call the LLM API. Returns (raw_text_response, tokens_used)."""
        ...

    def analyze(self, input_data: dict[str, Any]) -> LLMResult:
        """Run analysis: build prompts → call API → parse JSON → validate → return LLMResult."""
        system_prompt = _load_prompt("system.md")
        user_prompt = _render_user_prompt(input_data)

        self.logger.info("Calling LLM %s with ~%d chars input", self.model, len(user_prompt))

        try:
            raw_response, tokens_used = self._call_api(system_prompt, user_prompt)
        except Exception as exc:
            self.logger.error("LLM API call failed: %s", exc)
            return LLMResult(
                executive_summary=f"LLM analysis failed: {exc}",
                raw_output=str(exc),
                model_used=self.model,
            )

        # Extract JSON from response (may be wrapped in markdown code block)
        json_str = _extract_json(raw_response)

        try:
            parsed = json.loads(json_str)
        except json.JSONDecodeError as exc:
            self.logger.error("LLM response is not valid JSON: %s", exc)
            return LLMResult(
                executive_summary="LLM returned non-JSON response",
                raw_output=raw_response[:2000],
                model_used=self.model,
                tokens_used=tokens_used,
                validation_errors=[f"JSON parse error: {exc}"],
            )

        # Validate against schema
        validation_errors = _validate_schema(parsed)
        if validation_errors:
            self.logger.warning("LLM output schema violations: %s", validation_errors)

        return _to_llm_result(parsed, raw_response, self.model, tokens_used, validation_errors)


def _load_prompt(filename: str) -> str:
    prompt_dir = Path(__file__).parent / "prompts"
    path = prompt_dir / filename
    if path.exists():
        return path.read_text(encoding="utf-8")
    return ""


def _render_user_prompt(input_data: dict) -> str:
    template = _load_prompt("user.md")
    if not template:
        # Fallback: serialize input as JSON
        return json.dumps(input_data, indent=2, default=str)

    # Replace {{INPUT_JSON}} placeholder
    json_str = json.dumps(input_data, indent=2, default=str)
    return template.replace("{{INPUT_JSON}}", json_str)


def _extract_json(text: str) -> str:
    """Extract JSON object from text, handling markdown code blocks."""
    text = text.strip()
    # Remove markdown code blocks
    if text.startswith("```"):
        lines = text.splitlines()
        # Remove first and last lines (``` markers)
        inner = lines[1:-1] if lines[-1].startswith("```") else lines[1:]
        text = "\n".join(inner).strip()
    # Find first { and last }
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return text[start : end + 1]
    return text


def _validate_schema(parsed: dict) -> list[str]:
    if not _SCHEMA_PATH.exists():
        return []
    try:
        with _SCHEMA_PATH.open() as f:
            schema = json.load(f)
        jsonschema.validate(instance=parsed, schema=schema)
        return []
    except jsonschema.ValidationError as exc:
        return [exc.message]
    except Exception as exc:
        return [str(exc)]


def _to_llm_result(
    parsed: dict,
    raw: str,
    model: str,
    tokens: int,
    errors: list[str],
) -> LLMResult:
    return LLMResult(
        executive_summary=parsed.get("executive_summary", ""),
        risk_level=parsed.get("risk_level", "UNKNOWN"),
        breaking_changes=parsed.get("breaking_changes", []),
        risks=parsed.get("risks", [])[:10],
        recommendations=parsed.get("recommendations", [])[:10],
        missing_tests=parsed.get("missing_tests", []),
        performance_concerns=parsed.get("performance_concerns", []),
        observability_notes=parsed.get("observability_notes", []),
        score_adjustments=parsed.get("score_adjustments", {}),
        pr_checklist=parsed.get("pr_checklist", []),
        slack_summary=parsed.get("slack_summary", ""),
        raw_output=raw[:5000],
        model_used=model,
        tokens_used=tokens,
        validation_errors=errors,
    )
