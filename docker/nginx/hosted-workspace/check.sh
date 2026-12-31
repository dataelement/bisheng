#!/usr/bin/env bash
# No published ports or external network. Requires a local nginx image with curl.
set -euo pipefail
dir=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -f "$tmp/fullchain.pem" "$tmp/privkey.pem"; rmdir "$tmp"' EXIT
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=portal.test \
    -keyout "$tmp/privkey.pem" -out "$tmp/fullchain.pem" 2>/dev/null
docker run --rm -i --network none --pull never --entrypoint sh \
    -e BISHENG_WORKSPACE_HOST=portal.test -e 'NGINX_ENVSUBST_FILTER=^BISHENG_WORKSPACE_HOST$' \
    -v "$dir/default.conf.template:/etc/nginx/templates/default.conf.template:ro" \
    -v "$dir/../conf.d/default.conf:/tmp/frontend.conf:ro" \
    -v "$tmp:/etc/nginx/workspace-tls:ro" "${BISHENG_WORKSPACE_NGINX_IMAGE:-nginx:1.28.0-alpine}" -eu <<'CONTAINER'
/docker-entrypoint.d/20-envsubst-on-templates.sh
nginx -t
cd /etc/nginx/conf.d
# Only replace upstream addresses. Keep both listeners and the original frontend routes.
sed 's/backend:7860/127.0.0.1:7860/g;s/minio:9000/127.0.0.1:9000/g' /tmp/frontend.conf > frontend.conf
sed -i 's/app-proxy:8090/127.0.0.1:8090/g' frontend.conf default.conf
cat > echo.conf <<'ECHO'
server {
    listen 127.0.0.1:8090;
    add_header Content-Security-Policy "default-src 'self'";
    return 200 "$http_host|$http_x_bisheng_workspace_port|$http_x_forwarded_proto|$http_upgrade|$http_connection|$request_uri";
}
ECHO
nginx -t
nginx
check() {
    expected=$1
    shift
    result=$(curl -ksS --max-time 5 --path-as-is --http1.1 \
        --resolve portal.test:443:127.0.0.1 --resolve portal.test:8443:127.0.0.1 \
        -H 'X-Bisheng-Workspace-Port: 9443' -H 'X_Bisheng_Workspace_Port: 9443' \
        -D /tmp/headers -o /tmp/body -w '%{http_code}' "$@")
    if [ "$result" != "$expected" ]; then
        echo "Expected $expected, got $result for $*" >&2
        exit 1
    fi
}
origin=https://portal.test
apps=$origin:8443
check 200 "$origin/workspace/hosted-workspace.json"
grep -Fi 'Content-Type: application/json' /tmp/headers
grep -Fi 'Cache-Control: no-store' /tmp/headers
test "$(cat /tmp/body)" = '{"port":8443}'
check 405 -X POST "$origin/workspace/hosted-workspace.json"
check 200 "$apps/apps/demo-1/ws?x=1" -H 'Upgrade: websocket' -H 'Connection: Upgrade'
test "$(cat /tmp/body)" = 'portal.test:8443|8443|https|websocket|upgrade|/apps/demo-1/ws?x=1'
grep -Fi "Content-Security-Policy: default-src 'self'" /tmp/headers
grep -Fi "frame-ancestors 'self' https://portal.test; worker-src 'none'" /tmp/headers
check 200 "$origin/apps/demo/"
test "$(cat /tmp/body)" = 'portal.test||https||close|/apps/demo/'
grep -Fi "frame-ancestors 'none'" /tmp/headers
check 200 "$origin/apps/demo/inner" -H 'Sec-Fetch-Site: same-origin'
grep -Fi "frame-ancestors 'self'" /tmp/headers
grep -Fi "Vary: Sec-Fetch-Site" /tmp/headers
check 200 "$origin/apps/demo/inner" -H 'Sec-Fetch-Site: same-site'
grep -Fi "frame-ancestors 'none'" /tmp/headers
check 200 "$origin/apps/preview/ticket/"
if grep -qi 'frame-ancestors' /tmp/headers; then exit 1; fi
check 200 "$origin/apps/demo/../preview/ticket/"
grep -Fi "frame-ancestors 'none'" /tmp/headers
check 200 http://127.0.0.1:3001/apps/demo/
test "$(cat /tmp/body)" = '127.0.0.1||http||close|/apps/demo/'
for path in / /api/test /workspace/hosted-workspace.json /apps/ /apps/preview/ticket/ /apps/%70review/ticket/ /apps/demo/../preview/ticket/ /apps/.bad/; do
    check 404 "$apps$path"
done
check 421 "$apps/apps/demo/" -H 'Host: other.test:8443'
check 403 "$apps/apps/demo/sw.js" -H 'Service-Worker: script'
echo "PASS hosted workspace gateway"
CONTAINER
