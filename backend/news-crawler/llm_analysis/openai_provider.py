"""OpenAI Responses API adapter for the optional OpenAI configuration."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from openai import AsyncOpenAI, OpenAIError

from llm_analysis.headline_analysis import AnalysisError

LOGGER = logging.getLogger(__name__)

DEFAULT_MODEL = "gpt-4o-mini"


class OpenAIProvider:
    def __init__(self, *, max_tokens: int = 1024) -> None:
        self.api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not self.api_key:
            raise AnalysisError("Set OPENAI_API_KEY in the crawler environment")
        self.model = os.environ.get("OPENAI_MODEL", DEFAULT_MODEL).strip()
        if not self.model:
            raise AnalysisError("OPENAI_MODEL must be an OpenAI model ID")
        if not 128 <= max_tokens <= 4096:
            raise AnalysisError("LLM_MAX_OUTPUT_TOKENS must be between 128 and 4096")
        self.max_tokens = max_tokens
        self.client: AsyncOpenAI | None = None

    @asynccontextmanager
    async def session(self) -> AsyncIterator[OpenAIProvider]:
        try:
            async with AsyncOpenAI(api_key=self.api_key, max_retries=2) as client:
                self.client = client
                yield self
        except OpenAIError as exc:
            # Do not include provider responses, request bodies, or credentials.
            raise AnalysisError(f"OpenAI request failed ({type(exc).__name__})") from exc
        finally:
            self.client = None

    async def complete(self, system: str, user: str) -> str:
        if self.client is None:
            raise AnalysisError("OpenAI client is not open")
        response = await self.client.responses.create(
            model=self.model,
            instructions=system,
            input=user,
            max_output_tokens=self.max_tokens,
            temperature=0.1,
            text={"format": {"type": "json_object"}},
        )
        text = response.output_text
        if not text.strip():
            raise AnalysisError("OpenAI returned empty text")
        usage = response.usage
        LOGGER.info(
            "OpenAI model=%s input_tokens=%s output_tokens=%s",
            self.model,
            getattr(usage, "input_tokens", None),
            getattr(usage, "output_tokens", None),
        )
        return text
