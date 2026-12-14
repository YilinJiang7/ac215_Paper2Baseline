"""Submit, watch and log a Vertex AI supervised fine-tuning job for the chunk summarizer.

Cost = training tokens x epochs x price; for 3.5 Flash-Lite, $0.003 per 1K tokens.
Gemini 3.x tuning runs only on the `us` / `eu` multi-region endpoints, so LOCATION
is `us` (the bucket itself is in us-central1). Uses Application Default
Credentials locally and the attached service account on Vertex AI.

    uv run python src/tune.py submit --smoke --dry-run   # print the job config only
    uv run python src/tune.py submit --smoke             # tune on fake data (cost check)
    uv run python src/tune.py submit                     # tune on finetune-v1
    uv run python src/tune.py status <job_name>          # state + tuned endpoint
    uv run python src/tune.py wait <job_name>            # poll until done, then log
    uv run python src/tune.py log <job_name>             # log job to W&B
    uv run python src/tune.py ask <endpoint> "<build_unit_prompt() output>"

As a pipeline step (pipeline/pipeline.py): tune on given files, wait, write the result:

    python src/tune.py submit --train-uri gs://.../train.jsonl --val-uri gs://.../val.jsonl \
        --wait --output /tmp/outputs/result.json

In the retraining pipeline the files come from that round's dataset
(datasets/finetune-r<stamp>/), not from finetune-v1, so DATA_URIS below is only
the default for a manual submit. The tuned model is not deployed here: it is
evaluated and gated, and a passing model becomes the candidate
(docs/ML_WORKFLOW.md).

Each submit writes runs/<display_name>.json so a run can be traced and repeated.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from agent1.unit_prompt import UNIT_VERSION, UnitOutput, system_prompt
from google import genai
from google.genai import types

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "runs"
PROMPT_VERSION = UNIT_VERSION

PROJECT = "paper2baseline"
LOCATION = "us"
GCS_BUCKET = "paper2baseline-data-2026"
DATA_URIS = {
    "full": f"gs://{GCS_BUCKET}/datasets/finetune-v1/vertex/{UNIT_VERSION}",
    "smoke": f"gs://{GCS_BUCKET}/scratch/smoke/vertex/{UNIT_VERSION}",
}
WANDB_PROJECT = "paper2baseline"

DEFAULTS = {
    "base_model": "gemini-3.5-flash-lite",  # cheapest tunable model: $0.003 / 1K training tokens
    "epochs": 2,
    "adapter_size": 4,
    "learning_rate_multiplier": 1.0,
}
ADAPTER_SIZES = {
    1: types.AdapterSize.ADAPTER_SIZE_ONE,
    2: types.AdapterSize.ADAPTER_SIZE_TWO,
    4: types.AdapterSize.ADAPTER_SIZE_FOUR,
    8: types.AdapterSize.ADAPTER_SIZE_EIGHT,
    16: types.AdapterSize.ADAPTER_SIZE_SIXTEEN,
}
DONE_STATES = {"JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED"}


@lru_cache  # the SDK closes a client once nothing references it, so keep one alive
def client() -> genai.Client:
    return genai.Client(vertexai=True, project=PROJECT, location=LOCATION)


def state_name(job: types.TuningJob) -> str:
    return job.state.name if job.state else "UNKNOWN"


# ---------------------------------------------------------------- submit
def submit(args: argparse.Namespace) -> None:
    data = DATA_URIS["smoke" if args.smoke else "full"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    display_name = args.name or f"summarizer-{'smoke' if args.smoke else 'v1'}-{stamp}"
    run = {
        "display_name": display_name,
        "base_model": args.base_model,
        "location": LOCATION,
        "train_uri": args.train_uri or f"{data}/train.jsonl",
        "val_uri": args.val_uri or f"{data}/val.jsonl",
        "epochs": args.epochs,
        "adapter_size": args.adapter_size,
        "learning_rate_multiplier": args.lr_mult,
        "prompt_version": PROMPT_VERSION,
    }
    print(json.dumps(run, indent=2))
    if args.dry_run:
        return

    job = client().tunings.tune(
        base_model=args.base_model,
        training_dataset=types.TuningDataset(gcs_uri=run["train_uri"]),
        config=types.CreateTuningJobConfig(
            tuned_model_display_name=display_name,
            validation_dataset=types.TuningValidationDataset(gcs_uri=run["val_uri"]),
            epoch_count=args.epochs,
            adapter_size=ADAPTER_SIZES[args.adapter_size],
            learning_rate_multiplier=args.lr_mult,
            tuning_mode=types.TuningMode.TUNING_MODE_PEFT_ADAPTER,
            labels={"prompt_version": PROMPT_VERSION.replace("_", "-")},
        ),
    )
    run.update(job_name=job.name, submitted_at=stamp, state=state_name(job))
    RUNS_DIR.mkdir(exist_ok=True)
    (RUNS_DIR / f"{display_name}.json").write_text(json.dumps(run, indent=2) + "\n")
    print(f"submitted {job.name} ({state_name(job)})")

    if args.wait:
        job = poll(job.name, args.every)
        run.update(state=state_name(job),
                   tuned_model=job.tuned_model.model if job.tuned_model else None,
                   endpoint=job.tuned_model.endpoint if job.tuned_model else None,
                   gcs_metrics_uri=job.gcs_metrics_uri)
        try_log(job.name)
        if args.output:
            Path(args.output).parent.mkdir(parents=True, exist_ok=True)
            Path(args.output).write_text(json.dumps(run, indent=2) + "\n")
        if run["state"] != "JOB_STATE_SUCCEEDED":
            raise SystemExit(f"tuning job ended in {run['state']}: {job.error}")


# ---------------------------------------------------------------- status / wait
def status(args: argparse.Namespace) -> types.TuningJob:
    job = client().tunings.get(name=args.job)
    print(f"{job.name}: {state_name(job)}")
    if job.error:
        print(f"error: {job.error}")
    if job.tuned_model:
        print(f"model:    {job.tuned_model.model}")
        print(f"endpoint: {job.tuned_model.endpoint}")
    if job.gcs_metrics_uri:
        print(f"metrics:  {job.gcs_metrics_uri}")
    return job


def poll(job_name: str, every: int) -> types.TuningJob:
    while state_name(job := client().tunings.get(name=job_name)) not in DONE_STATES:
        print(f"{datetime.now():%H:%M} {state_name(job)}", flush=True)
        time.sleep(every)
    return job


def try_log(job_name: str) -> None:
    """Log to W&B when credentials exist (locally: `wandb login`; in a pipeline:
    WANDB_API_KEY). A missing key must not fail a tuning run that succeeded."""
    try:
        log(argparse.Namespace(job=job_name))
    except Exception as e:
        print(f"W&B logging skipped ({type(e).__name__}: {e}); run `tune.py log {job_name}` later")


def wait(args: argparse.Namespace) -> None:
    poll(args.job, args.every)
    status(args)
    try_log(args.job)


# ---------------------------------------------------------------- W&B
def read_metrics(uri: str) -> dict[int, dict[str, float]]:
    """metrics.json is one JSON object per line: step, metric_name, value."""
    from google.cloud import storage

    bucket, path = uri.removeprefix("gs://").split("/", 1)
    steps: dict[int, dict[str, float]] = {}
    for line in storage.Client().bucket(bucket).blob(path).download_as_text().splitlines():
        if line.strip():
            m = json.loads(line)
            steps.setdefault(m["step"], {})[m["metric_name"].strip("/")] = m["value"]
    return steps


def log(args: argparse.Namespace) -> None:
    import wandb

    job = client().tunings.get(name=args.job)
    run_file = next(
        (p for p in RUNS_DIR.glob("*.json") if json.loads(p.read_text()).get("job_name") == job.name),
        None,
    )
    config = json.loads(run_file.read_text()) if run_file else {"job_name": job.name}
    job_id = job.name.rsplit("/", 1)[-1]
    # one W&B run per tuning job: logging the same job again updates that run
    with wandb.init(
        project=WANDB_PROJECT,
        job_type="fine-tune",
        id=f"tune-{job_id}",
        resume="allow",
        name=job.tuned_model_display_name or job_id,
        config=config,
    ) as run:
        summary = {
            "state": state_name(job),
            "base_model": job.base_model,
            "tuned_model": job.tuned_model.model if job.tuned_model else None,
            "endpoint": job.tuned_model.endpoint if job.tuned_model else None,
            "gcs_metrics_uri": job.gcs_metrics_uri,
        }
        if job.start_time and job.end_time:
            summary["duration_min"] = round((job.end_time - job.start_time).total_seconds() / 60, 1)
        stats = job.tuning_data_stats and job.tuning_data_stats.supervised_tuning_data_stats
        if stats:
            summary.update({
                "billable_tokens": stats.total_billable_token_count,
                "train_examples": stats.tuning_dataset_example_count,
                "input_tokens_median": stats.user_input_token_distribution.median,
                "input_tokens_max": stats.user_input_token_distribution.max,
                "output_tokens_median": stats.user_output_token_distribution.median,
            })
        run.summary.update(summary)

        if job.gcs_metrics_uri and state_name(job) == "JOB_STATE_SUCCEEDED":
            for step, metrics in sorted(read_metrics(job.gcs_metrics_uri).items()):
                run.log(metrics, step=step)
    print(f"logged {job.name} to W&B project {WANDB_PROJECT}")


# ---------------------------------------------------------------- inference
def ask(args: argparse.Namespace) -> None:
    resp = client().models.generate_content(
        model=args.endpoint,
        contents=args.text,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt(),
            response_mime_type="application/json",
            response_schema=UnitOutput,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL),
        ),
    )
    print(resp.text)


def whole_number(s: str) -> int:
    """'2' or '2.0' -> 2 (Vertex AI Pipelines can render integer parameters as '2.0')."""
    f = float(s)
    if not f.is_integer():
        raise argparse.ArgumentTypeError(f"expected a whole number, got {s}")
    return int(f)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("submit")
    s.add_argument("--smoke", action="store_true", help="tune on the fake smoke-test data")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--name")
    s.add_argument("--base-model", default=DEFAULTS["base_model"])
    s.add_argument("--epochs", type=whole_number, default=DEFAULTS["epochs"])
    s.add_argument("--adapter-size", type=whole_number, choices=sorted(ADAPTER_SIZES), default=DEFAULTS["adapter_size"])
    s.add_argument("--lr-mult", type=float, default=DEFAULTS["learning_rate_multiplier"])
    s.add_argument("--train-uri", help="override the training file (pipeline step)")
    s.add_argument("--val-uri", help="override the validation file (pipeline step)")
    s.add_argument("--wait", action="store_true", help="poll until the job finishes")
    s.add_argument("--every", type=int, default=120, help="seconds between polls with --wait")
    s.add_argument("--output", help="with --wait: write the result (job, endpoint, state) here")
    s.set_defaults(fn=submit)

    for name, fn in (("status", status), ("log", log)):
        p = sub.add_parser(name)
        p.add_argument("job", help="projects/.../tuningJobs/...")
        p.set_defaults(fn=fn)

    w = sub.add_parser("wait")
    w.add_argument("job")
    w.add_argument("--every", type=int, default=120, help="seconds between polls")
    w.set_defaults(fn=wait)

    a = sub.add_parser("ask")
    a.add_argument("endpoint", help="tuned endpoint resource name")
    a.add_argument("text")
    a.set_defaults(fn=ask)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
