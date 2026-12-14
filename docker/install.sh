#!/usr/bin/env bash
# Copy the template, configure optional services, then let Compose deploy.
set +x
set -euo pipefail
umask 077
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/.env"
source "${SCRIPT_DIR}/lib/install-env.sh"
source "${SCRIPT_DIR}/lib/sandbox-security.sh"
source "${SCRIPT_DIR}/lib/credential-install.sh"
source "${SCRIPT_DIR}/lib/credential-migrate.sh"
source "${SCRIPT_DIR}/lib/credential-rotate.sh"
source "${SCRIPT_DIR}/lib/credential-runtime.sh"
source "${SCRIPT_DIR}/lib/credential-sealed-migrate.sh"
source "${SCRIPT_DIR}/lib/credential-es-migrate.sh"
source "${SCRIPT_DIR}/lib/gateway-install.sh"
die() { printf '此次部署脚本执行失败：%s\n' "$*" >&2; exit 1; }
deploy_succeed() {
  [[ -z ${1:-} ]] || printf '%s\n' "$1"
  printf '此次部署脚本执行成功。\n'
  exit 0
}
trap 'printf "此次部署脚本执行失败：命令未成功完成（退出码 %s）。\n" "$?" >&2' ERR

offline_load() {
  local root manifest arch host list key ref archive
  root="$(cd "${SCRIPT_DIR}/.." && pwd)"
  manifest="${root}/manifest.json"
  [[ -f "$manifest" ]] || die "找不到离线清单：${manifest}"
  command -v python3 >/dev/null 2>&1 || die "离线安装需要 python3 来读取 manifest.json"
  arch="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["arch"])' "$manifest")"
  host="$(uname -m)"
  case "$host" in
    x86_64) [[ "$arch" == amd64 ]] || die "离线包架构是 ${arch}，本机是 ${host}，需要 amd64 包" ;;
    aarch64) [[ "$arch" == arm64 ]] || die "离线包架构是 ${arch}，本机是 ${host}，需要 arm64 包" ;;
    *) die "无法识别的本机架构：${host}" ;;
  esac
  if command -v sha256sum >/dev/null 2>&1; then
    ( cd "$root" && sha256sum -c SHA256SUMS ) || die "离线包校验失败，尚未启动服务"
  elif command -v shasum >/dev/null 2>&1; then
    ( cd "$root" && shasum -a 256 -c SHA256SUMS ) || die "离线包校验失败，尚未启动服务"
  else
    die "离线安装需要 sha256sum"
  fi
  archive="$(python3 - "$manifest" <<'PY'
import json, sys
manifest = json.load(open(sys.argv[1], encoding="utf-8"))
files = manifest.get("files")
if files is None:
    print("images.tar.zst")  # legacy manifests
else:
    archives = [item["name"] for item in files if item["name"] in
                ("images.tar.gz", "images.tar.zst", "images/all-images.tar")]
    if len(archives) != 1:
        raise SystemExit("清单必须包含唯一的镜像归档")
    print(archives[0])
PY
)" || die "镜像归档清单无效"
  case "$archive" in
    images.tar.gz) gzip -dc "${root}/${archive}" | docker load || die "镜像导入失败" ;;
    images.tar.zst)
      command -v zstd >/dev/null 2>&1 || die "旧格式离线包需要 zstd"
      zstd -dc "${root}/${archive}" | docker load || die "镜像导入失败" ;;
    images/all-images.tar) docker load -i "${root}/${archive}" || die "镜像导入失败" ;;
  esac
  list="$(mktemp)"
  python3 - "$manifest" > "$list" <<'PY'
import json, sys
manifest = json.load(open(sys.argv[1], encoding="utf-8"))
images = manifest.get("images") or []
if not images:
    raise SystemExit("清单里没有镜像")
