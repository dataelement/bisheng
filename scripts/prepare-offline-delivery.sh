#!/usr/bin/env bash
# Finish a bundle with its standalone installer, optional Compose Gateway and index.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION=""; ARCH=""; DIR=""; DOCKER_DIR=""; WITH_GATEWAY=0; DO_PULL=1; COMPRESS=gzip
while [[ $# -gt 0 ]]; do
  case "$1" in
    --version) VERSION="${2:?}"; shift 2 ;;
    --arch) ARCH="${2:?}"; shift 2 ;;
    --dir) DIR="${2:?}"; shift 2 ;;
    --docker-dir) DOCKER_DIR="${2:?}"; shift 2 ;;
    --compress) COMPRESS="${2:?}"; shift 2 ;;
    --with-gateway) WITH_GATEWAY=1; shift ;;
    --no-pull) DO_PULL=0; shift ;;
    *) echo "未知参数：$1" >&2; exit 1 ;;
  esac
done
[[ "$ARCH" =~ ^(amd64|arm64)$ && -n "$VERSION" && -d "$DIR" && -d "$DOCKER_DIR" ]]
[[ "$VERSION" =~ ^[0-9][A-Za-z0-9._-]*$ ]] || { echo '版本号格式无效' >&2; exit 1; }
NAME="bisheng-offline-${VERSION}-${ARCH}"
cp "$ROOT/deploy.sh" "$DIR/deploy.sh"

if [[ "$WITH_GATEWAY" == 1 ]]; then
  # Compose must see absolute bind paths, even when --dir is relative.
  temporary="$(mktemp -d "$(cd "$DIR" && pwd -P)/.gateway.XXXXXX")"
  trap 'rm -rf -- "$temporary"' EXIT
  mkdir -p "$temporary/credentials"
  # Image resolution needs structural paths, never a real deployment credential.
  printf 'OPENFGA_DATASTORE_ENGINE=mysql\nOPENFGA_DATASTORE_URI=mysql://placeholder\n' > "$temporary/credentials/openfga.env"
  # Resolve the tag's actual Compose configuration, including .env.example defaults.
  # No platform-version substitution or guessed -arm64 suffix for Gateway.
  gateway="$(BISHENG_CREDENTIALS_DIR="$temporary/credentials" \
    BISHENG_SECRET_KEYS_FILE="$temporary/keys.json" \
    BISHENG_CREDENTIAL_REVISION=00000000000000000000000000000000 \
    BISHENG_SECRET_FILE_GID="$(id -g)" SANDBOX_TOKEN=offline-image-resolution \
    docker compose --env-file "$DOCKER_DIR/.env.example" \
    -f "$DOCKER_DIR/docker-compose.yml" --profile gateway config --format json \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["gateway"]["image"])')"
  [[ -n "$gateway" && "$gateway" != *[[:space:]]* ]]
  if [[ "$DO_PULL" == 1 ]]; then
    pulled=0
    for attempt in 1 2 3; do
      if docker pull --platform "linux/$ARCH" "$gateway"; then pulled=1; break; fi
      [[ "$attempt" == 3 ]] || sleep "$attempt"
    done
    [[ "$pulled" == 1 ]] || { echo 'Gateway 镜像拉取重试失败' >&2; exit 1; }
  fi
  actual="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$gateway")"
  [[ "$actual" == "linux/$ARCH" ]] || { echo "Gateway 镜像架构为 ${actual}，需要 linux/${ARCH}：${gateway}" >&2; exit 1; }
  repo="${gateway%@*}"
  if [[ "$repo" == "$gateway" && "${repo##*/}" == *:* ]]; then repo="${repo%:*}"; fi
  digest="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$gateway" \
    | awk -v prefix="${repo}@" 'index($0,prefix)==1 {sub(/^[^@]*@/, ""); print; exit}')"
  [[ "$digest" == sha256:* ]] || { echo "Gateway 缺少匹配仓库的 RepoDigest" >&2; exit 1; }
  mkdir -p "$DIR/gateway-addon"
  docker save -o "$temporary/images.tar" "$gateway"
  case "$COMPRESS" in
    gzip) archive=images.tar.gz; gzip -9 -c "$temporary/images.tar" > "$DIR/gateway-addon/$archive" ;;
    zstd) archive=images.tar.zst; zstd -q -f -T0 -10 "$temporary/images.tar" -o "$DIR/gateway-addon/$archive" ;;
    none) archive=images.tar; cp "$temporary/images.tar" "$DIR/gateway-addon/$archive" ;;
    *) echo '不支持的镜像归档格式' >&2; exit 1 ;;
  esac
  python3 - "$DIR/gateway-addon/manifest.json" "$gateway" "$ARCH" "$digest" "$archive" <<'PY'
import json, sys
with open(sys.argv[1], 'w', encoding='utf-8') as handle:
    json.dump(dict(image=sys.argv[2], arch=sys.argv[3], digest=sys.argv[4], archive=sys.argv[5]), handle, indent=2)
    handle.write('\n')
PY
fi

python3 - "$DIR" "$VERSION" "$ARCH" "$WITH_GATEWAY" <<'PY'
import hashlib, json, pathlib, re, sys
root, version, arch, gateway = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4] == '1'
if not re.fullmatch(r'[0-9][A-Za-z0-9._-]*', version):
    raise SystemExit('版本号格式无效')
bundle = 'bisheng-offline-%s-%s' % (version, arch)
parts_sum = root / ('SHA256SUMS-%s.parts' % bundle)
files = []

def add(name, path, component):
    source = root / name
    digest = hashlib.sha256()
    with source.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    files.append(dict(name=name, path=path, component=component,
                      size=source.stat().st_size, sha256=digest.hexdigest()))

add('deploy.sh', 'deploy.sh', 'base')
for line in parts_sum.read_text().splitlines():
    expected, filename = line.split(None, 1)
    filename = filename.lstrip('*')
    if '/' in filename or not filename.startswith(bundle + '.tar'):
        raise SystemExit('分卷校验清单文件名无效')
    add(filename, 'packages/' + filename, 'base')
    if files[-1]['sha256'] != expected:
        raise SystemExit('归档已变化：' + filename)
payload = dict(schema_version=1, product='bisheng', version=version, arch=arch, bundle=bundle, files=files)
if gateway:
    metadata = json.loads((root / 'gateway-addon/manifest.json').read_text())
    for name in (metadata['archive'], 'manifest.json'):
        add('gateway-addon/' + name, 'gateway-addon/' + name, 'gateway')
    payload['gateway'] = metadata
temporary = root / '.download.json.tmp'
temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
temporary.replace(root / 'download.json')
PY
