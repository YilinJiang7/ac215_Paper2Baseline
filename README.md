# Paper2Baseline — Milestone 2

Paper2Baseline accepts research PDFs and an experiment purpose, creates structured Paper Skills, assesses paper relevance, and generates an initial codebase.

## 1. Environment setup

Install Git and Docker with Docker Compose v2. On macOS or Windows, start Docker Desktop before running the project. Python and uv are installed inside the containers; no host Python environment is required.

Internet access and an OpenAI API key with available API quota are required. A GitHub token is optional for repository search.

Clone the Milestone 2 branch:

```bash
git clone --branch milestone2 --single-branch https://github.com/YilinJiang7/ac215_Paper2Baseline.git ac215-milestone2
cd ac215-milestone2
```

Create the configuration file on first setup:

```bash
cp .env.example .env
```

If `.env` already exists, edit it without copying over it. Set these values:

```dotenv
OPENAI_API_KEY=your_actual_api_key
OPENAI_MODEL=gpt-4.1-mini
GITHUB_TOKEN=
PAPER_PROCESSOR_URL=http://paper-processor:8001
BACKEND_URL=http://agent-backend:8000
```

Keep the service URLs as shown for Docker Compose. Leave `GITHUB_TOKEN` empty if not using a token. `.env` is ignored by Git; do not commit credentials.

## 2. Container build and startup

Each component has a Dockerfile and a `pyproject.toml`. Docker builds a Python 3.11 environment and uses uv to install dependencies.

| Component | Dockerfile | Role |
| --- | --- | --- |
| Paper processor | `paper_processor/Dockerfile` | Extract PDF text and create Paper Skills |
| Agent backend | `backend/Dockerfile` | Match purposes, load context, search repositories, generate code |
| Frontend | `frontend/Dockerfile` | Provide the Streamlit interface |

From the repository root, build and start the complete application with one command:

```bash
docker compose up --build
```

Alternatively, with Make installed:

```bash
make run
```

Wait for all three services to start, then open **http://localhost:8501**.

To build images only:

```bash
docker compose build
```

To build and run in the background:

```bash
docker compose up --build -d
```

## 3. Pipeline

```text
PDFs + experiment purpose (Streamlit, port 8501)
  -> PDF extraction and Paper Skill creation (processor, port 8001)
  -> resource selection and relevance assessment (backend, port 8000)
  -> GitHub repository search and ranking
  -> initial codebase generation for relevant papers
  -> results and downloadable ZIP in Streamlit
```

The processor and backend share a Docker volume mounted at `/data`, which stores PDFs, Paper Skills, and generated files. Retrieval currently loads LLM-selected section summary files; it does not use a vector database. The repository reuse branch is currently disabled for testing, so relevant papers proceed to code generation after repository ranking. Generated code is not automatically executed.

## 4. Data versioning

- Paper ID is the first 12 hexadecimal characters of the PDF's SHA-256 hash. Identical PDF content produces the same ID.
- Each Paper Skill's `manifest.json` records `source_sha256`, `schema_version` (`paper-skill-v1`), `parser` (`PyMuPDF`), `openai_model`, and `created_at`.
- `paper-processor` receives uploaded PDFs, saves them to `/data/uploads/<paper_id>.pdf`, and writes Paper Skills to `/data/skills/<paper_id>/`.
- `agent-backend` reads the shared `paper-skill-v1` artifacts and writes generated code to `/data/generated/<run_id>/`. Its `_generation_metadata.json` records input paper IDs, selected resources, and the model.
- `frontend` keeps results in session memory and does not persist dataset files.
- Existing Paper Skills are reused for identical PDFs. Changes to the model or prompts do not automatically invalidate this cache.

## 5. Retrieval design

Each paper becomes a **Paper Skill**, a self-describing package written by the processor to `/data/skills/<paper_id>/`:

```text
/data/skills/88ea9452a3e0/
├── SKILL.md          discovery card: description, summary, tags, resource list
├── manifest.json     structured metadata (see section 4)
└── references/       section summaries available for selective loading
    ├── abstract.md
    ├── method.md
    ├── experiments.md
    └── ...
```