for image in images:
    env_name = image.get("env") or ""
    ref = image.get("ref") or ""
    if (not env_name) or (not ref) or ("\n" in env_name + ref) or ("\t" in env_name + ref):
        raise SystemExit("清单镜像项缺少 env 或 ref")
    sys.stdout.write("%s\t%s\n" % (env_name, ref))
PY
  while IFS=$'\t' read -r key ref; do
    [[ -n "$key" && -n "$ref" ]] || die "清单镜像项不完整"
    env_set "$ENV_FILE" "$key" "$ref"
  done < "$list"
  rm -f "$list"
}

credential_generated_labels=(); credential_generated_values=()
BUNDLE=""; KEY_FILE=""; REVISION=""
credential_key_explicit=false
GATEWAY_CHOICE=""; FT_CHOICE=""; LICENSE_FILE=""; PUBLIC_URL=""; PREPARE_ONLY=false; OFFLINE=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --bundle|--key-file|--revision)
      [[ $# -ge 2 ]] || die '凭据路径参数缺失'
      case "$1" in --bundle) BUNDLE=$2 ;; --key-file) KEY_FILE=$2; credential_key_explicit=true ;; --revision) REVISION=$2 ;; esac
      shift 2 ;;
    --gateway) GATEWAY_CHOICE=true; shift ;;
    --no-gateway) GATEWAY_CHOICE=false; shift ;;
    --ft) FT_CHOICE=true; shift ;;
    --no-ft) FT_CHOICE=false; shift ;;
    --prepare-only) PREPARE_ONLY=true; shift ;;
    --offline) OFFLINE=true; shift ;;
    --license-file|--public-url)
      [[ $# -ge 2 && -n "$2" ]] || die "$1 需要参数"
      if [[ "$1" = --license-file ]]; then LICENSE_FILE="$2"; else PUBLIC_URL="$2"; fi
      shift 2 ;;
    -h|--help)
      printf '%s\n' '用法：bash docker/install.sh [--gateway | --no-gateway] [--ft | --no-ft] [--offline] [--prepare-only]' \
        '首次正式安装按提示手填密码，标有“直接回车随机生成”的组件可留空；重新部署逐项选择是否改密，回车保留。首次无参数部署不启用 Gateway 和 FT。' \
        '--offline 从上级 manifest.json 校验并导入基础镜像，复用凭据检查，不登录或拉取镜像。' \
        'FT 需要 NVIDIA GPU 和 NVIDIA Container Toolkit；--no-ft 不停止已运行容器。' \
        'Gateway 必须提供 license 文件路径：--license-file <文件> --public-url <平台地址>'
      exit 0 ;;
    *) die "未知参数：$1" ;;
  esac
done
if docker compose version >/dev/null 2>&1; then COMPOSE=(docker compose);
elif command -v docker-compose >/dev/null 2>&1; then COMPOSE=(docker-compose);
else die "请安装 Docker Compose（推荐 V2，也支持 docker-compose 命令入口）"; fi
if [[ $PREPARE_ONLY != true ]] && ! docker info --format '{{.ServerVersion}}' >/dev/null 2>&1; then
  die '当前账号无法访问Docker服务；请确认服务已启动并由管理员一次性授予Docker访问权限，再执行原命令'
fi
if [[ $PREPARE_ONLY != true ]]; then
  docker_mode=$(docker info --format '{{range .SecurityOptions}}{{if eq . "name=rootless"}}rootless{{end}}{{end}}') || die '无法核实Docker权限模式，未准备新凭据'
  [[ $docker_mode != rootless ]] || die '当前rootless Docker的密钥映射尚未通过验收；未准备新凭据或修改账号，请使用已验证的标准Docker环境'
