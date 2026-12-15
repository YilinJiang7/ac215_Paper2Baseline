"""The unit summarizer's model record, current.json: which model serves, which one is a candidate.

    gs://paper2baseline-data-2026/models/unit_summarizer/current.json

    {
      "production": {"endpoint": ..., "trained_until": ..., "dataset_uri": ..., "evaluation": ..., "promoted_at": ...},
      "candidate":  null | {"endpoint": ..., "tuning_job": ..., "trained_until": ..., "dataset_uri": ...,
                            "new_papers": [...], "evaluation": ..., "gate": ..., "created_at": ...},
      "history":    [ ...earlier production / rejected candidate entries... ]
    }

Who writes what: the retraining pipeline only sets `candidate`, and only while it
is null, so a candidate under shadow test is never replaced. The shadow-test and
promotion step moves a candidate to `production` (and updates the deployment's
`approved-model` ConfigMap) or rejects it; both clear `candidate`. Writes use the
object's generation as a precondition, so two writers cannot overwrite each other.

    python src/model_registry.py show
    python src/model_registry.py init      # first time only: production = restored v1
    python src/model_registry.py propose --tune-result result.json --round round.json \
        --evaluation gs://... --gate gs://.../gate.json
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

REGISTRY_URI = "gs://paper2baseline-data-2026/models/unit_summarizer/current.json"

# v1: tuning job 6959540267426775040, version 1, checkpoint 2, serving restored 2026-12-12
# (docs/milestone5/README.md). trained_until is when the v1 training data was fixed;
# uploads after it are new data.
V1_PRODUCTION = {
    "endpoint": "projects/959795059814/locations/us/endpoints/8538156390424772608",
    "tuning_job": "projects/959795059814/locations/us/tuningJobs/6959540267426775040",
    "trained_until": "2026-11-09T04:42:00+00:00",
    "dataset_uri": "gs://paper2baseline-data-2026/datasets/finetune-v1",
    "outline_version": "outline_v1",
    "unit_version": "unit_v1",
    "evaluation": "docs/hezi_test_evaluation_results.json",
    "promoted_at": "2026-11-09T04:54:21+00:00",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def initial_record() -> dict:
    return {"production": dict(V1_PRODUCTION), "candidate": None, "history": []}


class RegistryConflict(RuntimeError):
    """current.json changed between read and write, or the requested change is not allowed now."""


def with_candidate(record: dict, candidate: dict) -> dict:
    """A new record with `candidate` set; refuses while another candidate is pending."""
    if record.get("candidate"):
        raise RegistryConflict(f"a candidate is already pending: {record['candidate'].get('endpoint')}")
    if candidate.get("endpoint") == record["production"].get("endpoint"):
        raise RegistryConflict("the candidate is the production model")
    return {**record, "candidate": {**candidate, "created_at": candidate.get("created_at") or now()}}


# ---------------------------------------------------------------- storage
def _blob(uri: str):
    from google.cloud import storage
    bucket, _, path = uri.removeprefix("gs://").partition("/")
    return storage.Client().bucket(bucket).blob(path)


def load(uri: str = REGISTRY_URI) -> tuple[dict | None, int]:
    """(record, generation); (None, 0) if current.json does not exist yet."""
    blob = _blob(uri)
    if not blob.exists():
        return None, 0
    blob.reload()
    return json.loads(blob.download_as_text(if_generation_match=blob.generation)), blob.generation


def save(record: dict, generation: int, uri: str = REGISTRY_URI) -> int:
    """Write only if the object is still at `generation` (0 = must not exist yet)."""
    from google.api_core.exceptions import PreconditionFailed
    try:
        blob = _blob(uri)
        blob.upload_from_string(json.dumps(record, indent=2) + "\n", content_type="application/json",
                                if_generation_match=generation)
        return int(blob.generation)
    except PreconditionFailed as e:
        raise RegistryConflict(f"{uri} changed since it was read; read it again") from e


# ---------------------------------------------------------------- CLI
def json_arg(value: str) -> dict:
    """A JSON object given inline (pipeline parameter) or as a file path."""
    value = value.strip()
    return json.loads(value if value.startswith("{") else Path(value).read_text())


def candidate_from(tune_result: dict, round_info: dict, evaluation: str, gate: str) -> dict:
    return {
        "endpoint": tune_result["endpoint"],
        "tuning_job": tune_result.get("job_name"),
        "tuned_model": tune_result.get("tuned_model"),
        "trained_until": round_info["trained_until"],
        "dataset_uri": round_info["dataset_uri"],
        "outline_version": round_info.get("outline_version"),
        "unit_version": round_info.get("unit_version"),
        "new_papers": [p["paper_id"] for p in round_info.get("new_papers", [])],
        "evaluation": evaluation,
        "gate": gate,
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", default=REGISTRY_URI)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    sub.add_parser("init")
    p = sub.add_parser("propose")
    p.add_argument("--tune-result", required=True, help="tune step result (JSON text or file)")
    p.add_argument("--round", required=True, help="round info from retrain_data.py build (JSON text or file)")
    p.add_argument("--evaluation", required=True)
    p.add_argument("--gate", required=True)
    a = ap.parse_args(argv)

    record, generation = load(a.registry)
    if a.cmd == "show":
        print(json.dumps(record, indent=2) if record else f"{a.registry} does not exist yet")
    elif a.cmd == "init":
        if record is not None:
            raise SystemExit(f"{a.registry} already exists; not overwriting")
        save(initial_record(), 0, a.registry)
        print(f"created {a.registry} with production = v1")
    else:
        if record is None:
            raise SystemExit(f"{a.registry} does not exist; run `model_registry.py init` first")
        candidate = candidate_from(json_arg(a.tune_result), json_arg(a.round), a.evaluation, a.gate)
        save(with_candidate(record, candidate), generation, a.registry)
        print(f"candidate set: {candidate['endpoint']} (awaiting shadow test)")


if __name__ == "__main__":
    main()
