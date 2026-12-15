"""Text normalization and the quote check (design doc, section 5).

Models only ever see normalized text, and quotes are checked against the same
normalized text, so a quote copied from the model's input always matches.
Raw text on disk is never modified.
"""

from __future__ import annotations

import re
import unicodedata

_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_WHITESPACE = re.compile(r"\s+")
_ASCII = str.maketrans(
    {
        "‘": "'", "’": "'", "‚": "'", "‛": "'",
        "“": '"', "”": '"', "„": '"', "‟": '"',
        "‐": "-", "‑": "-", "‒": "-", "–": "-",
        "—": "-", "―": "-", "−": "-",
        " ": " ",
    }
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    text = text.translate(_ASCII)
    return _WHITESPACE.sub(" ", text).strip()


def quote_ok(quote: str, normalized_text: str, min_words: int = 5, max_words: int = 40) -> bool:
    """True if the quote is 5-40 words and appears verbatim (case-sensitive) in the text."""
    q = normalize(quote)
    return min_words <= len(q.split()) <= max_words and q in normalized_text


def match_key(text: str) -> str:
    """Loose key for matching heading titles to text lines: lowercase letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", normalize(text).lower())
