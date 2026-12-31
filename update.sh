#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

old_version="3.2.0-alpha2"
new_version="3.2.0-alpha3"
old_pattern=${old_version//./\\.}
normalized_version=${new_version/-alpha/a}
normalized_version=${normalized_version/-beta/b}
# Product hotfix labels are not valid Python versions; use a PEP 440 local label.
normalized_version=${normalized_version/-fix/+fix}

# Only current product metadata and deployment defaults. Historical migrations,
# feature documents, independent packages and middleware versions keep their IDs.
files=(
  docker/.env.example
  docker/docker-compose.yml
  docker/bisheng-sandbox/Dockerfile
  docker/README.md
  docker/helm/README.md
  docker/helm/bisheng/README.md
  docker/helm/bisheng/Chart.yaml
  docker/helm/bisheng/values.yaml
  docker/helm/bisheng-sandbox/Chart.yaml
  docker/helm/bisheng-sandbox/values.yaml
  deploy/kubernetes/app-runtime/Chart.yaml
  deploy/runtime-manager/README.md
  src/backend/bisheng/__init__.py
  src/backend/bisheng/app_runtime/domain/schemas/runtime_images.py
  src/runtime-manager/OPERATIONS.md
  src/runtime-manager/runtime_manager/__init__.py
  src/runtime-manager/runtime_manager/image_catalog.py
  src/app-proxy/app_proxy/__init__.py
  src/frontend/platform/package.json
  src/frontend/client/package.json
  scripts/tests/test_helm_package.py
)
for file in "${files[@]}"; do
  # Preserve historical feature paths and statements about when a change shipped.
  sed -E -i.bak -e "/features\\//b" -e "/${old_pattern} 起/b" \
    -e "s/${old_pattern}([^[:alnum:]_.+-]|$)/${new_version}\\1/g" "$file"
done

# The toolkit advertises the platform release separately from the CLI/SDK wheels.
BISHENG_RELEASE_VERSION="$new_version" python3 - <<'PY'
import json
import os
from pathlib import Path

manifest_file = Path("src/backend/bisheng/dev_toolkit/artifacts/manifest.json")
manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
manifest["platform"]["version"] = os.environ["BISHENG_RELEASE_VERSION"]
manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY

# Python metadata and uv.lock must use the same valid PEP 440 version. Update
# only each local package, leaving third-party dependency versions/hashes intact.
for entry in \
  backend:src/backend \
  bisheng-runtime-manager:src/runtime-manager \
  bisheng-app-proxy:src/app-proxy; do
  package=${entry%%:*}
  directory=${entry#*:}
  sed -i.bak "s/^version = .*/version = \"${normalized_version}\"/" "$directory/pyproject.toml"
  file=$directory/uv.lock
  sed -i.bak "/^name = \"${package}\"\$/ {
    n
    s/^version = .*/version = \"${normalized_version}\"/
  }" "$file"
done
