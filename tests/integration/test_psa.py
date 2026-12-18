#
# Copyright (c) 2026 Wind River Systems, Inc.
#
# SPDX-License-Identifier: Apache-2.0
#

"""Check IPsec Pod Security Admission in Flux resources and on an AIO-DX lab."""

import json
import os
from pathlib import Path
import subprocess
import tarfile
from uuid import uuid4

import pytest
import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
APP_NAME = "ipsec-policy-operator"
FLUXCD_MANIFESTS = (
    PROJECT_ROOT / f"stx-{APP_NAME}" / f"stx-{APP_NAME}" / "fluxcd-manifests"
)
AGENT = "daemonset/ipsec-policy-agent-controller-manager"
MANAGER = "deployment/ipsec-policy-manager-controller-manager"
ENFORCE_LABEL = "pod-security.kubernetes.io/enforce"


def assert_privileged_namespace(namespace):
    """Assert the operator namespace has all three privileged PSA labels."""
    assert namespace["kind"] == "Namespace"
    assert namespace["metadata"]["name"] == APP_NAME
    labels = namespace["metadata"]["labels"]
    for mode in ("enforce", "audit", "warn"):
        assert labels.get(f"pod-security.kubernetes.io/{mode}") == "privileged"


def test_fluxcd_includes_privileged_namespace():
    """Keep the namespace and its PSA labels in the app's Flux resources."""
    root = yaml.safe_load((FLUXCD_MANIFESTS / "kustomization.yaml").read_text())
    base = FLUXCD_MANIFESTS / "base"
    kustomization = yaml.safe_load((base / "kustomization.yaml").read_text())
    assert "base" in root["resources"]
    assert "namespace.yaml" in kustomization["resources"]
    assert_privileged_namespace(yaml.safe_load((base / "namespace.yaml").read_text()))


def test_agent_pod_admission_and_rollout():
    """Compare admission of the deployed agent template under both PSA levels."""
    context = os.environ.get("IPSEC_PSA_TEST_CONTEXT")
    if not context:
        pytest.skip("Set IPSEC_PSA_TEST_CONTEXT to an AIO-DX test context")
    package = os.environ.get("IPSEC_PSA_TEST_PACKAGE")
    assert package, "Set IPSEC_PSA_TEST_PACKAGE to the applied app tarball"

    def kubectl(*args, manifest=None, check=True):
        """Run kubectl against the explicitly selected test context."""
        result = subprocess.run(
            ["kubectl", "--context", context, "--request-timeout=30s", *args],
            input=None if manifest is None else json.dumps(manifest),
            capture_output=True, text=True, timeout=60,
        )
        if check:
            assert result.returncode == 0, result.stderr
        return result

    with tarfile.open(package, "r:gz") as archive:
        path = "fluxcd-manifests/base/namespace.yaml"
        entries = [item for item in archive if item.name.removeprefix("./") == path]
        assert len(entries) == 1 and entries[0].isfile(), path
        with archive.extractfile(entries[0]) as manifest:
            assert_privileged_namespace(yaml.safe_load(manifest))

    live_namespace = json.loads(
        kubectl("get", "namespace", APP_NAME, "-o", "json").stdout
    )
    assert_privileged_namespace(live_namespace)

    agent = json.loads(kubectl("-n", APP_NAME, "get", AGENT, "-o", "json").stdout)
    template = agent["spec"]["template"]
    pod_spec = template["spec"]
    assert any("hostPath" in volume for volume in pod_spec.get("volumes", []))
    assert pod_spec.get("securityContext", {}).get("runAsUser") == 0 or any(
        container.get("securityContext", {}).get("runAsUser") == 0
        for container in pod_spec["containers"]
    )
    # Avoid an unrelated admission failure for a service account that only
    # exists in the app namespace. Use the default account in both dry runs.
    pod_spec.pop("serviceAccountName", None)
    pod_spec.pop("serviceAccount", None)
    probe_name = f"ipsec-psa-{uuid4().hex[:12]}"
    pod = {"apiVersion": "v1", "kind": "Pod", **template}
    pod["metadata"]["name"] = probe_name
    baseline_namespace = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": probe_name,
            "labels": {
                ENFORCE_LABEL: "baseline",
                f"{ENFORCE_LABEL}-version": "latest",
            },
        },
    }

    kubectl("create", "-f", "-", manifest=baseline_namespace)
    try:
        kubectl("-n", probe_name, "wait", "--for=create", "serviceaccount/default",
                "--timeout=25s")
        dry_run = ("create", "--dry-run=server", "-f", "-")
        denial = kubectl("-n", probe_name, *dry_run, manifest=pod, check=False)
        assert denial.returncode != 0, "Baseline PSA admitted the IPsec agent pod"
        assert 'violates PodSecurity "baseline:latest"' in denial.stderr, denial.stderr
        assert "hostPath volumes" in denial.stderr, denial.stderr
        kubectl("-n", APP_NAME, *dry_run, manifest=pod)
    finally:
        kubectl("delete", "namespace", probe_name, "--timeout=25s")

    for workload in (AGENT, MANAGER):
        kubectl("-n", APP_NAME, "rollout", "status", workload, "--timeout=25s")
    agent_status = json.loads(
        kubectl("-n", APP_NAME, "get", AGENT, "-o", "json").stdout
    )["status"]
    assert agent_status["desiredNumberScheduled"] == agent_status["numberReady"] == 2
    manager_status = json.loads(
        kubectl("-n", APP_NAME, "get", MANAGER, "-o", "json").stdout
    )["status"]
    assert manager_status["readyReplicas"] == 1
