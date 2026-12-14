"""LLM client shared by Agent 2 (purpose matching) and Agent 3 (code agent).

MS3: the default provider is Gemini on Vertex AI, authenticated with
Application Default Credentials (locally: `gcloud auth application-default
login`; on Cloud Run: the attached service account). No API key is needed.
Set LLM_PROVIDER=openai to fall back to the MS2 OpenAI client.

The public interface is unchanged: `LLMClient().json(system, user)` returns a
dict parsed from the model's JSON answer.

Every model call (each format retry too) writes one JSON line with its token
counts and estimated cost; see `log_usage` at the end of this file.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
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
            self.location = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
            self.client = genai.Client(
                vertexai=True,
                project=os.getenv("GOOGLE_CLOUD_PROJECT", "paper2baseline"),
                location=self.location,
            )
        elif self.provider == "openai":
            from openai import OpenAI

            api_key = os.getenv("OPENAI_API_KEY")
            if not api_key:
                raise RuntimeError("OPENAI_API_KEY is not configured.")
            self.model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
            self.location = "openai"  # not in PRICES, so cost_usd is null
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
                call_start = time.perf_counter()
                if self.provider == "vertex":
                    content, usage = self._vertex(prompt, user_prompt, temperature if attempt == 1 else 0.0)
                else:
                    content, usage = self._openai(prompt, user_prompt, temperature if attempt == 1 else 0.0)
                call_usage = dict(
                    component="agent-backend", model=self.model,
                    location=getattr(self, "location", "global"),
                    tokens={k: usage.get(k) for k in _TOKEN_FIELDS},
                    latency_ms=(time.perf_counter() - call_start) * 1000, attempt=attempt,
                )
                try:
                    result = _json_object(content)
                except ValueError as exc:
                    log_usage(**call_usage, status="invalid_response")  # still billed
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
                log_usage(**call_usage)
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
            **gemini_tokens(meta),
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
            "cached_tokens": getattr(getattr(meta, "prompt_tokens_details", None), "cached_tokens", None),
            "output_tokens": getattr(meta, "completion_tokens", None),  # includes reasoning tokens
            "thinking_tokens": None,
            "finish_reason": response.choices[0].finish_reason,
        }
        return response.choices[0].message.content, usage


# --- Token and cost logging ------------------------------------------------
# Same code in agent1/src/agent1/llm.py and dataset_agent/src/llm.py: keep them in sync.
#
# One JSON line per completed model call, on stderr. On GKE, Cloud Logging
# stores it as jsonPayload: filter with jsonPayload.event="llm_call".
#
# USD per 1M tokens, from cloud.google.com/model-garden/pricing (checked
# 2026-12-14), global endpoint. Gemini 3.8 Flash is on introductory pricing until
# 2026-12-31 ($1.50 / $7.50 from 2027-01-01). Change prices without a rebuild with
# LLM_PRICES_JSON='{"gemini-3.8-flash": {"input": 1.5, "cached": 0.15, "output": 7.5}}'.
# cost_usd is an estimate; Billing > Reports, grouped by SKU, has the real charges.
PRICES = {
    "gemini-3.8-flash": {"input": 0.75, "cached": 0.075, "output": 3.75},
    "gemini-3.5-flash-lite": {"input": 0.30, "cached": 0.03, "output": 2.50},
    # Any tuned endpoint (ours are tuned 3.5 Flash-Lite, served in `us`): 1.5x the
    # non-global base price. A key with the full endpoint name takes precedence.
    "tuned-endpoint": {"input": 0.495, "cached": 0.0495, "output": 4.125},
}
NON_GLOBAL = 1.1  # base models on a regional endpoint cost 10% more than global

_TOKEN_FIELDS = {
    "input_tokens": "prompt_token_count",  # includes cached_tokens
    "cached_tokens": "cached_content_token_count",
    "output_tokens": "candidates_token_count",
    "thinking_tokens": "thoughts_token_count",  # billed at the output price
}


def _load_prices() -> dict[str, dict[str, float]]:
    prices = dict(PRICES)
    raw = os.getenv("LLM_PRICES_JSON")
    if raw:
        try:
            prices.update(json.loads(raw))
        except ValueError:
            logging.getLogger(__name__).warning("LLM_PRICES_JSON is not valid JSON; using built-in prices")
    return prices


_price_table = _load_prices()


def price_for(model: str, location: str = "global") -> dict[str, float] | None:
    if "/endpoints/" in model:
        return _price_table.get(model) or _price_table.get("tuned-endpoint")
    price = _price_table.get(model)
    if price and location != "global":
        price = {k: v * NON_GLOBAL for k, v in price.items()}
    return price


def gemini_tokens(meta) -> dict[str, int | None]:
    """Token counts from a Gemini response's usage_metadata (None if it has none)."""
    if meta is None:
        return dict.fromkeys(_TOKEN_FIELDS)
    return {key: getattr(meta, attr, None) or 0 for key, attr in _TOKEN_FIELDS.items()}


def estimate_cost(model: str, location: str, tokens: dict) -> float | None:
    price = price_for(model, location)
    if price is None or tokens.get("input_tokens") is None:
        return None
    cached = tokens.get("cached_tokens") or 0
    output = (tokens.get("output_tokens") or 0) + (tokens.get("thinking_tokens") or 0)
    usd = (tokens["input_tokens"] - cached) * price["input"] + cached * price["cached"] + output * price["output"]
    return round(usd / 1e6, 8)


# Own handler, not propagated: the services' basicConfig prefix would break the JSON.
_usage_log = logging.getLogger("llm_usage")
if not _usage_log.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _usage_log.addHandler(_handler)
    _usage_log.setLevel(logging.INFO)
    _usage_log.propagate = False


def log_usage(component: str, model: str, location: str, tokens: dict, latency_ms: float,
              status: str = "ok", **extra) -> dict:
    cost = estimate_cost(model, location, tokens)
    record = {
        "severity": "INFO" if status == "ok" else "WARNING",
        "message": f"llm_call {component} {model} input={tokens.get('input_tokens')} "
                   f"output={tokens.get('output_tokens')} cost_usd={cost}",
        "event": "llm_call",
        "component": component,
        "model": model,
        "location": location,
        "status": status,
        **tokens,
        "cost_usd": cost,
        "latency_ms": round(latency_ms),
        **extra,
    }
    _usage_log.info(json.dumps(record))
    return record
