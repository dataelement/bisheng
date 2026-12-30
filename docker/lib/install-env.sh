#!/usr/bin/env bash
# Shared deployment helpers. Only this checked-in file is sourced, never .env.

# Credentials stay outside the code tree. Tests may redefine this function.
credential_store_path() {
  printf '%s\n' /opt/bisheng/.credential-security
}

env_get() { awk -v MODE=get -v KEY="$2" -f "${SCRIPT_DIR}/lib/env.awk" "$1"; }

# Never start a legacy image with the new mounts. Select only the stock image by architecture.
ft_resolve_image() {
  local prepare_only="$1" image stock arch
  [[ -f "$ENV_FILE" ]] || { printf '%s\n' '请先准备 docker/.env' >&2; return 1; }
  image="${BISHENG_FT_IMAGE:-$(env_get "$ENV_FILE" BISHENG_FT_IMAGE)}" || return 1
  case "$image" in
    */bisheng-ft:v0.*|*/bisheng-ft:latest|*/bisheng-ft|bisheng-ft:v0.*|bisheng-ft:latest|bisheng-ft)
      printf '%s\n' 'FT 旧镜像与当前挂载不兼容。请先结束任务并备份，按 docker/README.md 更新 BISHENG_FT_IMAGE 为 v1.0.0 或 v1.0.0-arm64。' >&2
      return 1 ;;
  esac
  stock=$(env_get "$SCRIPT_DIR/.env.example" BISHENG_FT_IMAGE) || return 1
  if [[ -n ${BISHENG_FT_IMAGE:-} || ( -n $image && $image != "$stock" && $image != "${stock}-arm64" ) ]]; then
    printf '%s\n' "$image"
    return
  fi
  if [[ $prepare_only = true ]]; then
    arch=$(uname -m) || return 1
  else
    arch=$(docker info --format '{{.Architecture}}') || return 1
  fi
  case "${arch##*/}" in
    amd64|x86_64) printf '%s\n' "$stock" ;;
    arm64|aarch64) printf '%s-arm64\n' "$stock" ;;
    *) printf '%s\n' '当前架构没有默认 FT 镜像，请核对 BISHENG_FT_IMAGE' >&2; return 1 ;;
  esac
}

env_set() {
  local file="$1" key="$2" value="$3" temporary
  case "$value" in
    *$'\n'*|*$'\r'*) die "配置项不能包含换行：${key}" ;;
  esac
  temporary="$(mktemp "${file}.XXXXXX")"
  if BISHENG_ENV_VALUE="$value" awk -v MODE=set -v KEY="$key" \
      -f "${SCRIPT_DIR}/lib/env.awk" "$file" > "$temporary"; then
    chmod 600 "$temporary"
    mv "$temporary" "$file"
  else
    rm -f "$temporary"
    die "无法更新配置项：${key}"
  fi
}

# Normalize the saved list, optionally enabling or disabling one profile.
compose_profiles() {
  local profiles="$1" enabled="${2:-}" profile="${3:-}"
  awk -v profiles="$profiles" -v enabled="$enabled" -v profile="$profile" 'BEGIN {
    count = split(profiles, items, /[[:space:],]+/)
    for (i = 1; i <= count; i++) {
      item = items[i]
      if (item != "" && item != profile && !seen[item]++) result = result (result ? "," : "") item
    }
    if (enabled == "true") result = result (result ? "," : "") profile
    printf "%s", result
  }'
}
