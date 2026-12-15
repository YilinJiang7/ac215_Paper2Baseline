"""Writer -> feedback-only review -> Writer revisions, without model calls."""
import io
import json
import zipfile

import pytest

from conftest import FakeLLM, write_skill


PROJECT = """
[project]
name = "example"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["numpy>=1.26"]
"""
README = "uv sync --no-dev --no-install-project\nuv run --no-sync python main.py\n"


def bundle(code, project=PROJECT, readme=README):
    return {"summary": "An implementation", "assumptions": [],
            "entry_command": ["python", "main.py"], "metrics_expected": False, "files": [
        {"path": "README.md", "content": readme},
        {"path": "pyproject.toml", "content": project},
        {"path": "main.py", "content": code}]}


def review(*issues, blockers=()):
    return {"issues": list(issues), "blockers": list(blockers)}


def test_reviewer_loads_its_own_resources_and_final_code_is_saved(data_root):
    from src.code_agent import CodeAgent, zip_generated_run

    manifest = write_skill(data_root, "p1", {"method": "Method evidence", "training": "Training evidence"})
    draft = bundle("# TODO implement\npass\n")
    entry_command = ["python", "main.py", "--split", "held out"]
    revised = {**bundle("print('implemented')\n"), "changes": ["Implemented main.py"],
               "entry_command": entry_command}
    accepted = {**review(), "files": bundle("raise RuntimeError")["files"]}
    llm = FakeLLM([{"papers": {"p1": ["method"]}}, draft,
                   {"papers": {"p1": ["training", "nonexistent"]}}, review("Implement main.py"),
                   revised, {"papers": {"p1": ["training"]}}, accepted])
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
    revision_context = json.loads(llm.calls[4][1])
    assert revision_context["draft"] == draft
    assert revision_context["feedback"]["issues"] == ["Implement main.py"]
    assert revision_context["paper_evidence"]["p1"]["resources"] == {"method": "Method evidence"}
    assert revision_context["review_evidence"]["p1"]["resources"] == {"training": "Training evidence"}
    assert json.loads(llm.calls[6][1])["draft"] == revised
    assert metadata["review"]["changes"] == ["Implemented main.py"]
    assert metadata["review"]["writer_revisions"] == 1
    assert len(llm.calls) == 7
    assert all("Generated Python project contract:" in llm.calls[index][0] for index in (1, 3, 4, 6))
    assert metadata["review"]["artifact_errors"] == []
    assert metadata["entry_command"] == entry_command
    assert metadata["artifact"] == {
        "entrypoint": "main.py",
        "dependency_file": "pyproject.toml",
        "install_command": ["uv", "sync", "--no-dev", "--no-install-project"],
        "run_command": ["uv", "run", "--no-sync", *entry_command],
        "requires_python": ">=3.11",
        "dependencies": ["numpy>=1.26"],
    }
    with zipfile.ZipFile(io.BytesIO(zip_generated_run(metadata["run_id"]))) as archive:
        assert archive.read("main.py").decode() == "print('implemented')\n"
        assert archive.read("pyproject.toml").decode() == PROJECT
        assert b"def dataset_path(" in archive.read("_p2b_data.py")
        assert "_p2b_data.py" in metadata["files"]
        archived_metadata = json.loads(archive.read("_generation_metadata.json"))
        assert archived_metadata["artifact"] == metadata["artifact"]
        assert archived_metadata["entry_command"] == entry_command


def test_unresolved_and_python_syntax_errors_are_reported(data_root):
    from src.code_agent import CodeAgent

    manifest = write_skill(data_root, "p1", {"method": "Method"})
    draft = bundle("def broken(\n")
    first_revision = {**bundle("def still_broken(\n"), "changes": ["Edited main.py"]}
    second_revision = {**bundle("return 1\n"), "changes": ["Edited main.py again"]}
    llm = FakeLLM([{}, draft, {}, review("First issue"),
                   first_revision, {}, review("Second issue"),
                   second_revision, {}, review("Final issue", blockers=["External dataset needed"])])

    metadata = CodeAgent(llm).generate_codebase("Implement", [manifest])

    record = metadata["review"]
    assert record["status"] == "needs_attention"
    assert record["writer_revisions"] == 2
    assert record["unresolved"] == ["Final issue", "External dataset needed"]
    assert record["python_syntax_errors"][0]["path"] == "main.py"
    assert [item["revision"] for item in record["rounds"]] == [0, 1, 2]
    assert json.loads(llm.calls[4][1])["feedback"]["python_syntax_errors"][0]["path"] == "main.py"
    assert json.loads(llm.calls[7][1])["draft"] == first_revision
    assert json.loads(llm.calls[9][1])["draft"] == second_revision
    assert len(llm.calls) == 10
    assert (data_root / "generated" / metadata["run_id"] / "main.py").read_text() == "return 1\n"


