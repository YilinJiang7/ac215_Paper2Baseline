"""Check cloud model access from the real pods (two small, billable predictions).

This checks Workload Identity and endpoint availability, not model quality.
No paper, private repository, dataset or training job is used.
"""
import argparse
import datetime as dt
import json
from pathlib import Path

from ms5 import ROOT, check_context, kcmd, load_config, run


REMOTE = r'''
import json, os, re, sys, urllib.request
from google import genai
from google.genai import types
model = os.environ[sys.argv[1]]
match = re.match(r'^projects/[^/]+/locations/([^/]+)/endpoints/', model)
location = match.group(1) if match else os.getenv('GOOGLE_CLOUD_LOCATION', 'global')
result = {'model': model, 'location': location}
try:
    req=urllib.request.Request('http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/email',
                              headers={'Metadata-Flavor':'Google'})
    result['service_account']=urllib.request.urlopen(req,timeout=10).read().decode().strip()
    expected='p2b-ms5-runtime@'+os.environ['GOOGLE_CLOUD_PROJECT']+'.iam.gserviceaccount.com'
    assert result['service_account']==expected, 'unexpected runtime identity'
    client=genai.Client(vertexai=True,project=os.environ['GOOGLE_CLOUD_PROJECT'],location=location,
                        http_options=types.HttpOptions(timeout=45000))
    response=client.models.generate_content(model=model,contents='Reply with the word OK.',
        config=types.GenerateContentConfig(max_output_tokens=64,temperature=0))
    assert response.candidates, 'No prediction candidate was returned'
    result.update(status='passed',finish_reason=str(response.candidates[0].finish_reason))
    if response.usage_metadata:
        result['usage']=response.usage_metadata.model_dump(mode='json',exclude_none=True)
except Exception as error:
    result.update(status='failed',error_code=getattr(error,'code',None),error=str(error)[:700])
print(json.dumps(result))
'''


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=ROOT / "infra/config.json")
    ap.add_argument("--context", required=True)
    ap.add_argument("--out", type=Path, default=ROOT / "infra/evidence/gke/model-access.json")
    args = ap.parse_args()
    cfg = load_config(args.config)
    check_context(cfg, args.context, False)
    results = {"checked_at": dt.datetime.now(dt.timezone.utc).isoformat(), "context": args.context,
               "scope": "Workload Identity and endpoint access; not a model quality evaluation", "checks": {}}
    for service, key in (("agent-backend", "GEMINI_MODEL"), ("paper-processor", "AGENT1_UNIT_MODEL")):
        response = run(kcmd(args.context, "-n", cfg["namespace"], "exec", f"deployment/{service}",
                            "--", "python", "-c", REMOTE, key), capture=True)
        results["checks"][service] = json.loads(response.stdout)
        print(service + ": " + results["checks"][service]["status"], flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2) + "\n")
    if any(r["status"] != "passed" for r in results["checks"].values()):
        raise SystemExit("Model access check failed; inspect " + str(args.out))


if __name__ == "__main__":
    main()
