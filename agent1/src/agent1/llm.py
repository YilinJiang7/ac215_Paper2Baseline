"""Gemini on Vertex AI with structured (JSON schema) output.

Every model call writes one JSON line with its token counts and estimated cost
(see `log_usage`). Wrap a run in `with paper_scope(paper_id):` to tag those
lines with the paper they belong to.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "paper2baseline")
LOCATION = os.getenv("AGENT1_LOCATION", "global")

T = TypeVar("T", bound=BaseModel)


_clients: dict[str, genai.Client] = {}
_lock = threading.Lock()
_ENDPOINT_LOCATION = re.compile(r"^projects/[^/]+/locations/([^/]+)/endpoints/")


def location_for(model: str) -> str:
    """A tuned endpoint must be called in its own region (`locations/us/...`);
    base models use AGENT1_LOCATION (default global)."""
    m = _ENDPOINT_LOCATION.match(model)
    return m.group(1) if m else LOCATION


def client(location: str = LOCATION) -> genai.Client:
    """One shared client per location. Created under a lock: if parallel threads each
    built their own, the extras would be garbage-collected and closed while still in use."""
    with _lock:
        if location not in _clients:
            _clients[location] = genai.Client(vertexai=True, project=PROJECT, location=location)
        return _clients[location]


def structured(model: str, system: str, user: str, schema: type[T],
               thinking: types.ThinkingLevel = types.ThinkingLevel.MINIMAL) -> T:
    location = location_for(model)
    start = time.perf_counter()
    resp = client(location).models.generate_content(
        model=model,
        contents=user,
        config=types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0,
            thinking_config=types.ThinkingConfig(thinking_level=thinking),
        ),
    )
    usage = dict(component="agent1", model=model, location=location,
                 tokens=gemini_tokens(getattr(resp, "usage_metadata", None)),
                 latency_ms=(time.perf_counter() - start) * 1000,
                 paper_id=_paper_id.get(), schema=schema.__name__)
    try:
        result = parse(resp.text, schema)
    except Exception:
        log_usage(**usage, status="invalid_response")  # still billed
        raise
    log_usage(**usage)
    return result


def parse(text: str, schema: type[T]) -> T:
    """Parse model JSON leniently. PDF math fonts extract as control characters
    (0x00-0x1F), and the model sometimes copies one unescaped into a quote, which
    strict JSON rejects. strict=False accepts them inside strings."""
    return schema.model_validate(json.loads(text, strict=False))


# --- Token and cost logging ------------------------------------------------
# Same code in backend/src/llm.py and dataset_agent/src/llm.py: keep them in sync.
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


# --- Paper id for the log lines ---------------------------------------------
_paper_id: ContextVar[str | None] = ContextVar("agent1_paper_id", default=None)


@contextmanager
def paper_scope(paper_id: str) -> Iterator[None]:
    """Tag every model call inside with `paper_id`. Worker threads do not inherit
    it: submit their work with `contextvars.copy_context().run` (see run.step2)."""
    token = _paper_id.set(paper_id)
    try:
        yield
    finally:
        _paper_id.reset(token)
