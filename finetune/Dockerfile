# Image for the tuning step of the Vertex AI pipeline (pipeline/pipeline.py).
# Build from the repository root, because finetune depends on ../agent1:
#   gcloud builds submit . --config pipeline/cloudbuild.yaml --ignore-file pipeline/.gcloudignore
FROM python:3.11-slim

# git: evaluate.py records the commit with `git rev-parse`; without the binary it crashes
# (with git but no .git folder it records null).
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv

COPY agent1 /app/agent1
COPY finetune/pyproject.toml finetune/uv.lock /app/finetune/
WORKDIR /app/finetune
RUN uv sync --frozen --no-dev

COPY finetune/src /app/finetune/src
ENV PATH="/app/finetune/.venv/bin:$PATH"
