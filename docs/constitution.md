# BiSheng Architecture Constitution

> **The single source of truth for BiSheng's architectural laws — invariant across all features, never to be violated.**
>
> - `AGENTS.md` and every feature's `design.md` **reference this file; they never copy it.** Changing an implementation never requires editing this file (they point here).
> - `scripts/arch-guard.sh` is the **machine-enforcement arm** of this document: each RULE maps to a clause below (see the anchor table).
> - Violations are reported as **BLOCKER** during `/sdd-review design`.
> - **Change governance**: editing this file requires PR review (a law change affects every feature). If a RULE is involved, sync the "→ Cx" note in `arch-guard.sh`.
> - Last revised: 2026-09-16 (C5: registry re-derived to 41 modules — **263 mcp_face (F052)** added, the MCP server face plus the unified retrieval facade; previous revision 2026-09-15 took it to 40 with 261 public_endpoints and 270 commercial_license, 26044 F066 data scope in the personal-token sub-band and the 26050 / 26051 `delegate` ⊗ local-dev-toolkit codes).

## Anchor Table (clause ↔ arch-guard RULE)

| Clause | Law | arch-guard RULE | Severity |
|---|---|---|---|
| **C1** | DDD layered call chain | RULE-1 / 2 / 3 / 4 / 5 | VIOLATION (RULE-3 is WARNING during migration) |
| **C1** | Backend holds no orchestration privilege (F054 K1): no docker / kubernetes SDK import, no `/var/run/docker.sock`, no `DOCKER_HOST` anywhere under `src/backend/bisheng/**`. Container lifecycle is driven by desired-state intents sent to the standalone `src/runtime-manager/` process, which is the sole holder of that access surface. | RULE-10 | VIOLATION |
| **C2** | Dual-DB compatibility (MySQL + DM8) | — (review + CI) | — |
| **C3** | Multi-tenant read and write scope | — (review) | — |
| **C4** | Permission unified entry point | RULE-8 / 9 | VIOLATION |
| **C5** | Error-code convention | — (review) | — |
| **C6** | No hardcoded secrets | RULE-7 | WARNING |
| **C7** | Frontend store must not call HTTP directly | RULE-6 | WARNING |
| **C8** | No shared state on the local filesystem | — (review) | — |

---

## C1. DDD Layered Call Chain

Call chain — **never skip layers**: `Router → Endpoint → Service → Repository → DB`

- **Never** `import bisheng.database.models.*` in endpoints — go through a Domain Service/DAO (RULE-3, WARNING during migration).
- **Never** write ORM queries in Service; **never** add new DAO entry points for new features.
- `common/`, `core/` must not import `domain/`, `api/` (RULE-1).
- `database/models/` must not import `domain/` (RULE-2).
- `domain/models/` must not import `domain/services/` (RULE-4).
- The API layer must not cross-import between modules (RULE-5).
- `src/backend/bisheng/**` must not import a container/orchestration SDK (`docker`, `aiodocker`, `kubernetes`, `kubernetes_asyncio`), reference `/var/run/docker.sock`, or read `DOCKER_HOST` (RULE-10). The backend describes *desired state* over HTTP to the standalone `src/runtime-manager/` package; only that process holds the orchestration access surface. Rationale: a backend that can talk to dockerd is root-equivalent on the host, which defeats the isolation the whole hosted-app design rests on.

## C2. Dual-DB Compatibility (MySQL + DM8) ⚠️

Every new feature must work on both dialects. **DM8 is not optional.**

| ✅ Use | ❌ Never use |
|--------|-------------|
| `dialect_helpers.JsonType` | `sqlalchemy.JSON`, `mysql.JSON` |
| `dialect_helpers.LargeText` | `LONGTEXT`, `MEDIUMTEXT` |
| `dialect_helpers.UPDATE_TIME_SERVER_DEFAULT` | `ON UPDATE CURRENT_TIMESTAMP` |
| `SQLAlchemy inspect()` | `information_schema`, `DATABASE()` |
| Explicit relational columns | `JSON_EXTRACT` / `JSON_CONTAINS` / `JSON_SEARCH` |

