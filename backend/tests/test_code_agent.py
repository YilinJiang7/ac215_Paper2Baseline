"""Writer -> resource selection -> reviewer editing, without model calls."""
import json

import pytest

from conftest import FakeLLM, write_skill


def bundle(code):
    return {"summary": "An implementation", "assumptions": [], "files": [
        {"path": "README.md", "content": "Run python main.py"},
        {"path": "pyproject.toml", "content": '[project]\nname="example"\nversion="0.1.0"'},
        {"path": "main.py", "content": code}]}


def test_reviewer_loads_its_own_resources_and_final_code_is_saved(data_root):
    from src.code_agent import CodeAgent, zip_generated_run

    manifest = write_skill(data_root, "p1", {"method": "Method evidence", "training": "Training evidence"})
    draft = bundle("# TODO implement\npass\n")
    final = {**bundle("print('implemented')\n"), "review": {"changes": ["Implemented main.py"], "unresolved": []}}
    llm = FakeLLM([{"papers": {"p1": ["method"]}}, draft,
                   {"papers": {"p1": ["training", "nonexistent"]}}, final])
    metadata = CodeAgent(llm).generate_codebase("Implement the method", [manifest])
    root = data_root / "generated" / metadata["run_id"]
    assert (root / "main.py").read_text() == "print('implemented')\n"
    assert json.loads((root / "_writer_draft.json").read_text()) == draft
    assert metadata["review"]["selected_resources"] == {"p1": ["training"]}
    assert metadata["review"]["status"] == "reviewed"
    assert metadata["review"]["code_executed"] is False
    selection = json.loads(llm.calls[2][1])
    assert selection["draft"] == draft
    reviewer = json.loads(llm.calls[3][1])
    assert reviewer["paper_evidence"]["p1"]["resources"] == {"training": "Training evidence"}
    assert "milestone" not in llm.calls[1][0].lower()
    assert "skeleton" not in llm.calls[1][0].lower()
    assert len(llm.calls) == 4
    assert zip_generated_run(metadata["run_id"])


def test_unresolved_and_python_syntax_errors_are_reported(data_root):
    from src.code_agent import CodeAgent

    manifest = write_skill(data_root, "p1", {"method": "Method"})
    final = {**bundle("def broken(\n"), "review": {"changes": [], "unresolved": ["External dataset needed"]}}
    llm = FakeLLM([{}, bundle("pass"), {}, final])
    metadata = CodeAgent(llm).generate_codebase("Implement", [manifest])
    assert metadata["review"]["status"] == "needs_attention"
    assert metadata["review"]["python_syntax_errors"][0]["path"] == "main.py"


@pytest.mark.parametrize("path", ["../escape.py", "/tmp/escape.py", "_review.json", "x/../../escape", "C:/escape"])
def test_reviewer_cannot_write_unsafe_or_reserved_files(data_root, path):
    from src.code_agent import CodeAgent

    manifest = write_skill(data_root, "p1", {"method": "Method"})
    final = {**bundle("print('ok')"), "review": {"changes": [], "unresolved": []}}
    final["files"].append({"path": path, "content": "bad"})
    with pytest.raises(ValueError, match="Unsafe or reserved"):
        CodeAgent(FakeLLM([{}, bundle("pass"), {}, final])).generate_codebase("Implement", [manifest])
    assert not list((data_root / "generated").iterdir())


def test_incomplete_reviewer_bundle_is_not_silently_accepted(data_root):
    from src.code_agent import CodeAgent

    manifest = write_skill(data_root, "p1", {"method": "Method"})
    with pytest.raises(ValueError, match="README.md"):
        CodeAgent(FakeLLM([{}, bundle("pass"), {}, {"files": []}])).generate_codebase("Implement", [manifest])


def test_pipeline_returns_reviewed_code_and_download(client, data_root, monkeypatch):
    from src import main
    from test_api import FakeResponse, PDF

    write_skill(data_root, "p1", {"method": "Method"})
    monkeypatch.setattr(main.requests, "post", lambda *a, **k: FakeResponse({"paper_id": "p1"}))
    monkeypatch.setattr(main.CodeAgent, "discover_repositories", lambda *a: [])
    final = {**bundle("print('reviewed')"), "review": {"changes": ["Completed main.py"], "unresolved": []}}
    fake = FakeLLM([{"selected_resources": ["method"]}, {"decision": "relevant", "reason": "Matches"},
                    {}, bundle("pass"), {}, final])
    monkeypatch.setattr(main, "LLMClient", lambda: fake)
    response = client.post("/pipeline", data={"purpose": "Implement"}, files=[PDF])
    assert response.status_code == 200
    generated = response.json()["code_result"]["generated"]
    assert generated["review"]["status"] == "reviewed"
    assert client.get(f"/generated/{generated['run_id']}/download").status_code == 200


def test_run_uses_existing_repository_when_ranking_is_confident(data_root, monkeypatch):
    from src import code_agent

    write_skill(data_root, "p1", {"method": "Method"})
    candidate = {"html_url": "https://github.com/example/impl", "full_name": "example/impl",
                 "description": "Official code", "stars": 10, "language": "Python"}
    monkeypatch.setattr(code_agent, "search_repositories", lambda query, per_page=5: [candidate])
    llm = FakeLLM([{"suitable": True, "repositories": [
        {"html_url": candidate["html_url"], "confidence": 0.9, "reason": "official implementation"}]}])

    result = code_agent.CodeAgent(llm).run("Implement the method", ["p1"])

    assert result["mode"] == "existing_repository"
    assert result["generated"] is None
    assert result["repository_search"]["repositories"][0]["html_url"] == candidate["html_url"]
    assert len(llm.calls) == 1  # ranking only; no writer or reviewer call


def test_run_generates_when_no_repository_is_suitable(data_root, monkeypatch):
    from src import code_agent

    write_skill(data_root, "p1", {"method": "Method"})
    monkeypatch.setattr(code_agent, "search_repositories", lambda query, per_page=5: [])
    final = {**bundle("print('ok')\n"), "review": {"changes": [], "unresolved": []}}
    llm = FakeLLM([{"papers": {"p1": ["method"]}}, bundle("pass\n"), {}, final])

    result = code_agent.CodeAgent(llm).run("Implement the method", ["p1"])

    assert result["mode"] == "generated_codebase"
    assert result["repository_search"]["suitable"] is False
    assert result["generated"]["review"]["status"] == "reviewed"
