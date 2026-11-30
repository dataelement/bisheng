#!/usr/bin/env bash
# Record Compose calls; never start the application stack in this test.
set -euo pipefail
umask 077
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../docker" && pwd)"
source "${SCRIPT_DIR}/lib/install-env.sh"
TEST_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/bisheng-install-tests.XXXXXX")"
trap 'rm -rf -- "$TEST_ROOT"' EXIT
count=0
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
die() { fail "$@"; }
pass() { count=$((count + 1)); printf 'PASS: %s\n' "$*"; }
contains() { grep -Fq -- "$2" "$1" || fail "Missing expected text in $1"; }
absent() { ! grep -Fq -- "$2" "$1" || fail "Unexpected text in $1"; }
new_case() {
  CASE_ROOT="$(mktemp -d "${TEST_ROOT}/case.XXXXXX")"
  CASE_DIR="${CASE_ROOT}/docker"
  mkdir -p "$CASE_DIR" "${CASE_ROOT}/bin"
  for item in install.sh .env.example docker-compose.yml lib gateway nginx; do cp -R "${SCRIPT_DIR}/${item}" "$CASE_DIR/"; done
  printf 'fixture-license\n' > "${CASE_ROOT}/license"
  cat > "${CASE_ROOT}/bin/docker" <<'DOCKER'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\t' "$@" >> "$INSTALL_TEST_LOG"; printf '\n' >> "$INSTALL_TEST_LOG"
if [[ "$*" = 'compose version' && "${INSTALL_TEST_LEGACY:-}" = yes ]]; then exit 1; fi
if [[ "${1:-}" = login ]]; then
  IFS= read -r supplied_password
  [[ "$supplied_password" = "${INSTALL_TEST_EXPECTED_PASSWORD:-dataelem}" ]] || exit 18
  [[ "${INSTALL_TEST_FAIL:-}" != login ]] || exit 19
fi
if [[ "${INSTALL_TEST_FAIL:-}" = pull && " $* " = *' pull '* ]]; then exit 17; fi
DOCKER
  cp "${CASE_ROOT}/bin/docker" "${CASE_ROOT}/bin/docker-compose"
  cat > "${CASE_ROOT}/bin/python" <<'BLOCK'
#!/usr/bin/env bash
printf 'Python called\n' > "$INSTALL_TEST_PYTHON"
exit 99
BLOCK
  cp "${CASE_ROOT}/bin/python" "${CASE_ROOT}/bin/python3"
  chmod +x "${CASE_ROOT}/bin/"*
}
run_install() {
  : > "${CASE_ROOT}/calls"
  if PATH="${CASE_ROOT}/bin:$PATH" INSTALL_TEST_LOG="${CASE_ROOT}/calls" \
    INSTALL_TEST_PYTHON="${CASE_ROOT}/python-called" INSTALL_TEST_FAIL="${TEST_FAIL:-}" \
    INSTALL_TEST_LEGACY="${TEST_LEGACY:-}" INSTALL_TEST_EXPECTED_PASSWORD="${TEST_PASSWORD:-dataelem}" \
    INSTALL_TEST_UNAME="${TEST_UNAME:-}" \
    /bin/bash "${CASE_DIR}/install.sh" "$@" </dev/null >"${CASE_ROOT}/out" 2>"${CASE_ROOT}/err"; then result=0; else result=$?; fi
}
ok() { [[ $result = 0 ]] || { cat "${CASE_ROOT}/err" >&2; fail 'Installer failed'; }; }
failed() { [[ $result != 0 ]] || fail 'Installer should have failed'; }
gateway() { run_install --gateway --license-file "${CASE_ROOT}/license" --public-url https://example.invalid "$@"; }

new_case
run_install --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime ]] || fail 'Runtime is not enabled by default'
seen_secrets='|'
for key in BISHENG_RUNTIME_MANAGER_SECRET BISHENG_RUNTIME_CONTROL_SECRET BISHENG_RUNTIME_ENTRY_SECRET BISHENG_RUNTIME_EGRESS_SECRET BISHENG_APP_PROXY_HMAC_SECRET BISHENG_APP_OBO_SECRET BISHENG_RUNTIME_HOST_ISOLATION_SECRET; do
  value="$(env_get "${CASE_DIR}/.env" "$key")"
  [[ ${#value} = 64 ]] || fail 'Runtime secret missing'
  [[ "$seen_secrets" != *"|$value|"* ]] || fail 'Runtime identities share a secret'
  seen_secrets="${seen_secrets}${value}|"
  absent "${CASE_ROOT}/out" "$value"
done
[[ ${#seen_secrets} -gt 1 ]] || fail 'No runtime identities'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_RUNTIME_PAYLOAD_KEY)" =~ ^[A-Za-z0-9_-]{43}=$ ]] || fail 'Invalid Fernet key'
[[ "$(env_get "${CASE_DIR}/.env" MINIO_ROOT_USER)" = minioadmin ]] || fail 'Wrong MinIO user'
[[ "$(env_get "${CASE_DIR}/.env" MINIO_ROOT_PASSWORD)" = minioadmin ]] || fail 'Wrong MinIO password'
[[ "$(ls -l "${CASE_DIR}/.env" | awk '{print substr($1, 1, 10)}')" = -rw------- ]] || fail 'Unsafe .env permissions'
absent "${CASE_ROOT}/calls" $'login\t'
absent "${CASE_ROOT}/calls" $'pull\t'
absent "${CASE_ROOT}/calls" $'up\t'
pass 'Default setup enables runtime with independent secrets, preserves MinIO defaults, and does not deploy in prepare-only'

env_set "${CASE_DIR}/.env" MINIO_ROOT_PASSWORD existing-password
env_set "${CASE_DIR}/.env" BISHENG_BACKEND_IMAGE custom.example/backend:custom
printf 'CUSTOM_SETTING=preserved\n' >> "${CASE_DIR}/.env"
cp "${CASE_DIR}/.env" "${CASE_ROOT}/before"
run_install --prepare-only
ok
cmp "${CASE_DIR}/.env" "${CASE_ROOT}/before" || fail 'Existing .env changed'
pass 'Existing .env, credentials, image addresses and unknown settings remain byte-identical'

new_case
run_install
ok
awk '/^login\t/ { login = NR } /pull\t/ { pull = NR } /up\t-d\t$/ { up = NR } END { exit !(login && pull > login && up > pull) }' "${CASE_ROOT}/calls" || fail 'Default deploy is not pull then up -d'
absent "${CASE_ROOT}/calls" $'exec\t'
absent "${CASE_ROOT}/calls" $'--wait\t'
[[ ! -f "${CASE_ROOT}/python-called" ]] || fail 'Host Python called'
contains "${CASE_ROOT}/calls" $'login\tcr.dataelem.com\t--username\tdocker\t--password-stdin\t'
absent "${CASE_ROOT}/calls" $'\tdataelem\t'
absent "${CASE_ROOT}/out" dataelem
absent "${CASE_ROOT}/err" dataelem
pass 'Ordinary deployment logs in via stdin before pull and up -d, without Python'

new_case
run_install --prepare-only
ok
env_set "${CASE_DIR}/.env" CR_REGISTRY_USERNAME custom-user
env_set "${CASE_DIR}/.env" CR_REGISTRY_PASSWORD 'custom-password$literal'
TEST_PASSWORD='custom-password$literal' run_install
ok
contains "${CASE_ROOT}/calls" $'--username\tcustom-user\t--password-stdin\t'
absent "${CASE_ROOT}/calls" 'custom-password$literal'
absent "${CASE_ROOT}/out" 'custom-password$literal'
absent "${CASE_ROOT}/err" 'custom-password$literal'
pass 'Existing registry credentials override defaults without shell evaluation or argument exposure'

new_case
TEST_FAIL=login run_install
failed
absent "${CASE_ROOT}/calls" $'pull\t'
absent "${CASE_ROOT}/calls" $'up\t'
contains "${CASE_ROOT}/err" 'CR 镜像源登录失败'
pass 'Failed registry login stops before pull or service changes'

new_case
printf 'COMPOSE_PROFILES=\n' > "${CASE_DIR}/.env"
run_install
ok
contains "${CASE_ROOT}/calls" $'--username\tdocker\t--password-stdin\t'
pass 'Existing env files without registry settings use public defaults'

new_case
TEST_FAIL=pull run_install
failed
absent "${CASE_ROOT}/calls" $'up\t'
absent "${CASE_ROOT}/calls" $'build\t'
contains "${CASE_ROOT}/err" '*_IMAGE'
pass 'Missing images stop before any service changes and never build source'

new_case
run_install --gateway --public-url https://example.invalid --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" != *gateway* ]] || fail 'Gateway enabled without a file'
contains "${CASE_ROOT}/out" '跳过 Gateway'
pass 'Missing license file skips Gateway instead of accepting direct license text'

env_set "${CASE_DIR}/.env" BISHENG_GATEWAY_LICENSE cached-license-text
env_set "${CASE_DIR}/.env" COMPOSE_PROFILES gateway
run_install --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" != *gateway* ]] || fail 'Cached license bypassed file requirement'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_PRO)" = false ]] || fail 'Commercial flag remains enabled'
run_install --gateway --license-file "${CASE_ROOT}/missing-file" --prepare-only
failed
absent "${CASE_ROOT}/calls" $'up\t'
pass 'A cached license does not enable Gateway without a file; an unreadable file fails explicitly'

new_case
gateway
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,gateway ]] || fail 'Gateway profile missing'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_PRO)" = true ]] || fail 'Commercial flag missing'
for key in BISHENG_GATEWAY_HMAC_SECRET BISHENG_GATEWAY_DB_PASSWORD; do
  secret="$(env_get "${CASE_DIR}/.env" "$key")"
  [[ ${#secret} = 64 ]] || fail 'Gateway secret not independently generated'
  absent "${CASE_ROOT}/out" "$secret"
  absent "${CASE_ROOT}/err" "$secret"
done
awk '/pull\t/ { pull = NR } /up\t-d\tgateway\t$/ { gateway = NR } /up\t-d\t$/ { all = NR } END { exit !(pull && gateway > pull && all > gateway) }' "${CASE_ROOT}/calls" || fail 'Wrong Gateway start order'
absent "${CASE_ROOT}/calls" $'exec\t'
[[ ! -f "${CASE_ROOT}/python-called" ]] || fail 'Host Python called'
pass 'Gateway uses Compose dependencies for initialization and preserves independent generated credentials'

target="$(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR)"
contains "${target}/default.conf" 'proxy_pass http://gateway:8080;'
contains "${target}/websocket.conf" 'proxy_pass http://gateway:8080;'
contains "${target}/default.conf" 'proxy_pass http://minio:9000;'
contains "${target}/default.conf" 'set $bisheng_app_proxy http://app-proxy:8090;'
awk '/location \^~ \/internal\// { internal=1 } internal && /proxy_pass http:\/\/backend_server;/ { direct=1 } END { exit !direct }' "${target}/default.conf" || fail 'Internal routing changed'
cmp "${SCRIPT_DIR}/nginx/conf.d/default.conf" "${CASE_DIR}/nginx/conf.d/default.conf" || fail 'Source Nginx changed'
pass 'Gateway changes browser HTTP/WebSocket targets while preserving internal, app and MinIO routes'

secret="$(env_get "${CASE_DIR}/.env" BISHENG_GATEWAY_HMAC_SECRET)"
run_install --gateway --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_GATEWAY_HMAC_SECRET)" = "$secret" ]] || fail 'Gateway secret changed'
absent "${CASE_ROOT}/calls" $'pull\t'
pass 'Repeated Gateway configuration reuses the supplied license and credentials'

env_set "${CASE_DIR}/.env" COMPOSE_PROFILES gateway,app-runtime
run_install --no-gateway --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime ]] || fail 'Other profiles lost'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_PRO)" = false ]] || fail 'Commercial flag remains enabled'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR)" = ./nginx/conf.d ]] || fail 'Direct routing not restored'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_GATEWAY_HMAC_SECRET)" = "$secret" ]] || fail 'Gateway credentials changed'
absent "${CASE_ROOT}/calls" $'down\t'
pass 'Disabling Gateway restores direct routing without deleting data or other profiles'

