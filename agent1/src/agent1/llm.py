"""Gemini on Vertex AI with structured (JSON schema) output."""

from __future__ import annotations

import json
import os
import re
import threading
from typing import TypeVar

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
    resp = client(location_for(model)).models.generate_content(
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
    return parse(resp.text, schema)


def parse(text: str, schema: type[T]) -> T:
    """Parse model JSON leniently. PDF math fonts extract as control characters
    (0x00-0x1F), and the model sometimes copies one unescaped into a quote, which
    strict JSON rejects. strict=False accepts them inside strings."""
    return schema.model_validate(json.loads(text, strict=False))