def test_external_blocker_only_stops_without_revising(data_root):
    from src.code_agent import CodeAgent

    llm = FakeLLM([{}, bundle("print('ok')"), {}, review(blockers=["Missing dataset specification"])])

    record = CodeAgent(llm).generate_codebase("Implement", [])["review"]

    assert record["status"] == "needs_attention"
    assert record["unresolved"] == ["Missing dataset specification"]
    assert record["writer_revisions"] == 0
    assert len(llm.calls) == 4


@pytest.mark.parametrize("path", ["../escape.py", "/tmp/escape.py", "_review.json", "_p2b_data.py", "x/../../escape", "C:/escape"])
def test_writer_revision_cannot_write_unsafe_or_reserved_files(data_root, path):
    from src.code_agent import CodeAgent

    manifest = write_skill(data_root, "p1", {"method": "Method"})
    final = {**bundle("print('ok')"), "changes": []}
    final["files"].append({"path": path, "content": "bad"})
    with pytest.raises(ValueError, match="Unsafe or reserved"):
        CodeAgent(FakeLLM([{}, bundle("pass"), {}, review("Fix main.py"), final])).generate_codebase("Implement", [manifest])
    assert not list((data_root / "generated").iterdir())


def test_incomplete_writer_revision_is_not_silently_accepted(data_root):
    from src.code_agent import CodeAgent

    manifest = write_skill(data_root, "p1", {"method": "Method"})
    with pytest.raises(ValueError, match="README.md"):
        CodeAgent(FakeLLM([{}, bundle("pass"), {}, review("Fix main.py"), {"files": [], "changes": []}])).generate_codebase("Implement", [manifest])


def test_pipeline_returns_reviewed_code_and_download(client, data_root, monkeypatch):
    from src import main
    from test_api import FakeResponse, PDF

    write_skill(data_root, "p1", {"method": "Method"})
    monkeypatch.setattr(main.requests, "post", lambda *a, **k: FakeResponse({"paper_id": "p1"}))
    monkeypatch.setattr(main.CodeAgent, "discover_repositories", lambda *a: [])
    fake = FakeLLM([{"selected_resources": ["method"]}, {"decision": "relevant", "reason": "Matches"},
                    {}, bundle("print('reviewed')"), {}, review()])
    monkeypatch.setattr(main, "LLMClient", lambda: fake)
    response = client.post("/pipeline", data={"purpose": "Implement"}, files=[PDF])
    assert response.status_code == 200
    generated = response.json()["code_result"]["generated"]
    assert generated["review"]["status"] == "reviewed"
    assert generated["entry_command"] == ["python", "main.py"]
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
    llm = FakeLLM([{"papers": {"p1": ["method"]}}, bundle("print('ok')\n"), {}, review()])

    result = code_agent.CodeAgent(llm).run("Implement the method", ["p1"])

    assert result["mode"] == "generated_codebase"
    assert result["repository_search"]["suitable"] is False
    assert result["generated"]["review"]["status"] == "reviewed"
    assert result["generated"]["review"]["writer_revisions"] == 0
    assert len(llm.calls) == 4


@pytest.mark.parametrize(("project", "error"), [
    ("[broken", "pyproject.toml is invalid"),
    ("[tool.uv]", "must have a [project] table"),
    (PROJECT.replace('">=3.11"', '"current"'), "requires-python"),
    (PROJECT.replace('["numpy>=1.26"]', '[42]'), "array of requirement strings"),
    (PROJECT.replace('numpy>=1.26', 'numpy => 1.26'), "Invalid dependency requirement"),
])
def test_invalid_dependency_metadata_needs_attention(data_root, project, error):
    from src.code_agent import CodeAgent

    draft = bundle("print('ok')", project=project)
    unchanged = {**draft, "changes": []}
    llm = FakeLLM([{}, draft, {}, review(), unchanged, {}, review(), unchanged, {}, review()])

    metadata = CodeAgent(llm).generate_codebase("Implement", [])

    assert metadata["review"]["status"] == "needs_attention"
    assert any(error in issue for issue in metadata["review"]["artifact_errors"])


