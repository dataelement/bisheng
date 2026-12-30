#!/usr/bin/env bash
# Optional Gateway setup shared by online and offline installation.
gateway_prepare() {
  local license key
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
}

gateway_prepare_nginx() {
  local activation=$1 volume candidate current target rendered
  [[ -n $GATEWAY_CHOICE ]] || return 0
  volume=$(env_get "$activation" DOCKER_VOLUME_DIRECTORY); volume=${volume:-.}
  if [[ $GATEWAY_CHOICE = false ]]; then
    env_set "$activation" BISHENG_NGINX_CONF_DIR "${volume%/}/nginx/conf.d"
    return
  fi
  case "$volume" in /*) ;; *) volume="$SCRIPT_DIR/$volume" ;; esac
  [[ -f $volume/nginx/conf.d/default.conf ]] \
    || die '缺少 Gateway 所需的 Nginx 基础配置'
  mkdir -p "$SCRIPT_DIR/.generated/nginx"
  candidate=$(mktemp -d "$SCRIPT_DIR/.generated/nginx/gateway.XXXXXX")
  cp -R "$volume/nginx/conf.d/." "$candidate/"
  # Replace the copy, never write through a site's symlink to the original.
  rendered=$(mktemp "$candidate/.rendered.XXXXXX")
  # Older templates use a separate root-only fine-tuning location.
  # Only public API locations may change upstream. Keep internal calls direct.
  if ! awk '
    $1 == "location" {
      if (api) exit 1
      api = index($3, "^(/workspace)?/api") == 1 || index($3, "^/api/v1/finetune/") == 1
      if (!api && index($0, "/api/v1/finetune/")) exit 1
      if ($3 == "^(/workspace)?/api(/|$)") generic = 1
    }
    api && $1 == "proxy_pass" {
      if ($2 != "http://backend_server;" && $2 != "http://gateway:8080;") exit 1
      sub(/http:\/\/backend_server;/, "http://gateway:8080;")
      api = 0
    }
    { print }
    END { if (api || !generic) exit 1 }
  ' "$volume/nginx/conf.d/default.conf" > "$rendered"; then
    rm -rf -- "$candidate"
    die '无法识别 default.conf 的公开 API 转发，请对照本版模板合并自定义规则，未切换 Nginx 目录'
  fi
  mv "$rendered" "$candidate/default.conf"
  # Legacy installations can still supply a local secondary server.
  if [[ -f $volume/nginx/conf.d/websocket.conf ]]; then
    printf '检测到旧 websocket.conf，将保留自定义入口。请核对 8443 调用方并迁至 3001。\n' >&2
    rendered=$(mktemp "$candidate/.rendered.XXXXXX")
    sed 's|proxy_pass http://backend:7860;|proxy_pass http://gateway:8080;|g' \
      "$volume/nginx/conf.d/websocket.conf" > "$rendered"
    mv "$rendered" "$candidate/websocket.conf"
  fi
  current=$(env_get "$activation" BISHENG_NGINX_CONF_DIR)
  target=$candidate
  # Keep an unchanged mount path stable; changed routes recreate frontend via Compose.
  if [[ $current = "$SCRIPT_DIR/.generated/nginx/gateway."* && -d $current ]] \
      && diff -qr "$current" "$candidate" >/dev/null; then
    target=$current
    rm -rf -- "$candidate"
  fi
  env_set "$activation" BISHENG_NGINX_CONF_DIR "$target"
}

gateway_prepare_routes() {
  local activation=$1 candidate current
  [[ $GATEWAY_CHOICE == true ]] || return 0
  # Existing deployments reuse the checked bundle. Render a Spring routes-only
  # override with the installed backend image, without copying the Redis password.
  candidate=$(mktemp "$credential_store/gateway-routes.XXXXXX")
  if ! docker run --rm -i --pull=never --network none --read-only --ulimit core=0:0 \
      --user "$(id -u):$(id -g)" \
      --mount "type=bind,source=$BUNDLE/gateway-application.yml,target=/current.yml,readonly" \
      --mount "type=bind,source=$SCRIPT_DIR/gateway/config/application.yml,target=/template.yml,readonly" \
      --entrypoint python "$image" -I -B - /current.yml /template.yml \
      < "$SCRIPT_DIR/gateway/upgrade-routes.py" > "$candidate"; then
    rm -f -- "$candidate"
    die 'Gateway 路由合并失败，请核对现用规则与本版微调上传路由，未修改现用凭据包'
  fi
  current=$(env_get "$activation" BISHENG_GATEWAY_ROUTES_FILE)
  if [[ ! -s $candidate ]]; then
    rm -f -- "$candidate"
    if [[ -n $current ]]; then env_set "$activation" BISHENG_GATEWAY_ROUTES_FILE ''; fi
  elif [[ $current == "$credential_store/gateway-routes."* && -f $current ]] && cmp -s "$candidate" "$current"; then
    rm -f -- "$candidate"
  else
    chgrp "$secret_gid" "$candidate"
    chmod 640 "$candidate"
    env_set "$activation" BISHENG_GATEWAY_ROUTES_FILE "$candidate"
  fi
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
  gateway_wait_ready
  # Switch public routes only after Gateway is ready. Refresh cached upstreams too.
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
