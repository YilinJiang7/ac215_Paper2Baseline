"""Enable GKE FUSE, runtime-folder file access and required bucket metadata/list access.

An operator runs this once before deploying the bucket-backed manifests. Existing
bucket objects and the previous PVC are never copied, overwritten or deleted.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import shlex
import tempfile
import uuid

from ms5 import (DATA_SERVICES, DEFAULT_BUCKET, DEFAULT_PREFIX, ROOT, check_context,
                 kcmd, load_config, run)


def setup_commands(cfg):
    bucket = cfg.get("data_bucket", DEFAULT_BUCKET)
    prefix = cfg.get("data_prefix", DEFAULT_PREFIX)
    folder = f"gs://{bucket}/{prefix}/"
    runtime = f"serviceAccount:p2b-ms5-runtime@{cfg['project']}.iam.gserviceaccount.com"
    runner = (f"principal://iam.googleapis.com/projects/{cfg['project_number']}/locations/global/"
              f"workloadIdentityPools/{cfg['project']}.svc.id.goog/subject/ns/{cfg['namespace']}/sa/runner")
    return [
        ["gcloud", "container", "clusters", "update", cfg["cluster"], f"--project={cfg['project']}",
         f"--zone={cfg['zone']}", "--update-addons=GcsFuseCsiDriver=ENABLED", "--quiet"],
        *[["gcloud", "storage", "managed-folders", "add-iam-policy-binding", folder,
           f"--member={member}", "--role=roles/storage.objectUser", "--quiet"]
          for member in (runtime, runner)],
        # The managed sidecar probes the bucket without an object prefix. This
        # metadata/list role has no storage.objects.get/create/update/delete.
        *[["gcloud", "storage", "buckets", "add-iam-policy-binding", f"gs://{bucket}",
           f"--member={member}", "--role=roles/storage.legacyBucketReader", "--quiet"]
          for member in (runtime, runner)],
    ]


def prepare(cfg):
    folder = f"gs://{cfg['data_bucket']}/{cfg['data_prefix']}/"
    # Fail if the existing folder cannot be inspected; do not invent another bucket.
    run(["gcloud", "storage", "managed-folders", "describe", folder], capture=True)
    enabled = run(["gcloud", "container", "clusters", "describe", cfg["cluster"],
                   f"--project={cfg['project']}", f"--zone={cfg['zone']}",
                   "--format=value(addonsConfig.gcsFuseCsiDriverConfig.enabled)"], capture=True).stdout.strip()
    commands = setup_commands(cfg)
    if enabled.lower() == "true":
        commands = commands[1:]
    for command in commands:
        run(command)


def verify(cfg, context, out):
    """Prove GCS->all four mounts and all four mounts->GCS without model calls."""
    check_context(cfg, context, False)
    ns = cfg["namespace"]
    tag = "ms5-bucket-" + uuid.uuid4().hex
    base = f"gs://{cfg['data_bucket']}/{cfg['data_prefix']}/deployment_checks/{tag}"
    remote = f"/data/deployment_checks/{tag}"
    record = {"checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
              "context": context, "bucket": cfg["data_bucket"], "prefix": cfg["data_prefix"],
              "scope": "existing artifact checksum and unique marker roundtrip; existing objects unchanged",
              "services": {}}
    skills_uri = f"gs://{cfg['data_bucket']}/{cfg['data_prefix']}/skills/"
    existing = run(["gcloud", "storage", "ls", skills_uri + "*/manifest.json"], capture=True).stdout.splitlines()
    if not existing:
        raise RuntimeError("Expected existing bucket skill manifests; inspect storage before proceeding")
    sample = existing[0]
    relative = sample.split(f"gs://{cfg['data_bucket']}/{cfg['data_prefix']}/", 1)[1]
    record["existing_skill_count"] = len(existing)
    with tempfile.TemporaryDirectory() as tmp:
        original = Path(tmp) / "original.json"
        run(["gcloud", "storage", "cp", sample, str(original)], capture=True)
        digest = hashlib.sha256(original.read_bytes()).hexdigest()
        record["sample_artifact"] = {"uri": sample, "sha256": digest}
        marker = Path(tmp) / "marker.txt"
        marker.write_text(tag)
        try:
            run(["gcloud", "storage", "cp", str(marker), base + "/operator.txt"], capture=True)
            # Dataset/code publication renames a completed directory. Exercise
            # that non-POSIX-sensitive operation before calling the mount ready.
            rename = ("from pathlib import Path; "
                      f"p=Path({remote!r}); stage=p/'staging'; stage.mkdir(); "
                      f"(stage/'marker').write_text({tag!r}); stage.rename(p/'published')")
            run(kcmd(context, "-n", ns, "exec", "deployment/agent-backend", "-c", "agent-backend",
                     "--", "python", "-c", rename), capture=True)
            body = run(["gcloud", "storage", "cat", base + "/published/marker"], capture=True).stdout
            if body != tag:
                raise RuntimeError("Published-directory marker mismatch")
            record["directory_rename"] = "Non-empty directory publication passed (not atomic on flat buckets)"
            for service in DATA_SERVICES:
                script = ("from pathlib import Path; "
                          "import hashlib; "
                          f"assert hashlib.sha256(Path({('/data/' + relative)!r}).read_bytes()).hexdigest()=={digest!r}; "
                          f"p=Path({remote!r}); assert (p/'operator.txt').read_text()=={tag!r}; "
                          f"assert (p/'published'/'marker').read_text()=={tag!r}; "
                          f"(p/{service!r}).write_text({tag!r})")
                run(kcmd(context, "-n", ns, "exec", f"deployment/{service}", "-c", service,
                         "--", "python", "-c", script), capture=True)
                body = run(["gcloud", "storage", "cat", base + "/" + service], capture=True).stdout
                if body != tag:
                    raise RuntimeError("Bucket marker mismatch: " + service)
                record["services"][service] = "Existing artifact checksum, GCS-to-mount and mount-to-GCS passed"
        finally:
            # The full prefix contains our random UUID, not an existing artifact
            # path. Remove only this test's files and directory placeholders.
            run(["gcloud", "storage", "rm", "--recursive", base + "/"], capture=True, check=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=2) + "\n")
    print("Bucket roundtrip passed: " + str(out))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "verify"])
    parser.add_argument("--config", type=Path, default=ROOT / "infra/config.json")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--context")
    parser.add_argument("--out", type=Path, default=ROOT / "infra/evidence/gke/bucket-storage.json")
    args = parser.parse_args()
    cfg = load_config(args.config)
    if args.action == "verify":
        verify(cfg, args.context, args.out)
    elif args.execute:
        prepare(cfg)
    else:
        for command in setup_commands(cfg):
            print(shlex.join(command))


if __name__ == "__main__":
    main()
