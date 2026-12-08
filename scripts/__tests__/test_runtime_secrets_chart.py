"""Render the real chart: runtime secret fetch is default-off and, when on, the
backend gets a dedicated SA + projected token and NO CREDENTIAL_ENCRYPTION_KEY."""

import shutil
import subprocess
import unittest
from pathlib import Path

import yaml

CHART = Path(__file__).resolve().parents[2] / "deploy/helm/fuzekeys"
# Resolved from PATH only: a test must not execute a binary named by the environment.
HELM = shutil.which("helm")


def render(*extra):
    out = subprocess.check_output(
        [
            HELM,
            "template",
            "fuzekeys",
            str(CHART),
            "-f",
            str(CHART / "values-contabo.yaml"),
            *extra,
        ],
        text=True,
    )
    return [d for d in yaml.safe_load_all(out) if d]


def backend(docs):
    return next(
        d
        for d in docs
        if d["kind"] == "Deployment" and d["metadata"]["name"] == "fuzekeys-backend"
    )


def env_names(dep):
    c = dep["spec"]["template"]["spec"]["containers"][0]
    return {e["name"] for e in c.get("env", [])}, c.get("envFrom", [])


@unittest.skipUnless(HELM, "helm not installed")
class RuntimeSecretsChartTests(unittest.TestCase):
    def test_default_off_is_unchanged_envfrom(self):
        docs = render()
        dep = backend(docs)
        names, env_from = env_names(dep)
        self.assertIn({"secretRef": {"name": "fuzekeys-secrets"}}, env_from)
        self.assertFalse(any(n.startswith("RUNTIME_SECRETS") for n in names))
        self.assertEqual(
            dep["spec"]["template"]["spec"]["serviceAccountName"], "fuzekeys"
        )
        self.assertFalse(
            any(d["metadata"].get("name") == "fuzekeys-backend-runtime" for d in docs)
        )

    def test_enabled_has_no_encryption_key_in_env_or_envfrom(self):
        docs = render("--set", "runtimeSecrets.enabled=true")
        dep = backend(docs)
        spec = dep["spec"]["template"]["spec"]
        names, env_from = env_names(dep)
        self.assertNotIn("CREDENTIAL_ENCRYPTION_KEY", names)
        self.assertFalse(any("secretRef" in e for e in env_from))
        refs = {
            e["valueFrom"]["secretKeyRef"]["key"]
            for e in spec["containers"][0]["env"]
            if "secretKeyRef" in e.get("valueFrom", {})
        }
        self.assertNotIn("CREDENTIAL_ENCRYPTION_KEY", refs)
        self.assertIn("DATABASE_URL", refs)
        self.assertEqual(spec["serviceAccountName"], "fuzekeys-backend-runtime")
        vol = next(v for v in spec["volumes"] if v["name"] == "vault-workload-token")
        tok = vol["projected"]["sources"][0]["serviceAccountToken"]
        self.assertEqual(tok["audience"], "vault")
        self.assertIn("RUNTIME_SECRETS_ENABLED", names)

    def test_enabled_dedicated_sa_has_no_automount(self):
        docs = render("--set", "runtimeSecrets.enabled=true")
        sa = next(
            d
            for d in docs
            if d["kind"] == "ServiceAccount"
            and d["metadata"]["name"] == "fuzekeys-backend-runtime"
        )
        self.assertIs(sa["automountServiceAccountToken"], False)

    def test_enabled_bootstrap_binds_role_to_dedicated_sa(self):
        docs = render("--set", "runtimeSecrets.enabled=true")
        job = next(
            d
            for d in docs
            if d["kind"] == "Job" and d["metadata"]["name"].endswith("vault-bootstrap")
        )
        env = {
            e["name"]: e.get("value")
            for e in job["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        self.assertEqual(env["RUNTIME_SECRETS_SA_NAME"], "fuzekeys-backend-runtime")
        self.assertEqual(env["RUNTIME_SECRETS_AUDIENCE"], "vault")

    def test_enabled_fallback_secret_omits_key(self):
        docs = render(
            "--set", "runtimeSecrets.enabled=true", "--set", "secrets.existingSecret="
        )
        sec = next(
            d
            for d in docs
            if d["kind"] == "Secret" and d["metadata"]["name"] == "fuzekeys-secrets"
        )
        self.assertNotIn("CREDENTIAL_ENCRYPTION_KEY", sec["stringData"])


if __name__ == "__main__":
    unittest.main()
