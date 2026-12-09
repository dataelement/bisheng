"""Gateway install regression: real credential preparation, doubled Docker boundary."""

import contextlib
import io
import json
import os
import subprocess
from pathlib import Path
from unittest import mock

import pytest
import yaml

from bisheng.core.config.credential_loader import load_config
from test.deploy.test_credential_one_command import install as install
from test.deploy.test_credential_one_command import saved_env

ROOT = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize(
    "version,expired,expected", [(None, False, "starting"), ("pro", False, "ready"), (None, True, "invalid")]
)
def test_gateway_license_probe_distinguishes_initializing_valid_and_invalid(version, expired, expected):
    text = (ROOT / "docker/lib/gateway-install.sh").read_text()
    probe = text.split("python -c '\n", 1)[1].split("\n' 2>/dev/null", 1)[0]
    payload = {"status_code": 200, "data": {"version": version, "expired": expired}}
    output = io.StringIO()
    with mock.patch("urllib.request.build_opener") as build, contextlib.redirect_stdout(output):
        build.return_value.open.return_value = io.BytesIO(json.dumps(payload).encode())
        exec(compile(probe, "gateway-license-probe", "exec"), {})
    assert output.getvalue().strip() == expected


def test_gateway_fresh_install_and_retry_preserve_identities_and_credentials(install):
    root, _env, run, calls, values = install
    license_file = root / "license.txt"
    license_file.write_text("fixture-license")
    result = run("--gateway", "--license-file", str(license_file), "--public-url", "https://platform.example:3001/")
    assert result.returncode == 0, result.stderr
    env = saved_env(root)
    assert env["COMPOSE_PROFILES"] == "app-runtime,gateway"
    assert env["BISHENG_PRO"] == "true"
    assert env["BISHENG_PUBLIC_URL"] == "https://platform.example:3001"
    assert env["BISHENG_GATEWAY_LICENSE_FILE"] == str(license_file)
    for name in ("BISHENG_GATEWAY_HMAC_SECRET", "BISHENG_GATEWAY_DB_PASSWORD"):
        assert len(env[name]) == 64
        assert env[name] not in result.stdout + result.stderr + json.dumps(calls())
    bundle = Path(env["BISHENG_CREDENTIALS_DIR"])
    gateway = yaml.safe_load((bundle / "gateway-application.yml").read_text())
    assert gateway["spring"]["data"]["redis"]["password"] == values["redis"]["_expected"]
    assert gateway["spring"]["datasource"]["password"] == "${GATEWAY_DATABASE_PASSWORD}"
    assert gateway["bisheng"]["gateway-hmac-secret"] == "${BISHENG_GATEWAY_HMAC_SECRET}"
    document = load_config(bundle / "config.yaml", environ=env)
    assert document.sources[("sso_sync", "gateway_hmac_secret")] == "BISHENG_GATEWAY_HMAC_SECRET"
    assert document.data["sso_sync"]["gateway_hmac_secret"] == env["BISHENG_GATEWAY_HMAC_SECRET"]
    nginx = Path(env["BISHENG_NGINX_CONF_DIR"])
    assert "proxy_pass http://gateway:8080;" in (nginx / "default.conf").read_text()
    assert "proxy_pass http://gateway:8080;" in (nginx / "websocket.conf").read_text()
    assert "proxy_pass http://backend_server;" in (nginx / "default.conf").read_text()
    snapshot = {p: p.read_bytes() for p in bundle.rglob("*") if p.is_file()}
    env_snapshot = (root / "docker/.env").read_bytes()
    result = run()
    assert result.returncode == 0, result.stderr
    assert (root / "docker/.env").read_bytes() == env_snapshot
    assert all(p.read_bytes() == content for p, content in snapshot.items())
    assert sum("prepare" in command for command in calls()) == 1
    starts = [c for c in calls() if "up" in c]
    assert sum(c[-3:] == ["--no-deps", "--force-recreate", "frontend"] for c in starts) == 2
    assert next(i for i, c in enumerate(starts) if c[-1:] == ["gateway"]) < next(
        i for i, c in enumerate(starts) if c[-2:] == ["up", "-d"]
    )


