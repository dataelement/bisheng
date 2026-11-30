#!/usr/bin/env bash
# 2.4.0 -> 2.5.0-sg：OpenFGA + 换镜像 + 两段 Alembic + create_all。
# 禁止 stamp head。禁止把 entrypoint 的 WARNING-continue 当成功。
# 重跑可幂等: 库版本已等于当前镜像 alembic head 且部门表在则跳过 Alembic。
# 完成标准不是写死的 f058。已在 f011 或它之后时，只 upgrade head，禁止再 upgrade f011。
# 不含 F006 / 工作台，下一步 31-f006-workstation.sh。
set -euo pipefail
STEP="p2.30-2.5"
# compose 路径与宿主机文件位置一律自动发现，不写死。
# 2.5 的 backend/frontend/openfga 都以压缩包 docker-compose.yml 为准, 不用脚本默认 tag.
: "${DRILL:=0}"
: "${ALEMBIC_BEFORE_DEPT:=f011_backfill_create_knowledge_web_menu}"
: "${BACKEND_CONTAINER:=bisheng-backend}"
: "${WORKER_CONTAINER:=bisheng-backend-worker}"
: "${FRONTEND_CONTAINER:=bisheng-frontend}"
: "${MYSQL_CONTAINER:=bisheng-mysql}"
: "${MYSQL_DB:=bisheng}"
: "${MILVUS_CONTAINER:=bisheng-milvus-standalone}"
: "${MILVUS_SERVICE:=milvus}"
# shellcheck disable=SC1091
source "$(cd "$(dirname "$0")/.." && pwd)/lib/common.sh"
load_env
discover_deployment
find_pack_docker
# shellcheck disable=SC1091
source "$(cd "$(dirname "$0")" && pwd)/freeze_gate.sh"
require_pack_freeze_or_external_backup

# 宿主机上这两个文件本 hop 要改，位置从容器挂载反查，
# 不按 compose 目录拼路径（现场可能设了 DOCKER_VOLUME_DIRECTORY）。
resolve_host_file "${BACKEND_CONTAINER}" CONFIG_FILE "${CONFIG_YAML_DESTS[@]}"
# entrypoint 允许没挂载（那就用镜像自带的），所以用 optional 版本。
resolve_host_file_optional "${BACKEND_CONTAINER}" ENTRYPOINT_HOST "${ENTRYPOINT_DESTS[@]}"
HOP_OVERRIDE="${COMPOSE_WORKDIR%/}/docker-compose.hop-2.5.override.yml"

# 叠加 hop override，其余 -f / -p / --project-directory 交给 compose() 统一处理。
compose_hop() {
  COMPOSE_EXTRA_FILES=("${HOP_OVERRIDE}")
  compose "$@"
  COMPOSE_EXTRA_FILES=()
}

alembic_current() {
  docker exec -e PYTHONPATH=./ -w /app "${BACKEND_CONTAINER}" \
    bash -lc 'alembic current' | awk '/^f[0-9]|^[0-9a-f]{12}/{print $1; exit}'
}

# 以当前容器镜像里的 alembic head 为准, 不写死旧版本号.
alembic_heads() {
  docker exec -e PYTHONPATH=./ -w /app "${BACKEND_CONTAINER}" \
    bash -lc 'alembic heads' | awk '/^f[0-9]|^[0-9a-f]{12}/{print $1; exit}'
}

# 0: current 已是 gate，或 gate 在它的迁移祖先里。1: 还在 gate 之前。其他: 判断失败。
revision_at_or_after() {
  docker exec -e PYTHONPATH=./ -e FUSION_REV="$1" -e FUSION_GATE="$2" -w /app "${BACKEND_CONTAINER}" \
    bash -lc 'python - <<"PY"
import os
import sys

from alembic.config import Config
from alembic.script import ScriptDirectory

current = os.environ["FUSION_REV"]
gate = os.environ["FUSION_GATE"]
script = ScriptDirectory.from_config(Config("alembic.ini"))
if current == gate:
    sys.exit(0)
try:
    chain = list(script.iterate_revisions(current, "base"))
except Exception as exc:
    print("revision %s is not in this image: %s" % (current, exc), file=sys.stderr)
    sys.exit(2)
sys.exit(0 if any(rev.revision == gate for rev in chain) else 1)
PY'
}

