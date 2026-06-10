"""Thin LLM abstraction layer.

Why a wrapper at all:
 - single place to swap providers/models (model comes from env, not call sites)
 - retry policy in one place (SDK exponential backoff + one manual overload pass)
 - prompt caching applied uniformly (system prompt is the stable prefix)
"""
import asyncio
from typing import List, Optional

import anthropic

from app.config import settings


class LLMError(Exception):
    pass


class LLMClient:
    def __init__(self) -> None:
        if not settings.anthropic_api_key:
            raise LLMError(
                "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and fill it in."
            )
        # SDK already retries 429/5xx/connection errors with backoff.
        self._client = anthropic.AsyncAnthropic(
            api_key=settings.anthropic_api_key, max_retries=3
        )
        self.model = settings.model

    async def create(
        self,
        system: str,
        messages: List[dict],
        tools: Optional[List[dict]] = None,
        tool_choice: Optional[dict] = None,
        max_tokens: Optional[int] = None,
    ) -> anthropic.types.Message:
        kwargs = dict(
            model=self.model,
            max_tokens=max_tokens or settings.llm_max_tokens,
            # cache_control on the system block: tools+system render before
            # messages, so this caches the whole stable prefix across the many
            # calls of one agent run (~90% input-cost saving on later turns).
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
        )
        if tools:
            kwargs["tools"] = tools
        if tool_choice:
            kwargs["tool_choice"] = tool_choice

        # One extra manual pass on overload, on top of SDK retries.
        for attempt in (1, 2):
            try:
                return await self._client.messages.create(**kwargs)
            except anthropic.APIStatusError as e:
                if e.status_code in (429, 500, 529) and attempt == 1:
                    await asyncio.sleep(5)
                    continue
                raise LLMError(f"LLM call failed ({e.status_code}): {e.message}") from e
            except anthropic.APIConnectionError as e:
                raise LLMError(f"Cannot reach Anthropic API: {e}") from e
        raise LLMError("unreachable")
