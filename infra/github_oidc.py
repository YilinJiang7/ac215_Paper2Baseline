"""Prepare GitHub-to-GKE short-lived authentication. Print a plan unless --execute.

Operator credentials are required. The deploy identity never gets cluster-admin.
This does not install/replace Tong's CI pipeline or change repository settings.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex

import yaml

from ms5 import ROOT, check_context, execute_bootstrap, kcmd, load_config, run


def identity_commands(cfg):
    for key in ("project_number", "github_repository_id", "github_owner_id"):
        if not re.fullmatch(r"[0-9]+", str(cfg.get(key, ""))):
            raise ValueError(f"Set numeric {key} from the actual GCP/GitHub metadata")
    if cfg.get("github_repository") != "YilinJiang7/ac215_Paper2Baseline":
        raise ValueError("Review the trust policy before using a different repository")
    project, number = cfg["project"], str(cfg["project_number"])
    repo, owner = str(cfg["github_repository_id"]), str(cfg["github_owner_id"])
    sa = f"p2b-ms5-deployer@{project}.iam.gserviceaccount.com"
    pool = "p2b-ms5-github"
    provider = f"projects/{number}/locations/global/workloadIdentityPools/{pool}/providers/github"
    condition = (f"assertion.repository_id == '{repo}' && assertion.repository_owner_id == '{owner}'"
                 " && (assertion.ref == 'refs/heads/main' || assertion.ref == 'refs/heads/milestone5')")
    commands = [
        ["gcloud", "iam", "service-accounts", "create", "p2b-ms5-deployer", f"--project={project}"],
        ["gcloud", "iam", "workload-identity-pools", "create", pool,
         f"--project={project}", "--location=global", "--display-name=Paper2Baseline Milestone 5 GitHub"],
        ["gcloud", "iam", "workload-identity-pools", "providers", "create-oidc", "github",
         f"--project={project}", "--location=global", f"--workload-identity-pool={pool}",
         "--issuer-uri=https://token.actions.githubusercontent.com",
         "--attribute-mapping=google.subject=assertion.sub,attribute.repository_id=assertion.repository_id,attribute.repository_owner_id=assertion.repository_owner_id,attribute.ref=assertion.ref",
         f"--attribute-condition={condition}"],
        ["gcloud", "iam", "service-accounts", "add-iam-policy-binding", sa, f"--project={project}",
         "--role=roles/iam.workloadIdentityUser",
         f"--member=principalSet://iam.googleapis.com/projects/{number}/locations/global/workloadIdentityPools/{pool}/attribute.repository_id/{repo}"],
        ["gcloud", "projects", "add-iam-policy-binding", project,
         f"--member=serviceAccount:{sa}", "--role=roles/container.clusterViewer", "--condition=None"],
        ["gcloud", "artifacts", "repositories", "add-iam-policy-binding", cfg["registry_repository"],
         f"--project={project}", f"--location={cfg['registry_location']}",
         f"--member=serviceAccount:{sa}", "--role=roles/artifactregistry.writer"],
    ]
    variables = {
        "GCP_PROJECT_ID": project, "GKE_CLUSTER": cfg["cluster"], "GKE_ZONE": cfg["zone"],
        "GKE_NAMESPACE": cfg["namespace"], "AR_LOCATION": cfg["registry_location"],
        "AR_REPOSITORY": cfg["registry_repository"], "GCP_WIF_PROVIDER": provider,
        "GCP_DEPLOY_SERVICE_ACCOUNT": sa,
    }
    return commands, variables


def rbac(cfg):
    """Application rollout only; no secrets, IAM, RBAC, node or volume mutation."""
    ns = cfg["namespace"]
    role = {
        "apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role",
        "metadata": {"name": "github-deployer", "namespace": ns},
        "rules": [
            {"apiGroups": ["apps"], "resources": ["deployments"],
             "verbs": ["get", "list", "watch", "create", "patch", "update"]},
            {"apiGroups": [""], "resources": ["services"],
             "verbs": ["get", "list", "create", "patch", "update"]},
            {"apiGroups": [""], "resources": ["configmaps"], "resourceNames": ["application-config"],
             "verbs": ["get", "patch", "update"]},
        ],
    }
    binding = {
        "apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding",
        "metadata": {"name": "github-deployer", "namespace": ns},
        "subjects": [{"kind": "User", "name": f"p2b-ms5-deployer@{cfg['project']}.iam.gserviceaccount.com",
                      "apiGroup": "rbac.authorization.k8s.io"}],
        "roleRef": {"kind": "Role", "name": "github-deployer", "apiGroup": "rbac.authorization.k8s.io"},
    }
    return [role, binding]


def execute(command):
    # Providers use create-oidc rather than create; check existence before creating.
    if "create-oidc" in command:
        index = command.index("create-oidc")
        probe = command[:index] + ["describe", command[index + 1]]
        probe += [x for x in command[index + 2:] if x.startswith(("--project=", "--location=", "--workload-identity-pool="))]
        found = run(probe, capture=True, check=False)
        if found.returncode == 0:
            # An existing provider MUST have exactly this mapping and condition.
            existing = json.loads(run(probe + ["--format=json"], capture=True).stdout)
            expected = next(x.split("=", 1)[1] for x in command if x.startswith("--attribute-condition="))
            mapping = next(x.split("=", 1)[1] for x in command if x.startswith("--attribute-mapping="))
            if (existing.get("attributeCondition") != expected or
                    existing.get("attributeMapping") != dict(p.split("=", 1) for p in mapping.split(",")) or
                    existing.get("oidc", {}).get("issuerUri") != "https://token.actions.githubusercontent.com"):
                raise RuntimeError("Existing OIDC provider differs from the reviewed trust policy; inspect it manually")
            return
        if "NOT_FOUND" not in found.stderr:
            raise RuntimeError("Unable to inspect existing OIDC provider: " + found.stderr)
        run(command)
    else:
        execute_bootstrap(command)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", type=Path, default=ROOT / "infra/config.json")
    ap.add_argument("--context", required=True)
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    cfg = load_config(args.config)
    check_context(cfg, args.context, False)
    commands, variables = identity_commands(cfg)
    for command in commands:
        print("$", shlex.join(command), flush=True)
        if args.execute:
            execute(command)
    print(yaml.safe_dump_all(rbac(cfg), sort_keys=False))
    if args.execute:
        run(kcmd(args.context, "apply", "-f", "-"), input_text=yaml.safe_dump_all(rbac(cfg)))
    print("GitHub Actions repository variables (not private keys):")
    print(json.dumps(variables, indent=2))
    if not args.execute:
        print("PLAN ONLY. No cloud or GitHub configuration changed.")


if __name__ == "__main__":
    main()
