FROM python:3.11-slim

RUN pip install --no-cache-dir uv

# Common ML packages, installed once into the system interpreter so that each
# run's venv (created with --system-site-packages) only has to fetch the rest.
COPY base-requirements.txt /tmp/base-requirements.txt
RUN uv pip install --system --no-cache -r /tmp/base-requirements.txt \
    && uv pip install --system --no-cache --index-url https://download.pytorch.org/whl/cpu torch

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY src ./src
ENV PATH="/app/.venv/bin:$PATH"

# The service runs as root so it can write results to the shared /data volume.
# Generated programs never do: they are started as the unprivileged `sandbox`
# user, which owns only the per-run scratch folder under /work.
RUN useradd --system --create-home --shell /usr/sbin/nologin sandbox \
    && mkdir -p /data/generated /data/executions /data/datasets /work
# Dependency installs prefer CPU-only torch wheels over the much larger CUDA ones.
ENV RUNNER_SANDBOX_USER=sandbox \
    RUNNER_WORK_DIR=/work \
    RUNNER_BASE_PYTHON=/usr/local/bin/python3 \
    PIP_EXTRA_INDEX_URL=https://download.pytorch.org/whl/cpu \
    UV_TORCH_BACKEND=cpu

EXPOSE 8002

CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8002"]
