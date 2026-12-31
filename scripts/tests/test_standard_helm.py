"""F009 AC-08..25: render the real public Chart; fixtures are never releases."""

import base64
import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "docker/helm/bisheng"
sys.path.insert(0, str(ROOT / "src/runtime-manager"))
from runtime_manager.deployment_policy import DeploymentPolicy  # noqa: E402 - repository test bootstrap.  # noqa: E402 - repository test bootstrap.  # noqa: E402 - repository test bootstrap.  # noqa: E402 - repository test bootstrap.  # noqa: E402 - repository test bootstrap.  # noqa: E402 - repository test bootstrap.

HELM = os.environ.get("HELM_BIN") or shutil.which("helm")


def merge(left, right):
    result = copy.deepcopy(left)
    for key, value in right.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


@pytest.fixture(scope="session", autouse=True)
def dependencies():
    if not HELM:
        pytest.fail("HELM_BIN or helm on PATH is required")
    subprocess.run(
        [HELM, "dependency", "build", str(CHART), "--skip-refresh"],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def values():
    # Explicitly fictitious image refs, no build/push/cluster operations.
    return {
        "runtime": {
            "images": {
                name: "example.invalid/" + name + "@sha256:" + "a" * 64
                for name in (
                    "manager",
                    "entry",
                    "egress",
                    "admission",
                    "helper",
                    "assembler",
                )
            },
            "network": {
                "serviceCidrs": ["10.96.0.0/12"],
                "podCidrs": ["10.244.0.0/16"],
                "controlAllowedCidrs": ["10.244.0.0/16"],
                "entryAllowedCidrs": ["10.244.0.0/16"],
                "kubernetesApiCidrs": ["10.0.0.0/8"],
                "dnsCidrs": ["10.96.0.10/32"],
                "backendCidrs": ["10.96.0.0/12"],
            },
            "storage": {"sqliteCompatible": True},
        }
    }


def render(tmp_path, values, *, name="test", namespace="test", success=True):
    path = tmp_path / (name + "-values.yaml")
    path.write_text(yaml.safe_dump(values))
    result = subprocess.run(
        [HELM, "template", name, str(CHART), "--namespace", namespace, "-f", str(path)],
        text=True,
        capture_output=True,
    )
    if not success:
        assert result.returncode != 0
        return result.stderr
    assert result.returncode == 0, result.stderr
    return [item for item in yaml.safe_load_all(result.stdout) if item]


def blueprint(documents):
    return next(
        json.loads(item["data"]["deployment.json"])
        for item in documents
        if item["kind"] == "ConfigMap" and "deployment.json" in item.get("data", {})
    )


def test_configured_app_images_reach_initializer_and_workloads(tmp_path, values):
    reference = "private.example/python:custom-tag"
    documents = render(
        tmp_path,
        merge(
            values, {"config": {"appImages": {"BISHENG_APP_PYTHON_IMAGE": reference}}}
        ),
    )
    checked = set()
    for document in documents:
        if document["kind"] not in {"Deployment", "StatefulSet", "Job"}:
            continue
        pod = document["spec"]["template"]["spec"]
        for container in pod.get("initContainers", []) + pod.get("containers", []):
            environment = {
                item["name"]: item.get("value") for item in container.get("env", [])
            }
            if environment.get("config") == "/run/generated/config.yaml":
                assert environment["BISHENG_APP_PYTHON_IMAGE"] == reference
                assert "BISHENG_RUNTIME_CATALOG_REGISTRY" not in environment
                checked.add(document["kind"])
    assert checked == {"Deployment", "StatefulSet", "Job"}


def test_default_install_has_vibe_sandbox_and_no_gateway_or_environment_preflight(
    tmp_path, values
):
    documents = render(tmp_path, values)
    names = [item["metadata"]["name"] for item in documents]
    assert not any(name.endswith("-ft") for name in names)
    assert any("runtime-manager" in name for name in names)
    assert any("code-runner" in name for name in names)
    assert not any(item["kind"] == "CronJob" for item in documents)
    assert not any(
        item["kind"] == "Job"
        and (
            "verify" in item["metadata"]["name"]
            or "preflight" in item["metadata"]["name"]
        )
        for item in documents
    )
    assert not any("gateway" in name for name in names)
    assert not any(
        item["kind"] == "Namespace" and item["metadata"]["name"] == "test"
        for item in documents
    )
    settings = blueprint(documents)["settings"]
    assert settings["app_runtime"]["enabled"] is True
    assert "enabled" not in settings["bs_client"]
    assert "platform_public_url" not in settings["bs_client"]
    assert "dsh" not in settings
    assert "admin" not in settings
    assert len(settings["sandbox_conf"]["endpoints"]) == 2
    for value in settings["sandbox_conf"]["endpoints"]:
        assert ".test.svc.cluster.local:" in value
    for item in documents:
        if item["kind"] == "Deployment" and item["metadata"]["name"].endswith(
            "-backend"
        ):
            assert (
                item["spec"]["template"]["spec"]["automountServiceAccountToken"]
                is False
            )


def test_policy_matches_real_rendered_quota_without_probe_report(tmp_path, values):
    documents = render(tmp_path, values)
    raw = next(
        item["data"]["descriptor.json"]
        for item in documents
        if item["kind"] == "ConfigMap" and "descriptor.json" in item.get("data", {})
    )
    policy = DeploymentPolicy.parse(raw)
    assert "probe_report" not in policy.document
    quota = next(item for item in documents if item["kind"] == "ResourceQuota")
    assert (
        quota["spec"]["hard"]["limits.cpu"]
        == f"{policy.document['cpu_budget_millicores']}m"
    )
    assert (
        quota["spec"]["hard"]["limits.memory"]
        == f"{policy.document['memory_budget_mb']}Mi"
    )
    assert blueprint(documents)["settings"]["app_runtime"][
        "runtime_kubernetes_nodes"
    ] == {policy.document["node_id"]: "/run/runtime-policy/descriptor.json"}
    backend = next(
        item
        for item in documents
        if item["kind"] == "Deployment"
        and item["metadata"]["name"].endswith("-backend")
    )
    descriptor_cm = next(
        item["metadata"]["name"]
        for item in documents
        if item["kind"] == "ConfigMap" and "descriptor.json" in item.get("data", {})
    )
    assert (
        next(
            item
            for item in backend["spec"]["template"]["spec"]["volumes"]
            if item["name"] == "runtime-policy"
        )["configMap"]["name"]
        == descriptor_cm
    )


def test_existing_secrets_and_external_components_do_not_create_instances(
    tmp_path, values
):
    overrides = {
        name: {"enabled": False, "external": {"host": name + ".company.example"}}
        for name in ("mysql", "redis", "minio", "elasticsearch", "milvus", "openfga")
    }
    overrides["database"] = {
        "host": "mysql.company.example",
        "auth": {"existingSecret": "company-platform-db"},
    }
    overrides["redis"]["auth"] = {"existingSecret": "company-redis"}
    overrides["minio"]["auth"] = {"existingSecret": "company-minio"}
    documents = render(tmp_path, merge(values, overrides))
    assert not any(
        item["kind"] == "StatefulSet"
        and not item["metadata"]["name"].endswith(("code-runner", "-worker-workflow"))
        for item in documents
    )
    assert not any(
        item["kind"] == "Job" and "mysql-init" in item["metadata"]["name"]
        for item in documents
    )
    assert not any(
        item["kind"] == "Secret"
        and item["metadata"]["name"]
        in ("company-platform-db", "company-redis", "company-minio")
        for item in documents
    )
    assert blueprint(documents)["database"]["host"] == "mysql.company.example"


def test_mixed_dependencies_and_gateway_disabled_preserve_native_dsh(tmp_path, values):
    documents = render(
        tmp_path,
        merge(
            values,
            {
                "mysql": {"enabled": False},
                "database": {"host": "db.company.example"},
                "openfga": {"database": {"host": "db.company.example"}},
                "dsh": {"enabled": True},
                "publicUrl": "https://platform.example.com",
            },
        ),
    )
    assert "enabled" not in blueprint(documents)["settings"]["bs_client"]
    assert any(
        item["kind"] == "Deployment" and item["metadata"]["name"].endswith("openfga")
        for item in documents
    )
    assert not any(
        item["kind"] == "StatefulSet" and item["metadata"]["name"].endswith("mysql")
        for item in documents
    )


def test_new_install_features_can_be_disabled_without_dangling_jobs(tmp_path, values):
    documents = render(
        tmp_path,
        merge(values, {"runtime": {"enabled": False}, "sandbox": {"enabled": False}}),
    )
    text = yaml.safe_dump_all(documents)
    assert "runtime_manager" not in text
    assert "code-runner" not in text
    assert "key-init" not in text
    assert blueprint(documents)["settings"]["app_runtime"]["enabled"] is False


def test_two_releases_and_namespaces_are_isolated_even_for_long_names(tmp_path, values):
    first = render(tmp_path, values, name="a" * 40 + "one")
    second = render(tmp_path, values, name="a" * 40 + "two")

    def identities(documents):
        return {(item["kind"], item["metadata"]["name"]) for item in documents}

    assert not identities(first) & identities(second)
    other = render(tmp_path, values, name="a" * 40 + "one", namespace="other")
    assert not identities(first) & identities(other)
    for item in first:
        if (
            item["kind"] == "NetworkPolicy"
            and item["metadata"].get("namespace", "test") == "test"
        ):
            assert item["spec"]["podSelector"]


@pytest.mark.parametrize(
    "storage_class,exists", [(None, False), ("", True), ("bounded-ext4", True)]
)
def test_cache_storage_class_three_states(tmp_path, values, storage_class, exists):
    documents = render(
        tmp_path,
        merge(
            values,
            {"backend": {"cache": {"enabled": True, "storageClass": storage_class}}},
        ),
    )
    claim = next(
        item
        for item in documents
        if item["kind"] == "PersistentVolumeClaim"
        and item["metadata"]["name"].endswith("backend-cache")
    )
    assert ("storageClassName" in claim["spec"]) is exists
    if exists:
        assert claim["spec"]["storageClassName"] == storage_class


def test_nondefault_resource_timeout_and_placement_propagate(tmp_path, values):
    documents = render(
        tmp_path,
        merge(
            values,
            {
                "backend": {
                    "resources": {"limits": {"memory": "1536Mi"}},
                    "nodeSelector": {"pool": "platform"},
                },
                "runtime": {
                    "execution": {
                        "helperResources": {
                            "image-check": {"memory_mb": 384, "cpu_millicores": 1250}
                        },
                        "timeouts": {"image_check": 240},
                        "placement": {"nodeSelector": {"pool": "apps"}},
                    }
                },
            },
        ),
    )
    raw = next(
        item["data"]["descriptor.json"]
        for item in documents
        if item["kind"] == "ConfigMap" and "descriptor.json" in item.get("data", {})
    )
    policy = DeploymentPolicy.parse(raw)
    assert policy.helper("image-check") == {"memory_mb": 384, "cpu_millicores": 1250}
    assert policy.timeout("image_check") == 240
    assert policy.document["placement"]["nodeSelector"]["pool"] == "apps"
    backend = next(
        item
        for item in documents
        if item["kind"] == "Deployment" and item["metadata"]["name"].endswith("backend")
    )
    assert backend["spec"]["template"]["spec"]["nodeSelector"]["pool"] == "platform"


@pytest.mark.parametrize(
    "override",
    [
        {"beat": {"replicaCount": 2}},
        {"frontend": {"replicaCount": 0}},
        {"database": {"engine": "unknown"}},
        {"backend": {"replicaCount": 2, "cache": {"enabled": True}}},
        {"config": {"existingConfigMap": "provided", "settings": {"dev": True}}},
        {"redis": {"cacheDb": 20}},
        {"runtime": {"network": {"serviceCidrs": []}}},
    ],
)
def test_unsafe_combinations_fail_before_install(tmp_path, values, override):
    assert render(tmp_path, merge(values, override), success=False)


def workload_checksums(documents):
    return {
        obj["metadata"]["name"]: {
            key: value
            for key, value in obj["spec"]["template"]["metadata"]
            .get("annotations", {})
            .items()
            if key.startswith("checksum/")
        }
        for obj in documents
        if obj["kind"] in {"Deployment", "StatefulSet"}
    }


@pytest.mark.parametrize("workers,concurrency", [(1, 5), (2, 3)])
def test_beat_is_the_only_recreate_backend_role(tmp_path, values, workers, concurrency):
    if workers != 1:
        values["linsight"] = {"workerCount": workers, "maxConcurrency": concurrency}
    workloads = {
        obj["metadata"]["name"]: obj["spec"]
        for obj in render(tmp_path, values)
        if obj["kind"] in {"Deployment", "StatefulSet"}
        and obj["spec"]["selector"]["matchLabels"].get("app.kubernetes.io/component")
        in {"backend", "beat", "worker", "linsight"}
    }
    assert len(workloads) == 6
    for name, spec in workloads.items():
        if name.endswith("-beat"):
            assert spec["replicas"] == 1
            assert spec["strategy"] == {"type": "Recreate"}
            resources = spec["template"]["spec"]["containers"][0]["resources"]
            assert resources["requests"]["memory"] == "1Gi"
            assert resources["limits"]["memory"] == "1280Mi"
        elif name.endswith("-linsight"):
            assert "strategy" not in spec
            assert spec["template"]["spec"]["containers"][0]["command"] == [
                "python",
                "-m",
                "bisheng.linsight.worker",
                "--worker_num",
                str(workers),
                "--max_concurrency",
                str(concurrency),
            ]
        else:
            assert "strategy" not in spec
            assert "updateStrategy" not in spec


def test_unused_storage_values_are_ignored_on_upgrade(tmp_path, values):
    defaults = yaml.safe_load((CHART / "values.yaml").read_text())
    assert "cache" not in defaults["frontend"]
    assert "persistence" not in defaults["gateway"]
    base = merge(
        values,
        {
            "frontend": {"replicaCount": 2},
            "gateway": {"enabled": True, "license": {"existingSecret": "test-license"}},
        },
    )
    storage = {
        "enabled": True,
        "existingClaim": "obsolete",
        "accessMode": "ReadWriteOnce",
    }
    before = render(tmp_path, base)
    after = render(
        tmp_path,
        merge(
            base, {"frontend": {"cache": storage}, "gateway": {"persistence": storage}}
        ),
    )
    assert workload_checksums(before) == workload_checksums(after)
    assert "obsolete" not in yaml.safe_dump_all(after)
    assert [d for d in before if d["kind"] == "PersistentVolumeClaim"] == [
        d for d in after if d["kind"] == "PersistentVolumeClaim"
    ]


def test_only_gateway_rolls_on_managed_route_change(tmp_path, values, monkeypatch):
    # Test a template-only release change with identical values.
    chart = shutil.copytree(CHART, tmp_path / "chart")
    monkeypatch.setitem(globals(), "CHART", chart)
    enabled = merge(
        values,
        {"gateway": {"enabled": True, "license": {"existingSecret": "test-license"}}},
    )
    before = workload_checksums(render(tmp_path, enabled))
    config = chart / "templates/configmap-gateway.yaml"
    config.write_text(config.read_text().replace("bisheng-ft-upload", "changed-route"))
    after = workload_checksums(render(tmp_path, enabled))
    changed = [name for name in before if before[name] != after[name]]
    assert len(changed) == 1 and changed[0].endswith("-gateway")
    external = merge(
        enabled, {"gateway": {"config": {"existingConfigMap": "site-gateway"}}}
    )
    docs = render(tmp_path, external)
    assert not any(
        "application.yml" in d.get("data", {}) for d in docs if d["kind"] == "ConfigMap"
    )


def gateway_application(documents):
    config = next(
        item["data"]["application.yml"]
        for item in documents
        if item["kind"] == "ConfigMap" and "application.yml" in item.get("data", {})
    )
    return yaml.safe_load(config)


@pytest.mark.parametrize("key, value", [("enabled", True), ("check-concurrency", 0)])
def test_gateway_safety_rejects_invalid_overrides(tmp_path, values, key, value):
    values["gateway"] = {"config": {"contentSafety": {key: value}}}
    error = render(tmp_path, values, success=False)
    # Helm versions report schema paths in dotted or JSON Pointer form.
    assert "gateway.config.contentSafety" in error.replace("/", ".")
    assert key in error


def test_gateway_safety_overrides_keep_detection_disabled(tmp_path, values):
    gateway = {"enabled": True, "license": {"existingSecret": "test-license"}}
    defaults = workload_checksums(render(tmp_path, merge(values, {"gateway": gateway})))
    overrides = {
        "profile-timeout": "750ms",
        "check-concurrency": 4,
        "request-max-bytes": 16777216,
    }
    gateway["config"] = {"contentSafety": overrides}
    documents = render(tmp_path, merge(values, {"gateway": gateway}))
    safety = gateway_application(documents)["bs_client"]["content-safety"]
    docker = yaml.safe_load(
        (ROOT / "docker/gateway/config/application.yml").read_text()
    )
    assert safety == {**docker["bs_client"]["content-safety"], **overrides}
    updated = workload_checksums(documents)
    changed = [name for name in defaults if defaults[name] != updated[name]]
    assert len(changed) == 1 and changed[0].endswith("-gateway")


def test_gateway_enabled_has_matching_initialization_and_license_binding(
    tmp_path, values
):
    documents = render(
        tmp_path,
        merge(
            values,
            {
                "gateway": {
                    "enabled": True,
                    "license": {"existingSecret": "customer-license"},
                }
            },
        ),
    )
    assert any(
        item["kind"] == "Job" and "gateway-init" in item["metadata"]["name"]
        for item in documents
    )
    image = "cr.dataelem.com/dataelement/gateway:v2.1.0"
    assert (
        f"BISHENG_GATEWAY_IMAGE={image}"
        in (ROOT / "docker/.env.example").read_text().splitlines()
    )
    assert [
        container["image"]
        for item in documents
        if item["kind"] == "Deployment"
        for container in item["spec"]["template"]["spec"]["containers"]
        if container["name"] == "gateway"
    ] == [image]
    parsed = gateway_application(documents)
    docker = yaml.safe_load(
        (ROOT / "docker/gateway/config/application.yml").read_text()
    )
    for application in (parsed, docker):
        gateway = application["spring"]["cloud"]["gateway"]
        routes = {route["id"]: route for route in gateway["routes"]}
        http, mobile = routes["bisheng-http"], routes["bisheng-dsh-mobile-ws"]
        assert len(http["predicates"]) == 1
        upload = routes["bisheng-ft-upload"]
        assert upload["order"] < http.get("order", 0)
        assert upload["uri"] == http["uri"]
        assert upload["predicates"] == [
            "Method=POST",
            "Path=/api/v1/finetune/job/file,/api/v1/finetune/dataset-catalog/files",
            r"Header=Content-Type, (?i)^multipart/form-data(?:\s*;.*)?$",
        ]
        assert not upload.get("filters")
        assert gateway["default-filters"] == ["PreserveHostHeader"]
        assert http["filters"][0]["name"] == "CacheRequestBody"
        assert mobile["order"] < http.get("order", 0)
        assert mobile["uri"].startswith("ws://")
        assert mobile["predicates"] == [
            "Path=/api/v1/dsh/mobile/attach",
            "Header=Upgrade, (?i)websocket",
        ]
        assert not mobile.get("filters")
        assert gateway["global-filter"]["websocket-routing"]["enabled"] is False
        prefixes = application["bisheng"]["websocket"]["anonymous-path-prefixes"]
        assert "/api/v1/dsh/mobile/attach" in prefixes
        assert "/api/v3/assistant/chat" in prefixes
        assert "/api/v3/workflow/chat" in prefixes
        assert application["bs_client"]["content-safety"] == {
            "enabled": False,
            "profile-timeout": "5s",
            "check-concurrency": 16,
            "compile-concurrency": 2,
            "drain-concurrency": 8,
            "drain-timeout": "30s",
            "request-max-bytes": 33554432,
            "response-max-bytes": 33554432,
            "responses-event-max-bytes": 8388608,
            "encoded-buffer-max-bytes": 67108864,
            "matcher-cache-max-bytes": 134217728,
            "backend-namespace": "",
            "source-id": "",
        }
        for path in ("/api/v1/dsh/mobile/bind", "/api/v1/dsh/mobile/desktops"):
            assert not any(
                path == prefix or path.startswith(prefix + "/") for prefix in prefixes
            )
        assert (
            application["logging"]["level"][
                "com.dataelem.gateway.filter.SelfWebsocketRoutingFilter"
            ]
            == "warn"
        )
    assert "customer-license" in yaml.safe_dump_all(documents)


def test_no_startup_monkeypatch_or_host_configuration(tmp_path, values):
    documents = render(tmp_path, values)
    for item in documents:
        if item["kind"] == "ConfigMap":
            assert not any(key.endswith(".py") for key in item.get("data", {}))
    text = yaml.safe_dump_all(documents)
    assert "192.168.106.122" not in text
    assert "node122" not in text
    assert "/root/k8s-product" not in text


def test_all_probe_named_ports_resolve_in_real_containers(tmp_path, values):
    documents = render(
        tmp_path,
        merge(
            values,
            {
                "gateway": {
                    "enabled": True,
                    "license": {"existingSecret": "test-license"},
                }
            },
        ),
    )
    for item in documents:
        if item["kind"] not in {"Deployment", "StatefulSet"}:
            continue
        for container in item["spec"]["template"]["spec"]["containers"]:
            ports = {port.get("name") for port in container.get("ports", [])}
            for key in ("startupProbe", "readinessProbe", "livenessProbe"):
                probe = container.get(key, {})
                port = probe.get("httpGet", probe.get("tcpSocket", {})).get("port")
                if isinstance(port, str):
                    assert port in ports, (item["metadata"]["name"], key, port)


def test_manual_diagnostics_are_separate_and_internal_tls_has_destination_selector(
    tmp_path, values
):
    documents = render(
        tmp_path,
        merge(
            values,
            {
                "runtime": {"diagnostics": {"enabled": True}},
                "global": {"internalPlatformPort": 9443},
            },
        ),
    )
    diagnostic = next(
        row
        for row in documents
        if row["kind"] == "ConfigMap"
        and row["metadata"]["name"].endswith("runtime-diagnostics")
    )
    assert not diagnostic["data"]
    assert all(
        "probe_report" not in row.get("data", {}).get("descriptor.json", "")
        for row in documents
    )
    network = next(
        row
        for row in documents
        if row["kind"] == "NetworkPolicy"
        and row["metadata"]["name"].endswith("runtime-system-platform")
    )
    assert any(
        peer.get("podSelector", {})
        .get("matchLabels", {})
        .get("app.kubernetes.io/component")
        == "frontend"
        for rule in network["spec"]["egress"]
        if rule["ports"] == [{"protocol": "TCP", "port": 9443}]
        for peer in rule["to"]
    )
    key_job = next(
        row
        for row in documents
        if row["kind"] == "Job" and "key-init" in row["metadata"]["name"]
    )
    pod = key_job["spec"]["template"]["spec"]
    assert pod["securityContext"]["fsGroup"] == 10001
    assert pod["volumes"][0]["secret"]["defaultMode"] == 0o440


def test_mixed_external_schema_never_initialized_in_owned_mysql(tmp_path, values):
    documents = render(
        tmp_path,
        merge(
            values,
            {
                "database": {"host": "db.company.example"},
                "openfga": {"database": {"host": "fga.company.example"}},
            },
        ),
    )
    assert not any(
        row["kind"] == "Job" and "mysql-init" in row["metadata"]["name"]
        for row in documents
    )


def test_only_execution_pull_secret_has_an_admission_exception(tmp_path, values):
    def webhooks():
        return next(
            row["webhooks"]
            for row in render(tmp_path, values)
            if row["kind"] == "ValidatingWebhookConfiguration"
        )

    values["runtime"]["services"] = {
        "pullSecret": "control-registry",
        "managerAccount": "my-manager",
    }
    assert all("matchConditions" not in hook for hook in webhooks())

    values["runtime"]["execution"] = {
        "namespace": "custom-apps",
        "pullSecret": "apps-registry",
    }
    resources, status = webhooks()
    assert resources["name"].startswith("resources.")
    assert resources["failurePolicy"] == status["failurePolicy"] == "Fail"
    assert "secrets" in resources["rules"][0]["resources"]
    assert "matchConditions" not in status
    (condition,) = resources["matchConditions"]
    assert condition["name"] == "exclude-operator-pull-secret"
    expression = condition["expression"]
    assert expression.startswith("!(")
    assert "control-registry" not in expression
    assert "request.resource.resource == 'secrets'" in expression
    assert 'request.namespace == "custom-apps"' in expression
    assert (
        'request.userInfo.username != "system:serviceaccount:test:my-manager"'
        in expression
    )
    # Namespace cleanup may omit request.name. Rotation must check both versions.
    assert "[oldObject, object].all(" in expression
    assert 's.metadata.name == "apps-registry"' in expression
    assert "s.type == 'kubernetes.io/dockerconfigjson'" in expression
    assert "!('runtime.bisheng.io/resource' in s.metadata.labels)" in expression


def test_internal_tls_verifies_with_platform_ca(tmp_path, values):
    objects = render(tmp_path, values)
    secret = next(
        row
        for row in objects
        if row["kind"] == "Secret" and row["metadata"]["name"].endswith("-internal-tls")
    )
    for field in ("ca.crt", "tls.crt"):
        (tmp_path / field).write_bytes(base64.b64decode(secret["data"][field]))
    service = secret["metadata"]["name"].removesuffix("-tls")
    for suffix in ("", ".test.svc", ".test.svc.cluster.local", ".invalid"):
        result = subprocess.run(
            [
                "openssl",
                "verify",
                "-CAfile",
                "ca.crt",
                "-purpose",
                "sslserver",
                "-verify_hostname",
                service + suffix,
                "tls.crt",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert (result.returncode == 0) == (suffix != ".invalid"), result.stderr


@pytest.mark.parametrize(
    "missing,previous,requested",
    [
        (False, "", ""),
        (True, "", ""),
        (False, "", "r1"),
        (False, "r1", "r1"),
        (False, "r1", ""),
    ],
)
def test_upgrade_preserves_all_crypto_roots_public_keys_and_tls(
    tmp_path, values, missing, previous, requested
):
    from tests.test_k8s_installation import chart_lookup_api

    namespace = "upgrade-test"
    revision = "deployment.bisheng.io/internal-tls-revision"
    credentials = values.setdefault("global", {}).setdefault("credentials", {})
    credentials["internalTlsRevision"] = previous
    initial = render(tmp_path, values, namespace=namespace)
    credentials["internalTlsRevision"] = requested
    objects = {}
    for original in initial:
        if original["kind"] not in {"Secret", "ConfigMap"}:
            continue
        row = copy.deepcopy(original)
        meta = row["metadata"]
        meta.setdefault("namespace", namespace)
        meta.setdefault("annotations", {}).update(
            {
                "meta.helm.sh/release-name": "test",
                "meta.helm.sh/release-namespace": namespace,
            }
        )
        meta.setdefault("labels", {})["app.kubernetes.io/managed-by"] = "Helm"
        if meta["name"].endswith("data-public-keys"):
            row["data"] = {"public-keys.json": '{"data_v1":"' + "b" * 64 + '"}'}
        kind = "secrets" if row["kind"] == "Secret" else "configmaps"
        objects[f"/api/v1/namespaces/{meta['namespace']}/{kind}/{meta['name']}"] = row
    if missing:
        key = next(key for key in objects if key.endswith("-platform-keys"))
        objects.pop(key)
    path = tmp_path / "upgrade.yaml"
    path.write_text(yaml.safe_dump(values))
    with chart_lookup_api(objects) as (url, _):
        config = tmp_path / "kubeconfig.json"
        config.write_text(
            json.dumps(
                {
                    "apiVersion": "v1",
                    "kind": "Config",
                    "clusters": [{"name": "fake", "cluster": {"server": url}}],
                    "users": [{"name": "fake", "user": {}}],
                    "contexts": [
                        {"name": "fake", "context": {"cluster": "fake", "user": "fake"}}
                    ],
                    "current-context": "fake",
                }
            )
        )
        result = subprocess.run(
            [
                HELM,
                "template",
                "test",
                str(CHART),
                "-n",
                namespace,
                "-f",
                str(path),
                "--is-upgrade",
                "--dry-run=server",
                "--kubeconfig",
                str(config),
            ],
            capture_output=True,
            text=True,
        )
    if missing:
        assert result.returncode != 0 and "restore the original" in result.stderr
        return
    assert result.returncode == 0, result.stderr
    upgraded = [row for row in yaml.safe_load_all(result.stdout) if row]
    for row in upgraded:
        if row["kind"] == "Secret" or row["metadata"]["name"].endswith(
            "data-public-keys"
        ):
            kind = "secrets" if row["kind"] == "Secret" else "configmaps"
            key = f"/api/v1/namespaces/{row['metadata'].get('namespace', namespace)}/{kind}/{row['metadata']['name']}"
            old = objects[key]["data"]
            changed = {k for k in old if old[k] != row["data"][k]}
            rotate = (
                requested and requested != previous and key.endswith("-internal-tls")
            )
            assert changed == ({"tls.crt", "tls.key"} if rotate else set())
            assert old.keys() == row["data"].keys()
    cert = next(
        row
        for row in upgraded
        if row["kind"] == "Secret" and row["metadata"]["name"].endswith("internal-tls")
    )
    frontend = next(
        row
        for row in upgraded
        if row["kind"] == "Deployment" and row["metadata"]["name"].endswith("-frontend")
    )
    for meta in (cert["metadata"], frontend["spec"]["template"]["metadata"]):
        assert meta["annotations"].get(revision, "") == (requested or previous)
    webhook = next(
        row for row in upgraded if row["kind"] == "ValidatingWebhookConfiguration"
    )
    assert all(
        hook["clientConfig"]["caBundle"] == cert["data"]["ca.crt"]
        for hook in webhook["webhooks"]
    )


def test_global_secret_references_reach_children_without_render_order_dependency(
    tmp_path, values
):
    documents = render(
        tmp_path,
        merge(
            values,
            {
                "global": {
                    "credentials": {
                        "existingRuntimeSecret": "operator-runtime",
                        "existingIssuerSecret": "operator-issuer",
                        "existingDataSecret": "operator-data",
                    }
                }
            },
        ),
    )
    assert not any(
        row["kind"] == "Secret"
        and row["metadata"]["name"]
        in {"operator-runtime", "operator-issuer", "operator-data"}
        for row in documents
    )
    manager = next(
        row
        for row in documents
        if row["kind"] == "Deployment"
        and row["metadata"]["name"].endswith("runtime-manager")
    )
    pod = manager["spec"]["template"]["spec"]
    refs = [
        env["valueFrom"]["secretKeyRef"]["name"]
        for env in pod["containers"][0]["env"]
        if "valueFrom" in env
    ]
    assert refs and set(refs) == {"operator-runtime"}
    issuer = next(
        volume for volume in pod["volumes"] if volume["name"] == "material-issuer"
    )
    assert issuer["secret"]["secretName"] == "operator-issuer"
    job = next(
        row
        for row in documents
        if row["kind"] == "Job" and "key-init" in row["metadata"]["name"]
    )
    assert (
        job["spec"]["template"]["spec"]["volumes"][0]["secret"]["secretName"]
        == "operator-data"
    )


def test_nodeport_backend_port_and_database_volume_permissions_are_parameters(
    tmp_path, values
):
    documents = render(
        tmp_path,
        merge(
            values,
            {
                "frontend": {
                    "service": {
                        "type": "NodePort",
                        "nodePort": 30082,
                        "clientPort": 4001,
                        "clientNodePort": 30081,
                    }
                },
                "backend": {"service": {"port": 8765}},
            },
        ),
    )
    front = next(
        row
        for row in documents
        if row["kind"] == "Service" and row["metadata"]["name"].endswith("frontend")
    )
    assert front["spec"]["ports"] == [
        {"name": "http", "port": 3001, "targetPort": "http", "nodePort": 30082}
    ]
    frontend = next(
        row
        for row in documents
        if row["kind"] == "Deployment" and row["metadata"]["name"].endswith("-frontend")
    )
    assert frontend["spec"]["template"]["spec"]["containers"][0]["ports"] == [
        {"name": "http", "containerPort": 3001},
        {"name": "internal-tls", "containerPort": 8443},
    ]
    ingress = next(
        row
        for row in documents
        if row["kind"] == "NetworkPolicy"
        and row["metadata"]["name"].endswith("-frontend-ingress")
    )
    assert [
        port["port"] for rule in ingress["spec"]["ingress"] for port in rule["ports"]
    ] == [3001, 8443]
    nginx = next(
        row
        for row in documents
        if row["kind"] == "ConfigMap" and row["metadata"]["name"].endswith("-nginx")
    )
    config = "\n".join(nginx["data"].values())
    assert "listen 4001" not in config and "listen 3001;" in config
    assert (
        "location /workspace/" in config
        and "location ~ ^(/workspace)?/api(/|$)" in config
    )
    backend = next(
        row
        for row in documents
        if row["kind"] == "Deployment" and row["metadata"]["name"].endswith("backend")
    )
    env = backend["spec"]["template"]["spec"]["containers"][0]["env"]
    assert (
        next(item["value"] for item in env if item["name"] == "BISHENG_API_PORT")
        == "8765"
    )
    es = next(
        row
        for row in documents
        if row["kind"] == "StatefulSet"
        and row["metadata"]["name"].endswith("elasticsearch")
    )
    assert es["spec"]["template"]["spec"]["securityContext"]["fsGroup"] == 1001


@pytest.mark.parametrize("arch,tag", [("amd64", "v1.0.0"), ("arm64", "v1.0.0-arm64")])
def test_ft_uses_published_image_and_private_gpu(tmp_path, arch, tag):
    """AC-01: bind the manifest to the node and mount operator-owned storage."""
    ft = {
        "enabled": True,
        "modelsExistingClaim": "weights",
        "jobsExistingClaim": "output",
        "nodeSelector": {"kubernetes.io/arch": arch},
        "models": "Qwen3-0.6B",
    }
    docs = render(tmp_path, {"runtime": {"enabled": False}, "ft": ft})
    items = {
        doc["kind"]: doc["spec"]
        for doc in docs
        if doc["metadata"]["name"].endswith("-ft")
    }
    assert set(items) == {"Service", "Deployment", "NetworkPolicy"}
    deployment = items["Deployment"]
    assert deployment["replicas"] == 1 and deployment["strategy"]["type"] == "Recreate"
    pod = deployment["template"]["spec"]
    assert pod["nodeSelector"]["kubernetes.io/arch"] == arch
    assert pod["automountServiceAccountToken"] is False
    (ft_container,) = pod["containers"]
    assert ft_container["image"].startswith(
        f"cr.dataelem.com/dataelement/bisheng-ft:{tag}@sha256:"
    )
    assert "command" not in ft_container and "args" not in ft_container
    assert ft_container["env"] == [{"name": "BISHENG_FT_MODELS", "value": "Qwen3-0.6B"}]
    assert ft_container["resources"]["limits"]["nvidia.com/gpu"] == 1
    assert ft_container["readinessProbe"]["httpGet"]["path"] == "/health"
    mounts = {m["mountPath"]: m for m in ft_container["volumeMounts"]}
    assert mounts["/models"]["readOnly"] and not mounts["/data/jobs"].get("readOnly")
    assert [
        v["persistentVolumeClaim"]["claimName"]
        for v in pod["volumes"]
        if "persistentVolumeClaim" in v
    ] == ["weights", "output"]
    assert (
        items["Service"]["type"] == "ClusterIP"
        and items["Service"]["ports"][0]["port"] == 8000
    )
    assert items["Service"]["selector"] == deployment["selector"]["matchLabels"]
    policy = items["NetworkPolicy"]
    assert policy["podSelector"] == deployment["selector"]
    (rule,) = policy["ingress"]
    assert rule["ports"] == [{"protocol": "TCP", "port": 8000}]
    allowed = [item["podSelector"]["matchLabels"] for item in rule["from"]]
    assert len(allowed) == 2
    for labels in allowed:
        assert labels["app.kubernetes.io/instance"] == "test"
    for item in docs:
        if item["kind"] not in {"StatefulSet", "Deployment"}:
            continue
        labels = item["spec"]["template"]["metadata"]["labels"]
        matches = any(peer.items() <= labels.items() for peer in allowed)
        component = labels.get("app.kubernetes.io/component")
        assert matches == (
            component == "backend"
            or (component == "worker" and labels["bisheng.io/worker-role"] == "default")
        )


@pytest.mark.parametrize(
    "change",
    [
        {"modelsExistingClaim": ""},
        {"jobsExistingClaim": ""},
        {"jobsExistingClaim": "models"},
        {"resources": {"limits": {"nvidia.com/gpu": 2}}},
        {"nodeSelector": {"kubernetes.io/arch": "unknown"}},
        {"image": {"amd64": "latest"}},
        {"image": {"amd64": "v0.5.0@sha256:" + "a" * 64}},
    ],
)
def test_ft_rejects_incompatible_layout(tmp_path, change):
    ft = {
        "enabled": True,
        "modelsExistingClaim": "models",
        "jobsExistingClaim": "jobs",
        **change,
    }
    render(tmp_path, {"runtime": {"enabled": False}, "ft": ft}, success=False)


def worker_roles(documents):
    result = {}
    for item in documents:
        if item["kind"] not in {"StatefulSet", "Deployment"}:
            continue
        spec = item["spec"]
        labels = spec["template"]["metadata"]["labels"]
        if labels.get("app.kubernetes.io/component") == "worker":
            role = labels["bisheng.io/worker-role"]
            assert spec["selector"]["matchLabels"].items() <= labels.items()
            assert spec["selector"]["matchLabels"]["bisheng.io/worker-role"] == role
            assert role not in result
            result[role] = item
    return result


def test_worker_roles_and_workflow_queue_identity(tmp_path, values):
    """AC-03, AC-04: execute the rendered Pod command with a recording Celery CLI."""
    settings = {
        "knowledge_file_worker": {"ocr_queue_enabled": True, "ocr_queue": "scan_jobs"}
    }
    worker = {
        "replicaCount": 2,
        "concurrency": 8,
        "roles": {
            "workflow": {"replicaCount": 3, "concurrency": 11},
            "ocr": {"replicaCount": 1, "resources": {"limits": {"memory": "6Gi"}}},
        },
        "cache": {"existingClaim": "shared", "accessMode": "ReadWriteMany"},
    }
    docs = render(
        tmp_path, merge(values, {"worker": worker, "config": {"settings": settings}})
    )
    roles = worker_roles(docs)
    assert set(roles) == {"default", "knowledge", "ocr", "workflow"}
    for role, item in roles.items():
        pod = item["spec"]["template"]["spec"]
        assert [c["name"] for c in pod["initContainers"]] == [
            "render-settings",
            "wait-initialization",
        ]
        data = next(volume for volume in pod["volumes"] if volume["name"] == "data")
        assert data["persistentVolumeClaim"]["claimName"] == "shared"
        if role == "workflow":
            continue
        assert item["kind"] == "Deployment"
        assert item["spec"]["replicas"] == (1 if role == "ocr" else 2)
        container = pod["containers"][0]
        if role == "ocr":
            assert container["resources"]["limits"]["memory"] == "6Gi"
        else:
            assert container["resources"]["limits"]["memory"] == "4Gi"
        command = container["command"]
        assert (
            command[command.index("-Q") + 1]
            == {
                "default": "celery",
                "knowledge": "knowledge_celery",
                "ocr": "scan_jobs",
            }[role]
        )
        assert command[command.index("-c") + 1] == "8"
    workflow = roles["workflow"]
    assert workflow["kind"] == "StatefulSet" and workflow["spec"]["replicas"] == 3
    headless = next(
        doc
        for doc in docs
        if doc["kind"] == "Service"
        and doc["metadata"]["name"] == workflow["spec"]["serviceName"]
    )
    assert headless["spec"]["clusterIP"] == "None"
    assert headless["spec"]["selector"] == workflow["spec"]["selector"]["matchLabels"]
    container = workflow["spec"]["template"]["spec"]["containers"][0]
    field = next(x for x in container["env"] if x["name"] == "BISHENG_WORKFLOW_POD")
    assert field["valueFrom"]["fieldRef"]["fieldPath"] == "metadata.name"
    stub = tmp_path / "celery"
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    stub.chmod(0o700)
    for ordinal in ("0", "1", "2", "1", "12", "invalid"):
        env = {
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "BISHENG_WORKFLOW_POD": f"{workflow['metadata']['name']}-{ordinal}",
        }
        result = subprocess.run(
            container["command"] + container["args"],
            env=env,
            capture_output=True,
            text=True,
        )
        if ordinal == "invalid":
            assert result.returncode and not result.stdout
            continue
        assert result.returncode == 0, result.stderr
        args = result.stdout.splitlines()
        assert args[args.index("-c") + 1] == "11"
        assert args[args.index("-Q") + 1] == (
            "workflow_celery" if ordinal == "0" else f"workflow_celery_{ordinal}"
        )


def test_legacy_worker_auto_concurrency(tmp_path):
    opts = {"runtime": {"enabled": False}, "worker": {"concurrency": 0}}
    roles = worker_roles(render(tmp_path, opts))
    for role, item in roles.items():
        container = item["spec"]["template"]["spec"]["containers"][0]
        if role == "workflow":
            assert "-c 0 -Q" in container["args"][0]
        else:
            command = container["command"]
            assert command[command.index("-c") + 1] == "0"


def test_ocr_worker_is_optional_and_external_settings_keep_legacy_queue(tmp_path):
    """AC-03: keep the legacy consumer for opaque settings and explicit routes."""
    opts = {"runtime": {"enabled": False}}
    assert set(worker_roles(render(tmp_path, opts))) == {
        "default",
        "knowledge",
        "workflow",
    }

    def ocr_queue(config):
        docs = render(tmp_path, {**opts, "config": config})
        pod = worker_roles(docs)["ocr"]["spec"]["template"]["spec"]
        command = pod["containers"][0]["command"]
        return command[command.index("-Q") + 1]

    assert ocr_queue({"existingConfigMap": "provided"}) == "ocr_celery"
    scheduled = {
        "task": "legacy.scan",
        "schedule": 60,
        "options": {"queue": "ocr_celery"},
    }
    for celery_task in (
        {"task_routers": {"legacy.*": {"queue": "ocr_celery"}}},
        {"task_routers": {"legacy.*": "ocr_celery"}},
        {"beat_schedule": {"scan": scheduled}},
    ):
        settings = {"celery_task": celery_task}
        assert ocr_queue({"settings": settings}) == "ocr_celery"
        settings["knowledge_file_worker"] = {
            "ocr_queue_enabled": True,
            "ocr_queue": "scan_jobs",
        }
        assert ocr_queue({"settings": settings}) == "scan_jobs,ocr_celery"


@pytest.mark.parametrize(
    "params",
    [
        {"worker": {"concurrency": -1}},
        {"worker": {"roles": {"workflow": {"replicaCount": 0}}}},
        {"worker": {"roles": {"default": {"concurrency": 0}}}},
        {"worker": {"cache": {"enabled": True}}},
        {"worker": {"cache": {"existingClaim": "non-rwx"}}},
        *[
            {
                "config": {
                    "settings": {
                        "knowledge_file_worker": {
                            "ocr_queue_enabled": True,
                            "ocr_queue": q,
                        }
                    }
                }
            }
            for q in ("workflow_celery_1", "celery", "ocr,workflow_celery", "")
        ],
    ],
)
def test_invalid_worker_layout_is_rejected(tmp_path, params):
    render(tmp_path, {"runtime": {"enabled": False}, **params}, success=False)


def test_config_and_policy_updates_trigger_rollouts_without_startup_patches(
    tmp_path, values
):
    first = render(tmp_path, values)
    changed = render(
        tmp_path,
        merge(
            values,
            {
                "config": {"settings": {"database_pool": {"pool_size": 20}}},
                "runtime": {"execution": {"timeouts": {"health": 180}}},
                "gateway": {"enabled": True, "license": {"existingSecret": "license"}},
            },
        ),
    )

    def annotations(documents, suffix):
        return next(
            row["spec"]["template"]["metadata"]["annotations"]
            for row in documents
            if row["kind"] == "Deployment" and row["metadata"]["name"].endswith(suffix)
        )

    assert (
        annotations(first, "-backend")["checksum/settings"]
        != annotations(changed, "-backend")["checksum/settings"]
    )
    assert (
        annotations(first, "-backend")["checksum/runtime-policy"]
        != annotations(changed, "-backend")["checksum/runtime-policy"]
    )
    assert (
        annotations(first, "-runtime-manager")["checksum/deployment-policy"]
        != annotations(changed, "-runtime-manager")["checksum/deployment-policy"]
    )
    assert (
        annotations(first, "-frontend")["checksum/nginx"]
        != annotations(changed, "-frontend")["checksum/nginx"]
    )
    external = render(
        tmp_path,
        merge(
            values,
            {
                "config": {"existingConfigMap": "company-settings"},
                "global": {"configRevision": "rotation-2"},
            },
        ),
    )
    for suffix in ("-backend", "-runtime-manager", "-frontend"):
        assert (
            annotations(external, suffix)["deployment.bisheng.io/config-revision"]
            == "rotation-2"
        )


def test_partial_external_tls_is_rejected_before_claiming_external_ca(tmp_path, values):
    error = render(
        tmp_path,
        merge(
            values, {"global": {"credentials": {"existingCaConfigMap": "company-ca"}}}
        ),
        success=False,
    )
    assert "external TLS" in error


@pytest.mark.parametrize(
    "overrides",
    [
        {"dsh": {"enabled": False}},
        {"dsh": {"enabled": True}, "bs_client": {}},
        {"bs_client": {"enabled": False}},
        {"config": {"settings": {"dsh": {"enabled": False}}}},
        {
            "config": {
                "settings": {
                    "bs_client": {},
                    "dsh": {"enabled": False, "client_id": "old"},
                }
            }
        },
    ],
)
def test_client_defaults_and_legacy_overrides(tmp_path, values, overrides):
    baseline = render(tmp_path, values)
    docs = render(tmp_path, merge(values, overrides))
    settings = blueprint(docs)["settings"]
    assert "enabled" not in settings["bs_client"]
    assert "dsh" not in settings
    assert settings["bs_client"] == blueprint(baseline)["settings"]["bs_client"]
    assert workload_checksums(docs) == workload_checksums(baseline)


@pytest.mark.parametrize("legacy", [False, True])
def test_client_only_drops_obsolete_key_after_precedence(tmp_path, values, legacy):
    client = {
        "enabled": False,
        "trusted_proxy_hosts": ["edge.example"],
        "platform_public_url": "https://public.example",
        "access_ttl_seconds": 420,
        "nested": {"enabled": True},
    }
    inputs = (
        {"dsh": client}
        if legacy
        else {"dsh": {"client_id": "old"}, "bs_client": client}
    )
    inputs["credit_billing"] = {"enabled": legacy}
    docs = render(
        tmp_path,
        merge(values, {"bs_client": {"enabled": True}, "config": {"settings": inputs}}),
    )
    settings = blueprint(docs)["settings"]
    assert settings["bs_client"] == {k: v for k, v in client.items() if k != "enabled"}
    assert "dsh" not in settings
    assert settings["credit_billing"]["enabled"] is legacy


def test_compose_client_defaults_keep_proxies_and_no_ignored_switch():
    settings = yaml.load(
        (ROOT / "docker/bisheng/config/config.yaml").read_text(), Loader=yaml.BaseLoader
    )
    assert "enabled" not in settings["bs_client"]
    assert settings["bs_client"]["trusted_proxy_hosts"] == ["frontend", "gateway"]


def test_client_proxy_records_resolve_pods_not_service_cluster_ip(tmp_path, values):
    documents = render(tmp_path, values)
    settings = blueprint(documents)["settings"]
    peer_service = next(
        row
        for row in documents
        if row["kind"] == "Service"
        and row["metadata"]["name"].endswith("frontend-peers")
    )
    assert peer_service["spec"]["clusterIP"] == "None"
    assert peer_service["spec"]["selector"]["app.kubernetes.io/component"] == "frontend"
    assert settings["bs_client"]["trusted_proxy_hosts"][0].startswith(
        peer_service["metadata"]["name"] + "."
    )


def test_compose_default_package_sources_reach_wheels_and_npm_only_during_build():
    """覆盖 AC: AC-02, AC-03, AC-09 — deployment values drive the real policy."""
    from runtime_manager.config import Config
    from runtime_manager.egress import build_destinations, decide, runtime_destinations

    variables = dict(
        line.split("=", 1)
        for line in (ROOT / "docker/.env.example").read_text().splitlines()
        if line and not line.startswith("#") and "=" in line
    )
    config = Config(
        build_index_url=variables["BISHENG_RTM_BUILD_INDEX_URL"],
        build_npm_registry=variables["BISHENG_RTM_BUILD_NPM_REGISTRY"],
    )
    for host in ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org"]:
        assert decide(build_destinations(config), host, 443).allowed
        assert not decide(
            runtime_destinations(config, platform_api_base="https://platform.example"),
            host,
            443,
        ).allowed
    private = config.with_overrides(
        build_index_url="https://python.company.example/simple",
        build_npm_registry="https://npm.company.example",
    )
    for host in ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org"]:
        assert not decide(build_destinations(private), host, 443).allowed


def test_edge_proxy_does_not_forward_arbitrary_client_scheme(tmp_path, values):
    """覆盖 AC: AC-07 — the trusted backend peer must also sanitize its edge."""
    documents = render(tmp_path, values)
    nginx = next(
        row["data"]["default.conf"]
        for row in documents
        if row["kind"] == "ConfigMap" and "default.conf" in row.get("data", {})
    )
    assert "geo $bs_trusted_edge" in nginx
    assert 'default $scheme; "1:http" http; "1:https" https;' in nginx
    assert "map $http_host $bs_forwarded_host" in nginx
    assert "default $http_x_forwarded_proto" not in nginx