new_case
run_install --ft --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,ft ]] || fail 'FT profile missing'
absent "${CASE_ROOT}/calls" $'pull\t'
absent "${CASE_ROOT}/calls" $'up\t'
env_set "${CASE_DIR}/.env" BISHENG_FT_IMAGE custom.example/ft:custom
cp "${CASE_DIR}/.env" "${CASE_ROOT}/before"
run_install --prepare-only
ok
cmp "${CASE_DIR}/.env" "${CASE_ROOT}/before" || fail 'FT settings changed on rerun'
pass 'FT opt-in persists without deploying in prepare-only or replacing custom images'

env_set "${CASE_DIR}/.env" COMPOSE_PROFILES app-runtime,ft,ft
gateway --ft --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,gateway,ft ]] || fail 'Combined profiles lost or duplicated'
run_install --no-gateway --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,ft ]] || fail 'Disabling Gateway lost FT'
gateway --no-ft --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,gateway ]] || fail 'Disabling FT lost other profiles'
absent "${CASE_ROOT}/calls" $'stop\t'
absent "${CASE_ROOT}/calls" $'down\t'
pass 'Gateway and FT switches preserve each other and app-runtime without stopping services'

new_case
printf 'COMPOSE_PROFILES=\nCUSTOM_SETTING=preserved\n' > "${CASE_DIR}/.env"
run_install --ft
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = ft ]] || fail 'Legacy env cannot opt in'
contains "${CASE_DIR}/.env" 'CUSTOM_SETTING=preserved'
contains "${CASE_ROOT}/calls" $'pull\t'
contains "${CASE_ROOT}/calls" $'up\t-d\t'
pass 'Existing env files can enable FT without replacing configuration'

