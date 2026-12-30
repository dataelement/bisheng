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
no_pulls() { ! grep -Eq '(^|[[:space:]])pull([[:space:]]|$)' "$1" || fail 'Unexpected image pull'; }
new_case() {
  CASE_ROOT="$(mktemp -d "${TEST_ROOT}/case.XXXXXX")"
  CASE_DIR="${CASE_ROOT}/docker"
  mkdir -p "$CASE_DIR" "${CASE_ROOT}/bin"
  for item in install.sh credentials.sh .env.example docker-compose.yml lib gateway nginx; do cp -R "${SCRIPT_DIR}/${item}" "$CASE_DIR/"; done
  # Command-boundary fixture has no application topology bindings.
  mkdir -p "$CASE_DIR/bisheng/config"
  printf '# fixture topology\n' > "$CASE_DIR/bisheng/config/config.yaml"
  printf 'fixture-license\n' > "${CASE_ROOT}/license"
  cat > "${CASE_ROOT}/bin/docker" <<'DOCKER'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\t' "$@" >> "$INSTALL_TEST_LOG"; printf '\n' >> "$INSTALL_TEST_LOG"
if [[ "$*" = 'compose version' && "${INSTALL_TEST_LEGACY:-}" = yes ]]; then exit 1; fi
if [[ "${1:-}" = container ]]; then exit 1; fi
if [[ "${1:-}" = compose && "${2:-}" = --env-file && -n ${INSTALL_TEST_PROFILES:-} ]]; then
  [[ ${COMPOSE_PROFILES:-} = "$INSTALL_TEST_PROFILES" ]] || exit 16
fi
if [[ -n ${INSTALL_TEST_ORIGINAL_DIR:-} ]]; then
  if [[ $* = 'ps -aq '* && $* = *'service=backend' ]]; then printf 'old-backend\n'; exit 0; fi
  if [[ $* = 'inspect --format '*working_dir*' old-backend' ]]; then printf '%s\n' "$INSTALL_TEST_ORIGINAL_DIR"; exit 0; fi
fi
if [[ "$*" = 'info --format {{.Architecture}}' ]]; then printf '%s\n' "${INSTALL_TEST_ARCH:-x86_64}"; exit 0; fi
if [[ " $* " = *' pull ft_server '* ]]; then printf 'FT image %s\n' "${BISHENG_FT_IMAGE:-}" >> "$INSTALL_TEST_LOG"; fi
if [[ "${1:-}" = info ]]; then printf 'linux/amd64\n'; exit 0; fi
if [[ "$*" = *'--images-for-platform'* ]]; then
  printf 'fixture.local/vibe@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n'
  exit 0
fi
if [[ "${1:-}" = image && "$*" = *'{{.Id}}'* ]]; then
  printf 'sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n'
  exit 0
fi
if [[ " $* " = *' config --images '* ]]; then printf 'fixture.local/loaded-image:test\n'; fi
if [[ "${1:-}" = inspect ]]; then printf 'healthy\n'; fi
# Direct `docker ps` means no running stack. Compose `ps` is the readiness probe,
# which must see one container or the installer waits until timeout.
if [[ "${1:-}" = compose && " $* " = *' ps '* ]]; then printf 'fixture-container\n'; fi
if [[ "${1:-}" = exec ]]; then
  if [[ "$*" = *'/api/license/status'* ]]; then printf 'ready\n'; else printf 'java\n'; fi
fi
if [[ "$*" = *'artifact publish'* ]]; then
  bundle=''; destination=''; previous=''
  for arg in "$@"; do
    [[ $previous = --bundle ]] && bundle=$arg
    [[ $previous = --destination ]] && destination=$arg
    previous=$arg
  done
  if [[ -n $bundle && -n $destination && -d $bundle ]]; then
    mkdir -p "$destination"
    cp -R "$bundle"/. "$destination"/
  fi
fi
if [[ "$*" = *'artifact capabilities'* ]]; then
  printf 'plaintext-native-v1\n'
elif [[ "$*" = *'--field version'* ]]; then
  printf '2\n'
elif [[ "$*" = *'es-info'* ]]; then
  printf 'configured\n'
fi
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
  # The copied installer still defines the fixed credential root. Command-boundary
  # cases must not create or lock that directory on the machine running the test.
  cat >> "${CASE_DIR}/lib/install-env.sh" <<EOF
credential_store_path() { printf '%s\n' '${CASE_ROOT}/credential-store'; }
EOF
  # Real verify needs Linux root, iptables, and a reviewed host CIDR list.
  # Record the mandatory call, then let the command-boundary checks continue.
  cat > "${CASE_DIR}/lib/runner-egress.sh" <<'EOF'
#!/usr/bin/env bash
printf 'egress\t%s\n' "${1:-}" >> "${INSTALL_TEST_LOG:-/dev/null}"
[[ "${1:-}" == verify ]]
EOF
}
# Registry/Gateway contract fixtures start from saved deployment metadata.
# Real no-argument bootstrap and crypto are covered by test_credential_one_command.py.
saved_credentials() {
  [[ -f "${CASE_DIR}/.env" ]] || cp "${CASE_DIR}/.env.example" "${CASE_DIR}/.env"
  mkdir -p "${CASE_ROOT}/bundle"
  printf '{"version": 1, "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}\n' > "${CASE_ROOT}/bundle/manifest.json"
  cp "${CASE_DIR}/gateway/config/application.yml" "${CASE_ROOT}/bundle/gateway-application.yml"
  printf '{}\n' > "${CASE_ROOT}/keys.json"
  env_set "${CASE_DIR}/.env" BISHENG_CREDENTIALS_DIR "${CASE_ROOT}/bundle"
  env_set "${CASE_DIR}/.env" BISHENG_SECRET_KEYS_FILE "${CASE_ROOT}/keys.json"
  env_set "${CASE_DIR}/.env" BISHENG_CREDENTIAL_REVISION aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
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
for key in BISHENG_RUNTIME_MANAGER_SECRET BISHENG_RUNTIME_CONTROL_SECRET BISHENG_RUNTIME_ENTRY_SECRET BISHENG_RUNTIME_EGRESS_SECRET BISHENG_APP_PROXY_HMAC_SECRET BISHENG_APP_OBO_SECRET SANDBOX_TOKEN; do
  value="$(env_get "${CASE_DIR}/.env" "$key")"
  [[ ${#value} = 64 ]] || fail 'Runtime secret missing'
  [[ "$seen_secrets" != *"|$value|"* ]] || fail 'Runtime identities share a secret'
  seen_secrets="${seen_secrets}${value}|"
  absent "${CASE_ROOT}/out" "$value"
done
[[ ${#seen_secrets} -gt 1 ]] || fail 'No runtime identities'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_RUNTIME_PAYLOAD_KEY)" =~ ^[A-Za-z0-9_-]{43}=$ ]] || fail 'Invalid Fernet key'
# Only the generated runtime identities and sandbox token may differ from the template.
runtime_keys='^(BISHENG_RUNTIME_MANAGER_SECRET|BISHENG_RUNTIME_CONTROL_SECRET|BISHENG_RUNTIME_ENTRY_SECRET|BISHENG_RUNTIME_EGRESS_SECRET|BISHENG_APP_PROXY_HMAC_SECRET|BISHENG_APP_OBO_SECRET|BISHENG_RUNTIME_PAYLOAD_KEY|SANDBOX_TOKEN)='
cmp <(grep -Ev "$runtime_keys" "${SCRIPT_DIR}/.env.example") <(grep -Ev "$runtime_keys" "${CASE_DIR}/.env") || fail 'Default configuration was rewritten'
[[ -z "$(env_get "${CASE_DIR}/.env" BISHENG_SECRET_KEYS_FILE)" ]] || fail 'Structural check persisted a key path'
absent "${CASE_DIR}/.env" 'MINIO_ROOT_PASSWORD='
[[ "$(ls -l "${CASE_DIR}/.env" | awk '{print substr($1, 1, 10)}')" = -rw------- ]] || fail 'Unsafe .env permissions'
absent "${CASE_ROOT}/calls" $'login\t'
no_pulls "${CASE_ROOT}/calls"
absent "${CASE_ROOT}/calls" $'up\t'
absent "${CASE_ROOT}/calls" $'egress\tverify'
pass 'Prepare-only enables runtime with independent secrets, otherwise keeps the template, persists no credential placeholders, and starts nothing'

env_set "${CASE_DIR}/.env" MINIO_ROOT_PASSWORD existing-password
env_set "${CASE_DIR}/.env" BISHENG_BACKEND_IMAGE custom.example/backend:custom
printf 'CUSTOM_SETTING=preserved\n' >> "${CASE_DIR}/.env"
cp "${CASE_DIR}/.env" "${CASE_ROOT}/before"
run_install --prepare-only
ok
cmp "${CASE_DIR}/.env" "${CASE_ROOT}/before" || fail 'Existing .env changed'
pass 'Existing .env, credentials, image addresses and unknown settings remain byte-identical'

new_case
saved_credentials
run_install
ok
awk '/^egress\tverify$/ { egress = NR } /^login\t/ { login = NR } /pull\t/ { pull = NR } /up\t-d\t$/ { up = NR } END { exit !(egress && login > egress && pull > login && up > pull) }' "${CASE_ROOT}/calls" || fail 'Default deploy is not verified egress, then pull, then up -d'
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
saved_credentials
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
no_pulls "${CASE_ROOT}/calls"
absent "${CASE_ROOT}/calls" $'up\t'
contains "${CASE_ROOT}/err" 'CR镜像源登录失败'
pass 'Failed registry login stops before pull or service changes'

new_case
printf 'COMPOSE_PROFILES=\n' > "${CASE_DIR}/.env"
saved_credentials
run_install
ok
contains "${CASE_ROOT}/calls" $'--username\tdocker\t--password-stdin\t'
pass 'Existing env files without registry settings use public defaults'

new_case
saved_credentials
TEST_FAIL=pull run_install
failed
absent "${CASE_ROOT}/calls" $'up\t'
absent "${CASE_ROOT}/calls" $'build\t'
contains "${CASE_ROOT}/err" '镜像'
pass 'Missing images stop before any service changes and never build source'

new_case
run_install --gateway --public-url https://example.invalid --prepare-only
failed
contains "${CASE_ROOT}/err" 'license-file'
absent "${CASE_ROOT}/calls" $'up\t'
pass 'Gateway requires a readable license before changing service accounts'

new_case
saved_credentials
gateway
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,gateway ]] || fail 'Gateway profile missing'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_PRO)" = true ]] || fail 'Commercial flag missing'
contains "${CASE_ROOT}/calls" $'up\t-d\tgateway\t'
[[ ! -f "${CASE_ROOT}/python-called" ]] || fail 'Host Python called'
pass 'Gateway deploy uses the credential installer and starts before the final stack'

new_case
gateway --prepare-only
ok
nginx=$(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR)
contains "$nginx/default.conf" 'proxy_pass http://gateway:8080;'
[[ ! -e "$nginx/websocket.conf" ]] || fail 'Unused 8443 server installed'
absent "$nginx/default.conf" 'listen 8443'
contains "$nginx/default.conf" 'listen 3001;'
contains "$nginx/default.conf" 'proxy_set_header Upgrade $http_upgrade;'
for key in BISHENG_GATEWAY_HMAC_SECRET BISHENG_GATEWAY_DB_PASSWORD; do
  value=$(env_get "${CASE_DIR}/.env" "$key")
  [[ ${#value} = 64 ]] || fail 'Gateway identity missing'
  absent "${CASE_ROOT}/out" "$value"
done
cp "${CASE_DIR}/.env" "${CASE_ROOT}/gateway-before"
run_install --prepare-only
ok
cmp "${CASE_DIR}/.env" "${CASE_ROOT}/gateway-before" || fail 'Gateway identity or unchanged route path rotated'
absent "${CASE_ROOT}/calls" $'up\t'
pass 'Gateway prepare-only configures routes and preserves identities and mount paths on retry'

new_case
printf 'server { listen 9444; location /api { proxy_pass http://backend:7860; } }\n' > "${CASE_DIR}/nginx/conf.d/websocket.conf"
gateway --prepare-only
ok
nginx=$(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR)
contains "$nginx/websocket.conf" 'proxy_pass http://gateway:8080;'
contains "${CASE_DIR}/nginx/conf.d/websocket.conf" 'proxy_pass http://backend:7860;'
pass 'Local legacy WebSocket overrides are preserved, without changing the source'

for mode in --gateway --no-gateway; do
  new_case
  saved_credentials
  previous="$(cd "$CASE_ROOT" && pwd)/previous"
  mkdir -p "$previous"
  mv "${CASE_DIR}/.env" "$previous/.env"
  cp -R "${CASE_DIR}/nginx" "$previous/"
  env_set "$previous/.env" BISHENG_NGINX_CONF_DIR ./old-generated
  printf '# site-specific\n' >> "$previous/nginx/conf.d/default.conf"
  printf 'server { listen 9444; }\n' > "$previous/nginx/conf.d/websocket.conf"
  if [[ $mode == --gateway ]]; then
    INSTALL_TEST_ORIGINAL_DIR="$previous" gateway
  else
    INSTALL_TEST_ORIGINAL_DIR="$previous" run_install --no-gateway
  fi
  ok
  [[ $(env_get "${CASE_DIR}/.env" DOCKER_VOLUME_DIRECTORY) = "$previous" ]] || fail 'Original volume not imported'
  nginx=$(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR)
  contains "$nginx/default.conf" '# site-specific'
  contains "$nginx/websocket.conf" 'listen 9444;'
  if [[ $mode == --gateway ]]; then
    contains "$nginx/default.conf" 'proxy_pass http://gateway:8080;'
  else
    [[ $nginx = "$previous/nginx/conf.d" ]] || fail 'Original direct proxy not restored'
  fi
  absent "$previous/nginx/conf.d/default.conf" 'proxy_pass http://gateway:8080;'
done
pass 'Cross-directory upgrades select the original proxy configuration on the first install'

new_case
base="${CASE_DIR}/nginx/conf.d/default.conf"
sed 's|^.*location ~ \^(/workspace)?/api/v1/finetune/| location ~ ^/api/v1/finetune/|' "$base" > "$base.tmp"
mv "$base.tmp" "$base"
gateway --prepare-only
ok
nginx=$(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR)
contains "$nginx/default.conf" 'location ~ ^/api/v1/finetune/'
[[ $(grep -c 'proxy_pass http://gateway:8080;' "$nginx/default.conf") == 4 ]] || fail 'Legacy FT API still direct'
pass 'Older root-only FT locations also use Gateway'

new_case
gateway --prepare-only
ok
nginx=$(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR)
base="${CASE_DIR}/nginx/conf.d/default.conf"
awk '/location / {ft=($0 ~ /finetune/)} ft {sub("proxy_pass http://backend_server;", "proxy_pass http://custom;")} {print}' "$base" > "$base.tmp"
mv "$base.tmp" "$base"
gateway --prepare-only
failed
contains "${CASE_ROOT}/err" 'default.conf'
[[ $(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR) = "$nginx" ]] || fail 'Changed mount on incompatible template'
pass 'Unrecognized custom API upstreams do not silently bypass Gateway'

new_case
printf 'COMPOSE_PROFILES=gateway,app-runtime\nBISHENG_PRO=true\nBISHENG_GATEWAY_HMAC_SECRET=kept-secret\n' > "${CASE_DIR}/.env"
run_install --no-gateway --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime ]] || fail 'Other profiles lost'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_PRO)" = false ]] || fail 'Commercial flag remains enabled'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_NGINX_CONF_DIR)" = ./nginx/conf.d ]] || fail 'Direct routing not restored'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_GATEWAY_HMAC_SECRET)" = kept-secret ]] || fail 'Gateway credentials changed'
absent "${CASE_ROOT}/calls" $'down\t'
pass 'Disabling Gateway restores direct routing without deleting data or other profiles'

new_case
run_install --ft --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,ft ]] || fail 'FT profile missing'
case "$(uname -m)" in arm64|aarch64) ft_suffix=-arm64 ;; *) ft_suffix= ;; esac
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_FT_IMAGE)" = "cr.dataelem.com/dataelement/bisheng-ft:v1.0.0${ft_suffix}" ]] || fail 'Wrong published FT image'
no_pulls "${CASE_ROOT}/calls"
absent "${CASE_ROOT}/calls" $'up\t'
env_set "${CASE_DIR}/.env" BISHENG_FT_IMAGE custom.example/ft:custom
cp "${CASE_DIR}/.env" "${CASE_ROOT}/before"
run_install --prepare-only
ok
cmp "${CASE_DIR}/.env" "${CASE_ROOT}/before" || fail 'FT settings changed on rerun'
pass 'FT opt-in persists without deploying in prepare-only or replacing custom images'