A committed example is available in [skills/88ea9452a3e0/](skills/88ea9452a3e0/), including its [SKILL.md](skills/88ea9452a3e0/SKILL.md), [manifest](skills/88ea9452a3e0/manifest.json), and [reference files](skills/88ea9452a3e0/references/). This directory is an exported sample; the running services read `/data/skills/` in the shared Docker volume.

### Fixed semantic schema

`paper_processor/src/main.py` defines eleven sections:

```text
abstract, introduction, problem, method, architecture, data,
training, experiments, results, implementation, limitations
```

The model is instructed to map content by meaning rather than heading text, and to return an empty string for unsupported sections. Empty sections are omitted from `available_resources`. These instructions aim to avoid invented details, but the generated summaries still require review.

### Progressive resource loading

```text
Discover   inspect manifest-derived descriptions, summaries, capability tags,
           and available resource names
    ↓
Select     choose named resources needed for the current purpose
    ↓
Use        read only the selected reference files and judge relevance
           or generate code
```

`backend/src/skills.py` provides `discovery_view()` and `load_resources()`. The runtime discovery view is constructed from `manifest.json`; agents do not parse `SKILL.md`. Resource loading is restricted to names listed in the manifest:

```python
allowed = set(manifest.get("available_resources", []))
for name in names:
    if name not in allowed:
        continue
```

`PurposeMatchingAgent.select_resources()` selects context before judging relevance. Papers judged relevant or partially relevant proceed to the code stage, where `CodeAgent.select_generation_resources()` selects generation context. Each selector provides a deterministic fallback when its filtered selection is empty; this does not recover from API errors or all malformed responses.

### Why there is no vector database

For this milestone, each paper has at most eleven named summary resources. We chose explicit resource selection to make context use inspectable without adding an embedding index. This is a design rationale, not a measured accuracy advantage over vector retrieval.

### Auditability

The matching response and generation metadata record `selected_resources`, and each selector logs its chosen resource names. For example:

```text
Retrieval trace paper=88ea9452a3e0 selected_resources=['method', 'experiments', 'problem']
```

The [saved generation metadata](sample_result/_generation_metadata.json) records `method` and `training` for code generation. The committed reference files let reviewers inspect the selected content.

### Limitations

Selection is not re-planned if later reasoning finds context insufficient. The processor summarizes only the first 120,000 characters of extracted PDF text, so downstream context is limited by truncation and summary quality rather than direct access to the complete original paper. No quantitative retrieval-quality or token-savings evaluation is included in this milestone.

## 6. Run the application

1. Open http://localhost:8501.
2. Enter the experiment purpose.
3. Upload one or more research PDFs containing selectable text.
4. Click **Run pipeline**.
5. Review the Paper Skills, relevance decisions, selected resources, and generated output.
6. Click **Download generated codebase** when generation completes. If no paper is relevant, the code stage is skipped.

Check service readiness:

```bash
docker compose ps
curl --fail http://localhost:8001/health
curl --fail http://localhost:8000/health
curl --fail http://localhost:8501/_stcore/health
```

The APIs return `{"status":"ok"}` and Streamlit returns `ok`. If a service is still starting, wait and retry. These checks confirm service availability, not a successful pipeline run.

View logs:

```bash
docker compose logs -f
```

After changing `.env`, recreate containers to apply the configuration:

```bash
docker compose up -d --force-recreate
```

Stop the application while preserving stored data:

```bash
docker compose down
```

## 7. Running instances and example

The application runs locally in three Docker containers. The screenshot below shows all three services with an `Up` status.

![Running Docker containers](docs/images/running-containers.png)

### Sample input