def test_gateway_can_be_enabled_after_plain_install_and_disabled_without_rotation(install):
    root, _env, run, calls, _values = install
    result = run()
    assert result.returncode == 0, result.stderr
    initial = saved_env(root)
    bundle = Path(initial["BISHENG_CREDENTIALS_DIR"])
    initial_config = (bundle / "config.yaml").read_bytes()
    license_file = root / "license.txt"
    license_file.write_text("fixture-license")
    result = run("--gateway", "--license-file", str(license_file), "--public-url", "http://192.0.2.10:3001")
    assert result.returncode == 0, result.stderr
    enabled = saved_env(root)
    assert enabled["BISHENG_CREDENTIAL_REVISION"] == initial["BISHENG_CREDENTIAL_REVISION"]
    assert (bundle / "config.yaml").read_bytes() == initial_config
    assert enabled["BISHENG_PRO"] == "true"
    result = run("--no-gateway")
    assert result.returncode == 0, result.stderr
    disabled = saved_env(root)
    assert disabled["COMPOSE_PROFILES"] == "app-runtime"
    assert disabled["BISHENG_PRO"] == "false"
    assert disabled["BISHENG_GATEWAY_HMAC_SECRET"] == enabled["BISHENG_GATEWAY_HMAC_SECRET"]
    assert disabled["BISHENG_GATEWAY_DB_PASSWORD"] == enabled["BISHENG_GATEWAY_DB_PASSWORD"]
    assert not any(c[0] in ("stop", "rm") and "gateway" in c for c in calls())


@pytest.mark.parametrize("failure", ["missing", "empty", "invalid-url"])
def test_gateway_input_errors_stop_before_password_preparation_or_service_changes(install, failure):
    root, _env, run, calls, _values = install
    license_file = root / "license.txt"
    if failure != "missing":
        license_file.write_text("" if failure == "empty" else "fixture-license")
    public_url = "https://platform.example/path" if failure == "invalid-url" else "http://192.0.2.10:3001"
    result = run("--gateway", "--license-file", str(license_file), "--public-url", public_url)
    assert result.returncode != 0
    assert not any("prepare" in c or "up" in c or "pull" in c for c in calls())
    assert not saved_env(root).get("BISHENG_GATEWAY_HMAC_SECRET")


def test_gateway_invalid_license_is_not_reported_as_success_and_preserves_credentials(install):
    root, env, run, calls, _values = install
    license_file = root / "license.txt"
    license_file.write_text("fixture-license")
    env["GATEWAY_LICENSE_RESULT"] = "invalid"
    result = run("--gateway", "--license-file", str(license_file), "--public-url", "http://192.0.2.10:3001")
    assert result.returncode != 0
    assert "Gateway 许可校验未通过" in result.stderr
    assert "此次部署脚本执行成功" not in result.stdout
    before = saved_env(root)
    env["GATEWAY_LICENSE_RESULT"] = "ready"
    result = run()
    assert result.returncode == 0, result.stderr
    after = saved_env(root)
    assert after["BISHENG_CREDENTIAL_REVISION"] == before["BISHENG_CREDENTIAL_REVISION"]
    assert after["BISHENG_GATEWAY_DB_PASSWORD"] == before["BISHENG_GATEWAY_DB_PASSWORD"]
    assert sum("prepare" in c for c in calls()) == 1


def test_gateway_missing_local_image_stops_without_network_or_service_changes(install):
    root, env, run, calls, _values = install
    file = root / "docker/.env"
    file.write_text(file.read_text().replace("BISHENG_IMAGE_PULL_POLICY=always", "BISHENG_IMAGE_PULL_POLICY=never"))
    license_file = root / "license.txt"
    license_file.write_text("fixture-license")
    env["MISSING_GATEWAY"] = "1"
    result = run("--gateway", "--license-file", str(license_file), "--public-url", "http://192.0.2.10:3001")
    assert result.returncode != 0
    assert "配套镜像不可用" in result.stderr
    assert not any("up" in c or c[0] in ("pull", "login") for c in calls())


