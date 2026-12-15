"""Deployment contracts that protect shared data, identity boundaries and recovery."""
import copy
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import urllib.error

import yaml

import github_oidc
import bucket_storage
import ms5
from build_images import commands


def config():
    c = json.loads((Path(__file__).parent / "config.example.json").read_text())
    c.update(image_tag="a1b2c3d", project_number="959795059814",
             github_repository_id="1396323217", github_owner_id="230962506")
    return c


class DeploymentContracts(unittest.TestCase):
    def test_health_check_accepts_service_routing_convergence(self):
        attempts = []
        def http(url, timeout):
            attempts.append(url)
            if len(attempts) == 1:
                raise urllib.error.URLError("routing is warming")
            response = MagicMock()
            response.__enter__.return_value = response
            response.status = 200
            response.read.return_value = b"[]" if url.endswith("/skills") else b"ok"
            return response
        output = io.StringIO()
        with patch("urllib.request.urlopen", side_effect=http), patch("time.sleep"), contextlib.redirect_stdout(output):
            exec(ms5.VERIFY_PY, {})
        self.assertEqual(json.loads(output.getvalue())["health"]["frontend"]["attempts"], 2)

    def test_health_check_fails_when_routing_never_recovers(self):
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("unreachable")), patch("time.monotonic", side_effect=[0, 91]):
            with self.assertRaises(urllib.error.URLError):
                exec(ms5.VERIFY_PY, {})

    def test_rwo_data_services_share_one_node_and_claim(self):
        resources = ms5.manifests(config(), local=True)
        pods = [r["spec"]["template"]["spec"] for r in resources
                if r["kind"] == "Deployment" and r["metadata"]["name"] in ms5.DATA_SERVICES]
        self.assertEqual(len(pods), 4)
        for pod in pods:
            self.assertEqual(pod["nodeSelector"], {ms5.DATA_LABEL: "true"})
            self.assertEqual(pod["volumes"][0]["persistentVolumeClaim"]["claimName"], "shared-data")
        pvc = next(r for r in resources if r["kind"] == "PersistentVolumeClaim")
        self.assertEqual(pvc["spec"]["accessModes"], ["ReadWriteOnce"])
        self.assertNotIn("approved-model", [r["metadata"]["name"] for r in resources])

    def test_cloud_mounts_only_existing_runtime_prefix_without_disk_claim(self):
        resources = ms5.manifests(config())
        self.assertNotIn("PersistentVolumeClaim", [r["kind"] for r in resources])
        for item in resources:
            if item["kind"] != "Deployment":
                continue
            template = item["spec"]["template"]
            if item["metadata"]["name"] == "frontend":
                self.assertNotIn("volumes", template["spec"])
                continue
            self.assertEqual(template["metadata"]["annotations"]["gke-gcsfuse/volumes"], "true")
            csi = template["spec"]["volumes"][0]["csi"]
            self.assertEqual(csi["driver"], "gcsfuse.csi.storage.gke.io")
            self.assertEqual(csi["volumeAttributes"]["bucketName"], "paper2baseline-data-2026")
            options = csi["volumeAttributes"]["mountOptions"].split(",")
            self.assertIn("only-dir=runtime", options)
            self.assertIn("metadata-cache:ttl-secs:0", options)
            self.assertIn("metadata-cache:negative-ttl-secs:0", options)
            self.assertIn("rename-dir-limit=10000", options)

    def test_bucket_setup_grants_runtime_folder_only_not_training_or_models(self):
        commands = bucket_storage.setup_commands(config())
        self.assertIn("--update-addons=GcsFuseCsiDriver=ENABLED", commands[0])
        for command in commands[1:3]:
            self.assertEqual(command[1:3], ["storage", "managed-folders"])
            self.assertEqual(command[4], "gs://paper2baseline-data-2026/runtime/")
            self.assertIn("--role=roles/storage.objectUser", command)
        self.assertIn("/sa/runner", " ".join(commands[2]))
        for command in commands[3:]:
            self.assertEqual(command[1:3], ["storage", "buckets"])
            self.assertIn("--role=roles/storage.legacyBucketReader", command)
            self.assertNotIn("--role=roles/storage.objectUser", command)
        self.assertNotIn("roles/aiplatform", str(commands))

    def test_bucket_mount_rejects_path_traversal_and_option_injection(self):
        for prefix in ("../datasets", "runtime,only-dir=datasets", "/runtime", "runtime/../../"):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "config.json"
                path.write_text(json.dumps({**config(), "data_prefix": prefix}))
                with self.assertRaises(ValueError):
                    ms5.load_config(path)

    def test_only_frontend_is_public(self):
        public = [r["metadata"]["name"] for r in ms5.manifests(config())
                  if r["kind"] == "Service" and r["spec"]["type"] == "LoadBalancer"]
        self.assertEqual(public, ["frontend"])

    def test_runner_has_no_model_identity_or_secret(self):
        pod = ms5.deployment("runner", config())["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], "runner")
        self.assertFalse(pod["automountServiceAccountToken"])
        container = pod["containers"][0]
        self.assertNotIn("envFrom", container)
        self.assertFalse(any("GOOGLE" in e["name"] for e in container["env"]))
        self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])

    def test_paper_processor_build_context_includes_agent1(self):
        cmd = list(commands(config()))[2]
        self.assertEqual(cmd[-1], str(ms5.ROOT))
        self.assertIn("linux/amd64", cmd)
        self.assertIn("--push", cmd)

    def test_reject_wrong_context_before_any_mutation(self):
        with patch.object(ms5, "run") as execute:
            with self.assertRaises(ValueError):
                ms5.deploy(config(), "gke_other_project", False)
            execute.assert_not_called()

    def test_reject_multiple_data_nodes(self):
        nodes = {"items": [{"metadata": {"name": name, "labels": {ms5.DATA_LABEL: "true"}}}
                           for name in ("node-a", "node-b")]}
        with patch.object(ms5, "kjson", return_value=nodes), patch.object(ms5, "run") as execute:
            with self.assertRaises(RuntimeError):
                ms5.node_for_data("kind-p2b-ms5-check")
            execute.assert_not_called()

    def test_cloud_creation_uses_an_isolated_kubeconfig(self):
        command = next(c for c in ms5.bootstrap_commands(config()) if c[1:3] == ["container", "clusters"])
        with patch.object(ms5, "run") as execute:
            execute.side_effect = [subprocess.CompletedProcess([], 1, "", "NOT_FOUND"),
                                   subprocess.CompletedProcess([], 0)]
            ms5.execute_bootstrap(command)
            self.assertEqual(execute.call_args.kwargs["env"]["KUBECONFIG"], str(ms5.ROOT / "infra/gke.kubeconfig"))

    def test_ci_rollout_does_not_require_node_iam_or_model_mutation(self):
        calls = []
        def fake(command, **kw):
            calls.append((command, kw))
            return subprocess.CompletedProcess(command, 0, "", "")
        with patch.object(ms5, "run", side_effect=fake), patch.object(ms5, "node_for_data") as nodes:
            ms5.deploy(config(), "gke_paper2baseline_us-central1-a_paper2baseline-ms5", app_only=True)
            nodes.assert_not_called()
        resources = list(yaml.safe_load_all(calls[0][1]["input_text"]))
        self.assertEqual({r["kind"] for r in resources}, {"Deployment", "Service", "ConfigMap"})
        self.assertNotIn("approved-model", [r["metadata"]["name"] for r in resources])
        self.assertEqual(len(calls), 6)  # one apply and five completed rollout checks

    def test_existing_approved_model_is_preserved(self):
        calls = []
        def fake(command, **kw):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "configmap/approved-model" if "get" in command else "", "")
        with patch.object(ms5, "run", side_effect=fake), patch.object(ms5, "node_for_data"):
            ms5.deploy(config(), "kind-p2b-ms5-check", local=True)
        self.assertFalse(any("create" in c and "approved-model" in c for c in calls))

    def test_failed_scaling_restores_original_replica_count(self):
        calls = []
        def fail(command, **kw):
            calls.append(command)
            if "rollout" in command:
                raise RuntimeError("simulated rollout failure")
            return subprocess.CompletedProcess(command, 0)
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(ms5, "kjson", return_value={"spec": {"replicas": 1}}), patch.object(ms5, "run", side_effect=fail):
                with self.assertRaises(RuntimeError):
                    ms5.scale(config(), "kind-p2b-ms5-check", Path(tmp))
            self.assertIn("--replicas=1", calls[-1])
            self.assertTrue((Path(tmp) / "scaling.json").exists())

    def test_private_url_cannot_be_a_showcase_qr(self):
        for url in ("http://localhost", "http://127.0.0.2", "http://192.168.1.4", "http://user:pass@example.com"):
            with self.subTest(url=url), patch("urllib.request.urlopen") as http:
                with self.assertRaises(ValueError):
                    ms5.qr(url, Path("unused.png"))
                http.assert_not_called()

    def test_oidc_uses_numeric_owner_repo_and_trusted_refs(self):
        cmds, variables = github_oidc.identity_commands(config())
        provider = next(c for c in cmds if "create-oidc" in c)
        pool = next(c for c in cmds if "workload-identity-pools" in c and "create" in c)
        display_name = next(x.split("=", 1)[1] for x in pool if x.startswith("--display-name="))
        self.assertLessEqual(len(display_name), 32)
        condition = next(x for x in provider if x.startswith("--attribute-condition="))
        for expected in ("repository_id == '1396323217'", "repository_owner_id == '230962506'",
                         "refs/heads/main", "refs/heads/milestone5"):
            self.assertIn(expected, condition)
        self.assertNotIn("pull_request", condition)
        self.assertTrue(variables["GCP_WIF_PROVIDER"].startswith("projects/959795059814/"))
        bad = copy.deepcopy(config())
        bad["github_owner_id"] = "REPLACE"
        with self.assertRaises(ValueError):
            github_oidc.identity_commands(bad)

    def test_ci_role_has_no_cluster_or_secret_access(self):
        role, binding = github_oidc.rbac(config())
        self.assertEqual(role["kind"], "Role")
        for rule in role["rules"]:
            self.assertTrue(set(rule["resources"]).isdisjoint({"secrets", "nodes", "roles", "rolebindings", "persistentvolumeclaims"}))
        self.assertEqual(binding["metadata"]["namespace"], config()["namespace"])


if __name__ == "__main__":
    unittest.main()