- Paper: [Latent Spherical Flow Policy for Reinforcement Learning with Combinatorial Actions](https://arxiv.org/abs/2601.22211).
- Version used: [arXiv:2601.22211v2](https://arxiv.org/abs/2601.22211v2), uploaded as `2601.22211v2.pdf`.
- Experiment purpose:

> I want to develop a reinforcement learning method for sequential decision-making problems with combinatorial action spaces and hard feasibility constraints.

![PDF upload and experiment purpose](docs/images/demo-input.png)

### Run A: Code generation

The application created Paper Skills and judged the paper relevant. Agent 2 selected the `method`, `experiments`, and `results` resources. The final output listed generated files and provided a codebase download button.

![Generated Paper Skills](docs/images/paper-skills.png)

![Purpose matching and selected resources](docs/images/purpose-matching.png)

![Generated codebase result](docs/images/generated-code.png)

This demonstrates the application flow from PDF input to code generation. The generated output includes assumptions and TODOs, including supplying an environment and combinatorial solver. It does not demonstrate successful training or reproduction of the paper's results. The tested code version had the repository-reuse return branch disabled, so the generation screen's message does not establish that no suitable repository existed.

### Run B: Repository discovery

The repository-discovery example returned a candidate repository with an agent-assigned relevance score of 0.80. This is a retrieval result, not verification that the repository is an official or complete implementation.

![Candidate repository result](docs/images/repository-result.png)

### Sample run artifacts

- [Pipeline execution log](docs/sample_run.log): execution records from a sample pipeline run.
- [Generated code and configuration](sample_result/): the sample codebase produced by the pipeline.
- [Generation metadata](sample_result/_generation_metadata.json): the run ID, timestamp, experiment purpose, input paper IDs, selected resources, model, assumptions, and generated file list.

These artifacts document pipeline execution and code generation. They do not establish successful training or reproduction of the paper's results.

## 8. Early experiments and next steps

### Initial results

We tested the pipeline using the LSFlow paper (`2601.22211v2.pdf`) and an experiment purpose involving reinforcement learning with combinatorial actions and hard feasibility constraints.

- The processor produced a Paper Skill containing structured summaries and metadata.
- The purpose-matching agent selected relevant reference sections and classified the paper as relevant to the user's goal.
- The application demonstrated repository discovery and initial code generation, with results displayed in the UI. The committed sample includes generated Python files, configuration, and generation metadata.

These results demonstrate the initial application workflow. Retrieval accuracy and generated-code correctness have not yet been quantitatively evaluated.

### Next steps

- **Evaluate paper matching:** test additional relevant and irrelevant papers against human-reviewed decisions to assess whether the agent selects useful context and makes appropriate relevance judgments.
- **Validate generated code:** add a small test environment and a concrete feasibility solver, then check installation, execution, and constraint satisfaction before attempting larger training experiments.
- **Explore fine-tuning:** investigate whether fine-tuning on curated paper-analysis examples can improve extraction and relevance assessment.

## 9. Application wireframe and working prototype

### Milestone 1 wireframe

The original Paper2Baseline design shows three stages: submitting a paper and project requirements, tracking job progress, and reviewing results and downloading an implementation package.

![Milestone 1 application wireframe](docs/images/milestone1-wireframe.png)

### Milestone 2 implementation

The current Paper2Baseline prototype implements paper upload, experiment-purpose input, Paper Skill creation, relevance assessment, and code discovery/generation in a single Streamlit interface connected to the backend API. Section 7 shows the running interface and example results.

The front end runs as its own container and communicates with the back end over HTTP rather than in-process calls. The Streamlit app (port 8501) posts the experiment purpose and uploaded PDFs to `agent-backend` (port 8000); `agent-backend` calls `paper-processor` (port 8001) once per PDF, and the two services exchange artifacts through the shared `/data` volume rather than through request bodies. [Section 2](#2-container-build-and-startup) gives the container boundaries and [Section 3](#3-pipeline) the full request path.

Compared with the original wireframe, the milestone implementation combines submission and results into one page and exposes selected resources to make the agent workflow inspectable. Queued job tracking, compute-budget controls, execution validation, and reported-versus-reproduced metric comparisons remain planned features rather than implemented functionality.
