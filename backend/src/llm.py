"""LLM client shared by Agent 2 (purpose matching) and Agent 3 (code agent).

MS3: the default provider is Gemini on Vertex AI, authenticated with
Application Default Credentials (locally: `gcloud auth application-default
login`; on Cloud Run: the attached service account). No API key is needed.
Set LLM_PROVIDER=openai to fall back to the MS2 OpenAI client.

The public interface is unchanged: `LLMClient().json(system, user)` returns a
dict parsed from the model's JSON answer.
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
        self.provider = os.getenv("LLM_PROVIDER", "vertex").strip().lower()

        if self.provider == "vertex":
            from google import genai

            self.model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
            self.client = genai.Client(
                vertexai=True,
                project=os.getenv("GOOGLE_CLOUD_PROJECT", "paper2baseline"),
                location=os.getenv("GOOGLE_CLOUD_LOCATION", "global"),
            )
        elif self.provider == "openai":
            from openai import OpenAI

            api_key = os.getenv("OPENAI_API_KEY")
            if not api_key:
                raise RuntimeError("OPENAI_API_KEY is not configured.")
            self.model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
            self.client = OpenAI(api_key=api_key)
        else:
            raise RuntimeError(
                f"Unknown LLM_PROVIDER={self.provider!r}; use 'vertex' or 'openai'."
            )

    def json(
        self, system_prompt: str, user_prompt: str, temperature: float = 0.1
    ) -> dict[str, Any]:
        start = time.perf_counter()
        try:
            if self.provider == "vertex":
                content, usage = self._vertex(system_prompt, user_prompt, temperature)
            else:
                content, usage = self._openai(system_prompt, user_prompt, temperature)
            result = json.loads(content or "{}", strict=False)
        except Exception:
            logger.exception(
                "llm_call failed provider=%s model=%s latency_ms=%d",
                self.provider,
                self.model,
                (time.perf_counter() - start) * 1000,
            )
            raise
        logger.info(
            "llm_call ok provider=%s model=%s latency_ms=%d input_tokens=%s output_tokens=%s",
            self.provider,
            self.model,
            (time.perf_counter() - start) * 1000,
            usage.get("input_tokens"),
            usage.get("output_tokens"),
        )
        return result

    def _vertex(
        self, system_prompt: str, user_prompt: str, temperature: float
    ) -> tuple[str, dict[str, Any]]:
        from google.genai import types

        response = self.client.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                temperature=temperature,
            ),
        )
        meta = getattr(response, "usage_metadata", None)
        usage = {
            "input_tokens": getattr(meta, "prompt_token_count", None),
            "output_tokens": getattr(meta, "candidates_token_count", None),
        }
        return response.text, usage

    def _openai(
        self, system_prompt: str, user_prompt: str, temperature: float
    ) -> tuple[str, dict[str, Any]]:
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=temperature,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        meta = getattr(response, "usage", None)
        usage = {
            "input_tokens": getattr(meta, "prompt_tokens", None),
            "output_tokens": getattr(meta, "completion_tokens", None),
        }
        return response.choices[0].message.content, usage
