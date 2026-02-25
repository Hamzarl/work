"""
agent/llm/provider_openai.py — OpenAI GPT LLM provider.
"""
from __future__ import annotations

import logging
from typing import Optional

from agent.llm.provider_base import BaseLLMProvider

logger = logging.getLogger(__name__)


class OpenAIProvider(BaseLLMProvider):
    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o",
        temperature: float = 0.1,
        max_tokens: int = 4096,
    ):
        super().__init__(api_key, model, temperature, max_tokens)
        self._client: Optional[object] = None

    def _get_client(self):
        if self._client is None:
            try:
                import openai
                self._client = openai.OpenAI(api_key=self.api_key)
            except ImportError:
                raise RuntimeError(
                    "openai package not installed. Run: pip install openai"
                )
        return self._client

    def _call_api(self, system_prompt: str, user_prompt: str) -> tuple[str, int]:
        client = self._get_client()

        self.logger.debug("Calling OpenAI API model=%s", self.model)
        response = client.chat.completions.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},  # JSON mode when supported
        )

        choice = response.choices[0]
        text = choice.message.content or ""
        tokens_used = (
            (response.usage.prompt_tokens or 0) + (response.usage.completion_tokens or 0)
            if response.usage
            else 0
        )
        self.logger.info(
            "OpenAI response: %d chars, %d tokens", len(text), tokens_used
        )
        return text, tokens_used
