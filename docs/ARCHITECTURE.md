# Architecture Notes

Milestone 3 status: the three services below run locally with Docker Compose and on
Cloud Run (README sections 2 and 7). Agent 1 is the `agent1/` package with a
fine-tuned summarizer; Agents 2 and 3 call Gemini on Vertex AI. This note keeps the
reasoning behind the service boundaries and the retrieval design.

## Why three containers?

The services are separated by operational responsibility rather than by the number of agents.

1. **paper-processor**
   - PDF ingestion
   - PyMuPDF extraction
   - Paper-to-Skill transformation (`agent1`: outline → tuned unit summarizer → merge/metadata)
   - Paper snapshot/version metadata (`pipeline_version` cache key)

2. **agent-backend**
   - lightweight agent harness
   - Agent 2 purpose matching
   - selective resource loading
   - GitHub Search API tool execution
   - Agent 3 GitHub repository search, then Writer generation with Reviewer feedback and up to two Writer revisions when no suitable repository is found

3. **frontend**
   - upload PDFs
   - collect experiment purpose
   - show user-facing decisions and retrieval trace
   - download generated codebase

Agent 1 is implemented primarily in the paper-processor service.
Agents 2 and 3 share the backend service because they need the same LLM client,
skill loader, and tool-dispatch layer.

## Skill retrieval

No vector database is used.

Retrieval is hierarchical:

```text
Discover:
  paper_id + title + description + overall_summary + capability tags

Activate:
  agent decides which Paper Skills are relevant

Use resources:
  agent explicitly selects named references and only those files are loaded
```

This is intentionally auditable: the pipeline returns `selected_resources` for each paper.

## Agent 4 validation

The backend sends generated bundles to the Dataset Agent and Runner when both
service URLs are configured. The Runner evaluates the initial bundle on the
prepared dataset. A repairable failure goes back to the Writer with the
dataset card and execution result. The Runner then evaluates the revised
bundle on the same dataset. Each code version has its own run ID, and the
pipeline returns after at most two executions.

See [Writer and reviewer](writer_reviewer.md) for the artifact and feedback
contract.
