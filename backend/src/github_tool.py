from __future__ import annotations

import logging
import os
from typing import Any

import requests

logger = logging.getLogger(__name__)
GITHUB_API = "https://api.github.com"


def _headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "paper2baseline-milestone2",
    }
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def search_repositories(query: str, per_page: int = 5) -> list[dict[str, Any]]:
    logger.info("GitHub search query=%r", query)
    response = requests.get(
        f"{GITHUB_API}/search/repositories",
        headers=_headers(),
        params={
            "q": query,
            "sort": "stars",
            "order": "desc",
            "per_page": per_page,
        },
        timeout=20,
    )
    response.raise_for_status()
    items = response.json().get("items", [])
    return [
        {
            "name": item.get("name"),
            "full_name": item.get("full_name"),
            "html_url": item.get("html_url"),
            "description": item.get("description"),
            "stars": item.get("stargazers_count"),
            "language": item.get("language"),
            "updated_at": item.get("updated_at"),
        }
        for item in items
    ]
