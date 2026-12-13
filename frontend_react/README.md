# Paper2Baseline frontend (React)

The new web interface: upload a paper PDF, describe what you want to build, watch the
pipeline steps finish live, and download code that has already been run and checked.

It replaces the Streamlit app in `../frontend/`, which stays in place until this one
has passed a real end-to-end run. No backend, processor, dataset-agent or runner code
changes: this app uses the existing backend routes.

| Route (through `/api`) | Used for |
|---|---|
| `POST /pipeline/stream` | Start a run and read live progress events |
| `POST /pipeline` | Fallback for an older backend without streaming |
| `GET /generated/{run_id}/download` | The **Download code** button |

## How the browser reaches the backend

The browser only talks to this container. nginx serves the built site and forwards
`/api/*` to `BACKEND_URL` (see `nginx.conf.template`). The backend needs no CORS setup
and stays unreachable from outside, exactly as with the Streamlit frontend.

| Variable | Default | Meaning |
|---|---|---|
| `BACKEND_URL` | `http://agent-backend:8000` | Backend address, no trailing slash |
| `PORT` | `8501` | Port nginx listens on (Cloud Run sets this itself) |

## Run with Docker Compose

From the repository root:

```bash
docker compose up --build -d --wait
```

Open http://127.0.0.1:8601/ (change the port with `P2B_FRONTEND_REACT_PORT` in `.env`).
The old Streamlit frontend is still at http://127.0.0.1:8501/.

## Develop without Docker

Needs Node 20 or newer.

```bash
cd frontend_react
npm ci
BACKEND_URL=http://127.0.0.1:8000 npm run dev   # http://127.0.0.1:5173/
npm test                                        # unit tests
npm run build                                   # production build in dist/
```

`npm run dev` forwards `/api/*` to `BACKEND_URL`, the same job nginx does in Docker.
To try the screens without real models, point it at the stub in `../e2e/stub_backend.py`.

## Code map

| File | What it does |
|---|---|
| `src/App.jsx` | The four screens (input, running, done, error) and their state |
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