fi
# Host-owned runner egress is recommended. Missing policy must not block install;
# create the dedicated network so compose can attach runners without isolation.
if [[ $PREPARE_ONLY != true ]]; then
  if ! RUNNER_INTERNAL_CIDRS="${RUNNER_INTERNAL_CIDRS:-none}" \
      bash "${SCRIPT_DIR}/lib/runner-egress.sh" verify; then
    printf '%s\n' \
      '警告：沙箱 runner 宿主机出口策略未通过校验，安装继续；代码执行内网隔离可能未生效。' \
      '生产环境请由 root 审阅后执行：' \
      "  RUNNER_INTERNAL_CIDRS='none或已审阅CIDR' bash docker/lib/runner-egress.sh apply" \
      '  bash docker/lib/runner-egress.sh verify' \
      >&2
    if ! docker network inspect bisheng-runner >/dev/null 2>&1; then
      docker network create --driver bridge --subnet 172.30.166.0/24 \
        --opt com.docker.network.bridge.name=br-bsrunner bisheng-runner >/dev/null \
        || die '无法创建沙箱专用网络 bisheng-runner；未启动服务'
    fi
  fi
fi
# An existing .env is never replaced or merged automatically.
[[ -f "$ENV_FILE" ]] || cp "${SCRIPT_DIR}/.env.example" "$ENV_FILE"
chmod 600 "$ENV_FILE"
if [[ "$OFFLINE" == true ]]; then
  [[ "$FT_CHOICE" != true ]] || die '基础离线包不含 ft 镜像'
  case ",$(env_get "$ENV_FILE" COMPOSE_PROFILES)," in
    *,ft,*) die '基础离线包不含 ft 镜像，请先移除对应 profile' ;;
  esac
  if [[ $PREPARE_ONLY != true ]]; then offline_load; fi
  env_set "$ENV_FILE" BISHENG_IMAGE_PULL_POLICY never
fi
sandbox_initialize_token
compose() {
  if [[ $OFFLINE == true && ${1:-} == up ]]; then
    shift
    "${COMPOSE[@]}" --env-file "$ENV_FILE" -f "${SCRIPT_DIR}/docker-compose.yml" up --pull never --no-build "$@"
  elif [[ $OFFLINE == true && ${1:-} == run ]]; then
    shift
    "${COMPOSE[@]}" --env-file "$ENV_FILE" -f "${SCRIPT_DIR}/docker-compose.yml" run --pull never "$@"
  else
    "${COMPOSE[@]}" --env-file "$ENV_FILE" -f "${SCRIPT_DIR}/docker-compose.yml" "$@"
  fi
}
credential_initialize_store
profiles="$(env_get "$ENV_FILE" COMPOSE_PROFILES)"
if [[ -n "$LICENSE_FILE" ]]; then
  [[ "$GATEWAY_CHOICE" != false ]] || die "--license-file 不能与 --no-gateway 同时使用"
  GATEWAY_CHOICE=true
fi
if [[ -z "$GATEWAY_CHOICE" ]]; then
  case ",$profiles," in *,gateway,*) GATEWAY_CHOICE=true ;; esac
fi
if [[ "$GATEWAY_CHOICE" = true ]]; then
  gateway_prepare
  if [[ $OFFLINE == true && $PREPARE_ONLY != true ]]; then
    docker image inspect "$(env_get "$ENV_FILE" BISHENG_GATEWAY_IMAGE)" >/dev/null 2>&1 \
      || die 'Gateway 离线镜像不存在，请通过 deploy.sh install --gateway 导入交付组件'
  fi
elif [[ -n "$LICENSE_FILE" || -n "$PUBLIC_URL" ]]; then
  die 'Gateway 参数需要 --gateway'
fi
if [[ -n "$GATEWAY_CHOICE" ]]; then
  env_set "$ENV_FILE" COMPOSE_PROFILES "$(set_gateway_profile "$profiles" "$GATEWAY_CHOICE")"
  env_set "$ENV_FILE" BISHENG_PRO "$GATEWAY_CHOICE"
  if [[ "$GATEWAY_CHOICE" = false ]]; then
    volume="$(env_get "$ENV_FILE" DOCKER_VOLUME_DIRECTORY)"; volume="${volume:-.}"
    env_set "$ENV_FILE" BISHENG_NGINX_CONF_DIR "${volume%/}/nginx/conf.d"
  fi
