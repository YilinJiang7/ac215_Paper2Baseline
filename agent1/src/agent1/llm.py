"""Gemini on Vertex AI with structured (JSON schema) output."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "paper2baseline")
LOCATION = os.getenv("AGENT1_LOCATION", "global")

T = TypeVar("T", bound=BaseModel)


@lru_cache
def client() -> genai.Client:
    return genai.Client(vertexai=True, project=PROJECT, location=LOCATION)


def structured(model: str, system: str, user: str, schema: type[T]) -> T:
    resp = client().models.generate_content(
        model=model,
        contents=user,
        config=types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL),
        ),
    )
    return schema.model_validate_json(resp.text)
