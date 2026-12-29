"""Own-container lifecycle for Issue170; never discover or reuse an existing DB."""

import json
import os
import re
import secrets
import subprocess
import time
from dataclasses import dataclass

import pymysql

CONTEXT = "desktop-linux"
IMAGE = "sha256:7dcddc01f13bab2f15cde676d44d01f61fc9f99fe7785e86196dfc07d358ae2b"
TASK_KEY = "codex.task"
RUN_KEY = "codex.run"
OWN_KEY = "codex.test-owned"


def docker(arguments, *, env=None, timeout=30):
    try:
        result = subprocess.run(
            ["docker", "--context", CONTEXT, *arguments],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )
    except Exception:
        raise RuntimeError("n20_docker_command_failed_no_raw_error") from None
    if result.returncode:
        raise RuntimeError("n20_docker_command_rejected_no_raw_error")
    return result.stdout.strip()


@dataclass(repr=False)
class OwnedMySQL:
    allowed_ports: set
    container_id: str = ""
    port: int = 0
    password: str = ""
    username: str = "n20_test"
    database: str = "n20_170_test"

    def __repr__(self):
        return "OwnedMySQL(task=170, isolated=True, secrets_hidden=True)"

    def start(self):
        endpoint = docker(["context", "inspect", CONTEXT, "--format", "{{.Endpoints.docker.Host}}"])
        if endpoint != "npipe:////./pipe/dockerDesktopLinuxEngine":
            raise RuntimeError("n20_local_docker_context_required")
        if docker(["image", "inspect", IMAGE, "--format", "{{.Id}} {{.Os}}"]) != IMAGE + " linux":
            raise RuntimeError("n20_fixed_local_image_required")
        self.run_token = secrets.token_hex(12)
        self.name = "codex-n20-170-" + self.run_token
        self.password = secrets.token_urlsafe(32)
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper()
            in {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "COMSPEC"}
        }
        env.update(
            MYSQL_ROOT_PASSWORD=secrets.token_urlsafe(32),
            MYSQL_PASSWORD=self.password,
            MYSQL_USER=self.username,
            MYSQL_DATABASE=self.database,
        )
        arguments = [
            "run",
            "--pull=never",
            "--detach",
            "--name",
            self.name,
            "--label",
            TASK_KEY + "=170",
            "--label",
            RUN_KEY + "=" + self.run_token,
            "--label",
            OWN_KEY + "=true",
            "--publish",
            "127.0.0.1::3306",
            "--tmpfs",
            "/var/lib/mysql:rw,size=536870912",
            "--env",
            "MYSQL_ROOT_PASSWORD",
            "--env",
            "MYSQL_PASSWORD",
            "--env",
            "MYSQL_USER",
            "--env",
            "MYSQL_DATABASE",
            IMAGE,
        ]
        try:
            value = docker(arguments, env=env, timeout=40)
            if not re.fullmatch(r"[a-f0-9]{64}", value):
                raise RuntimeError("n20_created_id_invalid")
            self.container_id = value
            self.verify_owner(check_isolation=True)
            port = json.loads(
                docker(["inspect", "--format", '{{json (index .NetworkSettings.Ports "3306/tcp")}}', self.container_id])
            )
            if len(port) != 1 or port[0]["HostIp"] != "127.0.0.1":
                raise RuntimeError("n20_loopback_random_port_required")
            self.port = int(port[0]["HostPort"])
            self.allowed_ports.add(self.port)
            deadline = time.monotonic() + 75
            while time.monotonic() < deadline:
                try:
                    connection = pymysql.connect(
                        host="127.0.0.1",
                        port=self.port,
                        user=self.username,
                        password=self.password,
                        database=self.database,
                        connect_timeout=2,
                        read_timeout=2,
                        write_timeout=2,
                    )
                    connection.close()
                    print("N20 isolated MySQL ready; fixed image, own labels, loopback port, tmpfs verified")
                    return self
                except Exception:
                    # Bounded readiness only, never retry a service mutation or reflect credentials.
                    time.sleep(0.25)
            raise RuntimeError("n20_isolated_mysql_not_ready")
        except BaseException:
            if not self.container_id:
                try:
                    candidate = docker(["inspect", "--format", "{{.Id}}", self.name])
                    if re.fullmatch(r"[a-f0-9]{64}", candidate):
                        self.container_id = candidate
                except RuntimeError:
                    # No ID can be proven: never delete by name or prefix.
                    print("N20 startup returned no verifiable created ID; no unproven container deletion")
            self.cleanup()
            raise
        finally:
            env.clear()

    def verify_owner(self, *, check_isolation=False):
        if not re.fullmatch(r"[a-f0-9]{64}", self.container_id):
            raise RuntimeError("n20_cleanup_id_not_proven")
        template = "{{json .Id}}|{{json .Name}}|{{json .Image}}|{{json .Config.Labels}}|{{json .Mounts}}|{{json .HostConfig.Tmpfs}}"
        raw = docker(["inspect", "--format", template, self.container_id])
        cid, name, image, labels, mounts, tmpfs = [json.loads(part) for part in raw.split("|")]
        if (
            cid != self.container_id
            or name != "/" + self.name
            or image != IMAGE
            or labels.get(TASK_KEY) != "170"
            or labels.get(RUN_KEY) != self.run_token
            or labels.get(OWN_KEY) != "true"
        ):
            raise RuntimeError("n20_cleanup_ownership_not_proven")
        if check_isolation:
            if any(mount.get("Type") != "tmpfs" for mount in mounts) or "/var/lib/mysql" not in (tmpfs or {}):
                raise RuntimeError("n20_host_or_volume_mount_or_missing_db_tmpfs_rejected")

    def cleanup(self):
        if not self.container_id:
            return
        self.verify_owner()
        docker(["rm", "--force", self.container_id], timeout=30)
        if self.port:
            self.allowed_ports.discard(self.port)
        self.container_id = ""
        self.password = ""
        print("N20 own MySQL container removed after exact ID/image/name/task/run-label verification")