macOS: the DM8 driver (`dmPython`/`dmAsync`) is not installed (`sys_platform != 'darwin'`).
**DM8 is a development hard-requirement** — always use `dialect_helpers`, never MySQL-only syntax. But **DM8 compatibility is *verified* by a central regression run** (pre-release / periodic, on Linux), **not by per-feature CI gates** — day-to-day it's held by this law + review, not by a per-PR DM8 test.

## C3. Multi-Tenant Data Isolation

- **Ordinary ORM reads:** rely on the automatic filter for registered tenant-owned tables. If a query hides a tenant-owned table from the filter (for example, inside a subquery or `UNION`), attach the condition from `build_tenant_filter_clause()` to the relevant inner query.
- **Bulk UPDATE and DELETE:** apply `apply_strict_tenant_filter()` in the DAO or repository under the verified target tenant's execution context. The operation must stay within that tenant even when the read scope includes other tenants. An explicitly authorized maintenance bypass must still constrain the write to its authorized scope.
- **Raw SQL:** prefer an existing tenant-scoped ORM or repository path. If raw SQL is necessary, explicitly constrain it to the verified tenant or authorized tenant set using bound parameters.

`multi_tenant.enabled=false` behaves identically to single-tenant (default `tenant_id=1`).

## C4. Permissions — Verified Business Target + Unified Action Runtime

```python
from bisheng.permission.application.business_authorization import (
    require_business_action,
)

await require_business_action(
    login_user,
    resource_type="workflow",
    resource_id=workflow_id,
    action="edit",
)
```

- The owning business Service/adapter first loads the resource, checks
  tenant/status/parent/version rules, then creates `VerifiedPermissionTarget`.
  The permission module only performs business-independent authorization; it
  **must not** import or query business ORM/DAO/Repository/Service objects.
- **Never** query `role_access`, OpenFGA, or legacy relation/`permission_id`
  templates directly for resource authorization (RULE-8 / historical invariant
  **INV-T19**, VIOLATION). Concrete actions go through the sole F048 runtime.
- Resource creation/move/copy/delete, Grant mutation, mode switch, and Catalog
  publish must pre-record a durable operation/tuple projection ledger before
  OpenFGA mutation. SQL finalize is allowed only after the atomic projection
  succeeds; retry/forward repair uses the same idempotency key and frozen plan.
- Concrete resource decisions short-circuit in this order:
  `super_admin` → tenant mismatch deny → tenant admin → Catalog/action gate →
  OpenFGA. An open-platform natural-person actor narrowed by the tenant data
  scope (F066/D21) is denied **before** every shortcut above — the narrowing
  is a data-export control and outranks identity. RBAC menu access remains a
  separate navigation/API-capability concern and is never a fallback ALLOW
  for resource actions.
- Business modules depend only on application protocols exported by
  `permission.application`. They must never import an OpenFGA client/manager,
  construct transport tuples, or branch on OpenFGA-specific errors. Identity
  checks, relation queries, grants, revokes, and projection mutations all pass
  through the permission module; only permission infrastructure and explicit
  operational migration tools may access OpenFGA directly (RULE-9).
- Production resolves one unique OpenFGA Store by stable name and its latest
  model on first permission-runtime access, then requires that Store/model/checksum to match the one
  ACTIVE authorization release referenced by the SQL CURRENT Catalog. Every
  Check/List/Write still sends that resolved model ID explicitly. Legacy/
  dual-model clients, runtime model writes, and fail-open behavior are
  forbidden. During an explicit version upgrade, a predecessor model or an
  incomplete CURRENT Catalog must fail the lazy permission Context closed: it
  must not publish a ready heartbeat, serve production authorization, or start
  data migration. Migration traffic control belongs to deployment/ingress and
  queue operations; application health checks and global HTTP/WebSocket/Celery/
  Linsight gates must not encode the one-time migration procedure.

## C5. Error-Code Convention

- 5-digit `MMMEE` (3-digit module + 2-digit error), defined in `common/errcode/`.

**Module registry** (41 in use as of 2026-10-10). The authoritative source is always the `Code: int = NNNNN` / `Code = NNNNN` literals themselves; this table mirrors them and *will* drift. **Before claiming a new module number, re-derive the list:**

