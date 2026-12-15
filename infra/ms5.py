"""Kubernetes deployment and evidence tools for Mingjiao's Milestone 5 work.

Run from the repository root: uv run --project infra python infra/ms5.py --help
Cloud creation and IAM setup are explicit subcommands; render/plan/QR never deploy.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import ipaddress
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import yaml

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {
    "frontend": ("frontend", "frontend/Dockerfile", 8501, "/healthz"),
    "agent-backend": ("backend", "backend/Dockerfile", 8000, "/health"),
    "paper-processor": (".", "paper_processor/Dockerfile", 8001, "/health"),
    "dataset-agent": ("dataset_agent", "dataset_agent/Dockerfile", 8003, "/health"),
    "runner": ("runner", "runner/Dockerfile", 8002, "/health"),
}
DATA_SERVICES = tuple(s for s in SERVICES if s != "frontend")
DATA_LABEL = "paper2baseline.io/data-node"
APP_LABEL = "app.kubernetes.io/part-of"
KUBECTL = os.getenv("KUBECTL_BIN", "kubectl")
DEFAULT_MODEL = "projects/959795059814/locations/us/endpoints/8538156390424772608"
DEFAULT_BUCKET = "paper2baseline-data-2026"
DEFAULT_PREFIX = "runtime"


def run(args, *, capture=False, check=True, input_text=None, env=None):
    """No shell interpolation. Never log environment variables or Secret contents."""
    result = subprocess.run(list(map(str, args)), cwd=ROOT, text=True,
                            input=input_text, capture_output=capture, check=False, env=env)
    if check and result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {shlex.join(list(map(str, args)))}\n"
                           + (result.stderr.strip() if capture else "See command output."))
    return result


def load_config(path):
    cfg = json.loads(Path(path).read_text())
    rules = {
        "project": r"[a-z][a-z0-9-]{4,28}[a-z0-9]",
        "zone": r"[a-z]+-[a-z0-9]+[0-9]-[a-z]",
        "cluster": r"[a-z][a-z0-9-]{0,38}[a-z0-9]",
        "namespace": r"[a-z][a-z0-9-]{0,61}[a-z0-9]",
        "registry_location": r"[a-z]+-[a-z0-9]+[0-9]",
        "registry_repository": r"[a-z][a-z0-9-]{0,62}",
        "image_tag": r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}",
    }
    for key, pattern in rules.items():
        if not re.fullmatch(pattern, str(cfg.get(key, ""))):
            raise ValueError(f"Invalid {key}")
    if "REPLACE" in cfg["image_tag"]:
        raise ValueError("Set image_tag to the exact commit/build being deployed")
    for key in ("node_boot_disk_gb", "data_disk_gb"):
        if not isinstance(cfg.get(key), int) or not 10 <= cfg[key] <= 100:
            raise ValueError(f"{key} must be an integer from 10 to 100")
    if cfg.get("node_machine_type") != "e2-standard-4":
        raise ValueError("This reviewed single-node plan uses e2-standard-4; review changes explicitly")
    cfg.setdefault("data_bucket", DEFAULT_BUCKET)
    cfg.setdefault("data_prefix", DEFAULT_PREFIX)
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]", cfg["data_bucket"]):
        raise ValueError("Invalid data_bucket")
    if not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", cfg["data_prefix"]):
        raise ValueError("Invalid data_prefix")
    return cfg


def image_name(cfg, service):
    return (f"{cfg['registry_location']}-docker.pkg.dev/{cfg['project']}/"
            f"{cfg['registry_repository']}/{service}:{cfg['image_tag']}")


def obj(kind, name, **fields):
    return {"apiVersion": "apps/v1" if kind == "Deployment" else "v1", "kind": kind,
            "metadata": {"name": name}, **fields}


def deployment(service, cfg, local=False):
    _, _, port, health = SERVICES[service]
    labels = {"app.kubernetes.io/name": service, APP_LABEL: "paper2baseline"}
    requests = {
        "frontend": ("100m", "256Mi"), "agent-backend": ("100m", "256Mi"),
        "paper-processor": ("200m", "384Mi"), "dataset-agent": ("150m", "384Mi"),
        "runner": ("300m", "768Mi"),
    }
    limits = {"frontend": ("1", "1Gi"), "agent-backend": ("1", "1Gi"),
              "paper-processor": ("2", "2Gi"), "dataset-agent": ("2", "2Gi"),
              "runner": ("2", "3Gi")}
    cpu, mem = requests[service]
    max_cpu, max_mem = limits[service]
    container = {
        "name": service,
        "image": f"paper2baseline-{service}:{cfg['image_tag']}" if local else image_name(cfg, service),
        "imagePullPolicy": "Never" if local else "IfNotPresent",
        "ports": [{"name": "http", "containerPort": port}],
        "resources": {"requests": {"cpu": cpu, "memory": mem},
                      "limits": {"cpu": max_cpu, "memory": max_mem}},
        "securityContext": {"allowPrivilegeEscalation": False},
        "startupProbe": {"httpGet": {"path": health, "port": "http"},
                         "periodSeconds": 5, "failureThreshold": 60},
        "readinessProbe": {"httpGet": {"path": health, "port": "http"},
                           "periodSeconds": 5, "timeoutSeconds": 3},
        "livenessProbe": {"httpGet": {"path": health, "port": "http"},
                          "periodSeconds": 20, "timeoutSeconds": 5, "failureThreshold": 6},
    }
    pod = {"serviceAccountName": "model-runtime" if service in DATA_SERVICES and service != "runner" else service,
           "automountServiceAccountToken": False,
           "securityContext": {"seccompProfile": {"type": "RuntimeDefault"}},
           "terminationGracePeriodSeconds": 600,
           "containers": [container]}
    env = {}
    if service == "frontend":
        env = {"BACKEND_URL": "http://agent-backend:8000", "PORT": "8501"}
    else:
        pod["nodeSelector"] = {DATA_LABEL: "true"}
        if local:
            volume = {"persistentVolumeClaim": {"claimName": "shared-data"}}
        else:
            volume = {"csi": {"driver": "gcsfuse.csi.storage.gke.io", "volumeAttributes": {
                "bucketName": cfg.get("data_bucket", DEFAULT_BUCKET),
                "skipCSIBucketAccessCheck": "true",
                "mountOptions": "implicit-dirs,only-dir=" + cfg.get("data_prefix", DEFAULT_PREFIX)
                + ",rename-dir-limit=10000,metadata-cache:ttl-secs:0,metadata-cache:negative-ttl-secs:0"
                + ",kernel-list-cache-ttl-secs=0,file-mode=600,dir-mode=700"}}}
        pod["volumes"] = [{"name": "shared-data", **volume}]
        container["volumeMounts"] = [{"name": "shared-data", "mountPath": "/data"}]
        env = {"DATA_ROOT": "/data"}
        if service != "runner":
            env.update({"GOOGLE_CLOUD_PROJECT": cfg["project"], "GOOGLE_CLOUD_LOCATION": "global"})
            container["envFrom"] = [{"configMapRef": {"name": "application-config"}}]
        if service == "agent-backend":
            env.update({"PAPER_PROCESSOR_URL": "http://paper-processor:8001",
                        "DATASET_AGENT_URL": "http://dataset-agent:8003", "RUNNER_URL": "http://runner:8002",
                        "AGENT4_GOOGLE_AUTH": "false", "PAPER_PROCESSOR_TIMEOUT": "900"})
            container["envFrom"].append({"secretRef": {"name": "application-secrets", "optional": True}})
        if service == "paper-processor":
            container["env"] = [{"name": "AGENT1_UNIT_MODEL", "valueFrom": {
                "configMapKeyRef": {"name": "approved-model", "key": "AGENT1_UNIT_MODEL"}}}]
        if service == "runner":
            env.update({"RUNNER_SANDBOX_USER": "sandbox", "RUNNER_WORK_DIR": "/work",
                        "RUNNER_BASE_PYTHON": "/usr/local/bin/python3", "RUNNER_MEMORY_MB": "2048"})
            container["securityContext"]["capabilities"] = {
                "drop": ["ALL"], "add": ["CHOWN", "DAC_OVERRIDE", "SETUID", "SETGID"]}
            pod["volumes"].append({"name": "scratch", "emptyDir": {"sizeLimit": "3Gi"}})
            container["volumeMounts"].append({"name": "scratch", "mountPath": "/work"})
    container.setdefault("env", []).extend({"name": k, "value": str(v)} for k, v in env.items())
    strategy = {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}}
    if service == "runner":
        strategy = {"type": "Recreate"}  # avoid replacing a runner while it owns a local execution
    metadata = {"labels": labels}
    if service in DATA_SERVICES and not local:
        metadata["annotations"] = {"gke-gcsfuse/volumes": "true",
                                   "gke-gcsfuse/cpu-request": "100m",
                                   "gke-gcsfuse/cpu-limit": "1",
                                   "gke-gcsfuse/memory-request": "128Mi",
                                   "gke-gcsfuse/memory-limit": "512Mi",
                                   "gke-gcsfuse/ephemeral-storage-request": "256Mi",
                                   "gke-gcsfuse/ephemeral-storage-limit": "2Gi"}
    return obj("Deployment", service, spec={"replicas": 1, "revisionHistoryLimit": 3,
               "selector": {"matchLabels": {"app.kubernetes.io/name": service}},
               "strategy": strategy, "template": {"metadata": metadata, "spec": pod}})


def manifests(cfg, local=False):
    """GKE mounts the existing bucket prefix; kind uses a local single-node PVC."""
    ns = cfg["namespace"]
    resources = [obj("Namespace", ns)]
    for name in ("model-runtime", "runner", "frontend"):
        sa = obj("ServiceAccount", name, automountServiceAccountToken=False)
        if name == "model-runtime" and not local:
            sa["metadata"]["annotations"] = {
                "iam.gke.io/gcp-service-account": f"p2b-ms5-runtime@{cfg['project']}.iam.gserviceaccount.com"}
        resources.append(sa)
    resources.append(obj("ConfigMap", "application-config", data={
        "LLM_PROVIDER": "vertex", "GEMINI_MODEL": "gemini-3.8-flash"}))
    if local:
        resources.append(obj("PersistentVolumeClaim", "shared-data", spec={
            "accessModes": ["ReadWriteOnce"], "storageClassName": "standard",
            "resources": {"requests": {"storage": f"{cfg['data_disk_gb']}Gi"}}}))
    for name, (_, _, port, _) in SERVICES.items():
        resources.append(deployment(name, cfg, local))
        service = obj("Service", name, spec={
            "selector": {"app.kubernetes.io/name": name},
            "ports": [{"name": "http", "port": 80 if name == "frontend" else port, "targetPort": "http"}],
            "type": "LoadBalancer" if name == "frontend" and not local else "ClusterIP"})
        if name == "frontend":
            service["spec"]["sessionAffinity"] = "ClientIP"
        resources.append(service)
    for resource in resources:
        if resource["kind"] != "Namespace":
            resource["metadata"]["namespace"] = ns
        resource["metadata"].setdefault("labels", {})[APP_LABEL] = "paper2baseline"
    return resources


def render(cfg, local=False):
    return yaml.safe_dump_all(manifests(cfg, local), sort_keys=False)


def kcmd(context, *args):
    if not context:
        raise ValueError("Pass --context explicitly; the user's current kubectl context is never changed")
    return [KUBECTL, "--context", context, *args]


def check_context(cfg, context, local):
    if local:
        if not context.startswith("kind-p2b-ms5"):
            raise ValueError("Local mode requires an explicitly named kind-p2b-ms5 context")
    else:
        expected = f"gke_{cfg['project']}_{cfg['zone']}_{cfg['cluster']}"
        if context != expected:
            raise ValueError(f"Expected context {expected}, got {context}")


def kjson(context, *args):
    return json.loads(run(kcmd(context, *args, "-o", "json"), capture=True).stdout)


def node_for_data(context):
    nodes = kjson(context, "get", "nodes")["items"]
    labelled = [n for n in nodes if n["metadata"].get("labels", {}).get(DATA_LABEL) == "true"]
    if len(labelled) > 1:
        raise RuntimeError("More than one data node is labelled; review the single-node deployment placement")
    if labelled:
        return labelled[0]["metadata"]["name"]
    ready = [n for n in nodes if any(c["type"] == "Ready" and c["status"] == "True"
                                   for c in n["status"].get("conditions", []))]
    if len(ready) != 1:
        raise RuntimeError("Select one data node explicitly before deployment: kubectl label node NAME " + DATA_LABEL + "=true")
    name = ready[0]["metadata"]["name"]
    run(kcmd(context, "label", "node", name, f"{DATA_LABEL}=true"))
    return name


def deploy(cfg, context, local=False, app_only=False):
    check_context(cfg, context, local)
    ns = cfg["namespace"]
    if not app_only:
        node_for_data(context)
        run(kcmd(context, "apply", "-f", "-"), input_text=yaml.safe_dump(obj("Namespace", ns)))
        # ML owns model promotion. Only the initial operator run supplies a default.
        model = run(kcmd(context, "-n", ns, "get", "configmap", "approved-model", "--ignore-not-found", "-o", "name"), capture=True)
        if not model.stdout.strip():
            run(kcmd(context, "-n", ns, "create", "configmap", "approved-model",
                     "--from-literal=AGENT1_UNIT_MODEL=" + DEFAULT_MODEL))
    resources = manifests(cfg, local)
    if app_only:
        # CI cannot mutate cluster nodes, identities, storage, or the promoted model.
        resources = [r for r in resources if r["kind"] in ("Deployment", "Service", "ConfigMap")]
    run(kcmd(context, "apply", "--server-side", "--field-manager=p2b-ms5-deploy", "--force-conflicts", "-f", "-"),
        input_text=yaml.safe_dump_all(resources, sort_keys=False))
    for service in SERVICES:
        run(kcmd(context, "-n", ns, "rollout", "status", f"deployment/{service}", "--timeout=600s"))


def bootstrap_commands(cfg):
    project, zone, cluster = (cfg[k] for k in ("project", "zone", "cluster"))
    node_sa = f"p2b-ms5-node@{project}.iam.gserviceaccount.com"
    runtime_sa = f"p2b-ms5-runtime@{project}.iam.gserviceaccount.com"
    commands = [["gcloud", "services", "enable", "container.googleapis.com", "compute.googleapis.com",
                 "artifactregistry.googleapis.com", "iam.googleapis.com", "cloudresourcemanager.googleapis.com",
                 "iamcredentials.googleapis.com", "sts.googleapis.com",
                 f"--project={project}"]]
    for name in ("p2b-ms5-node", "p2b-ms5-runtime"):
        commands.append(["gcloud", "iam", "service-accounts", "create", name, f"--project={project}"])
    commands.append(["gcloud", "artifacts", "repositories", "create", cfg["registry_repository"],
                     f"--project={project}", f"--location={cfg['registry_location']}",
                     "--repository-format=docker"])
    for sa, role in ((node_sa, "roles/container.defaultNodeServiceAccount"), (runtime_sa, "roles/aiplatform.user")):
        commands.append(["gcloud", "projects", "add-iam-policy-binding", project,
                         f"--member=serviceAccount:{sa}", f"--role={role}", "--condition=None"])
    commands.append(["gcloud", "artifacts", "repositories", "add-iam-policy-binding", cfg["registry_repository"],
                     f"--project={project}", f"--location={cfg['registry_location']}",
                     f"--member=serviceAccount:{node_sa}", "--role=roles/artifactregistry.reader"])
    commands.append(["gcloud", "container", "clusters", "create", cluster, f"--project={project}", f"--zone={zone}",
                     "--num-nodes=1", f"--machine-type={cfg['node_machine_type']}",
                     f"--disk-size={cfg['node_boot_disk_gb']}", "--disk-type=pd-standard",
                     f"--service-account={node_sa}", "--scopes=https://www.googleapis.com/auth/cloud-platform",
                     f"--workload-pool={project}.svc.id.goog", "--workload-metadata=GKE_METADATA",
                     f"--node-labels={DATA_LABEL}=true", "--max-surge-upgrade=0", "--max-unavailable-upgrade=1",
                     "--enable-ip-alias", "--release-channel=regular", "--enable-autorepair"])
    commands.append(["gcloud", "iam", "service-accounts", "add-iam-policy-binding", runtime_sa,
                     f"--project={project}", "--role=roles/iam.workloadIdentityUser",
                     f"--member=serviceAccount:{project}.svc.id.goog[{cfg['namespace']}/model-runtime]"])
    return commands


def cloud_preflight(cfg):
    # Read-only inspection; no API enablement or resource creation.
    project = cfg["project"]
    for cmd in (["gcloud", "auth", "list", "--filter=status:ACTIVE", "--format=value(account)"],
                ["gcloud", "container", "clusters", "list", f"--project={project}",
                 "--format=table(name,location,status,currentNodeCount)"],
                ["gcloud", "artifacts", "repositories", "list", f"--project={project}",
                 "--format=table(name,format)"],
                ["gcloud", "billing", "projects", "describe", project]):
        print("$", shlex.join(cmd), flush=True)
        run(cmd + ["--quiet"])


def execute_bootstrap(command):
    """Skip resources already present; do not resize/reconfigure an existing cluster."""
    if "create" in command:
        probe = command.copy()
        pos = probe.index("create")
        probe[pos] = "describe"
        probe = probe[:pos + 2] + [x for x in probe[pos + 2:]
                                  if x.startswith(("--project=", "--zone=", "--location="))]
        if command[1:3] == ["iam", "service-accounts"]:
            project = next(x.split("=", 1)[1] for x in command if x.startswith("--project="))
            probe[pos + 1] = f"{command[pos + 1]}@{project}.iam.gserviceaccount.com"
        found = run(probe, capture=True, check=False)
        if found.returncode == 0:
            print(f"Already exists: {command[pos + 1]}; inspect before changing it.", flush=True)
            return
        if "NOT_FOUND" not in found.stderr and "not found" not in found.stderr.lower():
            raise RuntimeError("Could not inspect resource before creation: " + found.stderr.strip())
    if command[1:3] == ["container", "clusters"] and "create" in command:
        # gcloud cluster creation can implicitly select a kubectl context.
        run(command, env={**os.environ, "KUBECONFIG": str(ROOT / "infra/gke.kubeconfig")})
    else:
        run(command)


VERIFY_PY = r'''
import json, pathlib, urllib.request, urllib.error, os, time
def fetch(url):
    # Service routing can converge a little later than Deployment readiness.
    deadline=time.monotonic()+90
    attempts=0
    while True:
        attempts+=1
        try:
            with urllib.request.urlopen(url,timeout=5) as response:
                return response.status,response.read().decode(),attempts
        except (urllib.error.URLError,TimeoutError) as error:
            if isinstance(error,urllib.error.HTTPError) and error.code not in (500,502,503,504):
                raise
            if time.monotonic()>=deadline:
                raise
            time.sleep(2)
urls = {"frontend":"http://frontend/healthz", "frontend_proxy":"http://frontend/api/health", "backend":"http://agent-backend:8000/health", "processor":"http://paper-processor:8001/health",
        "dataset":"http://dataset-agent:8003/health", "runner":"http://runner:8002/health"}
result={"health":{}}
for name,url in urls.items():
    status,body,attempts=fetch(url)
    result["health"][name]={"status":status,"body":body,"attempts":attempts}
skills=json.loads(fetch("http://agent-backend:8000/skills")[1])
result["skills_count"]=len(skills)
print(json.dumps(result,indent=2))
'''


def verify(cfg, context, out):
    """Infrastructure acceptance: real service HTTP, invalid API request, shared filesystem."""
    out.mkdir(parents=True, exist_ok=True)
    ns = cfg["namespace"]
    records = {"checked_at": dt.datetime.now(dt.timezone.utc).isoformat(), "context": context,
               "namespace": ns, "scope": "readiness, HTTP routing, shared storage; no paid model calls"}
    records["deployments"] = kjson(context, "-n", ns, "get", "deployments")
    records["pods"] = kjson(context, "-n", ns, "get", "pods")
    result = run(kcmd(context, "-n", ns, "exec", "deployment/agent-backend", "--", "python", "-c", VERIFY_PY), capture=True)
    records["api"] = json.loads(result.stdout)
    marker = "ms5-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    write = f"from pathlib import Path; p=Path('/data/.ms5-evidence'); p.mkdir(exist_ok=True); (p/'{marker}').write_text('{marker}')"
    run(kcmd(context, "-n", ns, "exec", "deployment/paper-processor", "--", "python", "-c", write), capture=True)
    records["shared_storage"] = {}
    for service in DATA_SERVICES:
        read = f"from pathlib import Path; assert Path('/data/.ms5-evidence/{marker}').read_text() == '{marker}'; print('shared read ok')"
        run(kcmd(context, "-n", ns, "exec", f"deployment/{service}", "--", "python", "-c", read), capture=True)
        records["shared_storage"][service] = "passed"
    # Delete only this acceptance run's own temporary marker.
    cleanup = f"from pathlib import Path; Path('/data/.ms5-evidence/{marker}').unlink()"
    run(kcmd(context, "-n", ns, "exec", "deployment/paper-processor", "--", "python", "-c", cleanup), capture=True)
    probe = "import urllib.request,urllib.error; r=urllib.request.Request('http://paper-processor:8001/process',data=b'',method='POST');\ntry: urllib.request.urlopen(r,timeout=10); raise RuntimeError('expected validation failure')\nexcept urllib.error.HTTPError as e: assert e.code == 422, e.code; print('invalid upload: 422')"
    run(kcmd(context, "-n", ns, "exec", "deployment/agent-backend", "--", "python", "-c", probe), capture=True)
    records["invalid_upload"] = 422
    # A synthetic, dependency-free program tests the real sandbox and result API.
    # It does not run paper extraction, model inference, or model evaluation.
    smoke = r'''
import json, pathlib, urllib.request, uuid, shutil
run_id = 'ms5-smoke-' + uuid.uuid4().hex
source = pathlib.Path('/data/generated') / run_id
source.mkdir(parents=True)
program = "import os,json; assert os.getuid()!=0; open('metrics.json','w').write(json.dumps({'sandbox_uid':os.getuid(),'smoke_passed':1}))"
try:
    (source/'main.py').write_text(program)
    request=urllib.request.Request('http://runner:8002/executions',
        data=json.dumps({'run_id':run_id,'wait':True,'run_timeout':30,'install_timeout':60}).encode(),
        headers={'Content-Type':'application/json'},method='POST')
    result=json.loads(urllib.request.urlopen(request,timeout=120).read())
    assert result['status']=='succeeded', result
    assert result['metrics_raw']['smoke_passed']==1, result
    assert result['metrics_raw']['sandbox_uid']!=0, result
    print(json.dumps(result))
finally:
    shutil.rmtree(source)
    shutil.rmtree(pathlib.Path('/data/executions')/run_id,ignore_errors=True)
'''
    response = run(kcmd(context, "-n", ns, "exec", "deployment/agent-backend", "--", "python", "-c", smoke), capture=True)
    records["runner_smoke"] = json.loads(response.stdout)
    path = out / "verification.json"
    path.write_text(json.dumps(records, indent=2) + "\n")
    print(f"Verification passed: {path}. This does not establish a full model-assisted run.")


def scale(cfg, context, out, service="dataset-agent"):
    """Save real desired/ready replica states, then restore the original count even on error."""
    if service != "dataset-agent":
        raise ValueError("This reviewed demo scales dataset-agent only; other services hold sessions or executions")
    ns = cfg["namespace"]
    original = kjson(context, "-n", ns, "get", "deployment", service)["spec"].get("replicas", 1)
    if original != 1:
        raise RuntimeError("Start the recorded 1→3→1 demo with exactly one replica")
    out.mkdir(parents=True, exist_ok=True)
    records = {"context": context, "service": service, "original_replicas": original, "stages": []}
    try:
        for target in (1, 3, 1):
            cmd = kcmd(context, "-n", ns, "scale", f"deployment/{service}", f"--replicas={target}")
            run(cmd)
            run(kcmd(context, "-n", ns, "rollout", "status", f"deployment/{service}", "--timeout=300s"))
            # Wait for old terminating pods to disappear; rollout status alone can finish earlier.
            deadline = time.monotonic() + 90
            while True:
                state = kjson(context, "-n", ns, "get", "deployment", service)
                pods = kjson(context, "-n", ns, "get", "pods", "-l", f"app.kubernetes.io/name={service}")["items"]
                ready = state.get("status", {}).get("readyReplicas", 0)
                if ready == target and len(pods) == target:
                    break
                if time.monotonic() > deadline:
                    raise RuntimeError("Replica count did not settle")
                time.sleep(2)
            stage = {"at": dt.datetime.now(dt.timezone.utc).isoformat(), "command": shlex.join(cmd),
                     "desired": target, "ready": ready,
                     "pods": [{"name": p["metadata"]["name"], "node": p["spec"].get("nodeName"),
                               "phase": p["status"]["phase"]} for p in pods]}
            records["stages"].append(stage)
            (out / f"replicas-{target}-{len(records['stages'])}.json").write_text(json.dumps(stage, indent=2) + "\n")
            print(json.dumps(stage, indent=2))
    finally:
        run(kcmd(context, "-n", ns, "scale", f"deployment/{service}", f"--replicas={original}"), check=False)
        (out / "scaling.json").write_text(json.dumps(records, indent=2) + "\n")


def qr(url, out):
    import qrcode
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("Use a public http(s) application URL with no embedded credentials")
    if parsed.hostname == "localhost":
        raise ValueError("The showcase QR must point to the public deployment, not localhost")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        address = None
    if address and not address.is_global:
        raise ValueError("The showcase QR must use a globally routable address")
    with urllib.request.urlopen(url, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError("Public application did not return HTTP 200")
    out.parent.mkdir(parents=True, exist_ok=True)
    qrcode.make(url).save(out)
    out.with_suffix(".txt").write_text(url + "\n")
    print(f"Verified public URL and wrote {out}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=ROOT / "infra/config.json")
    sub = ap.add_subparsers(dest="action", required=True)
    r = sub.add_parser("render", help="Print manifests only; no deployment")
    r.add_argument("--local", action="store_true")
    sub.add_parser("plan", help="Print cloud resource creation commands; no execution")
    sub.add_parser("preflight", help="Read-only cloud inspection")
    b = sub.add_parser("bootstrap", help="Create the reviewed cloud resources and IAM bindings")
    b.add_argument("--execute", action="store_true", help="Required to mutate cloud resources")
    for action in ("deploy", "verify", "scale"):
        p = sub.add_parser(action)
        p.add_argument("--context", required=True)
        p.add_argument("--local", action="store_true")
        p.add_argument("--out", type=Path, default=ROOT / "infra/evidence")
        if action == "deploy":
            p.add_argument("--app-only", action="store_true", help="CI deployment after operator bootstrap")
    q = sub.add_parser("qr")
    q.add_argument("--url", required=True)
    q.add_argument("--out", type=Path, default=ROOT / "infra/showcase-qr.png")
    args = ap.parse_args(argv)
    if args.action == "qr":
        qr(args.url, args.out)
        return
    cfg = load_config(args.config)
    if args.action == "render":
        print(render(cfg, args.local), end="")
    elif args.action in ("plan", "bootstrap"):
        commands = bootstrap_commands(cfg)
        for command in commands:
            print("$", shlex.join(command), flush=True)
            if args.action == "bootstrap" and args.execute:
                execute_bootstrap(command)
        if args.action == "bootstrap" and not args.execute:
            print("PLAN ONLY. No resources or IAM policies changed. Use --execute after reviewing costs and access.")
    elif args.action == "preflight":
        cloud_preflight(cfg)
    else:
        check_context(cfg, args.context, args.local)
        if args.action == "deploy":
            deploy(cfg, args.context, args.local, args.app_only)
        elif args.action == "verify":
            verify(cfg, args.context, args.out)
        elif args.action == "scale":
            scale(cfg, args.context, args.out)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