fi
if [[ -n "$FT_CHOICE" ]]; then
  profiles="$(env_get "$ENV_FILE" COMPOSE_PROFILES)"
  env_set "$ENV_FILE" COMPOSE_PROFILES "$(set_optional_profile "$profiles" "$FT_CHOICE" ft)"
fi
# Runtime identities are installation-specific and stable across retries/upgrades.
case ",$(env_get "$ENV_FILE" COMPOSE_PROFILES)," in
  *,app-runtime,*)
    for key in BISHENG_RUNTIME_MANAGER_SECRET BISHENG_RUNTIME_CONTROL_SECRET BISHENG_RUNTIME_ENTRY_SECRET BISHENG_RUNTIME_EGRESS_SECRET BISHENG_APP_PROXY_HMAC_SECRET BISHENG_APP_OBO_SECRET; do
      if [[ -z "$(env_get "$ENV_FILE" "$key")" ]]; then
        env_set "$ENV_FILE" "$key" "$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
      fi
    done
    if [[ -z "$(env_get "$ENV_FILE" BISHENG_RUNTIME_PAYLOAD_KEY)" ]]; then
      env_set "$ENV_FILE" BISHENG_RUNTIME_PAYLOAD_KEY "$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\r\n')"
    fi
    ;;
esac
# Credential preparation requires every !env binding of the shipped config to
# exist in .env. An .env from an older release can lack newer keys; add those
# empty, the same as .env.example (values above are kept). Topology keys that
# must be objects/URLs get compose defaults — empty BS_ELASTICSEARCH_SSL_VERIFY
# becomes "" and prepare fails with "elasticsearch.ssl_verify: invalid object".
while IFS= read -r key; do
  if grep -qE "^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=" "$ENV_FILE"; then
    continue
  fi
  case "$key" in
    BS_ELASTICSEARCH_URL) value=http://elasticsearch:9200 ;;
    BS_ELASTICSEARCH_SSL_VERIFY) value='{}' ;;
    BS_MILVUS_CONNECTION_ARGS) value='{"host":"milvus","port":"19530","user":"","password":"","secure":false}' ;;
    BS_MILVUS_IS_PARTITION) value=true ;;
    BS_MILVUS_PARTITION_SUFFIX) value=1 ;;
    BS_MINIO_SCHEMA|BS_MINIO_CERT_CHECK) value=false ;;
    BS_MINIO_ENDPOINT|BS_MINIO_SHAREPOINT) value=minio:9000 ;;
    *) value='' ;;
  esac
  env_set "$ENV_FILE" "$key" "$value"
done < <(grep -vE '^[[:space:]]*#' "${SCRIPT_DIR}/bisheng/config/config.yaml" \
  | grep -oE '!env \$\{[A-Za-z_][A-Za-z0-9_]*\}' | sed -E 's/^!env \$\{(.*)\}$/\1/' | sort -u)
