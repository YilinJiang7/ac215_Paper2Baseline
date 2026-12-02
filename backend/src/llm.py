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
import re
import time
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
JSON_ATTEMPTS = 3


class ModelResponseError(RuntimeError):
    """A model response could not be used after bounded format retries."""


def _json_object(content: str | None) -> dict[str, Any]:
    if not isinstance(content, str) or not content.strip():
        raise ValueError("the model returned no text")
    text = content.strip().lstrip("\ufeff").strip()
    # Only unwrap a fence enclosing the entire response. Never guess at braces
    # inside generated Python or accept a partial/truncated code bundle.
    fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    try:
        result = json.loads(text, strict=False)
    except json.JSONDecodeError as exc:
        # No response contents in logs/errors: code may contain user data.
        raise ValueError(f"invalid JSON at line {exc.lineno}, column {exc.colno}") from exc
    if not isinstance(result, dict):
        raise ValueError("the model returned a non-object JSON value")
    return result


class LLMClient:
    def __init__(self) -> None:
        self.progress = lambda *args: None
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
            for attempt in range(1, JSON_ATTEMPTS + 1):
                prompt = system_prompt
                if attempt > 1:
                    prompt += (
                        "\n\nYour previous response could not be parsed as a JSON object. "
                        "Return one complete, valid JSON object matching the requested format. "
                        "Do not include Markdown fences, explanations outside JSON, or placeholders. "
                        "Escape quotes, backslashes and newlines inside JSON strings correctly. "
                        "Keep the answer concise while including all required files and fields."
                    )
                if self.provider == "vertex":
                    content, usage = self._vertex(prompt, user_prompt, temperature if attempt == 1 else 0.0)
                else:
                    content, usage = self._openai(prompt, user_prompt, temperature if attempt == 1 else 0.0)
                try:
                    result = _json_object(content)
                except ValueError as exc:
                    logger.warning(
                        "llm_response_invalid provider=%s model=%s attempt=%d/%d "
                        "chars=%d finish_reason=%s block_reason=%s input_tokens=%s output_tokens=%s reason=%s",
                        self.provider, self.model, attempt, JSON_ATTEMPTS,
                        len(content) if isinstance(content, str) else 0,
                        usage.get("finish_reason"), usage.get("block_reason"),
                        usage.get("input_tokens"), usage.get("output_tokens"), exc,
                    )
                    if attempt == JSON_ATTEMPTS:
                        self.progress("model_response", "error", "The model could not return a readable response after three attempts")
                        raise ModelResponseError(
                            f"The model returned an unreadable response after {JSON_ATTEMPTS} attempts "
                            f"({exc}). Please try again."
                        ) from exc
                    self.progress("model_response", "running", f"Model response format was invalid; retrying ({attempt + 1}/{JSON_ATTEMPTS})")
                    continue
                if attempt > 1:
                    self.progress("model_response", "done", "Model response recovered; continuing processing")
                break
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
            "finish_reason": str(getattr((getattr(response, "candidates", None) or [None])[0], "finish_reason", None)),
            "block_reason": str(getattr(getattr(response, "prompt_feedback", None), "block_reason", None)),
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
            "finish_reason": response.choices[0].finish_reason,
        }
        return response.choices[0].message.content, usage
