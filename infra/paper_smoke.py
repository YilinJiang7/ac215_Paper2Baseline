"""Process one synthetic PDF through the real Agent 1 container (billable model calls).

The test removes only its uniquely hashed synthetic PDF and skill. No baseline
code is generated or trained. This is a functional smoke test, not quality evaluation.
"""
import argparse
import datetime as dt
import json
from pathlib import Path

from ms5 import ROOT, check_context, kcmd, kjson, load_config, run


REMOTE = r"""
import hashlib,json,pathlib,shutil,sys,urllib.request,urllib.error,uuid
import pymupdf
title='MS5 Synthetic Application Smoke Test '+uuid.uuid4().hex[:8]
text=title+'''

1 Method
This document is a synthetic fixture for an application integration test.
It describes a simple linear regression baseline and does not report a
real scientific experiment. The inputs are four numeric features and one
continuous target. A synthetic dataset contains two hundred observations.
The first one hundred fifty observations form the training set. The final
fifty observations form the held-out test set. No private data is used.

The preprocessing step replaces missing numeric values with the median
computed from the training set. The same training medians are then applied
to the test set. Each feature is standardized with training-set means and
standard deviations. Test observations never determine these statistics.

2 Evaluation
The baseline fits ordinary least squares regression with an intercept.
The random seed is forty-two. Predictions are evaluated using mean squared
error on the held-out test set. The implementation records the split sizes,
preprocessing parameters, and evaluation metric. This fixture is intended
to check that the paper processor can extract methodological information
and produce a structured resource. It is not intended to establish the
predictive performance of the model or the quality of paper summarization.
'''
doc=pymupdf.open();page=doc.new_page()
assert page.insert_textbox(pymupdf.Rect(45,45,550,790),text,fontsize=10)>=0
doc.set_metadata({'title':title});doc.set_toc([[1,'1 Method',1],[1,'2 Evaluation',1]])
pdf=doc.tobytes();doc.close();paper_id=hashlib.sha256(pdf).hexdigest()[:12]
skill=pathlib.Path('/data/skills')/paper_id
assert not skill.exists(), 'synthetic hash already exists; refusing to remove it'
boundary='ms5-'+uuid.uuid4().hex
body=('--'+boundary+'\r\nContent-Disposition: form-data; name="file"; filename="ms5-synthetic-smoke.pdf"\r\nContent-Type: application/pdf\r\n\r\n').encode()+pdf+('\r\n--'+boundary+'--\r\n').encode()
try:
    request=urllib.request.Request('http://paper-processor:8001/process',data=body,
        headers={'Content-Type':'multipart/form-data; boundary='+boundary},method='POST')
    with urllib.request.urlopen(request,timeout=240) as response:
        result=json.loads(response.read());status=response.status
    assert result['models']['unit']==sys.argv[1],result['models']
    assert result['available_resources'], 'no resources'
    assert not result['missing_units'], result['missing_units']
    print(json.dumps({'http_status':status,'synthetic':True,'paper_id':paper_id,
        'source_filename':result['source_filename'],'page_count':result['page_count'],
        'pipeline_version':result['pipeline_version'],'models':result['models'],
        'available_resources':result['available_resources'],'missing_units':result['missing_units'],
        'cleanup':'only this test PDF and skill are removed'}))
except urllib.error.HTTPError as error:
    raise RuntimeError(error.read().decode()[:1500]) from error
finally:
    shutil.rmtree(skill,ignore_errors=True)
    (pathlib.Path('/data/uploads')/(paper_id+'.pdf')).unlink(missing_ok=True)
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=ROOT / "infra/config.json")
    ap.add_argument("--context", required=True)
    ap.add_argument("--out", type=Path, default=ROOT / "infra/evidence/gke/paper-processing.json")
    args = ap.parse_args()
    cfg = load_config(args.config)
    check_context(cfg, args.context, False)
    model = kjson(args.context, "-n", cfg["namespace"], "get", "configmap", "approved-model")["data"]["AGENT1_UNIT_MODEL"]
    response = run(kcmd(args.context, "-n", cfg["namespace"], "exec", "deployment/paper-processor",
                        "--", "python", "-c", REMOTE, model), capture=True)
    result = {"checked_at": dt.datetime.now(dt.timezone.utc).isoformat(), "context": args.context,
              "scope": "Real Agent 1 PDF processing on a synthetic fixture; no baseline training or quality evaluation",
              "result": json.loads(response.stdout)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print("Synthetic PDF processed successfully; no missing units. Evidence: " + str(args.out))


if __name__ == "__main__":
    main()