def test_gateway_database_init_failure_stops_before_frontend_and_retries_saved_identity(install):
    root, env, run, calls, _values = install
    license_file = root / "license.txt"
    license_file.write_text("fixture-license")
    env["FAIL_GATEWAY_INIT"] = "1"
    result = run("--gateway", "--license-file", str(license_file), "--public-url", "http://192.0.2.10:3001")
    assert result.returncode != 0
    assert not any(c[-2:] == ["up", "-d"] or ("up" in c and "frontend" in c) for c in calls())
    before = saved_env(root)
    env.pop("FAIL_GATEWAY_INIT")
    result = run()
    assert result.returncode == 0, result.stderr
    assert saved_env(root)["BISHENG_GATEWAY_DB_PASSWORD"] == before["BISHENG_GATEWAY_DB_PASSWORD"]
    assert sum("prepare" in c for c in calls()) == 1


def test_gateway_deployment_does_not_enable_unsupported_consumer_password_rotation(install):
    root, env, run, calls, values = install
    license_file = root / "license.txt"
    license_file.write_text("fixture-license")
    result = run("--gateway", "--license-file", str(license_file), "--public-url", "http://192.0.2.10:3001")
    assert result.returncode == 0, result.stderr
    inputs = Path(values["mysql"]["password_file"]).parent / "inputs.yaml"
    with (root / "docker/.env").open("a") as handle:
        handle.write("\nBISHENG_CREDENTIAL_ROTATION_INPUTS_FILE=" + str(inputs) + "\n")
    env["BISHENG_ALLOW_CREDENTIAL_ROTATION"] = "yes"
    result = run()
    assert result.returncode != 0
    assert "尚未接入 Gateway 消费者恢复" in result.stderr
    assert not any(c[0] == "stop" or ("rotation" in c and "step" in c) for c in calls())


@pytest.mark.parametrize("password", ["fixture-strong-password", "quote'and\"slash\\dollar$%"])
def test_gateway_database_initializer_uses_protected_mysql_credentials_and_checks_existing_account(tmp_path, password):
    script = ROOT / "docker/gateway/init.sh"
    schema = tmp_path / "schema.sql"
    schema.write_text("CREATE DATABASE IF NOT EXISTS bisheng_gateway;\n")
    root_client = tmp_path / "mysql-client.cnf"
    root_client.write_text('[client]\nuser=root\npassword="fixture-root-password"\n')
    root_client.chmod(0o600)
    copy = tmp_path / "init.sh"
    copy.write_text(
        script.read_text()
        .replace("/schema.sql", str(schema))
        .replace("/run/secrets/mysql-client.cnf", str(root_client))
    )
    binary = tmp_path / "bin"
    binary.mkdir()
    log = tmp_path / "calls.jsonl"
    mysql = binary / "mysql"
    mysql.write_text("""#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
a=sys.argv[1:]
client=Path(a[0].split('=',1)[1])
assert a[0].startswith('--defaults-extra-file=')
assert client.stat().st_mode & 0o077 == 0
row={'args':a,'sql':'' if '--execute=SELECT 1' in a else sys.stdin.read()}
if '--execute=SELECT 1' in a:
    expected=os.environ['GATEWAY_DATABASE_PASSWORD'].replace('\\\\','\\\\\\\\').replace('"','\\\\"')
    assert 'password="'+expected+'"' in client.read_text()
with open(os.environ['MYSQL_LOG'],'a') as f:f.write(json.dumps(row)+'\\n')
if '--execute=SELECT 1' in a and os.getenv('FAIL_BUSINESS_LOGIN'):sys.exit(1)
""")
    mysql.chmod(0o700)
    env = dict(
        os.environ,
        PATH=str(binary) + os.pathsep + os.environ["PATH"],
        MYSQL_LOG=str(log),
        GATEWAY_DATABASE_PASSWORD=password,
    )
    result = subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(calls) == 3
    assert all(c["args"][0] == "--defaults-extra-file=" + str(root_client) for c in calls[:2])
    assert "CREATE USER IF NOT EXISTS" in calls[1]["sql"]
    assert "ALTER USER" not in calls[1]["sql"]
    assert password not in result.stdout + result.stderr + json.dumps([c["args"] for c in calls])
    assert "NO_BACKSLASH_ESCAPES" in " ".join(calls[1]["args"])
    assert not Path(calls[2]["args"][0].partition("=")[2]).exists()
    result = subprocess.run(["bash", str(copy)], env=dict(env, FAIL_BUSINESS_LOGIN="1"), capture_output=True, text=True)
    assert result.returncode != 0