wait_container() {
  local name="$1" n=0
  while [[ "${n}" -lt 60 ]]; do
    if docker inspect -f '{{.State.Running}}' "${name}" 2>/dev/null | grep -q true; then
      return 0
    fi
    sleep 2
    n=$((n + 1))
  done
  die "容器未起来: ${name}"
}

wait_health() {
  local n=0
  while [[ "${n}" -lt 60 ]]; do
    if curl -sf http://127.0.0.1:7860/health >/dev/null; then
      return 0
    fi
    sleep 5
    n=$((n + 1))
  done
  die "/health 超时"
}

# milvus healthcheck 有 90s start_period, 重建后要等 healthy, 不能只看 Running.
wait_container_healthy() {
  local name="$1" n=0 st=""
  while [[ "${n}" -lt 120 ]]; do
    st="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "${name}" 2>/dev/null || true)"
    if [[ "${st}" == "healthy" ]]; then
      return 0
    fi
    if [[ "${st}" == "running" ]]; then
      return 0
    fi
    sleep 2
    n=$((n + 1))
  done
  die "容器未就绪: ${name} (${st:-unknown})"
}

# 新 compose 里 milvus 不再映射宿主机 8080, 但旧容器仍占着, OpenFGA 起不来.
# 必须按新文件 recreate; 镜像用现场正在跑的那张, 禁止去拉 Hub.
# 已经不占 8080 时不要重建 (重跑 hop 会反复打断检索).
release_host_8080_for_openfga() {
  docker inspect "${MILVUS_CONTAINER}" >/dev/null 2>&1 \
    || die "没有 ${MILVUS_CONTAINER}, 无法释放 8080"
  if ! docker inspect -f '{{json .HostConfig.PortBindings}}' "${MILVUS_CONTAINER}" | grep -q '"8080/tcp"'; then
    log "${MILVUS_CONTAINER} 未映射宿主机 8080, 跳过重建"
    return 0
  fi
  graft_running_image_to_service "${MILVUS_CONTAINER}" "${MILVUS_SERVICE}"
  log "按新 compose 重建 ${MILVUS_SERVICE}, 释放宿主机 8080 给 OpenFGA"
  compose up -d --no-deps --force-recreate "${MILVUS_SERVICE}"
  wait_container_healthy "${MILVUS_CONTAINER}"
  if docker inspect -f '{{json .HostConfig.PortBindings}}' "${MILVUS_CONTAINER}" | grep -q '"8080/tcp"'; then
    die "${MILVUS_CONTAINER} 重建后仍映射宿主机 8080"
  fi
}

ledger "${STEP}" "START" "gate=${ALEMBIC_BEFORE_DEPT}"
[[ -f "${CONFIG_FILE}" ]] || die "找不到 config.yaml: ${CONFIG_FILE}"

preflight_report
# 卷指错位置时后面的 alembic 会在一个崭新空库上一路建表成功，必须先挡住。
assert_data_dir_nonempty "${MYSQL_CONTAINER}" /var/lib/mysql

if [[ "${DRILL:-0}" != "1" ]]; then
  log "非演练机，确认 TARGET_* 已改成生产制品"
fi

column_exists knowledge auth_type || die "knowledge.auth_type 不存在，先做完 2.4 hop"
column_exists knowledgefile file_level_path || die "knowledgefile.file_level_path 不存在，先做完 2.4 hop"

log "1) 建 openfga 库"
docker exec -i "${MYSQL_CONTAINER}" sh -c \
  'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" --default-character-set=utf8mb4 -e "CREATE DATABASE IF NOT EXISTS openfga DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"'

ensure_image() {
  local img="$1"
  if docker image inspect "${img}" >/dev/null 2>&1; then
    log "本地已有 ${img}"
    return 0
  fi
  log "本地没有，pull ${img}"
  docker pull "${img}" || die "拉不到 ${img}。先 docker load D02 制品，或改脚本开头的镜像"
}

log "2) 用压缩包 docker/ 整份覆盖现场 compose / config.yaml / entrypoint / nginx"
replace_live_deploy_configs
# backend/frontend/openfga 用 YAML 里的 image. 生产每次镜像都可能不同, 禁止再写成脚本默认 tag.
TARGET_BACKEND_IMAGE="$(compose_service_image backend)"
TARGET_FRONTEND_IMAGE="$(compose_service_image frontend)"
TARGET_OPENFGA_IMAGE="$(compose_service_image openfga)"
[[ -n "${TARGET_BACKEND_IMAGE}" && "${TARGET_BACKEND_IMAGE}" != *"REPLACE"* ]] \
  || die "compose backend image 无效: ${TARGET_BACKEND_IMAGE}"