```bash
grep -rhoE "Code(:\s*int)?\s*=\s*[0-9]{5}" src/backend/bisheng/common/errcode/*.py \
  | grep -oE "[0-9]{5}" | cut -c1-3 | sort -un
```

| Range | Assignments |
|---|---|
| 10x | 100 server · 101 finetune · 102 model_deploy · 103 component · 104 assistant · 105 flow · 106 user · 107 tag · 108 llm · 109 knowledge |
| 11x | 110 linsight · 111 linsight (second block) |
| 12x–18x | 120 workstation · **121 memory (F132)** · 130 chat · 140 message · 150 tool · 160 dataset · **161 app_factory (F054) · 162 app_factory (F055)** · 170 telemetry · 180 knowledge_space · 181 approval |
| 19x (tenant / permission) | 190 channel + permission denied (19000) · 191 tenant_resolver · 192 tenant_fga · 193 sso_sync · 194 tenant_quota · 195 tenant_sharing · 196 resource_owner_transfer · 197 admin_scope · 198 llm_tenant |
| 20x–25x (org) | 200 tenant · 210 department · 220 org_sync **and** tenant_tree ⚠️ · 230 user_group · 240 role · 250 permission |
| 26x–27x (open / public API · license) | 260 open_api · 261 dsh · 262 dsh_market · **263 mcp_face (F052)** · 264 public_endpoints · **265 model_face (F051)** · 270 commercial_license |
| 261 | DSH Desktop access (F062, registered 2026-09-09); 260 remains reserved for F053 |
| 262 | Enterprise plugin marketplace |
| 264 | Anonymous public v3 channel / guest share links (`public_endpoints`, moved from 261 on 2026-10-08 after colliding with DSH) |
| 265 | Model protocol face (`model_face`, F051; moved from 262 on 2026-10-08 after colliding with the plugin marketplace) |
| 28x | 280 sandbox · **282 selfcheck (v3.2.0-beta1 F001)** |

