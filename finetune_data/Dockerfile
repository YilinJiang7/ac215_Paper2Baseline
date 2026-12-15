FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml .
RUN pip install --no-cache-dir uv && uv pip install --system .

COPY papers_candidates.csv .
COPY src ./src

ENTRYPOINT ["python", "src/select_papers.py"]
CMD ["--upload"]
