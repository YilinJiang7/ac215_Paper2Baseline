from __future__ import annotations

import json
import os
from typing import Any

from openai import OpenAI


class LLMClient:
    """Small explicit harness around the OpenAI API.

    The model proposes structured decisions; Python executes file/network tools.
    """

    def __init__(self) -> None:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        self.client = OpenAI(api_key=api_key)
        self.model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

    def json(self, system_prompt: str, user_prompt: str, temperature: float = 0.1) -> dict[str, Any]:
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=temperature,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = response.choices[0].message.content or "{}"
        return json.loads(content)
