#!/usr/bin/env bash
# Run from the repository root in authenticated Cloud Shell after IAM approval.
set -euo pipefail
project=paper2baseline
region=us-central1
repo=us-central1-docker.pkg.dev/$project/paper2baseline
runtime=paper2baseline-runtime@$project.iam.gserviceaccount.com
runner_sa=paper2baseline-runner@$project.iam.gserviceaccount.com
bucket=paper2baseline-data-2026
common=(--project="$project" --region="$region" --quiet)
volume=(--execution-environment=gen2
  --add-volume="name=shared-data,type=cloud-storage,bucket=$bucket,mount-options=rename-dir-limit=10000"
  --add-volume-mount=volume=shared-data,mount-path=/data)
backup="$HOME/p2b-ms4-backup-$(date +%Y%m%dT%H%M%S)"
mkdir -p "$backup"
for service in backend frontend paper-processor; do
  gcloud run services describe "$service" "${common[@]}" --format=export > "$backup/$service.yaml"
done

# Separate execution identity: storage access, without Vertex AI or secret access.
if ! gcloud iam service-accounts describe "$runner_sa" --project="$project" >/dev/null 2>&1; then
  gcloud iam service-accounts create paper2baseline-runner --project="$project" --display-name='Paper2Baseline code runner'
fi
if ! gcloud storage managed-folders describe "gs://$bucket/runtime/" >/dev/null 2>&1; then
  gcloud storage managed-folders create "gs://$bucket/runtime/"
fi
gcloud storage managed-folders add-iam-policy-binding "gs://$bucket/runtime/" \
  --member="serviceAccount:$runner_sa" --role=roles/storage.objectUser --quiet

gcloud run deploy runner "${common[@]}" --image="$repo/runner:ms4-3222269" \
  --port=8002 --service-account="$runner_sa" --memory=4Gi --cpu=2 \
  --timeout=1800 --concurrency=1 --min-instances=0 --max-instances=1 \
  --no-allow-unauthenticated --execution-environment=gen2 \
  --add-volume="name=shared-data,type=cloud-storage,bucket=$bucket,mount-options=only-dir=runtime" \
  --add-volume-mount=volume=shared-data,mount-path=/data \
  --set-env-vars=DATA_ROOT=/data
gcloud run deploy dataset-agent "${common[@]}" --image="$repo/dataset-agent:ms4-3222269" \
  --port=8003 --service-account="$runtime" --memory=1Gi --cpu=1 \
  --timeout=1200 --concurrency=1 --min-instances=0 --max-instances=1 \
  --no-allow-unauthenticated "${volume[@]}" \
  --set-env-vars=DATA_ROOT=/data/runtime,GOOGLE_CLOUD_PROJECT=paper2baseline,GOOGLE_CLOUD_LOCATION=global
for service in runner dataset-agent; do
  gcloud run services add-iam-policy-binding "$service" "${common[@]}" \
    --member="serviceAccount:$runtime" --role=roles/run.invoker
done
runner_url=$(gcloud run services describe runner "${common[@]}" --format='value(status.url)')
dataset_url=$(gcloud run services describe dataset-agent "${common[@]}" --format='value(status.url)')

gcloud run services update paper-processor "${common[@]}" --image="$repo/paper-processor:ms4-3222269"
gcloud run services update backend "${common[@]}" --image="$repo/backend:ms4-json-recovery-v1" \
  "${volume[@]}" \
  --timeout=3600 --update-env-vars="RUNNER_URL=$runner_url,DATASET_AGENT_URL=$dataset_url,AGENT4_GOOGLE_AUTH=true"
gcloud run services update frontend "${common[@]}" --image="$repo/frontend:ms4-workspace-v1" \
  --timeout=3600 --update-env-vars=PIPELINE_TIMEOUT=3600
gcloud run services list "${common[@]}" --format='table(metadata.name,status.url,status.conditions[0].status)'
echo "Rollback configurations: $backup"