[[ -n "${TARGET_FRONTEND_IMAGE}" && "${TARGET_FRONTEND_IMAGE}" != *"REPLACE"* ]] \
  || die "compose frontend image 无效: ${TARGET_FRONTEND_IMAGE}"
[[ -n "${TARGET_OPENFGA_IMAGE}" && "${TARGET_OPENFGA_IMAGE}" != *"REPLACE"* ]] \
  || die "compose openfga image 无效: ${TARGET_OPENFGA_IMAGE}"
log "YAML backend=${TARGET_BACKEND_IMAGE}"
log "YAML frontend=${TARGET_FRONTEND_IMAGE}"
log "YAML openfga=${TARGET_OPENFGA_IMAGE}"
ensure_image "${TARGET_BACKEND_IMAGE}"
ensure_image "${TARGET_FRONTEND_IMAGE}"
ensure_image "${TARGET_OPENFGA_IMAGE}"

log "3) 停 API/worker，先起 mysql/redis/openfga"
docker stop "${FRONTEND_CONTAINER}" "${BACKEND_CONTAINER}" "${WORKER_CONTAINER}" 2>/dev/null || true
compose up -d mysql redis
wait_container "${MYSQL_CONTAINER}"
release_host_8080_for_openfga
compose up -d openfga-migrate
log "等待 openfga-migrate"
docker wait bisheng-openfga-migrate || true
compose up -d openfga
wait_container bisheng-openfga

# 以 alembic_version 为准决定跳过哪段. 已是 head 时禁止 upgrade f011 (不会回退, 旧脚本会误判失败).
# 禁止 stamp. 2.4 常无此表, 无表就走两段 Alembic, 不要当失败.
dbv="$(alembic_db_version)"
if table_exists alembic_version; then
  log "alembic_version=${dbv:-<空>}"
  [[ -n "${dbv}" ]] || die "alembic_version 表在但无行, 禁止 stamp"
else
  log "无 alembic_version 表: 按 2.4 create_all 库处理, 接着跑两段 Alembic"
  dbv=""
fi

start_hop_backend() {
  log "4) 用 sleep infinity 起 backend, 拦住 entrypoint 抢跑 alembic upgrade head"
  cat >"${HOP_OVERRIDE}" <<'YAML'
services:
  backend:
    entrypoint: ["/bin/sleep"]
    command: ["infinity"]
  backend_worker:
    entrypoint: ["/bin/sleep"]
    command: ["infinity"]
YAML
  compose_hop up -d --no-deps backend
  wait_container "${BACKEND_CONTAINER}"
}

ensure_department_tables() {
  if table_exists department && table_exists user_department; then
    log "department / user_department 已在, 跳过 create_all"
    return 0
  fi
  log "6) create_all 补 department 等表 (不要跑 init_default_data, 会查尚未迁完的 role 列)"
  docker exec -e PYTHONPATH=./ -w /app "${BACKEND_CONTAINER}" \
    bash -lc 'python - <<"PY"
import asyncio
from bisheng.core.database.tenant_filter import register_tenant_filter_events
from bisheng.core.database import get_database_connection

register_tenant_filter_events()

async def main():
    db = await get_database_connection()
    await db.create_db_and_tables()
    print("create_all ok")

asyncio.run(main())
PY'
  table_exists department || die "create_all 后仍无 department"
  table_exists user_department || die "create_all 后仍无 user_department"
  log "department / user_department 已在"
}

start_hop_backend
expected="$(alembic_heads)"
[[ -n "${expected}" ]] || die "读不到镜像 alembic heads"
log "镜像 alembic head=${expected} 当前=${dbv:-<无>}"
if [[ -n "${TARGET_ALEMBIC_HEAD:-}" && "${TARGET_ALEMBIC_HEAD}" != "${expected}" ]]; then
  log "忽略 TARGET_ALEMBIC_HEAD=${TARGET_ALEMBIC_HEAD}; 完成标准是镜像 head ${expected}"
fi

dept_ready=0
if table_exists department && table_exists user_department; then
  dept_ready=1
