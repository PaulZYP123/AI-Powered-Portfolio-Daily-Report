"""Gemini Generate Content adapter for structured headline opinions."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from llm_analysis.headline_analysis import AnalysisError, HeadlineOpinion

LOGGER = logging.getLogger(__name__)
BASE_URL = "https://generativelanguage.googleapis.com/v1beta/"
DEFAULT_MODEL = "gemini-3.5-flash-lite"


class GeminiProvider:
    def __init__(self, *, max_tokens: int = 1024) -> None:
        self.api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not self.api_key:
            raise AnalysisError("Set GEMINI_API_KEY in the crawler environment")
        if not self.api_key.isascii() or not self.api_key.isprintable():
            raise AnalysisError("Invalid GEMINI_API_KEY format")
        self.model = os.environ.get("GEMINI_MODEL", DEFAULT_MODEL).strip()
        if not re.fullmatch(r"gemini-[a-z0-9][a-z0-9.-]*", self.model):
            raise AnalysisError("GEMINI_MODEL must be a Gemini model ID")
        if not 128 <= max_tokens <= 4096:
            raise AnalysisError("LLM_MAX_OUTPUT_TOKENS must be between 128 and 4096")
        self.max_tokens = max_tokens
        self.client: httpx.AsyncClient | None = None

    @asynccontextmanager
    async def session(self) -> AsyncIterator[GeminiProvider]:
        async with httpx.AsyncClient(
            base_url=BASE_URL, headers={"x-goog-api-key": self.api_key},
            timeout=httpx.Timeout(75.0, connect=10.0),
        ) as client:
            self.client = client
            try:
                yield self
            finally:
                self.client = None

    async def complete(self, system: str, user: str) -> str:
        if self.client is None:
            raise AnalysisError("Gemini client is not open")
        try:
            response = await self.client.post(f"models/{self.model}:generateContent", json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {
                    "candidateCount": 1,
                    "maxOutputTokens": self.max_tokens,
                    "responseMimeType": "application/json",
                    "responseJsonSchema": HeadlineOpinion.model_json_schema(),
                },
            })
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise AnalysisError(f"Gemini request failed (HTTP {exc.response.status_code})") from None
        except httpx.RequestError as exc:
            raise AnalysisError(f"Gemini request failed ({type(exc).__name__})") from None

        try:
            data = response.json()
            candidates = data.get("candidates")
            if not candidates:
                raise AnalysisError("Gemini returned no candidate")
            candidate = candidates[0]
            if candidate.get("finishReason") != "STOP":
                raise AnalysisError("Gemini did not finish generating the JSON response")
            text = "".join(part["text"] for part in candidate["content"]["parts"]
                           if "text" in part and not part.get("thought"))
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise AnalysisError("Gemini returned an invalid response envelope") from None
        if not text.strip():
            raise AnalysisError("Gemini returned empty text")
        usage = data.get("usageMetadata")
        if isinstance(usage, dict):
            input_tokens = usage.get("promptTokenCount")
            output_tokens = usage.get("candidatesTokenCount")
            if isinstance(input_tokens, int) and isinstance(output_tokens, int):
                LOGGER.info("Gemini model=%s input_tokens=%d output_tokens=%d",
                            self.model, input_tokens, output_tokens)
        return text