# Existing advanced path options stay compatible; normal deployment needs none.
BUNDLE=${BUNDLE:-$(env_get "$ENV_FILE" BISHENG_CREDENTIALS_DIR)}
KEY_FILE=${KEY_FILE:-$(env_get "$ENV_FILE" BISHENG_SECRET_KEYS_FILE)}
REVISION=${REVISION:-$(env_get "$ENV_FILE" BISHENG_CREDENTIAL_REVISION)}
volume=$(env_get "$ENV_FILE" DOCKER_VOLUME_DIRECTORY); volume=${volume:-.}
case "$volume" in /*) ;; *) volume="$SCRIPT_DIR/$volume" ;; esac
volume=$(cd "$volume" && pwd)
# Preserve the original prepare-only contract: no image/password requirement,
# no network or service changes. Placeholders validate Compose structure only.
if [[ $PREPARE_ONLY = true && -z $BUNDLE ]]; then
  rest_tls=$(env_get "$ENV_FILE" BISHENG_ES_REST_TLS); rest_tls=${rest_tls:-false}
  skip_transport_tls=$(env_get "$ENV_FILE" BISHENG_ES_SKIP_TRANSPORT_TLS); skip_transport_tls=${skip_transport_tls:-yes}
  pending="$(credential_store_path)/pending"
  mkdir -p "$pending" || die '无法准备 Compose 结构检查目录'
  # Compose stats env_file during config. This placeholder is not a credential.
  if [[ ! -f $pending/openfga.env ]]; then
    printf 'OPENFGA_DATASTORE_ENGINE=mysql\nOPENFGA_DATASTORE_URI=mysql://placeholder\n' > "$pending/openfga.env"
  fi
  BISHENG_CREDENTIALS_DIR="$pending" \
  BISHENG_SECRET_KEYS_FILE="$(credential_store_path)/pending-keys.json" \
  BISHENG_CREDENTIAL_REVISION=00000000000000000000000000000000 \
  BISHENG_SECRET_FILE_GID="$(id -g)" \
  BISHENG_ES_REST_TLS="$rest_tls" \
  BISHENG_ES_SKIP_TRANSPORT_TLS="$skip_transport_tls" \
  compose config --quiet
  deploy_succeed '部署参数已准备；正式运行原命令时将自动引导密码并检查凭据，尚未启动服务。'
fi
image=$(env_get "$ENV_FILE" BISHENG_BACKEND_IMAGE)
image=${image:-$(env_get "$SCRIPT_DIR/.env.example" BISHENG_BACKEND_IMAGE)}
if [[ $PREPARE_ONLY = true ]]; then
  [[ $BUNDLE = /* && -d $BUNDLE && $KEY_FILE = /* && -f $KEY_FILE ]] || die '预检查需要可读的现用配置包和配套密钥'
  credential_tool check --bundle "$BUNDLE" --key-file "$KEY_FILE" --env-file "$ENV_FILE" \
    || die '预检查失败，现有配置和账号未修改'
  BISHENG_CREDENTIALS_DIR="$BUNDLE" BISHENG_SECRET_KEYS_FILE="$KEY_FILE" \
    BISHENG_CREDENTIAL_REVISION="${REVISION:-$(credential_revision "$BUNDLE")}" \
    BISHENG_SECRET_FILE_GID="$(id -g)" \
    BISHENG_ES_REST_TLS=false BISHENG_ES_SKIP_TRANSPORT_TLS=yes compose config --quiet
  deploy_succeed '现用配置与Compose预检查通过，未准备新密码、调整密钥权限或启动服务。'
fi
if [[ "$PREPARE_ONLY" != true ]]; then
  credential_image_pull_policy=$(env_get "$ENV_FILE" BISHENG_IMAGE_PULL_POLICY)
  credential_image_pull_policy=${credential_image_pull_policy:-always}
  case "$credential_image_pull_policy" in always|missing|never) ;; *) die '镜像拉取策略仅支持always、missing或never' ;; esac
  credential_pull_image "$image" || die '后端工具镜像不可用；尚未启动服务'
  while ! credential_tool --help >/dev/null 2>&1 || [[ $(credential_tool artifact capabilities 2>/dev/null) != plaintext-native-v1 ]]; do
    [[ -t 0 ]] || die '当前后端镜像不支持凭据安装工具；请使用本版本配套镜像，或在交互终端重新执行原命令按提示选择镜像'
    IFS= read -r -p '当前后端镜像不支持凭据工具，请输入本版本配套后端镜像地址：' image || die '镜像选择已取消'
    [[ -n $image ]] || die '镜像地址不能为空，现有数据未改变'
    credential_pull_image "$image" || die '配套后端镜像不可用，现有数据未改变'
  done
  env_set "$ENV_FILE" BISHENG_BACKEND_IMAGE "$image"
  credential_runtime_prepare
fi
# Option C placeholders for legacy ES helper argv (ignored by plaintext apply_runtime).
credential_runtime_binary="${credential_runtime_binary:-}"
credential_role_key_dir="${credential_role_key_dir:-}"
for setting in BISHENG_ES_REST_TLS BISHENG_ES_SKIP_TRANSPORT_TLS; do
  if [[ -z "$(env_get "$ENV_FILE" "$setting")" ]]; then
    # These only render the standard chart; adoption never recreates native ES.
    case "$setting" in BISHENG_ES_REST_TLS) value=false ;; *) value=yes ;; esac
    env_set "$ENV_FILE" "$setting" "$value"
  fi
done
credential_setup
if [[ $GATEWAY_CHOICE == true ]]; then
  [[ -r $BUNDLE/gateway-application.yml ]] || die '现用凭据包缺少 Gateway 配置，请使用本版本配套配置包'
fi
# Native daemons drop root privileges. Only the explicitly mounted bundle
# files get group-read; key file stays private. The host directory remains 0700.
# Choose a dedicated deployment group on shared hosts.
secret_gid=$(env_get "$ENV_FILE" BISHENG_SECRET_FILE_GID)
secret_gid=${secret_gid:-$(id -g)}
[[ $secret_gid =~ ^[0-9]+$ ]] || die 'BISHENG_SECRET_FILE_GID 必须是数字'
credential_runtime_permissions
credential_sealed_environment_cleanup
credential_es_defer_rotation=false
if [[ $PREPARE_ONLY != true ]]; then
  if [[ -n ${credential_sealed_migration_session:-} ]] && [[ $(credential_sealed_migration_tool migrate-info --session-dir "$credential_sealed_migration_session" --field es-mode) != none ]]; then
    credential_es_defer_rotation=true
    printf '本次先完成ES认证与凭据迁移，再继续逐项选择其他组件是否改密。\n'
  else credential_rotation_select; fi
fi
find "$BUNDLE" -maxdepth 1 -type f -exec chgrp "$secret_gid" {} + -exec chmod 640 {} +
if [[ -d $BUNDLE/es-config ]]; then find "$BUNDLE/es-config" -type f -exec chgrp "$secret_gid" {} + -exec chmod 640 {} +; fi
if [[ -d $BUNDLE/milvus-config ]]; then find "$BUNDLE/milvus-config" -type f -exec chgrp "$secret_gid" {} + -exec chmod 640 {} +; fi
# Commit the paired paths and revision together. An interruption must not leave
# a new bundle pointing at the previous key or revision in the active .env.
activation="$credential_store/activation.env.tmp"
cp "$ENV_FILE" "$activation"
env_set "$activation" BISHENG_SECRET_FILE_GID "$secret_gid"
env_set "$activation" BISHENG_CREDENTIALS_DIR "$BUNDLE"
env_set "$activation" BISHENG_SECRET_KEYS_FILE "$KEY_FILE"
env_set "$activation" BISHENG_CREDENTIAL_REVISION "$REVISION"
es_security=$(credential_tool artifact info --bundle "$BUNDLE" --field es-security --key-file "$KEY_FILE") || die '无法核实ES认证模式'
env_set "$activation" BISHENG_ES_SECURITY_ENABLED "$es_security"
mv "$activation" "$ENV_FILE"
compose config --quiet
if [[ "$PREPARE_ONLY" = true ]]; then deploy_succeed '配置已生成并通过 Compose 校验。'; fi
# Pull first so missing images stop deployment before existing services change.
if [[ $credential_image_pull_policy = always ]]; then
  credential_registry_login
  compose pull || die '镜像拉取失败，尚未修改账号'
else
  image_list=$(compose config --images) || die '镜像清单读取失败'
  [[ -n $image_list ]] || die '镜像清单为空，未启动服务'
  while IFS= read -r native_image; do
    [[ -z $native_image ]] || credential_pull_image "$native_image" || die '配套镜像不可用，未修改账号'
  done <<< "$image_list"
fi
case ",$(env_get "$ENV_FILE" COMPOSE_PROFILES)," in
  *,app-runtime,*)
    runtime_platform=$(docker info --format '{{.OSType}}/{{.Architecture}}') || die '无法读取运行节点架构'
    case "$runtime_platform" in
      linux/aarch64|linux/arm64) runtime_platform=linux/arm64 ;;
      linux/x86_64|linux/amd64) runtime_platform=linux/amd64 ;;
      *) die 'Vibe 仅支持 Linux amd64/arm64 节点' ;;
    esac
    runtime_registry=$(env_get "$ENV_FILE" BISHENG_RUNTIME_CATALOG_REGISTRY)
    runtime_registry=${runtime_registry:-cr}
    runtime_images=$(docker run --rm --network none --read-only --cap-drop ALL -e "BISHENG_RUNTIME_CATALOG_REGISTRY=$runtime_registry" --entrypoint python "$image" \
      -m bisheng.app_runtime.domain.schemas.runtime_catalog --images-for-platform "$runtime_platform") \
      || die '配套后端镜像缺少有效的内置 Vibe 环境'
    [[ -n "$runtime_images" ]] || die '内置 Vibe 镜像清单为空'
    while read -r runtime_reference runtime_identity; do
      [[ -n "$runtime_reference" && -n "$runtime_identity" ]] || die '内置 Vibe 镜像清单格式错误'
      if ! docker image inspect "$runtime_identity" >/dev/null 2>&1; then
        credential_pull_image "$runtime_reference" || die "Vibe 镜像缺失：$runtime_reference"
      fi
      [[ $(docker image inspect --format '{{.Id}}' "$runtime_identity") == "$runtime_identity" ]] \
        || die 'Vibe 镜像内容与发行环境不匹配'
    done <<< "$runtime_images"
    ;;
esac
credential_sealed_migration_run
if [[ $credential_es_defer_rotation = true ]]; then credential_rotation_select; fi
if [[ -n ${credential_rotation_manifest:-}${credential_rotation_session:-} ]]; then
  [[ $GATEWAY_CHOICE != true ]] \
    || die 'Gateway 模式的自动中间件改密尚未接入 Gateway 消费者恢复；本次未修改账号，请保留现用密码部署'
  if [[ $credential_adopt = true ]]; then credential_migrate_database; fi
  credential_rotation_run || die '改密编排没有完成，保留计划后重试原命令'
  credential_lock_release
  deploy_succeed '选中密码已更新并验证；未选组件保持原配置。'
fi
if [[ ${credential_sealed_migration_completed:-false} = true ]]; then
  credential_lock_release
  deploy_succeed '加密文件迁移与服务恢复已完成，密码保持不变；后续继续执行原部署命令。'
fi
if [[ $credential_adopt = true || ${credential_preserve_native:-false} = true ]]; then
  if [[ $credential_adopt = true ]]; then credential_migrate_database; fi
  # All native identities and their original mounts stay unchanged during key
  # adoption. Recreating them with fresh authentication would be a password change.
  compose up -d --no-deps --force-recreate backend backend_worker
  gateway_start preserve-native
  compose up -d --no-deps frontend
  credential_wait_apps
  gateway_wait_ready
  credential_lock_release
  deploy_succeed '密钥外置迁移与应用启动已执行，原密码/认证状态保留；请验证组织同步、沙箱及业务，待治理密码不表示已完成改密。'
fi
# Existing volumes retain their real credentials. Changing initialization files
# does not rotate accounts; the read-only new-connection check must pass first.
credential_online_enforce=true
if [[ -f $BUNDLE/deployment-policy.json ]]; then credential_online_enforce=''; fi
credential_start_native
compose up -d --no-deps --force-recreate backend backend_worker
gateway_start
compose up -d
credential_wait_apps
gateway_wait_ready
credential_show_generated
credential_lock_release
deploy_succeed '已执行启动；部署凭据已保存，后续继续使用原命令即可。请使用 Compose ps / logs 确认业务就绪。'
