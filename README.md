# Paper2Code — Milestone 2

Paper2Code accepts research PDFs and an experiment purpose, creates structured Paper Skills, assesses paper relevance, and generates an initial codebase.

## 1. Environment setup

Install Git and Docker with Docker Compose v2. On macOS or Windows, start Docker Desktop before running the project. Python and uv are installed inside the containers; no host Python environment is required.

Internet access and an OpenAI API key with available API quota are required. A GitHub token is optional for repository search.

Clone the Milestone 2 branch:

```bash
git clone --branch milestone2 --single-branch https://github.com/YilinJiang7/ac215.git ac215-milestone2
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

## 4. Run the application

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