env_set "${CASE_DIR}/.env" COMPOSE_PROFILES app-runtime,ft,ft
run_install --ft --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,ft ]] || fail 'Combined profiles lost or duplicated'
run_install --no-ft --prepare-only
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime ]] || fail 'Disabling FT lost other profiles'
absent "${CASE_ROOT}/calls" $'stop\t'
absent "${CASE_ROOT}/calls" $'down\t'
pass 'FT switches preserve app-runtime without stopping services'

for tag in v0.5.0 latest; do
  env_set "${CASE_DIR}/.env" BISHENG_FT_IMAGE "cr.dataelem.com/dataelement/bisheng-ft:$tag"
  run_install --ft --prepare-only
  failed
  contains "${CASE_ROOT}/err" BISHENG_FT_IMAGE
  [[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime ]] || fail 'Legacy FT activated'
  no_pulls "${CASE_ROOT}/calls"
done
run_install --no-ft --prepare-only
ok
pass 'Legacy FT images cannot start on new mounts or block disabling FT'

COMPOSE_PROFILES='*' INSTALL_TEST_PROFILES=app-runtime run_install --no-ft --prepare-only
ok
env_set "${CASE_DIR}/.env" COMPOSE_PROFILES 'app-runtime, ft'
run_install --prepare-only
failed
contains "${CASE_ROOT}/err" BISHENG_FT_IMAGE
run_install --offline --prepare-only
failed
contains "${CASE_ROOT}/err" '基础离线包不含 ft'
env_set "${CASE_DIR}/.env" COMPOSE_PROFILES 'app-runtime,*'
run_install --no-ft --prepare-only
failed
contains "${CASE_ROOT}/err" COMPOSE_PROFILES
env_set "${CASE_DIR}/.env" COMPOSE_PROFILES app-runtime
pass 'Profile validation matches Compose even for exported variables, whitespace and wildcards'

