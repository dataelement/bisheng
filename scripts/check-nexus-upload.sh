#!/usr/bin/env bash
# Read-only publication preflight: validate credentials and the raw hosted target.
set -euo pipefail
python3 - <<'PY'
import base64
import json
import os
import sys
import urllib.error
import urllib.request

user, password = os.environ.get('NEXUS_USER'), os.environ.get('NEXUS_PASS')
if not user or not password:
    raise SystemExit('Nexus upload credentials are not configured: set Actions Secrets NEXUS_CI_USER and NEXUS_CI_PASS')
base = os.environ.get('NEXUS_BASE', 'https://nexus.dataelem.com').rstrip('/')
repository = os.environ.get('NEXUS_REPO', 'raw-hosted')
authorization = base64.b64encode((user + ':' + password).encode()).decode()
request = urllib.request.Request(base + '/service/rest/v1/repositories', headers={
    'Authorization': 'Basic ' + authorization,
    'Accept': 'application/json',
})
try:
    with urllib.request.urlopen(request, timeout=30) as response:
        repositories = json.load(response)
except urllib.error.HTTPError as error:
    raise SystemExit('Nexus repository preflight failed: HTTP %s' % error.code)
except (OSError, ValueError) as error:
    raise SystemExit('Nexus repository preflight could not read repository metadata: %s' % type(error).__name__)
target = next((item for item in repositories if item.get('name') == repository), None)
if not target:
    visible = [item['name'] for item in repositories if item.get('format') == 'raw' and item.get('type') == 'hosted']
    raise SystemExit('Nexus target repository is unavailable: %s; visible raw hosted repositories: %s'
                     % (repository, ', '.join(visible) or '(none)'))
if target.get('format') != 'raw' or target.get('type') != 'hosted':
    raise SystemExit('Nexus target must be a raw hosted repository: ' + repository)
print('Nexus credentials accepted; raw hosted target is available: ' + repository)
PY
