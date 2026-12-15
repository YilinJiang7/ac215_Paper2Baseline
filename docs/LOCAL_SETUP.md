# Local development setup

**Prerequisites:** Docker Desktop with Compose v2, the [gcloud CLI](https://cloud.google.com/sdk/docs/install),
and a Google account authorized for project `paper2baseline` and its Vertex AI
models/tuned endpoint. The default model configuration uses Vertex AI, without an API key.

**First-time setup on a new machine** (skip this if the repository, ADC and `.env` are already configured):

```bash
git clone --branch milestone5 https://github.com/YilinJiang7/ac215_Paper2Baseline.git
cd ac215_Paper2Baseline
gcloud config set project paper2baseline
gcloud auth application-default login
gcloud auth application-default set-quota-project paper2baseline
test -f .env || cp .env.example .env  # preserve an existing local configuration
```

Allow the requested Google Cloud scope during ADC authorization. Cloud Console
login alone does not create local ADC. Compose mounts ADC read-only in processor,
backend and Dataset Agent; Runner receives neither the credential file nor `.env`.
Credentials stay outside git. The optional `GITHUB_TOKEN` in `.env` raises search
rate limits; other model and prompt settings are listed in [.env.example](../.env.example).

**Daily startup**, from your existing repository directory; no cloning, ADC login
or `.env` copying is needed again while those settings and credentials remain valid:

```bash
docker compose up --build -d --wait
docker compose ps
```

| Host endpoint | Default URL | Port setting in `.env` |
|---|---|---|
| Frontend | http://127.0.0.1:8501/ | `P2B_FRONTEND_PORT=8501` |
| Backend / Swagger | http://127.0.0.1:8000/docs | `P2B_BACKEND_PORT=8000` |
| Paper Processor / Swagger | http://127.0.0.1:8001/docs | `P2B_PROCESSOR_PORT=8001` |

Host ports bind to localhost. If one is occupied, change these settings before
startup; the [documented acceptance run](LOCAL_COMPOSE_VALIDATION.md) used
8502 / 8800 / 8801. Internal service URLs stay unchanged. Health checks and
dependency ordering wait for readiness.

```bash
# Use your configured host ports if different from the defaults.
curl --fail http://127.0.0.1:8501/healthz
curl --fail http://127.0.0.1:8000/health
curl --fail http://127.0.0.1:8001/health
docker compose logs --tail=100
```

**Stop when finished:** `docker compose down` preserves the shared volume and
saved artifacts. Do not use `--volumes` unless you intend to delete that data.

If `.env` or ADC is missing, complete the one-time setup. For permission errors,
check the account's project/Vertex access and ADC quota project. For port conflicts,
change the three host ports and open the matching Compose frontend. Removing the named volume deletes local artifacts.