mkdir -p "${CASE_ROOT}/scripts"
cp "${SCRIPT_DIR}/../scripts/deploy.sh" "${CASE_ROOT}/scripts/"
update_ft() {
  : > "${CASE_ROOT}/calls"
  PATH="${CASE_ROOT}/bin:$PATH" INSTALL_TEST_LOG="${CASE_ROOT}/calls" INSTALL_TEST_ARCH="$1" \
    /bin/bash "${CASE_ROOT}/scripts/deploy.sh" update ft > "${CASE_ROOT}/out" 2> "${CASE_ROOT}/err"
}
if update_ft x86_64; then fail 'update ft accepted legacy image'; fi
no_pulls "${CASE_ROOT}/calls"
env_set "${CASE_DIR}/.env" BISHENG_FT_IMAGE cr.dataelem.com/dataelement/bisheng-ft:v1.0.0
update_ft aarch64
contains "${CASE_ROOT}/calls" 'FT image cr.dataelem.com/dataelement/bisheng-ft:v1.0.0-arm64'
contains "${CASE_ROOT}/calls" $'--profile\tft\tpull\tft_server'
absent "${CASE_ROOT}/calls" $'build\t'
absent "${CASE_ROOT}/calls" $'\tbackend\t'
env_set "${CASE_DIR}/.env" BISHENG_FT_IMAGE cr.dataelem.com/dataelement/bisheng-ft:v1.0.0-arm64
update_ft amd64
contains "${CASE_ROOT}/calls" 'FT image cr.dataelem.com/dataelement/bisheng-ft:v1.0.0'
absent "${CASE_ROOT}/calls" 'v1.0.0-arm64'
env_set "${CASE_DIR}/.env" BISHENG_FT_IMAGE mirror.example/ft:custom
update_ft aarch64
contains "${CASE_ROOT}/calls" 'FT image mirror.example/ft:custom'
pass 'FT update uses the Docker server architecture, honours overrides and never builds'

