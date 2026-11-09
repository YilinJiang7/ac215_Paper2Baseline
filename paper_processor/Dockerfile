# Build from the repository root, because the service imports ../agent1:
#   docker compose build paper-processor
FROM python:3.11-slim

RUN pip install --no-cache-dir uv

COPY agent1 /app/agent1
COPY paper_processor/pyproject.toml paper_processor/uv.lock /app/paper_processor/
WORKDIR /app/paper_processor
RUN uv sync --frozen --no-dev

COPY paper_processor/src /app/paper_processor/src
ENV PATH="/app/paper_processor/.venv/bin:$PATH"
RUN mkdir -p /data/uploads /data/skills

EXPOSE 8001

CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8001"]