- ⚠️ **220 is shared by two modules** — a pre-existing collision, not a precedent. Permission errors formerly at 19001–19007 moved to 25020–25026; 19000 remains permission denied and 19001–19007 belong only to channel errors. Never reuse an occupied number.
- **130 = chat** (`common/errcode/chat.py`, 13004–13010). Earlier revisions of this table called it "registered but unused" because its codes are declared `Code = NNNNN` without the `: int` annotation and the old derive command skipped that style. It is occupied — do not treat it as free; do not cite it as an example.
- **260 is assigned** to Open API authentication and identity (`/api/v2`; F053, `common/errcode/open_api.py`). Do not reuse it. Sub-bands as of 2026-09-15: 26001–26019 open face (`/api/v2` credential / scope / delegation / identity headers) · 26020–26031 service-account management face (`/api/v1/service-accounts/**`) · 26040–26044 personal tokens (`/api/v1/personal-tokens/**`; 26044 = F066 tenant data-scope narrowing) · 26050 onward the `delegate` ⊗ local development toolkit scope policy, one code per gate (26050 `OpenApiDelegateExclusiveScopeError`: the combination refused at issue / edit time, service-account keys and personal tokens alike, HTTP 400 · 26051 `OpenApiDelegateLocalDevRefusedError`: a key that already carries it refused at the `/api/v2` channel entrance, HTTP 403 — INV-31 运行期兜底) · 26060–26068 the task-mode Open API (F073: sync transport, conversation id, unavailable skills, delegated user without task mode, stopping a finished task, content safety, unavailable model / tool, queue unavailable) · 26070 onward service-account management, continued (26020–26031 is full; 26028 stays retired): 26070 `ServiceAccountNameTakenError`, the name is held by a live or deleted account of the tenant, HTTP 409; 26032–26039 and 26045–26049 stay reserved. Holes inside those ranges are not free by default (26013 / 26014 were retired and are never reused) — read the file before claiming a number. Every 260xx carries a real `http_status`, which `open_api/api/exception_handlers.py` returns on `/api/v2` paths (200 elsewhere); copy for each code must land in `packages/locales/src/api_errors/*.json` (all three languages) in the same change. Codes in this file are declared `Code = NNNNN` without the `: int` annotation — the derive command above matches both styles for that reason.
- **180 = knowledge space** (`common/errcode/knowledge_space.py`): 18026 `SpaceFileFormatError` — an upload whose extension the pipeline cannot process. The server-side list lives in `knowledge/domain/upload_policy.py` and is applied at the knowledge-space staging entries and again at registration against the stored object, since the drop-zone allow-list is only a client affordance. The generic `/knowledge/upload` attachment staging stays size-only: workflow file inputs have their own per-node formats. Copy landed in `packages/locales/src/api_errors/*.json` (all three languages) with the code.
- **181 = approval** (F025 审批中心, `common/errcode/approval.py`): 18100–18120 in use (18120: an existing approved execution failed; explicit recovery is required before reapplying). Note that 181 is the band for the approval **engine**, which every scenario shares — `withdraw` / `decide` guards live here (e.g. **18118** `ApprovalInstanceNotPendingError`, F055 T051), *not* in a scenario owner's band such as 162. A code added here tightens behaviour for menu access, channel subscription, knowledge-space join and app publish at once, so it needs regression coverage in every live scenario, and its copy must land in `packages/locales/src/api_errors/*.json` (all three languages) in the same change.
- **161–164 = app_factory** (v3.0.0 应用工场). One band, four owners — split so each feature can claim codes without touching another's file: **161 = F054** (hosted-app domain + runtime, `common/errcode/app_factory.py`) · **162 = F055** (publish pipeline, `common/errcode/app_publish.py`) · **163 = F056** (app square / governance) · **164 = F059** (k8s runtime backend). 161 sub-ranges: `16100-16119` domain/state machine · `16120-16139` runtime/orchestration · `16140-16159` entry & identity injection · `16160-16179` data plane/logs · `16180-16199` deployment switch/ops. The same assignment is mirrored in `features/v3.0.0/release-contract.md` ("已分配模块编码"), which is where F055 / F056 / F059 look it up — update both together.
- **263 is assigned** to the MCP tool face and the unified retrieval facade (F052, `common/errcode/mcp_face.py`). Sub-bands: **26300–26319** MCP tool face — since 2026-10-10 the only MCP server is F067's `open_mcp/`; F052's own server was folded into it, 26305 / 26306 are raised by `open_mcp/tools/`, and 26301–26304 (F052's transport gate) are retired and never reused · **26320–26339** the retrieval facade, shared by its callers (the MCP retrieve tool, `POST /api/v2/filelib/retrieve`, the hosted-app runtime, the SDK's `retrieve`) · **26340+** reserved. It deliberately does **not** extend 260: that band's 26032–26039 / 26045–26049 holes are pinned by `test/open_api/test_error_codes.py`. Every 263xx carries a real `http_status` returned via `open_api/domain/http_status.py` on `/api/v2` paths (200 elsewhere), and every subclass spells its code `Code: int = 263xx` — the un-annotated form used in `open_api.py` is invisible to `pnpm check-i18n`'s backend-code regex, so a missing translation would pass CI.
- **264 is assigned** to the anonymous public channel (`/api/v3`, `common/errcode/public_endpoints.py`, 26401–26404; was 261 until 2026-10-08). Its codes carry a real transport status for the v3 handler. Do not reuse it.
- **265 is assigned** (was 262 until 2026-10-08) to the OpenAI-compatible model protocol face (`/api/v2/model/v1`; F051, `common/errcode/model_face.py`). Do not reuse it. Sub-bands: `26500–26509` protocol face / endpoint / request shape (26501 endpoint not offered · 26502 Anthropic path · 26503 malformed request · 26504 access token refused · 26505 delegation-style identity header refused) · `26510–26529` callable range and name resolution (26511 not found · 26512 offline · 26513 revoked · 26514 ambiguous bare name · 26515 capability undeclared · 26516 catalog undecidable, fail-closed 503 · 26517 provider daily limit, 429) · `26530–26549` upstream and streaming (26531 upstream failure · 26532 upstream rejection, transport status taken from the provider · 26533 upstream rate limit · 26534 stream interrupted, only inside an SSE event) · `26550–26559` records and ledger, reserved. `ModelFaceError` subclasses `OpenApiAuthError` purely to reuse the v2 handler's `http_status` branch — they are not authentication errors. Each code also carries `openai_type` / `openai_code`, the OpenAI-shaped rendering the face returns under its own path prefix; copy for each code must land in `packages/locales/src/api_errors/*.json` (all three languages) in the same change, and codes here are declared `Code: int = NNNNN` so `check-i18n` actually sees them.
- **270 is assigned** to commercial license status aggregation and reporting (`commercial_license`). Do not reuse it. Do not treat Gateway business code 11001 as a BISHENG module number.
- **280 is assigned** to isolation-environment (sandbox) execution (`sandbox`). Do not reuse it.
- **282 is assigned** to the setup guide and system self-check (v3.2.0-beta1 F001, `common/errcode/selfcheck.py`): 28201 a run is already in progress · 28202 not the global super administrator · 28203 a user named `selfcheck_bot` exists that self-check did not create · 28204 run not found · 28205 the guide tried to change a setting key outside its whitelist. Copy is in all three `api_errors` locales. 281 is already taken by `oauth2_provider.py`.
- When you claim a number, add it here in the same change.

