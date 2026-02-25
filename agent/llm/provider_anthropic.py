"""
agent/llm/provider_anthropic.py — Anthropic Claude LLM provider.
"""
from __future__ import annotations

import logging
from typing import Optional

from agent.llm.provider_base import BaseLLMProvider

logger = logging.getLogger(__name__)


class AnthropicProvider(BaseLLMProvider):
    def __init__(
        self,
        api_key: str,
        model: str = "claude-sonnet-4-6",
        temperature: float = 0.1,
        max_tokens: int = 4096,
    ):
        super().__init__(api_key, model, temperature, max_tokens)
        self._client: Optional[object] = None

    def _get_client(self):
        if self._client is None:
            try:
                import anthropic
                self._client = anthropic.Anthropic(api_key=self.api_key)
            except ImportError:
                raise RuntimeError(
                    "anthropic package not installed. Run: pip install anthropic"
                )
        return self._client

    def _call_api(self, system_prompt: str, user_prompt: str) -> tuple[str, int]:
        client = self._get_client()

        self.logger.debug("Calling Anthropic API model=%s", self.model)
        response = client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            system=system_prompt,
            messages=[
                {"role": "user", "content": user_prompt},
            ],
        )

        text = response.content[0].text if response.content else ""
        tokens_used = (
            (response.usage.input_tokens or 0) + (response.usage.output_tokens or 0)
            if response.usage
            else 0
        )
        self.logger.info(
            "Anthropic response: %d chars, %d tokens", len(text), tokens_used
        )
        return text, tokens_used
