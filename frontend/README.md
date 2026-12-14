# Paper2Baseline frontend (React)

The web interface: upload a paper PDF, describe what you want to build, watch the
pipeline steps finish live, and download code that has already been run and checked.

The footer introduces the five team members and includes a scannable QR code for
the public app. Its layout stacks on phones. If the public address changes, update
the link in `src/TeamFooter.jsx` and replace `src/assets/showcase-qr.png` with the
regenerated showcase QR from `docs/milestone5/`.

It replaced the Milestone 4 Streamlit app. No backend, processor, dataset-agent or
runner code changed: this app uses the existing backend routes.

| Route (through `/api`) | Used for |
|---|---|
| `POST /pipeline/stream` | Start a run and read live progress events |
| `POST /pipeline` | Fallback for an older backend without streaming |
| `GET /generated/{run_id}/download` | The **Download code** button |

## How the browser reaches the backend

The browser only talks to this container. nginx serves the built site and forwards
`/api/*` to `BACKEND_URL` (see `nginx.conf.template`). The backend needs no CORS setup.

| Variable | Default | Meaning |
|---|---|---|
| `BACKEND_URL` | `http://agent-backend:8000` | Backend address, no trailing slash |
| `PORT` | `8501` | Port nginx listens on (Cloud Run sets this itself) |

## Production deployment

The current GKE frontend is at **[http://34.133.236.188](http://34.133.236.188)**
(HTTP on port 80; HTTPS is not configured). nginx listens on 8501 inside the
container and forwards `/api/*` to the private backend Service. The frontend needs
no Google credentials. Its health endpoint is **`/healthz`**, not `/_stcore/health`.

`nginx.conf.template` disables response buffering and caching for `/api/*`, sets
proxy read/send inactivity timeouts to 3600 seconds, and allows request bodies up
to `200m` (200 MiB including multipart overhead). Runs can take several minutes.
An additional HTTP load balancer or Ingress must allow long-running requests,
stream progress without buffering, and accept the same upload size. The current
GKE entry point is a TCP LoadBalancer Service, without an HTTP Ingress.

`PIPELINE_TIMEOUT` is not used by this frontend. The root `deploy-ms4.sh` still
targets the older Cloud Run images; use the [Kubernetes operator guide](../infra/README.md)
for this deployment. [Live checks and scaling evidence](../docs/milestone5/README.md)
are recorded separately from the stub-backed browser screenshots.

## Run with Docker Compose

From the repository root:

```bash
docker compose up --build -d --wait
```

Open http://127.0.0.1:8501/ (change the port with `P2B_FRONTEND_PORT` in `.env`).

## Develop without Docker

Needs Node 20 or newer.

```bash
cd frontend
npm ci
BACKEND_URL=http://127.0.0.1:8000 npm run dev   # http://127.0.0.1:5173/
npm test                                        # unit tests
npm run build                                   # production build in dist/
```

`npm run dev` forwards `/api/*` to `BACKEND_URL`, the same job nginx does in Docker.
To try the screens without real models, point it at the stub in `../e2e/stub_backend.py`.
The browser end-to-end tests in `../e2e/` drive the production build against that stub;
see [docs/TESTING.md](../docs/TESTING.md).

## Code map

| File | What it does |
|---|---|
| `src/App.jsx` | The four screens (input, running, done, error) and their state |
| `src/TeamFooter.jsx` | Team introduction, member names and showcase QR |
| `src/components.jsx` | Step track, step details panel, "How it works" dialog, icons |
| `src/pipeline.js` | Pure logic: progress events to step states, result to summary and step details |
| `src/api.js` | Calls the backend and reads the NDJSON progress stream |
| `src/history.js` | "Recent" list: the last 5 finished baselines, kept in the browser's localStorage |
| `src/styles.css` | All styling (notebook paper background, one red-brown accent) |
| `src/*.test.js` | Unit tests for `pipeline.js` and `api.js` |

## What each screen state means

- **Ready** appears only when the code ran successfully *and* the result check passed.
  A run that succeeded but looks suspicious, or whose check could not finish, is shown
  as a warning, never as ready.
- A recommended GitHub repository is shown as "Not run here"; the run and evaluate
  steps are marked as skipped.
- A started run is never retried automatically, so a second experiment cannot start by
  accident. After an error the goal and papers are kept for a manual retry.
- **Recent** (top right) reopens one of the last 5 finished baselines. They are stored in
  this browser only (localStorage), not on the backend; their Download button uses the
  same backend route and works while the server still has the generated files.
- A finished step can be opened while the run is still going: it shows the backend's own
  progress messages for that step. The full details replace them when the run ends,
  because they are read from the final result.