- **F113 allocations (2026-10-28)**: 26071 owner/account tenant mismatch (403), 26072 owner current tenant unresolved (403), 26073 service-account management scope changed (409), in `common/errcode/open_api.py`. These continue the occupied 26070 management band; they do not allocate a new module.

- **170 allocations (alpha2 F001, 2026-12-02)**: 17020 invalid usage events (400), 17021 payload too large (413), 17022 statistics scope denied (403), 17023 unsupported query (400), 17024 query budget exceeded (422), 17025 dependency unavailable (503). Owned by `common/errcode/telemetry.py`; these extend the existing telemetry module, with copy in all three api_errors locales.

## C6. No Hardcoded Secrets (RULE-7)

No `password` / `secret_key` / `api_key` / `access_token` literals in code. Use config + Fernet encryption (passwords in `config.yaml` are Fernet-encrypted; never write plaintext).

## C7. Frontend Store Must Not Call HTTP Directly (RULE-6)

A frontend store must not call HTTP directly — go through `controllers/API/` (platform) or `api/` (client).
All other frontend conventions (state library, UI library, path aliases, i18n, Toast, etc.) live in `.claude/rules/platform-frontend.md` and `.claude/rules/client-frontend.md` (see also `src/frontend/AGENTS.md`).

## C8. No Shared State on the Local Filesystem ⚠️

**Multi-node is the default assumption, not an edge case.** The backend already runs as several
processes that need not share a machine: API replicas (`uvicorn --workers`), Celery workers, the
Linsight worker (`bisheng/linsight/worker.py`, hostname-derived `node_id` + heartbeats), and Beat.
Two processes agreeing today only because a single-host `docker compose` happens to bind-mount the
same `/app/data` is an accident, not a design.

The authoritative store for anything read by more than one process is **MySQL/DM8, Redis, or MinIO**.
The local filesystem is a cache: disposable, rebuildable, never the source of truth.

| ✅ Use | ❌ Never |
|--------|---------|
| Object storage for bytes + DB row for the pointer | A DB row whose payload only exists on the writer's disk |
| Content-addressed keys, local cache keyed by that hash | A mutable local path treated as the live copy |
| Startup work registered in **every** process role that needs it | Initialization only in `main.py`'s FastAPI lifespan |
| Fail loudly, or report the gap to the user | Log a warning and continue silently degraded |

Reference implementations: `WorkspaceBackend` (MinIO truth + write-through cache) and `SkillStore`
(content-addressed objects + local materialization) in `bisheng/linsight/domain/services/`.

Precedents that make this a law rather than advice: skill bundles shipped as node-local files and
were unreadable from any other host (fixed by moving them to object storage); the F048 resource
registry was installed only in the API process and had to be retrofitted into the background
workers (`02cbb921a`). Both failed **silently** — which is the real cost, and why the last row of
the table matters as much as the first.