new_case
TEST_LEGACY=yes run_install --prepare-only
ok
contains "${CASE_ROOT}/calls" $'config\t--quiet\t'
pass 'Both docker compose and standalone docker-compose command names are supported'

new_case
printf 'CUSTOM_SETTING=$(touch "%s")\n' "${CASE_ROOT}/must-not-exist" > "${CASE_DIR}/.env"
printf 'COMPOSE_PROFILES=\n' >> "${CASE_DIR}/.env"
run_install --prepare-only
ok
[[ ! -f "${CASE_ROOT}/must-not-exist" ]] || fail 'Dotenv executed'
for value in "quote'and\"double" 'trailing\' 'slash\and$literal${VALUE}'; do
  env_set "${CASE_DIR}/.env" ROUNDTRIP "$value"
  [[ "$(env_get "${CASE_DIR}/.env" ROUNDTRIP)" = "$value" ]] || fail 'Dotenv literal changed'
done
pass 'Dotenv content stays data and literal special characters round-trip'

prepare_offline() {
  local arch="$1"
  printf '#!/bin/bash\nexec %q "$@"\n' "$(command -v python3)" > "${CASE_ROOT}/bin/python3"
  cat > "${CASE_ROOT}/bin/uname" <<'EOF'
#!/bin/bash
if [[ "${1:-}" == -m ]]; then printf '%s\n' "${INSTALL_TEST_UNAME:-x86_64}"; exit 0; fi
exec /usr/bin/uname "$@"
EOF
  printf '#!/bin/bash\nexit 0\n' > "${CASE_ROOT}/bin/zstd"
  chmod +x "${CASE_ROOT}/bin/python3" "${CASE_ROOT}/bin/uname" "${CASE_ROOT}/bin/zstd"
  printf '{"product":"bisheng","arch":"%s","images":[{"env":"BISHENG_BACKEND_IMAGE","service":"backend","ref":"cr.dataelem.com/dataelement/bisheng-backend:v3.1.0"}]}\n' "$arch" > "${CASE_ROOT}/manifest.json"
  printf 'image-bytes\n' > "${CASE_ROOT}/images.tar.zst"
  printf 'docker-archive\n' > "${CASE_ROOT}/docker.tar.gz"
  if command -v sha256sum >/dev/null 2>&1; then
    ( cd "$CASE_ROOT" && sha256sum manifest.json images.tar.zst docker.tar.gz > SHA256SUMS )
  else
    ( cd "$CASE_ROOT" && shasum -a 256 manifest.json images.tar.zst docker.tar.gz > SHA256SUMS )
  fi
}

