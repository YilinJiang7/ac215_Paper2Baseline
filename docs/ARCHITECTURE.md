# Architecture Notes

## Why three containers?

The services are separated by operational responsibility rather than by the number of agents.

1. **paper-processor**
   - PDF ingestion
   - PyMuPDF extraction
   - Paper-to-Skill transformation
   - Paper snapshot/version metadata

2. **agent-backend**
   - lightweight agent harness
   - Agent 2 purpose matching
   - selective resource loading
   - GitHub Search API tool execution
   - Agent 3 code generation fallback

3. **frontend**
   - upload PDFs
   - collect experiment purpose
   - show user-facing decisions and retrieval trace
   - download generated codebase

Agent 1 is implemented primarily in the paper-processor service.
Agents 2 and 3 share the backend service because they need the same LLM client,
skill loader, and tool-dispatch layer.

## Skill retrieval

No vector database is used in this milestone.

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

## Future Agent 4

A later execution service can be added without changing the Paper Skill format:

```text
Agent 3 codebase
      |
      v
Execution sandbox
      |
      v
metric extraction
      |
      v
compare to references/results.md
      |
   match?
   /   \
 yes   no
 |      |
done   feedback -> Agent 3
```
