"""LLM client for the dataset step: Gemini on Vertex AI.

Same interface as the backend's client: `LLMClient().json(system, user)`
returns a dict parsed from the model's JSON answer. Authentication is
Application Default Credentials; no API key is needed.

Every model call writes one JSON line with its token counts and estimated
cost; see `log_usage` at the end of this file.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


class LLMClient:
    def __init__(self) -> None:
        from google import genai

        self.provider = "vertex"
        self.model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        self.location = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
        self.client = genai.Client(
            vertexai=True,
            project=os.getenv("GOOGLE_CLOUD_PROJECT", "paper2baseline"),
            location=self.location,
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
        except Exception:
            logger.exception("llm_call failed provider=%s model=%s latency_ms=%d",
                             self.provider, self.model, (time.perf_counter() - start) * 1000)
            raise
        usage = dict(component="dataset-agent", model=self.model, location=self.location,
                     tokens=gemini_tokens(getattr(response, "usage_metadata", None)),
                     latency_ms=(time.perf_counter() - start) * 1000)
        try:
            result = json.loads(response.text or "{}", strict=False)
        except ValueError:
            log_usage(**usage, status="invalid_response")  # still billed
            logger.exception("llm_call failed provider=%s model=%s: response is not JSON", self.provider, self.model)
            raise
        log_usage(**usage)
        return result if isinstance(result, dict) else {}


# --- Token and cost logging ------------------------------------------------
# Same code in agent1/src/agent1/llm.py and backend/src/llm.py: keep them in sync.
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