fi

if [[ "${dbv}" == "${expected}" && "${dept_ready}" == "1" ]]; then
  log "5-8) 已是镜像 head ${expected} 且部门表已在, 跳过两段 Alembic / create_all"
else
  past_gate=0
  if [[ -n "${dbv}" ]]; then
    if revision_at_or_after "${dbv}" "${ALEMBIC_BEFORE_DEPT}"; then
      past_gate=1
    else
      gate_rc=$?
      if [[ "${gate_rc}" != "1" ]]; then
        die "无法判断 ${dbv} 是否已过 ${ALEMBIC_BEFORE_DEPT} (exit ${gate_rc})。版本不在镜像迁移链上时禁止继续"
      fi
    fi
  fi

  if [[ "${past_gate}" == "1" ]]; then
    log "5) 当前 ${dbv} 已在 ${ALEMBIC_BEFORE_DEPT} 或之后, 跳过第一段 Alembic"
  else
    log "5) Alembic 第一段 -> ${ALEMBIC_BEFORE_DEPT}"
    docker exec -e PYTHONPATH=./ -w /app "${BACKEND_CONTAINER}" \
      bash -lc "alembic upgrade ${ALEMBIC_BEFORE_DEPT}"
    cur="$(alembic_current)"
    dbv="$(alembic_db_version)"
    log "alembic current=${cur} db=${dbv}"
    if [[ "${dbv}" != "${ALEMBIC_BEFORE_DEPT}" && "${dbv}" != "${expected}" ]]; then
      log "第一段后 current=${dbv}, 视为已过 ${ALEMBIC_BEFORE_DEPT}, 继续 create_all + upgrade head"
    fi
  fi

  ensure_department_tables

  log "7) 2.4 的 tag.business_type ENUM 装不下 tag_library, 先改成 varchar"
  if column_exists tag business_type; then
    mysql_exec "ALTER TABLE tag MODIFY business_type VARCHAR(64) NOT NULL DEFAULT 'APPLICATION'"
  fi

  dbv="$(alembic_db_version)"
  if [[ "${dbv}" == "${expected}" ]]; then
    log "8) 已是镜像 head ${expected}, 跳过第二段 Alembic"
  else
    log "8) Alembic 第二段 -> ${expected}"
    docker exec -e PYTHONPATH=./ -w /app "${BACKEND_CONTAINER}" \
      bash -lc 'alembic upgrade head'
    cur="$(alembic_current)"
    dbv="$(alembic_db_version)"
    log "alembic current=${cur} db=${dbv}"
  fi
  [[ "${dbv}" == "${expected}" ]] || die "head 不是镜像 ${expected}, 当前 ${dbv}. 禁止 stamp"
fi

log "9) 去掉 hop override，按正常入口拉起"
rm -f "${HOP_OVERRIDE}"
# 发现阶段可能把已删除的 hop override 留在 -f 列表里, 必须拿掉再 up.
_kept=()
for file in ${COMPOSE_CONFIG_FILES[@]+"${COMPOSE_CONFIG_FILES[@]}"}; do
  [[ "${file}" == "${HOP_OVERRIDE}" ]] && continue
  _kept+=("${file}")
done
COMPOSE_CONFIG_FILES=("${_kept[@]}")
unset _kept
compose up -d backend backend_worker frontend
wait_container "${BACKEND_CONTAINER}"
wait_health

restart_logs="$(docker logs --since 3m "${BACKEND_CONTAINER}" 2>&1 || docker logs --tail 200 "${BACKEND_CONTAINER}" 2>&1 || true)"
if printf '%s\n' "${restart_logs}" | grep -q "WARNING: alembic migration failed"; then
  die "正常启动仍出现 alembic WARNING，不算成功"
fi
cur="$(alembic_current)"
expected="$(alembic_heads)"
[[ -n "${expected}" ]] || die "读不到镜像 alembic heads"
[[ "${cur}" == "${expected}" ]] || die "重启后 current=${cur}, 镜像 head=${expected}"

ledger "${STEP}" "OK" "alembic=${dbv}"
log "schema 完成: ${dbv}。不要开 SG 同步。下一步："
log "  CONFIRM_F006=0 bash p2/31-f006-workstation.sh"
log "  CONFIRM_F006=1 bash p2/31-f006-workstation.sh"
