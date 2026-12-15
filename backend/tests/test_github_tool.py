"""GitHub repository search used by Agent 3, with the GitHub API replaced by a fake."""
from __future__ import annotations

import pytest
import requests

from src import github_tool

ITEM = {
    "name": "repo", "full_name": "example/repo", "html_url": "https://github.com/example/repo",
    "description": "Official code", "stargazers_count": 42, "language": "Python",
    "updated_at": "2026-01-01T00:00:00Z", "owner": {"login": "example"},
}


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} from GitHub")

    def json(self):
        return self.payload


def fake_get(calls, response):
    def get(url, headers, params, timeout):
        calls.append({"url": url, "headers": headers, "params": params, "timeout": timeout})
        return response
    return get


def test_search_sends_the_query_and_keeps_only_the_needed_fields(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    calls = []
    monkeypatch.setattr(github_tool.requests, "get", fake_get(calls, FakeResponse({"items": [ITEM]})))

    repos = github_tool.search_repositories('"Attention Is All You Need"', per_page=3)

    assert repos == [{
        "name": "repo", "full_name": "example/repo", "html_url": "https://github.com/example/repo",
        "description": "Official code", "stars": 42, "language": "Python",
        "updated_at": "2026-01-01T00:00:00Z",
    }]
    call = calls[0]
    assert call["url"] == "https://api.github.com/search/repositories"
    assert call["params"] == {"q": '"Attention Is All You Need"', "sort": "stars",
                              "order": "desc", "per_page": 3}
    assert call["timeout"] == 20
    assert "Authorization" not in call["headers"]  # anonymous without a token


def test_search_uses_the_token_when_configured(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    calls = []
    monkeypatch.setattr(github_tool.requests, "get", fake_get(calls, FakeResponse({"items": []})))
    assert github_tool.search_repositories("q") == []
    assert calls[0]["headers"]["Authorization"] == "Bearer test-token"


def test_search_without_items_returns_empty_list(monkeypatch):
    monkeypatch.setattr(github_tool.requests, "get", fake_get([], FakeResponse({"message": "odd"})))
    assert github_tool.search_repositories("q") == []


def test_search_raises_on_http_error(monkeypatch):
    monkeypatch.setattr(github_tool.requests, "get", fake_get([], FakeResponse({}, status=403)))
    with pytest.raises(requests.HTTPError):
        github_tool.search_repositories("q")


def test_agent3_keeps_working_when_github_search_fails(data_root, monkeypatch):
    # Imported after data_root: code_agent creates its output folder on import.
    from src import code_agent

    def rate_limited(query, per_page=5):
        raise requests.HTTPError("403 rate limit")

    monkeypatch.setattr(code_agent, "search_repositories", rate_limited)
    manifest = {"title": "A Paper", "github_urls": ["https://github.com/example/paper-code"]}

    candidates = code_agent.CodeAgent(llm=None).discover_repositories([manifest])

    # The link from the paper itself is still a candidate.
    assert [c["html_url"] for c in candidates] == ["https://github.com/example/paper-code"]
