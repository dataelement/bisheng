#!/usr/bin/env bash
# Optional Gateway setup shared by online and offline installation.
gateway_prepare() {
  local license key volume candidate current target
  LICENSE_FILE="${LICENSE_FILE:-$(env_get "$ENV_FILE" BISHENG_GATEWAY_LICENSE_FILE)}"
  if [[ -z $LICENSE_FILE && -t 0 ]]; then
    IFS= read -r -p 'Gateway license 文件路径：' LICENSE_FILE || die 'Gateway 配置已取消'
  fi
  [[ -n $LICENSE_FILE && -f $LICENSE_FILE && -r $LICENSE_FILE ]] || die 'Gateway 需要可读的 --license-file'
  LICENSE_FILE="$(cd "$(dirname "$LICENSE_FILE")" && pwd)/$(basename "$LICENSE_FILE")"
  license=$(cat "$LICENSE_FILE")
  [[ $license =~ [^[:space:]] ]] || die 'Gateway license 文件不能为空'
  PUBLIC_URL="${PUBLIC_URL:-$(env_get "$ENV_FILE" BISHENG_PUBLIC_URL)}"
  if [[ -z $PUBLIC_URL && -t 0 ]]; then
    IFS= read -r -p '平台对外地址（如 http://服务器IP:3001）：' PUBLIC_URL || die 'Gateway 配置已取消'
  fi
  [[ $PUBLIC_URL =~ ^https?://[^/?#@[:space:]]+/?$ ]] || die '请填写不带路径的平台 http(s) 地址'
  # Validate user input before generating or changing deployment identities.
  env_set "$ENV_FILE" BISHENG_GATEWAY_LICENSE "$license"
  env_set "$ENV_FILE" BISHENG_GATEWAY_LICENSE_FILE "$LICENSE_FILE"
  env_set "$ENV_FILE" BISHENG_PUBLIC_URL "${PUBLIC_URL%/}"
  for key in BISHENG_GATEWAY_HMAC_SECRET BISHENG_GATEWAY_DB_PASSWORD; do
    if [[ -z $(env_get "$ENV_FILE" "$key") ]]; then
      env_set "$ENV_FILE" "$key" "$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
    fi
  done
  volume=$(env_get "$ENV_FILE" DOCKER_VOLUME_DIRECTORY); volume=${volume:-.}
  case "$volume" in /*) ;; *) volume="$SCRIPT_DIR/$volume" ;; esac
  [[ -f $volume/nginx/conf.d/default.conf && -f $volume/nginx/conf.d/websocket.conf ]] \
    || die '缺少 Gateway 所需的 Nginx 基础配置'
  mkdir -p "$SCRIPT_DIR/.generated/nginx"
  candidate=$(mktemp -d "$SCRIPT_DIR/.generated/nginx/gateway.XXXXXX")
  cp -R "$volume/nginx/conf.d/." "$candidate/"
  awk '
    /^[[:space:]]*location[[:space:]]/ { api = index($0, "^(/workspace)?/api") > 0 }
    api { sub(/proxy_pass http:\/\/backend_server;/, "proxy_pass http://gateway:8080;") }
    { print }
  ' "$volume/nginx/conf.d/default.conf" > "$candidate/default.conf"
  sed 's|proxy_pass http://backend:7860;|proxy_pass http://gateway:8080;|g' \
    "$volume/nginx/conf.d/websocket.conf" > "$candidate/websocket.conf"
  current=$(env_get "$ENV_FILE" BISHENG_NGINX_CONF_DIR)
  target=$candidate
  # Keep an unchanged mount path stable; changed routes recreate frontend via Compose.
  if [[ $current = "$SCRIPT_DIR/.generated/nginx/gateway."* && -d $current ]] \
      && diff -qr "$current" "$candidate" >/dev/null; then
    target=$current
    rm -rf -- "$candidate"
  fi
  env_set "$ENV_FILE" BISHENG_NGINX_CONF_DIR "$target"
}

gateway_start() {
  [[ $GATEWAY_CHOICE == true ]] || return 0
  if [[ ${1:-} == preserve-native ]]; then
    # Adoption must not recreate existing middleware with new mount definitions.
    compose run --rm --no-deps gateway-db-init
    compose up -d --no-deps gateway
  else
    compose up -d gateway
  fi
  # install.sh recreates backend; reload nginx's cached upstream addresses too.
  compose up -d --no-deps --force-recreate frontend
}

gateway_wait_ready() {
  [[ $GATEWAY_CHOICE == true ]] || return 0
  local backend attempt result
  backend=$(compose ps --all -q backend) || die '无法确认 Gateway 授权探针的后端容器'
  [[ -n $backend && $backend != *$'\n'* ]] || die '后端容器归属不唯一，无法检查 Gateway'
  for attempt in {1..30}; do
    result=$(docker exec "$backend" python -c '
import json, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open("http://gateway:8080/api/license/status", timeout=3) as response:
    payload = json.load(response)
data = payload.get("data") or {}
if payload.get("status_code") == 200 and data.get("expired") is False and data.get("version") in ("pro", "trial"):
    print("ready")
elif data.get("expired") is True:
    print("invalid")
else:
    print("starting")
' 2>/dev/null) || result=starting
    case "$result" in
      ready) return 0 ;;
      invalid) die 'Gateway 许可校验未通过，请检查 license 与 Gateway 日志；现用配置已保留' ;;
    esac
    sleep 2
  done
  die 'Gateway 授权接口启动等待超时，请检查 gateway 日志；现用配置已保留'
}
