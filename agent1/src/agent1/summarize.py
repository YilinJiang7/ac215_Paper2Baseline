"""Step 2 call (`unit_v1`): one unit in, structured summary out, then the quote check.

The same function produces teacher labels (gemini-3.8-flash, thinking HIGH)
and runs the student at inference (tuned gemini-3.5-flash-lite, thinking
MINIMAL), so both see the identical prompt.
"""

from __future__ import annotations

from google.genai import types

from . import llm
from .unit_prompt import UnitOutput, build_unit_prompt, system_prompt
from .normalize import quote_ok

TEACHER_MODEL = "gemini-3.8-flash"
TEACHER_THINKING = types.ThinkingLevel.HIGH


def clean(output: UnitOutput, unit: dict) -> tuple[UnitOutput, dict]:
    """Drop facts and secondary tags whose quote is not in the unit text, and tags
    the schema does not allow for this unit. Returns the cleaned output and counts."""
    text, primary = unit["text"], unit["tag"]
    facts = [f for f in output.facts if quote_ok(f.quote, text) and (f.type != "other" or f.label)]
    tags, seen = [], set()
    for t in output.secondary_tags:
        if t.tag != primary and t.tag not in seen and quote_ok(t.quote, text):
            tags.append(t)
            seen.add(t.tag)
    stats = {
        "facts_valid": len(facts), "facts_total": len(output.facts),
        "tags_valid": len(tags), "tags_total": len(output.secondary_tags),
        "summary_words": len(output.summary.split()),
    }
    return UnitOutput(summary=output.summary, facts=facts, secondary_tags=tags), stats


def summarize_unit(unit: dict, context: dict, model: str = TEACHER_MODEL,
                   thinking: types.ThinkingLevel = TEACHER_THINKING, **length) -> dict:
    prompt = build_unit_prompt(unit, context, **length)
    raw = llm.structured(model, system_prompt(), prompt, UnitOutput, thinking=thinking)
    cleaned, stats = clean(raw, unit)
    return {"prompt": prompt, "raw": raw.model_dump(), "output": cleaned.model_dump(), "quote_check": stats}
