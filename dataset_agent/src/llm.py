"""LLM client for the dataset step: Gemini on Vertex AI.

Same interface as the backend's client: `LLMClient().json(system, user)`
returns a dict parsed from the model's JSON answer. Authentication is
Application Default Credentials; no API key is needed.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


class LLMClient:
    def __init__(self) -> None:
        from google import genai

        self.provider = "vertex"
        self.model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        self.client = genai.Client(
            vertexai=True,
            project=os.getenv("GOOGLE_CLOUD_PROJECT", "paper2baseline"),
            location=os.getenv("GOOGLE_CLOUD_LOCATION", "global"),
        )

    def json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1) -> dict[str, Any]:
        from google.genai import types

        start = time.perf_counter()
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    temperature=temperature,
                ),
            )
            result = json.loads(response.text or "{}", strict=False)
        except Exception:
            logger.exception("llm_call failed provider=%s model=%s latency_ms=%d",
                             self.provider, self.model, (time.perf_counter() - start) * 1000)
            raise
        meta = getattr(response, "usage_metadata", None)
        logger.info("llm_call ok provider=%s model=%s latency_ms=%d input_tokens=%s output_tokens=%s",
                    self.provider, self.model, (time.perf_counter() - start) * 1000,
                    getattr(meta, "prompt_token_count", None), getattr(meta, "candidates_token_count", None))
        return result if isinstance(result, dict) else {}