new_case
prepare_offline arm64
TEST_UNAME=x86_64 run_install --offline
failed
contains "${CASE_ROOT}/err" '离线包架构'
absent "${CASE_ROOT}/calls" $'load\t'
absent "${CASE_ROOT}/calls" $'config\t'
pass 'Offline install rejects a different CPU architecture before load or compose'

new_case
prepare_offline amd64
printf '0000000000000000000000000000000000000000000000000000000000000000  manifest.json\n' > "${CASE_ROOT}/SHA256SUMS"
TEST_UNAME=x86_64 run_install --offline
failed
contains "${CASE_ROOT}/err" '离线包校验失败'
absent "${CASE_ROOT}/calls" $'load\t'
absent "${CASE_ROOT}/calls" $'up\t'
pass 'Offline install stops when the bundle checksum fails'

new_case
prepare_offline amd64
TEST_UNAME=x86_64 run_install --offline
ok
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_BACKEND_IMAGE)" = cr.dataelem.com/dataelement/bisheng-backend:v3.1.0 ]] || fail 'Offline image ref was not written'
secret="$(env_get "${CASE_DIR}/.env" BISHENG_RUNTIME_MANAGER_SECRET)"
[[ ${#secret} = 64 ]] || fail 'Offline install dropped runtime secrets'
contains "${CASE_ROOT}/calls" $'load\t'
absent "${CASE_ROOT}/calls" $'login\t'
absent "${CASE_ROOT}/calls" $'pull\t'
contains "${CASE_ROOT}/calls" $'up\t-d\t'
awk '/load\t/ { load = NR } /config\t/ { config = NR } /up\t-d\t$/ { up = NR } END { exit !(load && config > load && up > config) }' "${CASE_ROOT}/calls" || fail 'Offline order is not load, config, up'
cp "${CASE_DIR}/.env" "${CASE_ROOT}/before"
run_install --offline
ok
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_RUNTIME_MANAGER_SECRET)" = "$secret" ]] || fail 'Repeated offline install rotated a secret'
cmp "${CASE_DIR}/.env" "${CASE_ROOT}/before" || fail 'Repeated offline install rewrote .env'
pass 'Offline install loads tags, skips login and pull, and keeps secrets on retry'

new_case
prepare_offline amd64
python3 - "${CASE_ROOT}/manifest.json" <<'PY'
import json, sys
path = sys.argv[1]
with open(path) as handle:
    manifest = json.load(handle)
manifest['files'] = [{'name': 'images.tar.gz'}, {'name': 'docker.tar.gz'}]
with open(path, 'w') as handle:
    json.dump(manifest, handle)
PY
gzip -c "${CASE_ROOT}/images.tar.zst" > "${CASE_ROOT}/images.tar.gz"
rm "${CASE_ROOT}/images.tar.zst"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$CASE_ROOT" && sha256sum manifest.json images.tar.gz docker.tar.gz > SHA256SUMS)
else
  (cd "$CASE_ROOT" && shasum -a 256 manifest.json images.tar.gz docker.tar.gz > SHA256SUMS)
fi
printf '#!/bin/sh\necho "zstd must not be called" >&2\nexit 99\n' > "${CASE_ROOT}/bin/zstd"
TEST_UNAME=x86_64 run_install --offline
ok
contains "${CASE_ROOT}/calls" $'load\t'
absent "${CASE_ROOT}/calls" $'pull\t'
pass 'Gzip offline packages load without calling zstd'

new_case
TEST_UNAME=x86_64 run_install --offline --gateway --license-file "${CASE_ROOT}/license" --public-url https://example.invalid
failed
contains "${CASE_ROOT}/err" 'gateway'
absent "${CASE_ROOT}/calls" $'load\t'
pass 'Offline install refuses gateway because that image is not in the bundle'

new_case
printf 'COMPOSE_PROFILES=app-runtime,ft\n' > "${CASE_DIR}/.env"
TEST_UNAME=x86_64 run_install --offline
failed
contains "${CASE_ROOT}/err" 'ft'
absent "${CASE_ROOT}/calls" $'load\t'
pass 'Offline install refuses an existing ft profile'

printf '\n%s installer checks passed.\n' "$count"