def test_missing_root_entrypoint_and_run_instructions_need_attention(data_root):
    from src.code_agent import CodeAgent

    draft = bundle("print('ok')", readme="Run python package/cli.py")
    draft["files"][-1]["path"] = "package/cli.py"
    unchanged = {**draft, "changes": []}
    llm = FakeLLM([{}, draft, {}, review(), unchanged, {}, review(), unchanged, {}, review()])

    metadata = CodeAgent(llm).generate_codebase("Implement", [])

    assert metadata["review"]["status"] == "needs_attention"
    assert metadata["review"]["artifact_errors"] == [
        "Missing root entry point: main.py",
        "README.md must document: uv sync --no-dev --no-install-project",
        "README.md must document: uv run --no-sync python main.py",
    ]


def test_standard_library_project_can_declare_no_dependencies():
    from src.code_artifact import validate_artifact

    files = {"README.md": README, "pyproject.toml": PROJECT.replace('["numpy>=1.26"]', '[]'),
             "main.py": "print('ok')"}

    artifact, errors = validate_artifact(files)

    assert errors == []
    assert artifact["dependencies"] == []


def test_static_findings_go_to_writer_even_when_reviewer_has_no_issues(data_root):
    from src.code_agent import CodeAgent

    draft = bundle("print('ok')", readme="Run python main.py")
    revised = {**bundle("print('ok')"), "changes": ["Documented commands in README.md"]}
    llm = FakeLLM([{}, draft, {}, review(), revised, {}, review()])

    record = CodeAgent(llm).generate_codebase("Implement", [])["review"]

    assert "README.md must document" in json.loads(llm.calls[4][1])["feedback"]["artifact_errors"][0]
    assert record["artifact_errors"] == []
    assert record["status"] == "reviewed"


def test_malformed_feedback_is_rejected(data_root):
    from src.code_agent import CodeAgent

    llm = FakeLLM([{}, bundle("print('ok')"), {}, {"issues": "a string", "blockers": []}])

    with pytest.raises(ValueError, match="lists of strings"):
        CodeAgent(llm).generate_codebase("Implement", [])
    assert not list((data_root / "generated").iterdir())


@pytest.mark.parametrize("invalid", [None, "python main.py", ["uv", "run", "main.py"],
                                     ["python", "main.py", None], ["python", "main.py", ""]])
def test_invalid_entry_command_is_reported_to_writer(data_root, invalid):
    from src.code_agent import CodeAgent

    draft = {**bundle("print('ok')"), "entry_command": invalid}
    revised = {**bundle("print('ok')"), "changes": ["Fixed entry command"]}
    llm = FakeLLM([{}, draft, {}, review(), revised, {}, review()])

    metadata = CodeAgent(llm).generate_codebase("Implement", [])

    assert "entry_command must be an argument array" in json.loads(
        llm.calls[4][1]
    )["feedback"]["artifact_errors"][0]
    assert metadata["entry_command"] == ["python", "main.py"]
    assert metadata["review"]["status"] == "reviewed"
    assert "metrics.json" in llm.calls[1][0]
    assert "metrics.json" in llm.calls[6][0]


def test_runner_demo_option_is_sent_back_to_writer(data_root):
    from src.code_agent import CodeAgent

    draft = {**bundle("print('ok')"), "entry_command": ["python", "main.py", "--demo"]}
    revised = {**bundle("print('ok')"), "changes": ["Removed demo flag"]}
    llm = FakeLLM([{}, draft, {}, review(), revised, {}, review()])

    metadata = CodeAgent(llm).generate_codebase("Implement", [])

    assert json.loads(llm.calls[4][1])["feedback"]["artifact_errors"] == [
        "entry_command must use the experiment path without --demo",
    ]
    assert metadata["entry_command"] == ["python", "main.py"]