new_case
saved_credentials
INSTALL_TEST_ARCH=aarch64 gateway --ft
ok
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = app-runtime,gateway,ft ]] || fail 'Combined Gateway/FT profile missing'
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_FT_IMAGE)" = cr.dataelem.com/dataelement/bisheng-ft:v1.0.0-arm64 ]] || fail 'FT install ignored the server architecture'
contains "${CASE_ROOT}/calls" $'pull\t'
contains "${CASE_ROOT}/calls" $'up\t-d\t'
absent "${CASE_ROOT}/calls" $'build\t'
pass 'Gateway and FT can be enabled together on the Docker server architecture'

new_case
printf 'COMPOSE_PROFILES=\nCUSTOM_SETTING=preserved\n' > "${CASE_DIR}/.env"
run_install --ft
failed
[[ "$(env_get "${CASE_DIR}/.env" COMPOSE_PROFILES)" = ft ]] || fail 'Legacy env cannot opt in'
contains "${CASE_DIR}/.env" 'CUSTOM_SETTING=preserved'
absent "${CASE_ROOT}/calls" $'up\t'
pass 'Existing env files can record FT, and deployment still stops without the base config'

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

new_case
run_install --offline --prepare-only
ok
absent "${CASE_ROOT}/calls" $'load\t'
no_pulls "${CASE_ROOT}/calls"
absent "${CASE_ROOT}/calls" $'up\t'
pass 'Offline prepare-only retains the release structural-check contract without loading images'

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
saved_credentials
TEST_UNAME=x86_64 run_install --offline
ok
[[ "$(env_get "${CASE_DIR}/.env" BISHENG_BACKEND_IMAGE)" = cr.dataelem.com/dataelement/bisheng-backend:v3.1.0 ]] || fail 'Offline image ref was not written'
secret="$(env_get "${CASE_DIR}/.env" BISHENG_RUNTIME_MANAGER_SECRET)"
[[ ${#secret} = 64 ]] || fail 'Offline install dropped runtime secrets'
contains "${CASE_ROOT}/calls" $'load\t'
absent "${CASE_ROOT}/calls" $'login\t'
no_pulls "${CASE_ROOT}/calls"
contains "${CASE_ROOT}/calls" $'up\t--pull\tnever\t--no-build\t-d\t'
awk '/load\t/ { load = NR } /config\t/ { config = NR } /up\t--pull\tnever\t--no-build\t-d\t$/ { up = NR } END { exit !(load && config > load && up > config) }' "${CASE_ROOT}/calls" || fail 'Offline order is not load, config, up'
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
saved_credentials
TEST_UNAME=x86_64 run_install --offline
ok
contains "${CASE_ROOT}/calls" $'load\t'
no_pulls "${CASE_ROOT}/calls"
pass 'Gzip offline packages load without calling zstd'

new_case
prepare_offline amd64
saved_credentials
TEST_UNAME=x86_64 gateway --offline
ok
contains "${CASE_ROOT}/calls" $'load\t'
contains "${CASE_ROOT}/calls" $'up\t--pull\tnever\t--no-build\t-d\tgateway\t'
no_pulls "${CASE_ROOT}/calls"
absent "${CASE_ROOT}/calls" $'login\t'
pass 'Offline Gateway uses already imported images and the same credential-aware installer'

new_case
printf 'COMPOSE_PROFILES=app-runtime,ft\n' > "${CASE_DIR}/.env"
TEST_UNAME=x86_64 run_install --offline
failed
contains "${CASE_ROOT}/err" 'ft'
absent "${CASE_ROOT}/calls" $'load\t'
pass 'Offline install refuses an existing ft profile'

printf '\n%s installer checks passed.\n' "$count"
