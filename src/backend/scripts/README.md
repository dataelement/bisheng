# Script Directory

This directory contains manual maintenance and migration scripts for the backend.

## Enterprise sidebar menu upgrade (3.2.0-alpha4 F003)

Close old role editor tabs and keep role writes paused until the new admin UI
has loaded. The Alpha4 base form drops capabilities, square and
upload_personal_skill even on a metadata-only edit. Its full menu replacement
is indistinguishable from a deliberate revocation in the public API. Hard
refresh the admin UI and verify all three grants against the snapshot before
resuming edits. The one-time backfill cannot repair subsequent revocations.

After applying the schema and before opening the new service, pause role and
approval updates. Back up the affected tenant's role and personal menu grants.
Run from `src/backend` with the deployment's `config` and a privileged operator
account. Repeat for each existing tenant, including headquarters. Replace the
example IDs with those verified for the deployment.

```bash
PYTHONPATH=. .venv/bin/python scripts/backfill_navigation_menus.py --tenant-id 2
PYTHONPATH=. .venv/bin/python scripts/backfill_navigation_menus.py --tenant-id 2 --apply
```

Compare the preview counts with the snapshot before applying. The tool writes
the new role and active personal grants and a unique
`enterprise-navigation:v1:{tenant_id}` completion key together in one transaction.
Home grants map to capabilities. Home, apps, subscription and knowledge space
grants preserve access to the square. Only a role with a workbench parent and
home can receive the F011 upload default. Explicit upload opt-outs remain off.
On interruption, rerun the preview. A committed tenant reports
`already_completed`, including after deliberate revocations. Retry only
unfinished tenants. Keep the completion key when rolling back clients. Compare
any later manual edits before restoring grants from the backup.

Inspect the tenant's active `user_menu_access` rows with
`grant_source=navigation_upgrade_v1` to identify migrated permissions.
To revoke a single migrated permission, select either `square` or
`capabilities`. Record the actual operator ID for audit. The trusted maintenance
command uses the deployment's database privileges. Its ID argument only records
attribution. The first command previews the result and the second applies it.

```bash
PYTHONPATH=. .venv/bin/python scripts/backfill_navigation_menus.py --tenant-id 2 --revoke square --user-id 100 --operator-id 31
PYTHONPATH=. .venv/bin/python scripts/backfill_navigation_menus.py --tenant-id 2 --revoke square --user-id 100 --operator-id 31 --apply
```

Recheck access after refresh. Any separate role or approved access still applies.
The command does not change approval history or grants in other tenants.

## File/folder edit Catalog upgrade (beta2)

Run `python scripts/upgrade_knowledge_edit_scopes.py plan` with the live service
`config`. The default is read-only. Apply the returned digest with
`apply --plan-digest DIGEST --operator-id USER_ID --idempotency-key KEY`, then
run `verify`. Use the same key/operator with `resume --draft-id ID` after an
interruption. It publishes the missing edit scopes through the existing Catalog
publisher, preserving custom selections and resource grants; no schema rebuild.
See [upgrade and recovery guide](../../../docs/upgrades/v3.1.0-beta2-knowledge-edit.md).

## Child tenant system model settings snapshot (3.1.0, F005)

From 3.1.0 a child tenant reads only its own system model settings. Run once,
after alembic and before the new services start:

```bash
python scripts/snapshot_child_model_defaults.py --operator-user-id 1
python scripts/snapshot_child_model_defaults.py --operator-user-id 1 --apply
```

The default only previews. `--apply` copies Root's settings into each active
child for the keys the child has not configured, keeps only models the child can
use, and fills empty slots from those models. The report lists, per tenant, the
copied keys and the slots that stay empty. A rerun writes nothing new. Exit code
2 means at least one tenant failed; rerun after fixing it. See
[upgrade guide](../../../features/v3.1.0/005-tenant-model-share-snapshot/upgrade.md).

## Restore omitted Root model sharing

**3.1.0 (F005):** use this only as the v3.1.0-beta1 upgrade step, before any
administrator saves a provider's share list. `--apply` shares an enabled provider
with every active child.

Run from `src/backend` using the live service `config`. This tool recognizes the
legacy Root switch through actual sharing recipients and honors newer explicit
OFF records. Preview never writes grants or receiving policies:

```bash
python scripts/repair_model_sharing.py --operator-id 191 --manifest /tmp/model-sharing.json
python scripts/repair_model_sharing.py --operator-id 191 --manifest /tmp/model-sharing.json --apply --provider-ids 337,358
```

Apply requires explicit provider IDs from that preview and a currently authorized
Root global super administrator. The original sharing Owner checks the preview's
intent/version under the provider lock, then journals and projects missing grants.
Only absent receiving visibility policies are initialized; existing restrictions,
prices, defaults, provider credentials and pending operation records are preserved.
Results include remaining coverage gaps and conflicts. Failed commands retain
their original reservation and frozen manifest; do not delete or re-sign them.

For an independently confirmed **unstarted** historical preparation, the preview
may contain `unstarted_preparation` with its immutable fingerprint. Only with
explicit operational authorization may that exact preparation be retired:

```bash
python scripts/repair_model_sharing.py --operator-id 191 --manifest /tmp/model-sharing.json --apply --provider-ids 12 --abandon-preparing
```

This refuses any changed fingerprint, nonempty frozen execution, receiving
receipt or existing projection journal. The terminal `ABANDONED` record retains
its original actor, command, request hash and plan digest, with the cancelling
actor/fingerprint audited in its acknowledgement. A delayed worker or journal
cannot execute it. Re-preview before repairing grants; cancellation and sharing
are separate commands. It never cancels a started/reserved projection.

## Single-version document path recovery

Run `python scripts/repair_knowledge_document_path.py --tenant-id T --space-id S --file-id F`
to preview a legacy logical-document/physical-file path mismatch. This command only accepts
one primary version, an idle space/file, a valid folder chain and a CURRENT permission parent
that already agrees with the physical file. It never moves files, rewrites indexes or grants access.
Apply the inspected plan using `--apply --expected-digest HASH --backup /private/new-backup.json`.
The backup must be new and is saved with mode 0600 before writing; changed facts reject the apply.
Multi-version, ambiguous or permission-inconsistent data requires a separate recovery plan.

## Redis usage and Linsight processing indexes

`backfill_redis_processing_indexes.py` is the explicit upgrade step for old DSH
usage streams and Linsight checkpoints. Normal consumers, including their first
invocation, never enumerate the Redis DB. From `src/backend`, export the same
`config` as the target service and use the new image/code for this command:

1. Close ingress and stop all old API, Celery Workers, Beat and Linsight Workers.
   Keep Redis and the configured infrastructure available. Do not clear event
   streams, broker queues, consumer groups, request ledgers or checkpoint data.
2. Preview, apply, then verify while all producers/consumers remain stopped:

```bash
python scripts/backfill_redis_processing_indexes.py
python scripts/backfill_redis_processing_indexes.py --apply --services-stopped
python scripts/backfill_redis_processing_indexes.py --verify
```

3. Require `ready: true` and exit code 0 before starting new consumers. On error,
   keep the services stopped, investigate and repeat the command; partial index
   additions are safe to repeat. Never discard events to bypass a migration error.
4. Start the new Celery Worker and Beat to drain the registered usage backlog.
   Confirm pending work has cleared and SQL projection is correct before starting
   Linsight/API and reopening traffic. Do not run old and new code together.

The default inventories and checks indexes without writing them; `--verify`
returns nonzero for incomplete coverage. Apply refuses to run without the stopped
service confirmation. The command initializes/closes service infrastructure
clients. It registers every retained usage stream, schedules pending/unread work
and invalidates old scheduling owners only. Payloads, stream IDs, group offsets,
ACKs, request ledgers, counters, SQL and checkpoint TTLs are preserved. Drained
streams are indexed for inspection without being unnecessarily queued again.
Checkpoint completeness markers are published only after indexing old writes.
Run against every service Redis DB being upgraded; usage migration is enabled
when that service's DSH setting is enabled. Redis data/index restores require the
same stopped-service verification. Fresh installs maintain indexes from their
first writes and need no legacy scan.

## Built-in knowledge retrieval tool

`register_work_knowledge_tool.py` completes the Work knowledge-search upgrade in
an existing database: register `bisheng_knowledge_search`, reconcile its category
through the F048 permission facade, and verify the projection is CURRENT. Fresh
installations use the seed catalog. Run one process during release maintenance
from `src/backend` with the live service `config`:

```bash
python scripts/register_work_knowledge_tool.py
python scripts/register_work_knowledge_tool.py --apply --confirm-store-id <store-id-from-preview> --operator-id <user-id>
```

The preview returns the Store/model identity, catalog plan, permission state and
`ready`. Apply validates the selected Store and runtime readiness before writing,
creates missing catalog rows with database-assigned IDs in one transaction, and
projects exactly the knowledge category. Existing entries, account switches,
administrator configuration and current permission modes are preserved. Conflicting
ownership, duplicate keys, deleted entries or a pending projection require operator
resolution. A permission failure exits with an error; repeat the same command after
recovering the service to complete the committed catalog's projection.

Both container entrypoints expose the same upgrade operation. After deploying the
backend code, use the service's working directory and configuration:

```bash
docker compose exec backend sh entrypoint.sh upgrade-work-knowledge
docker compose exec backend sh entrypoint.sh upgrade-work-knowledge --apply --confirm-store-id <store-id-from-preview> --operator-id <user-id>
```

For repository-managed Compose updates, `scripts/deploy.sh update` includes this
operation as a required release stage whenever `backend` is selected. It requires
the confirmed Store and audit operator, waits for backend readiness, runs the
upgrade, then updates the remaining services. See the
[deployment procedure](../../../docker/README.md) for preview, failure recovery
and external-pipeline integration.

Completion requires `ready: true`, then ordinary-user discovery and execution.
Verify single-space retrieval and K1/K2 multi-selection with distinct source markers
and citations in Work. Keep the account enable switch and document permissions in
the acceptance path. Code deployment, successful data upgrade, and real Work task
acceptance are separate delivery states.

## Departed membership visibility repair

`repair_f048_membership_orphan.py` cleans the exact direct `visible` tuple left
by the membership reactivation version bug. Deploy the code fix first. Run from
`src/backend` with the same `config` as the live service:

```bash
python scripts/repair_f048_membership_orphan.py \
  --tenant-id 1 --resource-key knowledge_space:14 --user-id 10
```

The default is read-only. The JSON plan contains the Store/model, resource
version, historical source evidence, exact tuple selection and `plan_checksum`.
It requires no ACTIVE business membership, only INACTIVE unprotected membership
sources, and evidence of a RETIRED projection with an older source version.
All current SQL source contributions are checked before selecting an orphan.
An ACTIVE persisted contribution (including protected/non-Grant sources) also
prevents deletion. Other users' tuples are never selected.

For apply, back up the business and OpenFGA databases, stop **all permission
writers using this Store**, including API, workers and periodic jobs, then wait
for F048 heartbeats to expire (default TTL 45 seconds). Use an isolated maintenance
process with the same config, mounts, network and installed backend image;
copying this script is sufficient because it reuses the shipped reconciliation
module. Do not restart the normal API entrypoint to run maintenance.

```bash
python scripts/repair_f048_membership_orphan.py \
  --tenant-id 1 --resource-key knowledge_space:14 --user-id 10 \
  --apply --operator-id 1 --confirm-store-id <preview-store-id> \
  --confirm-plan-checksum <preview-plan-checksum>
```

Apply repeats the preview, checks Store/plan confirmations, refuses live runtime
heartbeats or nonterminal projections, and deletes through the durable F048
projection ledger. It verifies that the selected tuple disappeared and all other
direct visible tuples stayed unchanged. The resource version advances through
the normal finalizer; retired source records and memberships remain as history.
Repeated successful apply is a no-op. A changed plan must be previewed again.

Resume the stopped services and verify the departed ordinary user's joined list
and resource/file visibility, as well as the creator's access. No full-Store
reconcile, model publication, Catalog cutover or table deletion is performed.
For another confirmed case, repeat with its exact tenant/resource/user; channels
use `--resource-key channel:<id>`. The script intentionally does not infer that
every unsupported relation was caused by this bug.

Exit codes: `0` success/read-only preview; `2` invalid arguments; `3` a safety or
data invariant blocked the operation; other nonzero codes indicate runtime failure.
Retain the preview, database backups and projection operation IDs. On a partial
failure, keep writers stopped and recover the recorded operation with the existing
projection recovery procedure; do not restore a tuple without reviewing current
authorization sources.

## Diagnostic Scripts

### `measure_dsh_model_audit.py`

Post-development DSH audit timing probe for the **disposable loopback fixture only**.
Start `python -m test.dsh.audit_local_server --real-stores` first. Supply its
synthetic administrator/user tokens via `DSH_AUDIT_ADMIN_TOKEN` and
`DSH_AUDIT_USER_TOKEN`; never use business credentials. The default performs
read-only preflight. `--apply` sends synthetic requests, measures OFF/METADATA/CONTENT,
and restores the initial mode. It neither loads application config nor opens DB clients.

```bash
python scripts/measure_dsh_model_audit.py --base http://127.0.0.1:8786
python scripts/measure_dsh_model_audit.py --base http://127.0.0.1:8786 --apply --samples 10
```

JSON output separates first content/response duration, metadata/body visibility,
and the existing persisted `dsh_model_call` Token baseline. An independent fixture
model-entered counter supplies the denominator. Small-sample percentiles and process
peak RSS are observations, not a production SLA; production identity/model/Gateway/DM8
are outside this fixture. No prompt text or credentials are printed.

### `diagnose_dm_column_reflection.py`

Read-only comparison of DM8 catalog metadata, SQLAlchemy
`Inspector.get_columns()`, and BiSheng's shared `column_exists()` helper. Use it
when Alembic reports that a column already exists after the helper reported it
missing.

Run inside an API or worker container from `/app`; the default target is
`knowledge.metadata_fields`:

```bash
cd /app
/app/.venv/bin/python scripts/diagnose_dm_column_reflection.py
```

Specify another target or override the schema inferred from `database_url`:

```bash
/app/.venv/bin/python scripts/diagnose_dm_column_reflection.py \
  --schema BISHENG \
  --table knowledge \
  --column metadata_fields
```

The script never writes to the database. Exit `0` means reflection found the
column, exit `2` confirms a catalog/reflection mismatch, exit `3` means the
column is absent from the DM catalog, and exit `4` means the diagnostic itself
failed.

## Model Configuration Upgrade

### `backfill_model_pricing.py`

F016 upgrade step: gives every existing LLM model a price (`llm_model.config.pricing`) with the
same rule as saving a model in the admin UI — the built-in catalog price when the provider type and
model name match, otherwise 0 (free) — then gates the upgrade. Existing prices are never touched.
Run it after `alembic upgrade head` while the service is still stopped; the full sequence is in
`features/v3.1.0-beta1/016-credit-pricing/runbook.md`.

```bash
cd src/backend/
bash scripts/backfill_model_pricing.sh          # dry run: list what each model would get
bash scripts/backfill_model_pricing.sh apply    # write prices for models that have none
bash scripts/backfill_model_pricing.sh check    # gate: exit 0 passed, 2 something is missing
```

Models marked `default 0 (free)` in the dry run include paid cloud models whose names the catalog
does not know (for example Volcengine Ark endpoint IDs); they stay free until an admin sets a price.

Skipping the step does not stop conversations: a model without a price is billed as free (0 credits,
with a warning log) and shows "price missing" in the admin table until it is backfilled or priced.
An invalid stored price (fails the price schema) is treated the same way: the dry run lists it as
`replace invalid` with its old value, `apply` replaces it, and `check` fails until it is fixed.

### `migrate_model_token_configs.py`

Convert legacy LLM `config.max_tokens` into advanced `config.user_kwargs` while
preserving the effective limit and other parameters. Ollama writes `num_ctx`;
other LLM providers write `max_tokens`. Model IDs, status, tenant ownership and
provider daily-call quotas retain their values.

Run from `src/backend/` with the live service's `config` environment:

```bash
python scripts/migrate_model_token_configs.py --all-tenants
python scripts/migrate_model_token_configs.py --tenant-id 1
```

The CLI explicitly registers and initializes only its own database manager in
the shared application context, using the service settings. It closes that
manager in the same event loop on success, failure or cancellation; it does
not start the FastAPI lifespan or initialize unrelated storage clients.

Dry-run is the default. After draining model calls and stopping API/Worker/
Linsight configuration writers, use the new backend runtime and a fresh private
backup path to apply. Complete the target schema upgrade first:

```bash
python scripts/migrate_model_token_configs.py --all-tenants --apply \
  --backup-file /secure-backups/model-tokens-before.json
```

Any invalid legacy configuration blocks the entire batch. The script creates
an exclusive mode-0600 backup before writing; an existing backup path blocks
writes. Re-running migrated rows is a no-op. Reports contain identifiers and
counts; protect the backup because model configuration can contain credentials.
Restart API/Worker/Linsight after migration to clear process-local model caches.
Never delete daily-call Redis counters during this upgrade.

To restore from a reviewed backup in the same maintenance window:

```bash
python scripts/migrate_model_token_configs.py --all-tenants \
  --restore-backup /secure-backups/model-tokens-before.json
python scripts/migrate_model_token_configs.py --all-tenants --apply \
  --restore-backup /secure-backups/model-tokens-before.json \
  --backup-file /secure-backups/model-tokens-before-restore.json
```

Restore checks the saved identity and post-upgrade configuration before writing.
A later edit or a missing model blocks the batch; newly created models stay
intact. Fix reported conflicts before retrying. MySQL/DM8 JSON conversion runs
in Python; this procedure performs data maintenance outside Alembic revisions.
See [the feature upgrade runbook](../../../features/v3.0.0/model-discovery/upgrade.md).

### `verify_mcp_stdio_blocked.py`

Remote check that STDIO MCP is fail-closed after the 15025 freeze. Hits
`POST /api/v1/tool/mcp/test` (must return business code 15025), optionally
`POST /api/v1/tool/mcp/schema`, then `POST /api/v1/tool/mcp/refresh`. The probe
payload uses a non-existent command name and does not create tools.

```bash
cd src/backend
bash scripts/verify_mcp_stdio_blocked.sh --base-url http://HOST:7860 \
  --username admin --password '***'

BISHENG_PASSWORD='***' bash scripts/verify_mcp_stdio_blocked.sh \
  --base-url http://HOST:7860 --username admin
```

Hosts with `use_captcha` (login error “验证码错误” / `Kode verifikasi salah`)
write `mcp-stdio-login-captcha.png` and prompt, or take `--captcha AB12`.
Alternatively copy `access_token_cookie` from the browser and pass `--token`.

Exit `0` = required checks passed. `1` = login/network. `2` = `/mcp/test`
(or `/mcp/schema`) did not return 15025. `3` = refresh still reconnected a
saved STDIO tool.

## Self-check (3.2.0, F001)

`run_selfcheck.py` starts the required self-check items, waits for the result and prints
what did not pass. The release pipeline runs it on the test environment after a deployment.
It needs a running Celery worker, creates and removes temporary `selfcheck_` data, and the
report is also in the admin console.

```bash
docker exec <backend-container> python scripts/run_selfcheck.py                # exit 1 when a required item did not pass
docker exec <backend-container> python scripts/run_selfcheck.py --report-only  # exit 0 in that case
```

Exit code 2 means no result: no enabled super administrator, another run did not end within
7 minutes, the run was interrupted, or it took longer than `--timeout` (30 minutes).

## Export Scripts

### `export_daily_chat_messages.py`

Export 日常模式（`flow_type = 15`）对话内容，默认导出最近 30 天消息并按会话聚合为 JSON。

Usage:

```bash
PYTHONPATH=./ .venv/bin/python scripts/export_daily_chat_messages.py
PYTHONPATH=./ .venv/bin/python scripts/export_daily_chat_messages.py --days 7
PYTHONPATH=./ .venv/bin/python scripts/export_daily_chat_messages.py --format csv
PYTHONPATH=./ .venv/bin/python scripts/export_daily_chat_messages.py --tenant-id 3
PYTHONPATH=./ .venv/bin/python scripts/export_daily_chat_messages.py --full-session
```

Options:

- `--config`: 指定配置文件，默认取环境变量 `config`，否则使用 `config.yaml`
- `--days`: 最近多少天，默认 `30`
- `--format`: `json` 或 `csv`
- `--tenant-id`: 仅导出指定租户
- `--user-id`: 仅导出指定用户
- `--chat-id`: 仅导出指定会话
- `--include-deleted`: 包含已删除会话
- `--full-session`: 只要会话在时间窗口内活跃，就导出该会话的全部消息

## Verification Scripts

### `verify_open_mcp.py`

Verify the F067 Streamable HTTP MCP endpoint with the official MCP client. The
script initializes the connection, lists the tools visible to the supplied API
key or PAT, compares them with an explicit expected profile in both directions, and can
optionally invoke one of the three read-only tools. It never prints the
credential and does not expose write or destructive calls.

Run from `src/backend/`:

```bash
export BISHENG_MCP_URL=https://bisheng.example.com/api/v2/mcp
export BISHENG_API_KEY='<full-scope-api-key>'
.venv/bin/python scripts/verify_open_mcp.py --expected-profile full
```

Optional read-only smoke calls:

```bash
.venv/bin/python scripts/verify_open_mcp.py \
  --expected-profile full \
  --call-tool bisheng_knowledge_list \
  --arguments-json '{"type":0,"page_size":1}'

.venv/bin/python scripts/verify_open_mcp.py \
  --expected-profile full \
  --call-tool bisheng_knowledge_file_list \
  --arguments-json '{"knowledge_id":123,"page_size":1}'
```

Use `--expected-profile pat` for a PAT, which must expose exactly the three
read-only tools. `--expected-profile scope-filtered` is diagnostic-only for an
intentionally restricted API key: it still rejects tools outside the F067
allowlist, but does not prove that all ten release tools are present.

```bash
export BISHENG_API_KEY='<personal-access-token>'
.venv/bin/python scripts/verify_open_mcp.py --expected-profile pat
```

For delegated service-account mode, add `--on-behalf-of <external-user-id>`.
Use `--end-user <partition>` only for the existing end-user partition mode;
the two headers are mutually exclusive. To keep secrets out of shell history
and process arguments, the credential is accepted only through the environment
variable named by `--api-key-env` (default `BISHENG_API_KEY`). Exit codes are
`0` for success, `2` for missing/invalid local configuration, `3` for a
connection/protocol failure, and `4` for an allowlist or tool-call failure.

## Permission Scripts

For an existing F048 installation, run the model publisher below in the release
maintenance window even when its dry-run says the model is already current.
Model equality does not establish that historical service-account resource
markers exist. This is an explicit deployment operation: container startup,
`alembic upgrade head`, and `scripts/deploy.sh update` do not run data repairs.

For a first migration from pre-F048 ReBAC, use `migrate_f048_permission_data.py`;
its resource projection already writes both `user:*` and `service_account:*`
markers at every hierarchy level. Do not repeat the first migration to repair
an existing F048 installation. Legacy RBAC environments must first complete
the 2.5.x upgrade stage described below.

### `repair_deleted_app_grants.py`

Close the permission gate of hosted apps deleted before the 2026-09-16 delete
fix (`AppStateService.delete` used to re-read the permission record after
flipping the app to `deleted`, got 19003, and skipped the delete projection, the
delete audit and the lifecycle hooks). F048's delete plan removes only the
`permission_enabled` markers on the object; grant links, `custom_mode` and
visible-projection tuples stay, as after deleting any F048 resource. The script
lists deleted apps that still carry `permission_enabled` and, with `--apply`,
projects the removal using the pre-deletion record. Dry-run is the default.

```bash
cd src/backend
PYTHONPATH=./ .venv/bin/python scripts/repair_deleted_app_grants.py                  # list only
PYTHONPATH=./ .venv/bin/python scripts/repair_deleted_app_grants.py --apply          # repair all
PYTHONPATH=./ .venv/bin/python scripts/repair_deleted_app_grants.py --apply --app-id <app_id>
```

Exit code 1 means at least one app still has a `permission_enabled` marker after `--apply`.

### `cleanup_f048_user_group_admin_grants.py`

Audit and revoke resource Grant sources assigned to one user group's
administrator userset (`user_group:<id>#admin`). The command does not change
group administrator membership, ordinary member Grants, protected creator
sources, or unrelated assignments. It retires selected assignee rows through
the normal F048 Grant projection service so the SQL control plane, durable
projection ledger, flattened `visible` sources, and OpenFGA tuples remain
consistent.

Run a dry-run first from `src/backend/` with the live `config`. The default
batch contains at most 100 resources:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python \
  scripts/cleanup_f048_user_group_admin_grants.py \
  --tenant-id 1 \
  --user-group-id 2
```

The report identifies the exact Store/model/Catalog pin, selected assignees,
resource/model/source breakdown, blockers, remaining resource count, resume
cursor, and `plan_checksum`. The safest apply mode requires a maintenance
window: stop ingress and all API/Worker/Linsight processes, wait for F048
heartbeat TTLs to expire, then repeat the same selection arguments with all
confirmation values from the immediately preceding dry-run:

```bash
PYTHONPATH=./ .venv/bin/python \
  scripts/cleanup_f048_user_group_admin_grants.py \
  --tenant-id 1 \
  --user-group-id 2 \
  --apply \
  --operator-id <operator-user-id> \
  --confirm-store-id <store-id> \
  --confirm-model-id <model-id> \
  --confirm-plan-checksum <plan-checksum>
```

If the service cannot be stopped, an online apply is available only when the
operator has confirmed that no new matching `user_group:<id>#admin` Grants can
be created during the run. It processes resources serially, defaults to a
100-ms delay between resources, and stops if the per-resource version or exact
source identity changes concurrently:

```bash
PYTHONPATH=./ .venv/bin/python \
  scripts/cleanup_f048_user_group_admin_grants.py \
  --tenant-id 1 \
  --user-group-id 2 \
  --apply \
  --online \
  --delay-ms 100 \
  --operator-id <operator-user-id> \
  --confirm-store-id <store-id> \
  --confirm-model-id <model-id> \
  --confirm-plan-checksum <plan-checksum>
```

Maintenance apply refuses active F048 runtime heartbeats and in-flight
projection operations. Both modes refuse non-current Grant/resource
projections, non-`CUSTOM` resources, protected sources, changed candidates, or
a mismatched confirmation. Use repeatable `--resource-type` filters for a
narrower rollout. When the report has more resources, review the next dry-run
with `--after-assignee-id` set to the last successful
`resume_after_assignee_id`; never advance the cursor past a failed resource.
For an explicitly reviewed full-type cleanup, `--max-resources` accepts up to
50,000 resources while remaining bound to one exact plan checksum. `--quiet`
suppresses routine runtime logs but keeps JSON reports and failures visible.

Deleted assistant/workflow rows can leave an active permission mirror that the
business resolver intentionally rejects. Such an orphan is blocked by default.
After verifying the resource is absent, repeat both dry-run and apply with
`--allow-orphan-applications`; the apply path asks the owning business loader to
confirm absence before constructing a target from the CURRENT permission mirror
and still uses the normal Grant/projection mutation.

Unpublished knowledge spaces/libraries are also rejected by the normal visible
target resolver. After verifying that these lifecycle states should have their
administrator Grants retired, repeat dry-run and apply with
`--allow-unpublished-knowledge-containers`. The fallback accepts only a valid
record from the owning knowledge loader, requires a non-`PUBLISHED` status and
an exact tenant/identity/version match, then continues through the normal
Grant/projection mutation.

Deleted knowledge containers require the separate
`--allow-orphan-knowledge-containers` flag. The owning loader must confirm that
the record is absent, while the permission mirror must remain CUSTOM/CURRENT
with one consistent version and parent scope; the script then uses the same
normal Grant/projection mutation.

### `publish_authorization_model_change.py`

Publish the OpenFGA Authorization Model generated by the current code and move
the CURRENT Permission Catalog pin to it. Use this when the authorization-model
DSL changed but the existing F048 control-plane actions/models and Grant data do
not need a formal data migration, or when historical service-account resource
markers need repair under the current model.

Run dry-run first from `src/backend/` with the live `config`:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python scripts/publish_authorization_model_change.py
```

The report prints the current Store/model/Catalog pin, the latest OpenFGA model
observed in the Store, the code-generated target model checksum, and whether a
model publish or Catalog cutover is required. `service_account_marker_tuple_count`
is the expected marker count from CURRENT SQL resource modes, not the number of
missing tuples. Apply requires an explicit Store
and checksum confirmation copied from the immediately preceding dry-run:

```bash
PYTHONPATH=./ .venv/bin/python scripts/publish_authorization_model_change.py \
  --apply \
  --confirm-store-id <store-id> \
  --confirm-target-model-checksum <target-model-checksum> \
  --operator-id <operator-user-id>
```

Action scopes follow the code: a resource type the CURRENT Catalog has never
scoped receives the scopes `ACTION_RESOURCE_SCOPES` gives it, while types the
Catalog already knows keep their current scopes. Custom permission models are
republished unchanged, including their F118 visibility provenance
(`visibility_only_resource_types`, `visibility_level`, `retired_use_level_floor`).

After apply and before starting the services, `--verify` checks read-only that
the CURRENT Catalog passes the same consistency check every process runs at
startup and carries the code's model checksum and action scopes. It prints
`"verified": true` or the list of problems and exits 3:

```bash
PYTHONPATH=./ .venv/bin/python scripts/publish_authorization_model_change.py --verify
```

Apply refuses active F048 runtime heartbeats, in-flight permission projection
operations, a write-fenced CURRENT Catalog, or a confirmation mismatch. It
idempotently ensures `service_account:*` `permission_enabled` and the existing
`custom_mode`/`inherit_mode` on every CURRENT resource, including nested folders
and files, then verifies them with higher consistency. It preserves CUSTOM
boundaries, existing parent edges, and per-account Grants. This also runs before
the `already_current` result; `service_account_marker_tuples_verified` records
successful verification. A write or verification failure exits nonzero.

On the `already_current` path it also ensures the CURRENT Catalog's own
`service_account:*` markers (`active`, and `enabled_marker` / `<action>_marker` /
`grant_level_<n>_marker` on every model release), compiled with the same rule a
publish uses; `service_account_catalog_marker_tuples_verified` records them. A
Catalog released before service accounts joined the model (2026-09-09) carries
only `user:*` markers there, so every action a service account receives through
a model (edit, use, manage_permission ...) was denied until this ran. The user
half of the Catalog is never touched.

When the model changes, it publishes or reuses the immutable model in the same
Store and its `authorization_model_release`. It verifies the markers against
that target model before publishing a no-op Permission Catalog release bound
to it and retiring older active model-release rows. It does not
create or modify a formal `permission_migration_run`, does not rewrite Grants,
and does not clean legacy tuples such as `public_reader`.
Stop ingress and all API/Worker/Linsight processes before apply, wait for their
runtime heartbeats to expire, and restart them only after success. Run the
command from an independent maintenance process/container using the same live
configuration. If canonical Grant visible projections also need rebuilding,
use `reconcile_f048_visible_projection.py` instead.

Verification and repeat deployments:

```bash
PYTHONPATH=./ .venv/bin/python scripts/publish_authorization_model_change.py --verify
```

The publisher adds code-defined scopes only for resource types the Catalog
has never scoped, preserving existing narrowed scopes, action policy, standard
model selections and custom visibility provenance. It publishes through
CatalogService so SQL actions/models, the full publication checksum, staged
OpenFGA model tuples and CURRENT markers agree. A matching model with missing
scopes or an invalid Catalog still requires publication. `--verify` is read-only
and runs the actual SQL startup checker plus physical OpenFGA discovery; it
must pass before services restart. Every successful apply also runs this check.

Interrupted PROJECTING/COMMITTED publication resumes with the same code,
operator and base Catalog; another operator's fence and FAILED_CLOSED remain
blocked. Expired drafts and changed impact bindings require a new reviewed
publication, not an overwritten checksum. Publication keys include the base
Catalog, so repairing a later Catalog under the same model does not reuse an
older completed draft.

Cost: build and the two pre-commit checks each scan candidate Grants in pages
of at most 200; their model-impact bindings also read current Grant references.
No user-by-resource product is enumerated. A no-op checks the small Catalog and
existing service-account marker sets without scanning Grant impact again.
The 200/400-Grant regression records scan rows, SQL calls, tuple writes, memory
and time; local SQLite/in-memory transport timings are not a production window.

### `cleanup_f048_public_reader_tuples.py`

Audit and delete stale `user:* public_reader -> knowledge_space:<id>` OpenFGA
tuples written by older F048 public-space logic. Public square discovery is no
longer a permission grant, so the hotfix model ignores these tuples; this
script physically removes the old Store data after review.

Run dry-run first from `src/backend/` with the live `config`:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python scripts/cleanup_f048_public_reader_tuples.py
```

The dry-run prints `store_id`, `model_id`, `stale_tuple_count`, the exact tuple
list, and `cleanup_checksum`. Apply requires copying both confirmations from
the immediately preceding dry-run:

```bash
PYTHONPATH=./ .venv/bin/python scripts/cleanup_f048_public_reader_tuples.py \
  --apply \
  --confirm-store-id <store-id> \
  --confirm-cleanup-checksum <cleanup-checksum>
```

Use repeated `--object knowledge_space:<id>` flags for a scoped cleanup. Apply
exits without deleting if the Store ID or checksum does not match.

### `reconcile_f048_visible_projection.py`

Audit and repair environments that already completed an older F048 data
migration before the final flattened-visible and service-account marker design.
The command also mirrors each CURRENT resource's `permission_enabled` and
`custom_mode`/`inherit_mode` state to `service_account:*`. The command is
available in production as well as development/test; safety comes from the
same maintenance and consistency gates, not from an environment-name allowlist.

Run dry-run first from `src/backend/` with the live `config`:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_visible_projection.py
```

The JSON report includes canonical Grant/assignee source counts, persisted
source differences, service-account resource marker counts, and the
deduplicated expected tuple count/checksum. Add an explicit Store scan to
report missing and orphan direct `visible` tuple keys:

```bash
PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_visible_projection.py \
  --audit-orphan-tuples \
  --orphan-object folder:97394
```

The audit treats the union of canonical Grant sources and every ACTIVE SQL
visible-source contribution as supported, so non-Grant system/resource sources
are not classified as orphans. With `--orphan-object`, it uses an exact OpenFGA
Read for those resources and prints the scoped anomaly set plus a stable cleanup
checksum. Repeat the flag to select more than one reviewed resource. Omit it to
scan the whole Store and select every audited orphan.

For apply, stop ingress traffic and all API/Worker/Linsight processes, wait for
their F048 heartbeat TTL to expire, and copy the dry-run `store_id` into the
explicit confirmation:

```bash
PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_visible_projection.py \
  --apply \
  --confirm-store-id <store-id> \
  --operator-id <operator-user-id> \
  --allow-model-upgrade
```

`--allow-model-upgrade` is required only when dry-run reports that CURRENT
still points at an older F048 model. Apply exits with code `3` before writing
when Store confirmation differs, a runtime heartbeat or projection operation
is active, the CURRENT Catalog has an unrelated/non-resumable fence, canonical
SQL data is incomplete, or stale source projections would require a classified
revocation. It publishes/reuses the final immutable model in the same Store,
ensures every Grant-derived direct `visible` tuple and service-account resource
state marker in batches of at most 90 with OpenFGA duplicate-ignore semantics,
verifies them with higher consistency, then activates the rebuilt Grant source
rows and publishes a no-op Catalog release bound to the new Authorization Model
release. It does not create or modify a formal `permission_migration_run`.
Re-running after an interruption is forward-only and idempotent.

To delete reviewed orphan tuple keys, keep the maintenance window in place and
copy both `store_id` and `orphan_tuple_checksum` from the immediately preceding
dry-run:

```bash
PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_visible_projection.py \
  --apply \
  --audit-orphan-tuples \
  --orphan-object folder:97394 \
  --cleanup-orphan-tuples \
  --confirm-orphan-checksum <orphan-tuple-checksum> \
  --confirm-store-id <store-id> \
  --operator-id <operator-user-id>
```

Cleanup is an independent operation: it does not backfill or retire SQL source
rows and does not publish an Authorization Model/Catalog release. It is refused
if the selected orphan set changes. Each resource is fenced by its current
permission version, each exact delete is recorded as a
`VISIBLE_ORPHAN_CLEANUP` projection operation, and higher-consistency reads must
confirm that no selected orphan direct tuple remains. Other unselected anomalies
are untouched. Effective `visible` checks can still be true through an inherited
parent; the audit verifies exact direct tuple presence instead.
Restart all permission-using processes after success; they discover the latest
model through the stable Store name and validate the new SQL CURRENT Catalog
pin.

### `reconcile_f048_projection_operations.py`

Inspect and recover explicitly selected F048 permission projection ledger
operations. The script validates tenant ownership, the live Catalog/OpenFGA
Store and model pin, durable tuple rows, and the resource projection fence. It
then delegates recovery to the normal projection reconciler; it never updates
ledger status or OpenFGA tuples directly.

Run from `src/backend/` with the same `config` value as the live service. The
default is dry-run:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python \
  scripts/reconcile_f048_projection_operations.py \
  --tenant-id 1 11 15 18
```

After reviewing every `preflight` record, apply the recovery:

```bash
PYTHONPATH=./ .venv/bin/python \
  scripts/reconcile_f048_projection_operations.py \
  --tenant-id 1 11 15 18 --apply
```

The command exits with code `3` without writing if an operation is from a
different tenant, uses a different Store/model pin, has an incomplete ledger,
is `FAILED_CLOSED`, or no longer owns the expected resource projection fence.
Exit code `4` indicates an unexpected runtime/infrastructure failure. Re-run
is safe: already `FINALIZED` operations are verified and skipped. Catalog
publish should only be retried when the final `remaining_active` report is
empty.

### `reconcile_f048_system_owned_resources.py`

Audit and repair missing F048 projections for business-verified platform
resources. `--resource-type` selects the inventory (repeatable; default `tool`):
`tool` covers preset tool categories (`is_preset=1 AND is_delete=0`), regardless
of historical `user_id`; `dsh_market_plugin` / `dsh_market_workbench` cover
approved historical system imports (`publisher_user_id IS NULL`), deleted ones included, so a
restoring re-import keeps its grants (F022 upgrade backfill, see
`features/v3.1.0/003-dsh-market-permission/upgrade-guide.md`). Employee imports,
pending/rejected imports and cloud workbenches are excluded; their owners and
approval flows control authorization. Preset dashboards are intentionally
excluded: they are ordinary resources owned by the first super administrator.
The reconciler does not infer system ownership from the resource-type
allowlist alone.

The default dry-run reports missing/non-current modes. CURRENT resources retain
their current authorization, including a revoked all-member grant. Bootstrap
never requires or restores legacy public `user:*` visibility/use markers.
`missing_count` counts resources without a mode.
Dry-run writes no permission modes, operations, grants, or tuples:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python \
  scripts/reconcile_f048_system_owned_resources.py
```

After reviewing the Store ID and exact resource list, apply with an explicit
Store confirmation and audit operator:

```bash
PYTHONPATH=./ .venv/bin/python \
  scripts/reconcile_f048_system_owned_resources.py \
  --apply \
  --confirm-store-id '<dry-run store_id>' \
  --operator-id 1
```

Apply calls `authorize_system_owned` only for absent modes, creating a revocable
all-member grant for the owning tenant through the durable projection protocol.
CURRENT resources are not changed. Non-CURRENT resources remain blocked and
must use the original bootstrap ledger to resume; other operations require
the ordinary operation/FAILED_CLOSED recovery scripts.

For the enterprise market upgrade, publish and verify the matching Authorization
Model/Catalog first, then run the following from `src/backend/` with the live
`config`. Back up both the business and OpenFGA databases and keep services
stopped during the maintenance window:

```bash
# Preview: inspect store_id and every selected resource (no writes).
PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_system_owned_resources.py \
  --resource-type dsh_market_plugin --resource-type dsh_market_workbench
# Apply: only missing registrations are created; existing grants stay unchanged.
PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_system_owned_resources.py \
  --resource-type dsh_market_plugin --resource-type dsh_market_workbench \
  --apply --confirm-store-id '<preview store_id>' --operator-id 1
# Verify: a separate read-only pass; exit 3 if any registration is incomplete.
PYTHONPATH=./ .venv/bin/python scripts/reconcile_f048_system_owned_resources.py \
  --resource-type dsh_market_plugin --resource-type dsh_market_workbench --verify
```

Require `verified: true`, `remaining_missing_count: 0` and
`remaining_blocked_count: 0` before restarting. Unlike a successful preview,
`--verify` fails for missing/non-CURRENT rows. It checks SQL registration states
and the live permission runtime pin; it does not audit every OpenFGA tuple.
After restarting, verify a permission dialog and resource visibility with an
ordinary employee as well as an administrator. Re-running apply preserves
existing grants, including revoked all-member access.

For an existing installation upgrading from public markers, use the explicit
`migrate_capability_authorization.py` procedure after publishing the matching
authorization model and Catalog. This bootstrap command does not migrate or
reset existing grants and does not audit actual tuples against the SQL ledger.

### `recover_f048_failed_closed_projection.py`

Forward-recover one explicitly selected F048 resource operation that has
already entered `FAILED_CLOSED`. This is separate from ordinary reconcile: it
uses the operation ledger's frozen AFTER state, reads the exact live tuples
with higher consistency, and proposes only the missing writes and surplus
deletes. It never derives authorization intent from staged SQL rows and never
updates SQL or OpenFGA directly.

Run a dry-run first from `src/backend/` with the same `config` as the service:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python \
  scripts/recover_f048_failed_closed_projection.py \
  --tenant-id 1 \
  --resource-type knowledge_space \
  --resource-id 4166
```

The dry-run prints the live Store/model pins and a
`recovery_confirmation_checksum` bound to the exact correction proposal. Copy
those three values into the apply command:

```bash
PYTHONPATH=./ .venv/bin/python \
  scripts/recover_f048_failed_closed_projection.py \
  --tenant-id 1 \
  --resource-type knowledge_space \
  --resource-id 4166 \
  --apply \
  --confirm-store-id '<dry-run store_id>' \
  --confirm-model-id '<dry-run model_id>' \
  --confirm-recovery-checksum '<dry-run recovery_confirmation_checksum>'
```

The script resolves the active operation from the resource mode row; operators
do not need to discover or enter an operation ID. The resolved ID remains in
the dry-run output for audit. Apply is refused when tenant, resource scope,
operation ownership, expected
version, CURRENT Catalog Store/model pin, durable ledger checksum, or the live
tuple proposal changed after dry-run. The correction must fit one atomic
OpenFGA write (at most 90 tuples). Only resource scopes are supported; external
business-owned scopes such as department remain manual-analysis cases. A
successful run higher-consistency verifies the full AFTER state, finalizes the
staged SQL rows, advances the resource version, and ends at
`operation=FINALIZED` plus `resource projection_state=CURRENT`. Re-running a
finalized operation only verifies and skips it.

### `migrate_f048_permission_data.py`

Legacy `user_group:<id>#admin` resource `manager`/`can_manage` tuples are
retired with an INFO audit item instead of becoming F048 Grants or visible
contributions. User groups no longer grant resource management separately to
administrators. These tuples are not reassigned to `#member`; existing member
Grants and protected resource creators still migrate normally. The retired
F006 RBAC-to-ReBAC scripts are no longer shipped on this release line.

Formal, forward-only migration from the legacy relation-model Config and
resource tuples to the F048 Catalog / Model / Grant control plane. This is the
only F048 business-data migration entry point. Alembic remains DDL-only, and
the service never invokes this script from API startup, Celery, or Linsight.

Upgrade prerequisite for legacy RBAC environments:

1. Upgrade to a 2.5.x release that ships F006. Follow that release's schema
   and data-upgrade instructions, then run its F006 RBAC-to-ReBAC migration
   and verification. Require zero permission regressions and verify resource
   access with a non-admin account before continuing.
2. Upgrade from the verified 2.5.x environment to the target release while
   retaining its database and OpenFGA Store, then run the F048 migration and
   verification below. F048 consumes the existing ReBAC tuples; it does not
   replace F006's conversion of legacy `roleaccess` rows.

Do not skip the 2.5.x stage for a pure RBAC environment or restore/run F006
inside an F048 deployment. Existing pre-F048 ReBAC environments that have
already completed F006 do not need to repeat that stage.

Run every command from `src/backend/` with the same `config` value as the live
deployment.

Normal Compose upgrade flow:

```bash
docker compose pull
docker compose up -d
docker exec -it <backend-container> bash

cd /app
PYTHONPATH=./ .venv/bin/python scripts/migrate_f048_permission_data.py migrate --apply
PYTHONPATH=./ .venv/bin/python scripts/migrate_f048_permission_data.py verify --run-id <run-id>
exit

docker compose restart backend backend_worker
```

Migration traffic control is an operator responsibility; the application does
not couple `/health` or a global HTTP/WebSocket middleware to F048 migration
state. If the deployment splits Celery/Linsight into additional Compose
services, include all backend process services in the final restart.
API, Celery, and Linsight register the permission runtime as a lazy application
Context; Store/model/Catalog validation and the ready heartbeat begin only on
the first permission operation in that process. Department projection is a
separate lazy Context and initializes only on the first department mutation
that needs an OpenFGA projection.

#### D0/D1 prerequisites

1. Update the backend image and start the normal Compose services. Before
   migration, use the deployment platform or ingress to stop business traffic.
   When the latest OpenFGA model is still the predecessor model,
   API/Worker/Linsight do not initialize the F048 permission runtime or publish
   a ready heartbeat. Celery/Linsight task consumption remains paused until the
   post-migration restart. Use the migration command output and exit code as the
   authoritative operational status; `/health` remains a process-liveness
   check.
2. Enter the backend container. Confirm the configured stable OpenFGA Store
   name. The script discovers the unique matching Store and latest source
   model, persists both IDs in the durable migration run, and prints them for
   the change ticket; operators do not query or copy them into configuration.
3. The API entrypoint has already run `alembic upgrade head`. Verify the
   database revision and the single code head:

   ```bash
   export config=config.yaml
   PYTHONPATH=./ .venv/bin/alembic current
   PYTHONPATH=./ .venv/bin/alembic heads
   ```

   Both commands must identify `f048_visible_source_projection` as the head.
   Its predecessor `f048_migration_item_message_longtext` widens the frozen
   source payload column before the data script records large legacy Config
   values; the head then creates the single-slot visible source projection
   table required by migration and D4 verification.
4. Do not proceed if Redis is unavailable, a ready F048 runtime heartbeat
   remains, dashboard tenant attribution is ambiguous, an unresolved failed
   tuple exists, or the source watermark changes between scans.

No Store/model ID or manual stop acknowledgement is required. The script
checks schema, the unique named Store, Redis readiness heartbeats, and two
identical source scans.

#### D2/D3 migrate

From the started backend container, use its normal OpenFGA
connection/Store-name configuration:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python scripts/migrate_f048_permission_data.py \
  migrate \
  --apply
```

The command creates one durable run, publishes one new immutable model in the
same Store, writes SQL rows in batches of at most 500 and OpenFGA tuples in
batches of at most 90, verifies target tuples with higher consistency, then
removes only the recorded legacy tuples. The two legacy Config rows remain
read-only as migration/debug evidence and are never used by the F048 runtime.
The script prints the run ID; record it in the change ticket.

If the process exits before `VERIFYING`, leave the automatic migration gate in
place, fix the forward path, and resume the same run:

```bash
PYTHONPATH=./ .venv/bin/python scripts/migrate_f048_permission_data.py \
  migrate \
  --run-id <run-id> \
  --apply
```

Resume uses the frozen source facts stored in `permission_migration_item`; it
does not infer a new plan from a partially rewritten Store. Repeating a
completed batch is idempotent.

#### D4 verify and runtime discovery

After migrate reports `VERIFYING`, leave the automatic migration gate in place
and do not restart the processes yet. Do not query Store/model/Catalog tables
for values to copy into configuration. The migration always reuses the durable
Store, source model and target model pinned by the original run; operators
cannot replace them with command-line parameters. Then run:

```bash
PYTHONPATH=./ .venv/bin/python scripts/migrate_f048_permission_data.py \
  verify --run-id <run-id>
```

Verification independently rebuilds source and target checksums, requires one
traceable visible contribution for every legal assignee, validates the
deduplicated direct `visible` aggregate and complete streamed enumeration,
checks high-risk dashboard/download semantics, preserves allowed Store facts,
requires the run target release to be the one referenced by the SQL CURRENT
Catalog, and requires unattributed visible tuples, legacy tuples and blockers
to be zero. The report still records the retained legacy Config count for
audit, but that count does not block verification. Success moves the run to
`READY_TO_START`; restart API and Worker processes so they discover the new
F048 model and automatically remove the migration gate.

At D5 each process resolves the unique Store by stable `store_name`, selects
its latest model, and requires the discovered Store/model/checksum to equal the
ACTIVE authorization release referenced by the SQL CURRENT Catalog. Each
Check/List/Write then sends that resolved model ID explicitly. A duplicate
Store name or missing Store/model still fails startup. A predecessor checksum
keeps the process alive but not ready for the explicit migration; after the
post-migration restart, any model/Catalog mismatch fails readiness.

There is no preview, dry-run, cleanup, rollback, Store replacement,
intermediate permission model, relation-slot switch, second migration, or
automatic API/Celery startup migration. A failure keeps maintenance active and
is repaired only by a forward fix against the same run and target model.

Exit codes:

- `0`: command completed successfully
- `3`: a migration or verification safety gate blocked progress
- `4`: unexpected runtime/infrastructure failure; traceback is printed

### `upgrade_f048_authorization_model.py` / `.sh`

Compatibility entry point for `publish_authorization_model_change.py` above.
`plan`, `apply`, and `verify` delegate to the same complete Catalog publisher.
The old direct SQL update was unsafe: it stored the action checksum as the full
Catalog checksum, omitted model tuple publication, and verified only the `app`
action joins. A matching authorization model did not imply a usable Catalog.

```bash
cd src/backend/
export config=config.yaml
bash scripts/upgrade_f048_authorization_model.sh plan
bash scripts/upgrade_f048_authorization_model.sh apply \
  --confirm-store-id STORE_ID \
  --confirm-target-model-checksum TARGET_CHECKSUM \
  --operator-id OPERATOR_USER_ID
bash scripts/upgrade_f048_authorization_model.sh verify
```

Copy the Store ID and target checksum from the preceding plan. Stop ingress
and all API/Worker/Linsight processes and wait for their runtime heartbeats to
expire before applying. `rollback` and `--allow-live` now fail before any write:
changing a SQL pin alone cannot roll back the immutable model selected by
runtime discovery. Use a reviewed forward publication for recovery; do not
manually edit CURRENT checksums or pointers.

Exit codes: `0` success, `2` invalid arguments, `3` a safety gate blocked
progress, `4` unexpected runtime failure.

### `benchmark_f048_permission_paths.py`

Reproducible BENCH-01 harness for the single F048 OpenFGA model. It prepares a
deterministic dataset in an operator-created benchmark Store, then measures
Check, BatchCheck 20/50/100, ListObjects direct/department/group/inherit/
multi-grant and 10/100/1000 result sets, plus the default business
cursor+BatchCheck path. The report contains P50/P95/P99, result checksums,
error rate, and request-correlated OpenFGA `dispatch_count` /
`datastore_query_count`.

The script refuses production environment names, never creates or switches a
Store, never runs data migration, and never maintains an old/new model pair.
`prepare` writes only a new F048 model and the benchmark namespace into the
explicit Store. Use a disposable Store.

The repository fixture
`test/permission/fixtures/f048_bench_contract.synthetic.json` is checksum-pinned
but explicitly synthetic. It only validates the harness. A formal release
BENCH-01 run must replace it with a checksum-pinned, production-derived
sanitized distribution; `--allow-synthetic` can never produce
`release_ready=true`.

Prepare from `src/backend/`:

```bash
PYTHONPATH=./ .venv/bin/python scripts/benchmark_f048_permission_paths.py \
  prepare \
  --environment performance \
  --api-url http://127.0.0.1:8080 \
  --store-id <dedicated-benchmark-store> \
  --expected-contract-checksum <fixture-checksum> \
  --apply
```

Capture OpenFGA JSON logs for only the benchmark window, then run the model ID
printed by `prepare`:

```bash
PYTHONPATH=./ .venv/bin/python scripts/benchmark_f048_permission_paths.py \
  run \
  --environment performance \
  --api-url http://127.0.0.1:8080 \
  --store-id <same-benchmark-store> \
  --model-id <f048-model-id> \
  --fixture <production-derived-sanitized-fixture.json> \
  --expected-contract-checksum <fixture-checksum> \
  --openfga-log <openfga-benchmark.jsonl> \
  --output <bench-01-report.json>
```

Exit codes:

- `0`: all performance/semantic/observability gates passed
- `2`: unsafe environment, invalid fixture, or checksum/pin mismatch
- `3`: a measured gate failed or the fixture is not release-eligible
- `4`: unexpected runtime/infrastructure failure

> F048 business-data conversion has exactly one entry point:
> `migrate_f048_permission_data.py`. Legacy relation-template and permission
> repair CLIs were removed because they cannot run against the F048 model.

### `migrate_workstation_models_to_workbench.py`

One-off migration for moving the legacy daily-workbench model list from the
global `config.key = "workstation"` row into the default tenant's
`tenant_system_model_config.key = "linsight_llm"` row.

Behavior:

- reads `workstation.models` from `config`
- writes only to default tenant `tenant_id = 1`
- if Root already has `linsight_llm`, merges by updating only `models`
- if Root does not have `linsight_llm`, creates a new row
- preserves legacy `workstation.models`; later UI save flows can handle cleanup/overwrite

Usage:

```bash
PYTHONPATH=./ .venv/bin/python scripts/migrate_workstation_models_to_workbench.py
PYTHONPATH=./ .venv/bin/python scripts/migrate_workstation_models_to_workbench.py --apply

bash scripts/migrate_workstation_models_to_workbench.sh
bash scripts/migrate_workstation_models_to_workbench.sh apply
```

Options:

- `--apply`: perform writes; default is dry-run

Legacy F006/F033/F034/F040 permission migration, relation-model backfill, and
channel-member repair CLIs were removed by F048. They target retired
`permission_id`/relation-template/Config semantics and are not valid after the
formal F048 migration. Historical feature documents may still describe the
commands that existed in those releases; do not reconstruct or run them on an
F048 deployment.

## Linsight Scripts (F035)

### `migrate_sop_to_skill.sh` / `migrate_sop_to_skill.py`

> **Upgrade-required (< v2.6 → v2.6, F035 step 4 of 4) — MANUAL.** Run after
> `alembic upgrade head`. Unlike the F035 menu/model backfills (steps 2/3, which
> auto-run at startup), this SOP→Skill data migration is **not** auto-run — it
> writes object storage and is heavier, so it stays a manual ops script. Part of
> the F035 upgrade checklist — see `docs/architecture/08-deployment.md` → 升级 checklist.

One-shot migration of legacy `linsight_sop` rows into tenant custom skills
(a `linsight_skill` row + its bundle object in storage).
`display_name` keeps the original (Chinese) SOP name; the skill ID is a
pypinyin slug; `metadata.sop-id` makes re-runs idempotent. The skill description
uses the SOP's own description, falling back to the SOP name when absent (no LLM
call — a skill description is mandatory and can never be blank). Prints and writes
a JSON migration summary (ops artifact — there is no in-product migration report).

Usage (from `src/backend/`, dry-run by default):

```bash
bash scripts/migrate_sop_to_skill.sh                       # dry-run, all tenants
bash scripts/migrate_sop_to_skill.sh apply                 # persist
bash scripts/migrate_sop_to_skill.sh --tenant-id 2 apply   # single tenant
```

Options: `--apply` (persist), `--tenant-id <id>`,
`--report-file <path>` (default `./migrate_sop_to_skill_report.json`).

### `migrate_skills_to_object_storage.py`

> **Upgrade-required (→ v3.0) — run on EVERY host that has served the API.**
> Startup performs a deliberately narrow version of this automatically; the script
> is what resolves everything the self-heal refuses to guess at. See
> `docs/architecture/08-deployment.md` → 升级 checklist.

Skill bundles used to be authoritative on the node's local disk, so an upgraded
deployment has rows whose `content_hash` is empty and whose bytes exist only on
whichever host wrote them — those skills silently fail to load. This publishes
them to object storage and repoints the row.

The startup self-heal only publishes a bundle whose local byte count matches what
the row recorded, and skips `source='builtin'` rows (the seeder republishes those
from the image). Anything else — a size mismatch, or a bundle held by a different
host — is logged **by name** and left for this script.

Idempotent: a row that already resolves is skipped; publishing the same bundle
twice writes the same content-addressed object. Dry-run by default.

```bash
PYTHONPATH=./ .venv/bin/python scripts/migrate_skills_to_object_storage.py             # dry-run
PYTHONPATH=./ .venv/bin/python scripts/migrate_skills_to_object_storage.py --apply
```

Options: `--apply`, `--tenant-id <id>`, `--legacy-root <path>` (defaults to
`linsight_conf.skills_root`). Prints a JSON report; a non-empty `unresolved` list
means those bundles live on another host — run it there too.

### `restore_skills_to_local.py`

> **Rollback aid only.** Needed before rolling BACK to a release that reads skill
> bundles from `SKILLS_ROOT` instead of object storage.

Writes every skill bundle back to the legacy on-disk layout. Skills created or
edited while the newer release was running exist only as objects; the older code
looks on local disk, finds nothing, and — because that path only warns — the skill
silently stops working. Run on every host that will serve the older release.

```bash
PYTHONPATH=./ .venv/bin/python scripts/restore_skills_to_local.py             # dry-run
PYTHONPATH=./ .venv/bin/python scripts/restore_skills_to_local.py --apply
```

### `backfill_linsight_task_mode_web_menu.py`

> **F035 step 3 of 4 — AUTO at startup.** Runs automatically on service startup
> (`main.lifespan`, idempotent, failure never blocks boot); shared logic in
> `bisheng/permission/domain/linsight_task_mode_menu_backfill.py`. This CLI is only
> for a manual re-run or dry-run preview. See `docs/architecture/08-deployment.md` → 升级 checklist.

Grants WEB_MENU `linsight_task_mode` to every role that already has `home`.
F035 split 任务模式 (`/linsight`) out of the shared `home` menu permission into
its own sub-toggle; without this backfill, upgraded deployments would lose
任务模式 access for existing roles (the route guard now checks
`linsight_task_mode`). Idempotent & re-runnable; dry-run by default.

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_linsight_task_mode_web_menu.py            # dry-run
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_linsight_task_mode_web_menu.py --apply    # write
```

### `migrate_linsight_task_model_to_default.py`

> **F035 step 2 of 4 — AUTO at startup.** Runs automatically on service startup
> (`main.lifespan`, idempotent, failure never blocks boot); shared logic in
> `bisheng/llm/domain/services/linsight_default_model_backfill.py`. This CLI is only
> for a manual re-run or dry-run preview. See `docs/architecture/08-deployment.md` → 升级 checklist.

F035 Track E (deepagents). Rewrites every tenant's `linsight_llm` config row in
`tenant_system_model_config`: drops the legacy `task_model` / `linsight_executor_mode`
keys and sets the new single `linsight_default_model_id` (keeps the old
`task_model.id` when it still exists in the row's `models` list, otherwise falls
back to the first model id, or empty when `models` is empty). JSON is parsed in
Python (no `JSON_EXTRACT`) for DM8/MySQL compatibility. Idempotent (rows without
`task_model` are skipped) & re-runnable; dry-run by default.

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/migrate_linsight_task_model_to_default.py            # dry-run
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/migrate_linsight_task_model_to_default.py --apply    # write
```

### `backfill_workbench_upgrade.py`

> **v3.0 upgrade — AUTO at startup.** Both steps run on service startup
> (`main.lifespan`, idempotent, failure never blocks boot). This CLI is for a
> dry-run preview or a manual re-run. See `docs/architecture/08-deployment.md` → 升级 checklist.

Carries pre-3.0 workbench model settings into the 3.0 model settings:

1. **Daily-mode default model** — a `linsight_llm` row whose `chat_default_model_id` is
   absent or `null` gets the last listed model, which is what the 2.x client opened daily
   chat with (and what the 3.0 client still falls back to when no default is set).
2. **User-selectable model visibility** — each active tenant's workbench models become
   "visible to all members". Runs once per tenant (audit
   `migration:workbench-visibility-v1`), so an admin's later edits are kept. A tenant that
   already has any `dsh_model_visibility` row is skipped (its admin already manages
   visibility); pass `--include-configured-tenants` to fill only its unconfigured models.
   A tenant holding unmigrated legacy DSH grants is skipped: run
   `scripts/dsh/migrate_unified_credits.py` for it first, then rerun this script.

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_workbench_upgrade.py            # dry-run
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_workbench_upgrade.py --apply    # write
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_workbench_upgrade.py --apply --tenant-id 2 --actor-id 1
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_workbench_upgrade.py --apply --tenant-id 2 --include-configured-tenants
```

### `backfill_capability_usage_modes.py`

> **v3.2.0-beta1 upgrade (F006) — AUTO at startup.** The API runs the same backfill
> in the background (log prefix `capability usage modes backfill`). Use the CLI for an
> offline upgrade with the service stopped (large tenants), a preview, a resume, or the
> final check. Upgrade guide: `features/v3.2.0-beta1/006-capability-usage-modes/upgrade.md`.

Per tenant (every status, root first): writes each tool group's usage mode from the
pre-upgrade workbench "available tools" list, clears skills' unused `default_checked`,
and writes the personal switches that keep each existing user's composer as before.
Progress lives in `config` key `capability-usage-modes:{tenant_id}`; a `done` tenant is
never touched again. Exit codes: `0` done, `2` a tenant is not done, `3` the permission
runtime is not ready.

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_capability_usage_modes.py                    # preview
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_capability_usage_modes.py --apply            # write
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_capability_usage_modes.py --apply --tenant-id 2
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_capability_usage_modes.py --verify           # all done?
```

### `seed_overflow_skill.py`

> **Dev/QA fixture — NOT part of any upgrade checklist.** Seeds ONE throwaway
> "overflow QA" skill whose fields are pushed to their limits so the skill-detail
> drawer (`SkillDetailSheet.tsx`, 2026-06-16 overflow hardening, Track I) can be
> eyeballed. Idempotent (re-run replaces the same skill); `--remove` deletes it.

Inserts a skill into the target tenant (default 1) with `display_name`=255 chars,
`name`=64 chars, `description`=1024 chars (no spaces), a SKILL.md body carrying a
400-char unbroken token, and a long-named bundle asset — covering all four
overflow points (title / ID chip / description / preview) plus the file tree.
Manual-verification checklist: `features/v2.6.0/035-linsight-task-mode/tasks.md` → TI-1.

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/seed_overflow_skill.py            # dry-run
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/seed_overflow_skill.py --apply    # create
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/seed_overflow_skill.py --remove   # clean up
```

## Tenant / Data Fix Scripts

### `migrate_f068_knowledge_chat_entries.py`

F068 知识空间历史会话入口迁移。脚本只访问数据库，扫描指定会话租户（不传
`--tenant-id` 时扫描全部租户）的全部知识空间 session，识别原资源已删除或已移出
原空间的活动会话，并把 `message_session.entry_flow_id` 指向原空间根目录。脚本不会
改写 session/message/citation 的内容 `flow_id`，也不会初始化 OpenFGA、Redis、Milvus
或 Elasticsearch。

默认 dry-run，输出不含密码的数据库身份、稳定 manifest SHA-256、分类计数和掩码后的
chat 样例。先处理所有 `unparseable`、`cross_tenant_conflict` 和非法 entry blocker，
再复制 dry-run 的 SHA 执行 apply。apply 按 `--batch-size` 独立提交，并把同一 manifest
hash 与最后完成的 `(tenant_id, chat_id)` 写入 checkpoint；可用同一命令续跑。原知识
空间已删除的会话只计入非阻断的 `deleted_space_skipped`，不写 entry。

> 前置：先执行包含 `f068_knowledge_chat_entry` 的 `alembic upgrade head`。运行期间应保持
> 资源迁移/删除和知识空间会话写入入口关闭，避免 dry-run 与 apply 之间输入变化。

Usage (from `src/backend/`):

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python scripts/migrate_f068_knowledge_chat_entries.py --tenant-id 3

PYTHONPATH=./ .venv/bin/python scripts/migrate_f068_knowledge_chat_entries.py \
  --tenant-id 3 \
  --apply \
  --expected-input-sha256 <dry-run-sha256> \
  --batch-size 500 \
  --checkpoint-file /var/lib/bisheng/f068-tenant-3.checkpoint.json
```

### `backfill_message_citation_relations.py`

把历史 `message_citation.message_id` 回填到新的 `message_citation_relation` 关联表，使同一个全局 `citation_id` 可以被多条工作流输出消息复用。脚本默认 dry-run、分批执行且幂等；必须在升级后的服务已经创建 `message_citation_relation` 表后运行。

可选 `--recover-markers` 会额外扫描消息正文中的引用标记，恢复旧版本中“消息已提交、随后引用唯一键冲突”留下的关联。恢复时会校验 `chat_id/flow_id`，找不到引用实体或作用域不匹配的标记只统计、不写入。

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_message_citation_relations.py
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_message_citation_relations.py --recover-markers --apply

# 或用 shell 包装（自动探测解释器 / PYTHONPATH / config）：
bash scripts/backfill_message_citation_relations.sh
bash scripts/backfill_message_citation_relations.sh --recover-markers apply
```

### `dedupe_gpts_tools.py`

清理同一租户下 `(tool_key, tenant_id)` 重复的**预置**工具 / 工具类型行。历史上"复制内置工具到子租户"未显式带 `tenant_id`，在 root 上下文下被 `server_default=1` 盖成 root，加上 `t_gpts_tools.tool_key` 当时没有唯一约束，导致 root 下同一 `tool_key` 堆了多份（如 `web_search` ×3）。这会让 `get_tool_by_tool_key().first()` 解析到非预期的那条（工作流读到旧配置），也会阻止后续添加 `UNIQUE(tool_key, tenant_id)` 约束。

行为：每组保留最小 id 为 canonical，重定向 `assistantlink.tool_id`、`t_gpts_tools.type` 到 canonical，硬删 stray 行。非预置（自定义 API/MCP）重复**只报告不删除**。工作台配置 JSON / OpenFGA 中对 stray id 的引用也只报告，需人工跟进。

Usage (from `src/backend/`，**apply 前先备份数据库**):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/dedupe_gpts_tools.py           # dry-run（默认，不写库）
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/dedupe_gpts_tools.py --apply    # 执行清理（硬删 + 重定向引用）
```

apply 干净后再手动加约束：

```sql
ALTER TABLE t_gpts_tools ADD CONSTRAINT uk_gpts_tools_key_tenant UNIQUE (tool_key, tenant_id);
```

### `converge_media_no_asr_transcript.py`

收敛"识别为空却入库成功"的音视频知识文件。历史 bug：ASR 返回 200 但没有识别出任何句子（`output: null`）时，`str(RecognitionResult)` 整个 JSON 信封（`{"status_code": 200, "request_id": ...}`）被当作识别文本入库，文件被标记为解析成功、可点开预览，识别文本显示这串 JSON 垃圾。服务端已修复（`_call_aliyun_asr` 不再回退到 `str(result)`，无识别文本时抛 10956）；本脚本把存量脏数据统一收敛为与其他"未检测到可识别音频"一致的失败态。

行为：扫描媒体后缀且 `status=SUCCESS` 的 `knowledgefile`，下载其 MinIO 转写预览（`preview/{id}.md`）判断入库文本；若为空或为原始 JSON 信封 → 删除该文件的 Milvus/ES 向量（保留 MinIO 源文件，可重新解析/下载），并置 `status=FAILED`、`remark=10956 错误 JSON`（前端据此显示"失败"徽标 + 悬浮原因，且不可点开）。无预览文件的 SUCCESS 行只报告不动。幂等：收敛后的行不再命中 `status=SUCCESS` 条件，可重复运行。

Usage (from `src/backend/`，需 MinIO/Milvus/ES 可达):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/converge_media_no_asr_transcript.py                    # dry-run（默认，不写库）
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/converge_media_no_asr_transcript.py --apply            # 执行收敛
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/converge_media_no_asr_transcript.py --knowledge-id 123 # 限定单个知识库/空间
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/converge_media_no_asr_transcript.py --file-id 456 --apply
```

### `converge_knowledge_rebuild_failed_state.py`

把重建失败留下的**容器级** `FAILED` 状态收敛回 `PUBLISHED`。

背景：重建 worker 过去只要有一个文件重建失败，就把整个知识库/知识空间标成
`KnowledgeState.FAILED`。这个标记本是给"下次自动重建"用的，但失败文件已经不能自动
重建、必须走重新解析，所以它只剩副作用：权限目标解析要求容器处于 `PUBLISHED`
(`knowledge_permission_service.py`)，于是一个坏文件让整个空间在权限层面"不存在"，
接口报 19003「资源类型或 ID 无效」，用户进不去。服务端已不再写这个状态
(`rebuild_knowledge_worker.py`)；本脚本收敛存量。

只改容器状态，**不碰文件状态**——哪些文件失败仍记录在 `knowledge_file` 上，重新解析
要靠它。`--scope space`（默认）只处理知识空间；`all` 再加普通知识库与个人知识库。
QA 知识库不在范围内，其 `FAILED` 由 `worker/knowledge/qa.py` 另行写入、语义未变。

Usage (from `src/backend/`，默认 dry-run):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/converge_knowledge_rebuild_failed_state.py
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/converge_knowledge_rebuild_failed_state.py --apply
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/converge_knowledge_rebuild_failed_state.py --scope all --apply
```

### `backfill_knowledge_space_user_pin.py`

F037：知识空间置顶从 `space_channel_member.is_pinned` 解耦到独立的 `knowledge_space_user_pin` 表（置顶是纯个人偏好，不再寄生在成员关系上）。本脚本把历史置顶迁移到新表，让升级后用户保留已置顶的空间。

来源行：`space_channel_member` 中 `business_type='space'` 且 `is_pinned` 为真且 `status='ACTIVE'`，每条转成 `knowledge_space_user_pin(user_id, space_id=business_id)`。幂等：已存在的 `(user_id, space_id)` 跳过，可重复运行。

> 前置：先 `alembic upgrade head`（建好 `knowledge_space_user_pin` 表，迁移 `f044_knowledge_space_user_pin`）。

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_knowledge_space_user_pin.py            # dry-run（默认，不写库）
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_knowledge_space_user_pin.py --apply    # 写入

# 或用 shell 包装（自动探测解释器 / PYTHONPATH / config）：
bash scripts/backfill_knowledge_space_user_pin.sh          # dry-run
bash scripts/backfill_knowledge_space_user_pin.sh apply    # 写入
```

### `backfill_departments_under_single_root.py`

把所有"误挂为根"的部门收编到默认组织根部门(`BS@root`)下，保证全平台只有一个根部门。

背景：历史上 SSO 网关同步的顶层部门(`parent_external_id` 为空)被挂为 `parent_id=None`，变成与"默认组织"平级的兄弟根，导致出现多个根、且其 `path` 不以默认组织根 path 为前缀(按 `path LIKE '{root_path}%'` 圈定租户成员时被漏算)。同步逻辑已修复(顶层部门改挂默认组织根下)，但增量推送未重推的存量部门需本脚本一次性收编。

做什么：默认租户下、除默认组织根外的所有 active 根部门(`parent_id IS NULL`)，设 `parent_id=默认组织根.id` 并级联重写整棵子树 `path`。不区分 source，不触碰挂载状态。幂等：收编后 `parent_id` 不再为空，重复运行被自然跳过。

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_departments_under_single_root.py            # dry-run（默认，不写库）
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_departments_under_single_root.py --apply    # 写入

# 或用 shell 包装（自动探测解释器 / PYTHONPATH / config）：
bash scripts/backfill_departments_under_single_root.sh          # dry-run
bash scripts/backfill_departments_under_single_root.sh apply    # 写入
```

### `backfill_user_tenant_associations.py`

把缺失/未激活的默认租户归属回填到 `user_tenant` 表。这段逻辑原先挂在服务启动流程 `init_default_data()` 的 `_init_default_tenant` 里，每次进程启动都会全表扫描 `users`/`user_tenant`（一次反连接 + 一次"把全部 `is_active=1` 行读进内存"），在大用户量部署下属于把数据维护塞进了热路径。已从启动流剥离——启动只保证默认租户(id=1)存在。

运行期不依赖这张回填表：`UserPayload` 租户解析在用户无 `user_tenant` 行时回退到 `DEFAULT_TENANT_ID`，多租户登录还会惰性补挂，故缺行不会阻塞登录/查询，本回填是纯数据一致性维护，按需运行一次即可。

做什么（两步，与原启动逻辑等价、幂等）：①对没有任何 `user_tenant` 行的用户插入默认租户行 `(tenant_id=1, is_default=1, is_active=1, status='active')`；②对 `tenant_id=1 / is_default=1 / status='active' / is_active IS NULL` 且该用户当前无任何 `is_active=1` 行的孤儿默认行，置 `is_active=1`（每用户只激活一条）。只新增/激活，不删除、不 demote。

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_user_tenant_associations.py            # dry-run（默认，不写库）
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_user_tenant_associations.py --apply    # 写入

# 或用 shell 包装（自动探测解释器 / PYTHONPATH / config）：
bash scripts/backfill_user_tenant_associations.sh          # dry-run
bash scripts/backfill_user_tenant_associations.sh apply    # 写入
```

### `backfill_department_parent_tuples.py`

把 DB 部门树的父子关系回填成 OpenFGA 的 `department#parent` 继承边（additive，只加不删，幂等）。

背景：写 `department:{parent}#parent@department:{child}` 边的只有 F002 手动建/移部门；SSO 同步及早期 f006 迁移进来的部门在 FGA 里没有这条边，导致部门 admin 的 FGA 继承对其失效。SSO 同步链路已修复为实时维护 parent 边，本脚本按 DB 当前树形一次性补齐**存量**部门的边。

遍历所有 `status='active'` 且 `parent_id` 非空的部门（全租户、全来源），每个发一条 `write department:{parent_id}#parent department:{id}`。`batch_write_tuples` 对重复写幂等，可反复跑。

> 运行顺序：在 `backfill_departments_under_single_root.py`（定型 parent_id）**之后**运行，会一并补上被收编部门的 root→顶层 边。

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_department_parent_tuples.py            # dry-run（默认）
config=config.yaml PYTHONPATH=./ .venv/bin/python scripts/backfill_department_parent_tuples.py --apply     # 写入

# 或用 shell 包装（自动探测解释器 / PYTHONPATH / config）：
bash scripts/backfill_department_parent_tuples.sh          # dry-run
bash scripts/backfill_department_parent_tuples.sh apply    # 写入
```

### `seed_load_test_org.py`

压测数据脚本：批量生成**部门树 + 用户**灌入数据库，用于大用户量下的体验/性能测试（尤其 ReBAC 读路径）。

在平台默认根部门（`Tenant.root_dept_id`）下按 `--fanout` 广度优先生成 `--departments` 个部门（自动维护物化 `path` 与 `department#parent` FGA 边），再生成 `--users` 个本地用户轮询分配主部门（`is_primary=1`，可选 `--secondary-ratio` 挂附属部门），每人写 user + 默认角色 + user_department + user_tenant 及 `department#member` FGA 边。

所有数据打 `source=<--source>`（默认 `loadtest`）标签 + `external_id=loadtest_dept_*/loadtest_user_*`，因此**幂等**且可用 `--purge` 一键清理。统一密码 `Test@1234ab`。

> 干跑是默认行为，`--apply` 才写库/写 FGA/删数据。默认写 OpenFGA；`--no-fga` 只灌库。`--with-role-fga` 才逐用户同步默认角色到 FGA（慢）。

Usage (from `src/backend/`):

```bash
config=config.yaml PYTHONPATH=./ python scripts/seed_load_test_org.py --departments 200 --users 50000 --fanout 8             # dry-run（默认）
config=config.yaml PYTHONPATH=./ python scripts/seed_load_test_org.py --departments 200 --users 50000 --fanout 8 --apply      # 写入 DB + FGA
config=config.yaml PYTHONPATH=./ python scripts/seed_load_test_org.py --departments 200 --users 50000 --apply --no-fga        # 只灌库
config=config.yaml PYTHONPATH=./ python scripts/seed_load_test_org.py --purge --apply                                        # 清理压测数据

# 或用 shell 包装（自动探测解释器 / PYTHONPATH / config）：
bash scripts/seed_load_test_org.sh --departments 200 --users 50000 --apply
```

### `dsh_migrate_role_policies.py`

只读盘点旧角色授权及对应的个人额度迁移计划。旧的按用户、按模型策略写入已下线。统一积分规则的历史迁移使用 `scripts/dsh/migrate_unified_credits.py`。

从 `src/backend/` 运行，`config` 与线上服务配置一致。

```bash
python scripts/dsh_migrate_role_policies.py --tenant 2 --actor 1 --model 7
```

## Vibe runtime v2 deployment bindings

`upgrade_vibe_runtime.py` uses authenticated scope APIs only. Export a signed manager
`/v2/upgrade/inventory` during the maintenance window, review its SHA256, then run
dry-run first with `BISHENG_MANAGEMENT_TOKEN`, `--inventory`, `--base-url` and
`--report`. `--apply` additionally requires `--acknowledge-maintenance` and
`--expected-inventory-sha256`. The backend rechecks live Engine facts. After import,
use `POST /api/v1/apps/{app_id}/runtime/upgrade/rebind` to rebuild the current frozen
image with backend storage; pending approved versions are preserved. Do not restore
an older SQLite database as part of a code rollback.
## DSH audit model-name digest backfill

After the `dsh_audit_model_lookup` schema migration and deployment of all new writers,
run from `src/backend/` using the same `config` environment as the service:

```bash
python scripts/backfill_dsh_audit_model_names.py --tenant-id 1
python scripts/backfill_dsh_audit_model_names.py --tenant-id 1 --apply --batch-size 200 --max-batches 20
```

Dry-run is the default. Repeat per tenant until `has_more=false`; resume with
`--after-request-id` from the previous output. Rerun from the beginning for a final
check. Only missing digests are filled; original names and bodies remain unchanged.
Historical exact-name lookup is incomplete until this operation finishes. No fuzzy
query fallback or automatic startup backfill is performed.

## 启用 DSH 前补齐模型可见范围

不部署 DSH 时，没有可见范围记录的对话模型默认全员可见；启用 DSH 后，没有记录的模型对所有人不可见。启用 DSH 之前，对每个租户运行一次，为缺少记录的对话模型（本租户及 Root 共享、含已下线）补一条「全员可见」记录；只新增，不改已有记录。

```bash
python scripts/backfill_model_visibility_everyone.py --tenant-id 1                              # 预览
python scripts/backfill_model_visibility_everyone.py --tenant-id 1 --apply --actor-user-id 1    # 写入
```

## DSH audit presentation preparation

Run from `src/backend/` using the live service config. `python scripts/backfill_dsh_audit_presentation.py --tenant-id 1` previews one bounded batch; add `--apply --max-batches 20` to prepare historical presentation statuses and mark conversation projection. Resume with the reported `--after-request-id`, then rerun from the start to catch late rows. The independent audit inspection task projects groups; no model bodies, policy or keys are changed.

## Audit conversation hierarchy

After upgrading all audit writers and preparing legacy audit status/group data,
run from `src/backend/` using the live service's `config` environment variable:

```bash
python scripts/prepare_dsh_audit_tree.py --tenant-id 1
python scripts/prepare_dsh_audit_tree.py --tenant-id 1 --apply --max-steps 100
```

The default is read-only. Each applied step handles at most 100 records/nodes;
SQL checkpoints allow rerunning to continue. This rebuilds navigation only and
never reads model bodies, replays requests, or merges audit/billing records.
An active background lease returns BUSY; do not override it. Terminal histories
and tenants currently in OFF mode are also processed by the independent worker.

## DSH content-safety replay and retention

Run `dsh_content_safety_maintenance.py` from `src/backend/`, with the same
`config` environment variable as the live service. It uses only the shared SQL
configuration and a strict, explicit tenant scope; it does not start Redis,
object storage, model admission, SSO or the full application context.

```bash
export config=config.yaml
python scripts/dsh_content_safety_maintenance.py rebuild --tenant-id 1
python scripts/dsh_content_safety_maintenance.py rebuild --tenant-id 1 --apply --batch-size 100 --max-batches 20
python scripts/dsh_content_safety_maintenance.py purge-details --tenant-id 1 --before 2026-10-01T00:00:00Z
python scripts/dsh_content_safety_maintenance.py purge-details --tenant-id 1 --before 2026-10-01T00:00:00Z --apply
python scripts/dsh_content_safety_maintenance.py purge-audit --tenant-id 1 --before 2026-10-01T00:00:00Z --apply --max-batches 20
```

All commands default to **dry-run**. It validates configuration and tenant
existence, and prints proposed bounds without scanning or writing facts; it is
not a count of recoverable or removable records. No retention period is enabled
implicitly. Both purge commands require an explicit timezone-aware `--before`;
cutoffs are normalized to UTC and exclusive. Disabled or archived tenants remain
eligible for maintenance of retained history.

`rebuild` replays only facts still present and permitted by the persisted deletion
watermark. Each JSONL report describes a committed batch: `examined` includes
`skipped_expired`, so examined rows must not be described as restored rows.
Resume with `--cursor '<next_cursor>'`, using the same tenant. No retained fact
means no reconstruction of deleted details or conversion of unknown legacy checks
to PASSED. Group and hierarchy summaries converge through their normal worker.

`purge-details` removes facts by receipt time, preserving main audit summaries and
any existing main-cleanup watermark or cursor. `purge-audit` first commits its
monotonic deletion watermark separately, then deletes bounded eligible main rows
and their associated safety facts, updating affected summaries atomically. A
failed batch rolls back while earlier batches and the watermark remain committed.
Rerun with the same cutoff to resume; its persisted cursor is independent of the
rebuild cursor. Running or unsettled rows are skipped and can be revisited by
another run with the same cutoff after they finish, even after `has_more=false`.
A report is emitted only after its batch commits; a lost report can be retried.

The default is one batch of at most 100 rows; `--batch-size` accepts 1..100 and
`--max-batches` accepts 1..10000. These operations do **not** reclaim native body
metadata, shared objects, encryption keys, model-call records or monthly usage.
Main cleanup does not remove unrelated unassociated safety facts. Deploy the
retention guards for all writers before applying a main-audit deletion checkpoint.
Exit codes: 0 success, 2 invalid arguments/request, 3 missing service database
configuration/dependencies, 4 unknown tenant, 5 operational failure. The standalone
CLI suppresses infrastructure logging and prints only its own JSONL and fixed,
type-only errors; importing it does not change the host logging configuration.
Errors omit SQL, credentials and payloads. MySQL/DM8 concurrency, interruption and
recovery require the separate real-database acceptance; SQLite CLI tests do not
establish those guarantees.

## 企业插件与企业工作台授权升级（F022 / F003，f048-v6-app-f118-f022-f003）

已部署环境在维护窗口内依次执行：`publish_authorization_model_change.py`（预览 → `--apply`）、`reconcile_f048_system_owned_resources.py --resource-type dsh_market_plugin --resource-type dsh_market_workbench`（预览 → `--apply`）、`publish_authorization_model_change.py --verify`，然后启动全部进程。完整顺序、回退与 docker compose 写法见 [升级说明](../../../features/v3.1.0/003-dsh-market-permission/upgrade-guide.md)。全新安装无需操作。

## 工具与技能全员授权升级（f048-v6）

`migrate_capability_authorization.py` 将现有内置工具及企业技能的全员可用状态转换为所属租户成员的可撤销 Grant。默认 dry-run，apply 需要 Store 确认与操作人；在发布授权模型后、业务进程停止期间执行。重复执行保留管理员的撤销结果。完整顺序见 [升级说明](../../../features/local/tools-skills-authorization/upgrade.md)。

### F009 managed tenant inventory (read-only)

From `src/backend/`: `python scripts/managed_tenant_preflight.py --tenant-id <T> [--user-id <id>] [--limit 100]`. Lists current role eligibility differences and pending resource/copy associations within the specified scope. There is no apply mode. Historical READY defaults are not proof of complete permission projections; verify against the existing permission inventory before rollout. Resolve pending/uncertain copies manually before downgrading the four columns.

## F118 knowledge-space unification

Existing channel sync selections with the old picker's `new-folder-<digits>`
folder ID retain their original SQL configuration. M2 logs the channel/sync IDs
requiring manual rebind, skips only that invalid folder reference, and keeps
space/other real references. The selected invalid sync item cannot deliver to
the space root; users must remove or rebind it in the channel configuration.
Other malformed IDs and explicitly saved new selections remain strict.

### Legacy historical preparation (existing plans only)

For the normal upgrade use the unified dry-run/apply entry below. This section
retains the standalone script's original plan compatibility and repair details;
it is not a prerequisite command for a new unified Run.

`prepare_f118_history.py` backs and cleans proven orphan files/documents/versions,
invalid tags/members, repairs parent ownership/depth and unmapped empty-resource
embedding names, and purges invalid derived permissions. Exact orphan MinIO
objects and ES/Milvus slices are backed before deletion; live index bindings,
shared stores, audit, roles and queues remain. Operators stop every writer/consumer.

Retired PRIVATE libraries (`Knowledge.type=2`) retain their existing rows and
permissions. History preparation does not require new permission modes or repair
depth/parent projections for their files/documents. Valid ownership/parent-chain
checks remain; this is not permission to discard malformed or foreign rows.

```bash
cd src/backend
export config=config.yaml
export PYTHONPATH=./
python scripts/prepare_f118_history.py --plan /secure/upgrade/f118-history.json
python scripts/prepare_f118_history.py --plan /secure/upgrade/f118-history.json --apply --operator-id 7
```

Preview saves a private, checksummed selected-row/FGA backup and plan using
exclusive creation. Apply and retries read exactly that plan; never overwrite
it with a new baseline. The adjacent `.events.jsonl` retains execution events.
An active frozen Run is rejected. Ambiguous ownership, changed facts, unknown
types or remaining live downstreams stop apply before repair. Preview/apply
classify deterministic repairs, retained historical invalidity and blockers;
the ordinary commands above require no per-row SQL edits or force option.
Apply returns permission operation IDs; exit 2 reports unresolved blockers,
and exit 3 means an error requiring the same plan to be inspected/resumed.
Preview exit 0 does not certify migration readiness.

Flat historical files whose Knowledge parent is globally absent and whose SQL,
FGA and saved references contain no authorization/live contribution are retained
when the original physical index is unknown. Their full rows enter the immutable
new M2 baseline and are checked again during conversion/resume/Coverage. No index
is guessed and no physical data is deleted for these retained records. Populated
Knowledge resources with old embedding names retain the raw name and original
index, with a source fingerprint and a `legacy_embedding_preserved` warning.
The source is invalid for model execution until explicitly reconfigured to a
lawful model. New resource creation remains strict; there is no default fallback.

Successful old NORMAL-library files lacking every permission mirror, FGA edge and
historical operation can initialize only their original parent's INHERIT mode
through a native RESOURCE_CREATE ledger. No personal or everyone Grant is added.
An existing FAILED_CLOSED GRANT_MUTATION with an intact original ledger, matching
Store/model and original version fence uses native checksum-bound forward recovery.
Changed evidence or a failed native recovery stops execution. All newly supported
repairs remain tied to the exact saved plan and operator on retry. Older frozen
Run materials are not rewritten or assigned the new retention policy.

For a historical deleted resource whose saved plan contains only one of the two
`permission_enabled` technical markers, apply can automatically forward-recover
its own `history-delete` operation if strict OpenFGA deletion leaves it
`FAILED_CLOSED`. Recovery verifies the original ledger/checksums, tenant, version,
business absence, downstreams, mirrors and Catalog Store/model pin. It delegates
only the remaining marker deletes to the native checksum-bound recovery service,
verifies the complete frozen AFTER state, then continues derived cleanup. It does
not restore missing markers or recover unrelated permission failures. New graph
relations, changed fences/versions, a corrupted ledger, or a healthy original pair
that later became mixed still stop execution.

To resume such a failure, use the **updated script with the same saved plan and
original operator ID**, repeating the apply command above. No new plan or manual
SQL/OpenFGA edit is required. Completed operations reuse their original receipts;
interruption after correction or during SQL finalization/cleanup resumes through
the original ledger. Keep the plan, events and payload backups until the upgrade
is verified. If recovery is refused, the CLI reports a safe reason code and, when
available, the operation ID/status; investigate rather than replacing the plan.

SQL evidence is saved before physical inspection in `.candidates.json`; exact
payload backups use `.payloads/`. Missing original bindings/file identities stop
cleanup; no whole-index deletion or guessed replacement is allowed. This selected
evidence does not replace a full environment backup. See
[implemented rules and complete flow](../../../docs/reviews/f118-confirmed-rules-implementation-20261113.md).

Historical preparation reads business rows and permission modes in primary-key
pages of 200. Its internal `f118_history_snapshot.py` helper stores complete row
payloads and lookup indexes in private, disposable SQLite files; invoke the
maintenance command above, not that helper. Set `TMPDIR` to a local disk with
space for the complete JSON inventory and indexes. Actual repair can retain
several snapshots simultaneously. Normal exit, exceptions and async cancellation
remove them; a force-killed process can leave private temporary directories for
operator cleanup. These files are not recovery evidence; retain the original
plan/events/payload backups. No-op/replayed business repairs compare the complete
digest without requesting write locks. Real repairs retain the locked recheck.

### `repair_f118_folder_inheritance.py`

Use only when an operator has explicitly confirmed that selected legacy folders
with **no mode, Grants, visible-source rows or FGA tuples** should inherit their
canonical parent. This is an optional repair for a reported history-preparation
blocker, not a required upgrade stage or a backup-proof workflow. Stop all
writers/consumers and finish any running history apply first; an active frozen
F118 Run refuses this repair.

Example IDs below are synthetic; replace them with the reviewed tenant/library,
folder and operator IDs. Preview saves a NEW private selected-row/pin/parent plan:

```bash
python scripts/repair_f118_folder_inheritance.py \
  --plan /app/data/upgrade/3.1.0-beta1/folder-inherit.json \
  --tenant-id 101 --knowledge-id 10 \
  --folder-id 50 --folder-id 51 --folder-id 52 --operator-id 7

python scripts/repair_f118_folder_inheritance.py \
  --plan /app/data/upgrade/3.1.0-beta1/folder-inherit.json \
  --apply --confirm-inherit
```

Apply and retries use the same saved plan and operator. The script writes only
the native `HISTORICAL_INHERIT_REPAIR` operation, its fenced mode and five
parent/INHERIT/permission-enabled tuples per selected folder. It does not infer
creator ownership or add people/role Grants. Native projection verification and
finalization establish CURRENT; no SQL status is forced. Parent folders complete
before children. An uncertain/failed operation resumes its original journal;
later grants, parent changes, foreign modes/journals or a changed pin refuse it.

The selection is bounded to 20 folders and 200 ancestor IDs, with at most 200
distinct tenant keys per relevant permission table and 500 tuples per external
parent. Tenant-index enumeration plus selected ranges preserve cross-tenant
absence checks without repeatedly scanning large permission tables or loading
all Grant/source payloads. Scope-limit failures stop rather than sample data.

Keep the original `f118-history.json`, events and payload backups unchanged.
If that original apply completed its selected cleanup but returned blocked
missing modes, complete this explicit repair, then preview history preparation
into a **different** file such as `f118-history-after-inherit.json`. Review its
blocked/selected list and apply that new plan. Require `blocked=[]` and
`preparation_complete=true` before starting M2. Do not rewrite the old plan's
blocked list/checksum or perform this repair while an old apply is still running.

### First installation before schema migration

For a new installation, run `python scripts/initialize_installation.py --apply`
from `src/backend/` with the service's config **before** `alembic upgrade head`.
Both packaged entrypoints run this automatically. Source/systemd installations
must use the same order. Without `--apply` the command is read-only.
Only an empty database can acquire the durable pending installation marker.
Interrupted schema creation is resumable; default Root and marker completion
commit together before historical migrations can seed Root. Existing databases
are left unchanged. The current reference-hint contract does not issue or require
Coverage for installation, tenant creation or normal business operations; a
missing Coverage row alone is not a reason to run a historical data migration.
Historical Alembic revisions are unchanged. See the confirmed
[reference-hint contract](../../../features/v3.1.0-beta2/006-reference-hints/spec.md),
especially AC-07, AC-10 and AC-11.

### Formal stopped-service migration

This is the historical F118 business-data conversion/recovery procedure, not a
mandatory reference-index readiness check for every deployment. Determine whether
the actual old knowledge/file/version/permission data needs that conversion first.
An environment already using the native resource format does not need to create
Coverage or rebuild all reference hints just to start the current services. Keep
the procedure's failed diagnostics when it is evaluated; do not call a failed
dry-run successful or fabricate migration records to satisfy it.

From `src/backend/`, with the service's exact `config`, completed schema upgrade,
DBA-confirmed consistent backups, a persistent private data directory, and all
business writers/consumers stopped:

```bash
python scripts/unify_knowledge_spaces.py --run-id maintenance-1 --dry-run
python scripts/unify_knowledge_spaces.py --run-id maintenance-1 --apply --operator-id 7
```

Use a real active user's positive ID. The environment is discovered from the
unique native CURRENT/ACTIVE release; `--environment` is an assertion. The first
command checks the repair-after facts, complete SQL/permission plans and real
six-source configuration/target/index closure without SQL, Run, FGA, Redis or
remote artifact writes. Passing means exit 0, `can_apply=true`,
`preflight_complete=true`, `ready=false`. It does not certify a completed migration.

The second command consumes that exact plan, automatically prepares history,
freezes the native baseline, converts SQL and permissions, registers/retire
references, verifies the complete current universe and issues native Coverage.
Only full success reports `ready=true`. Repeat the identical apply command after
interruption; neither stage selection nor `--resume` is required.

Default persistent materials:
`/app/data/upgrade/3.1.0-beta1/f118/<run-id>/`. Override with `--materials-dir`.
Directories/files are 0700/0600. Keep the immutable `flow.json`, `objects/`,
private selected-row backups in `private/`, and summaries/progress in `reports/`.
A failed report write does not publish a new executable candidate. Shared
content-addressed replay/semantics and native Run bindings permit continuation
after local material loss; private rollback backups should still be retained.

Ordinary rootless files, old embedding names, missing historical creators and
proven invalid saved versions retain their original rows/content/index bindings
and invalid semantics with reports. Known depth/parent/permission receipt repairs
execute automatically through their native owner rules. No owner replacement,
account creation or new access is inferred. Unknown authority, tenant conflicts,
cycles, changed proofs and unclosed external requests block. A physical cleanup
that lacks a safe durable replay recipe is explicitly `not_evaluated`, never a
passing plan. Existing standalone physical cleanup plans keep their old contract.

Normal migration preserves SQL `index_name`/`collection_name` bindings without
ES/Milvus health/count scans, per-file object stat, reparsing or index rebuilding.
It does not scan broker tasks, copy tenant roles, stop/start services or attest
DBA backups. Other model/pricing/schema/Redis migrations remain separate.

Progress emits at stage changes and roughly every 15 seconds, including Run,
tenant, unit, processed/committed counts, known total, elapsed time, observed rate,
ETA, last acknowledged progress and current wait. Unknown total/rate/ETA is null.
Command-local immutable input and compiler reuse avoids duplicate work; necessary
live before/staged/after checks remain. Reference batches keep whole-source atomic
commits. Their normal budget covers up to 100 sources, detail count and serialized
plan bytes. An oversized single source is processed alone: its native configuration
and complete source index are still loaded as one source, so memory is not constant.
The final stable-order source/index tail check counts actual business plus index
bytes and refuses drift before Coverage.

Exit codes: 0 = complete executable preflight or declared-scope success;
2 = parameter/data blocker; 3 = material/identity/pin/fact drift;
4 = incomplete execution/check/output or cancellation. Failure JSON includes
native phase/confirmed-position summaries, uncertainty and same-Run recovery.
No provider error payload or credentials are printed. Report output failure does
not undo committed business effects; the native ledger remains authoritative.

For old frozen Runs, the same dry-run validates native SQL/permission recovery
and full references, preserving original baseline/plan hashes, ordinal and receipts.
Candidates are append-only under `reconciliation/<sha>/`. Apply uses a bound
candidate or one uniquely matching a single current observation, never newest
mtime. Missing proof requires maintenance reconciliation; unproven real source
changes cannot be ignored. SQL Knowledge/default after-state checks stay exact.

No `--backup-ref`, `--schema-ref`, `f118-inputs.json` or manual history plan is
required. Old descriptor flags only assert existing frozen fields; their DBA
objects are not fetched. `--verify --apply` strictly reverifies completed Runs;
normal completed replays return the original Coverage result without adding
checkpoints.

#### Legacy diagnostic and history compatibility

The earlier standalone history section documents existing plans, not an extra
normal step. Preserve their original schema/checksum/operator, events and payload
backups. Do not run them concurrently with the unified command.

`--permissions-only --apply` and
`--register-references-only --apply --resume` remain explicit diagnostics for an
existing frozen Run. They share the global control lock, native attempt guards and
uncertain-request handling. They do not certify full Ready; permission-only leaves
references unverified, while registration-only retains its original committed
proofs for a later full invocation. New Runs must use the unified dry-run/apply path.

The detailed version upgrade sequence, result checks and business acceptance
remain in [v3.1.0-beta1 upgrade guide](../../../docs/upgrades/v3.1.0-beta1.md).

## 中间件凭据维护（v3.1.0-beta2）

部署密钥不在源码中。配置准备/原生改密/备份恢复见 [凭据运维手册](../../../docker/中间件凭据运维手册.html)。以下从 src/backend 执行，使用与服务相同的 config 和 BS_SECRET_KEYS_FILE。

- `rewrap_credentials.sh` / `rewrap_credentials.py`：组织同步与沙箱页令牌的独立重加密；默认 dry-run，显式 --all-tenants，--apply 前 fsync 密文备份，失败按 journal resume，不修改真实中间件密码。
  ```bash
  bash scripts/rewrap_credentials.sh --all-tenants --backup-dir /secure/bisheng/rewrap/run-a
  bash scripts/rewrap_credentials.sh --all-tenants --backup-dir /secure/bisheng/rewrap/run-a --apply
  bash scripts/rewrap_credentials.sh --all-tenants --resume /secure/bisheng/rewrap/run-a --apply
  ```
- `check_image_secrets.py`：离线检查实际交付源码与 Docker-save 所有镜像层，不提取档案、不连接服务；缺档案/格式不支持非零退出。可通过 --keyring 传受控文件做已知 key 匹配，不把 key 写参数。
  ```bash
  python scripts/check_image_secrets.py --source-root . --image-archive /secure/release/backend.tar
  ```


中间件逐项改密使用原部署入口 `bash docker/install.sh` / `bash scripts/deploy.sh install` 内部编排。容器内管理接口为 `python -m bisheng.core.config.credential_tool rotation`，独立SDK位于 `bisheng/core/config/credential_rotation_native.py`，不初始化全应用上下文，不持有Docker权限；正常运维无需手动执行内部子命令。实际验收范围见特性003的验证记录。


### 中间件凭据 v2（2026-11-14）

仍执行原部署入口，不要求运维手动调用加解密、重新加密或权限修改工具。首次隐藏输入；重部署逐项选择是否改密，默认保留。v2 输入、原生配置包、历史和恢复材料加密；主密钥外置并限制访问，运行所需明文只在经过检查的内存文件系统或进程内存中使用。受管 v1 转换失败时保留现场，再次执行原命令恢复。未经验证的旧原生布局不得绕过拒绝检查。

Milvus 原生内部消息 Base64 凭据为用户确认的明确例外，部署器生成材料仍加密。DM、正式发布镜像及主机重启尚待验收，不能将本地覆盖镜像的通过结果扩展到所有部署形态。参见 [HTML 运维手册](../../../docker/中间件凭据运维手册.html)。

## 统一 agent 内核技术验证（F004 前置，v3.1.0-beta2）

`spike_unified_runtime/` 下是只读的框架行为验证脚本，不读写业务数据。`s3c_steer_real_model.py` 需要连数据库读模型配置并调用真实模型，其余脚本不连接任何中间件。结论与运行方法见 [spike_unified_runtime/README.md](spike_unified_runtime/README.md)。

```bash
.venv/bin/python scripts/spike_unified_runtime/s1_todo_and_tool_output.py
.venv/bin/python scripts/spike_unified_runtime/s3b_diff_todos_alignment.py
.venv/bin/python scripts/spike_unified_runtime/s3c_steer_real_model.py --list
```

## Repair permissions left by an audited tenant unmount

`repair_unmounted_tenant_permissions.py` handles the historical case where an archived Child's
business resources have already moved to Root but their F048 modes/Grants still belong to
that Child. It is environment-independent: pass the source Child and current system-admin
operator, and use the same `config` as the backend. Run from `src/backend/`.

```bash
python scripts/repair_unmounted_tenant_permissions.py --source-tenant <child-id> --operator-id <admin-id> --plan-file /var/tmp/tenant-repair/preview.json
python scripts/repair_unmounted_tenant_permissions.py --source-tenant <child-id> --operator-id <admin-id> --plan-file /var/tmp/tenant-repair/preview.json --apply --confirm-checksum <preview-checksum>
# After interruption: continue the original durable projection journals.
python scripts/repair_unmounted_tenant_permissions.py --source-tenant <child-id> --operator-id <admin-id> --plan-file /var/tmp/tenant-repair/preview.json --resume --confirm-checksum <preview-checksum>
```

The default is a read-only SQL/FGA preview plus an exclusive private plan/backup file;
it never overwrites an existing plan. Retain this file outside the container before apply.
Only audited unmounts, actual Root ownership, CURRENT source mirrors and matching physical
Grant graphs are admitted. Conflicting destination modes/Grants, pending operations, unknown
physical sources or changed preview/Catalog fail closed. No direct UPDATE-only shortcut,
broad FGA reset, model publication, owner reassignment or expansion to Root-wide audiences.
The source Child's presets stay with that Child. Permission SQL and native journals commit
in one transaction; FGA writes and recovery use those original journals. Apply/resume verifies
all selected SQL provenance and physical objects, then exercises permission-version readback.
This script does not support arbitrary cross-tenant ownership transfer or invent authorization
for missing/ambiguous historical records.

## F025 数据集目录兼容登记

`register_f025_dataset_catalog.py` 在指定租户内检查旧目录和历史训练版本，保留原文件，补分类、来源和目录/版本关联；不读取推理媒体，不恢复已软删除目录。默认仅 dry-run。

```bash
cd src/backend
uv run python scripts/register_f025_dataset_catalog.py --tenant-id <目标租户ID>
uv run python scripts/register_f025_dataset_catalog.py --tenant-id <目标租户ID> --apply
```

先执行本次 Alembic 加列迁移，使用目标部署现有配置、密钥文件和对象存储连接。核对 dry-run 的 registered/skipped/errors 后再 apply。支持按同一租户重复执行；有错误时退出码为 1，输出对应目录或版本 ID 及异常类型，不输出连接密码。不能读取或无法识别的旧数据保留原状，应按错误清单核对，不把未知格式强行标为新版文本。回退应用时保留新增列和原文件，不用删除数据的方式回退。

### 清理已退役 Catalog 的模型发布关联

从 `src/backend/` 使用服务正在使用的配置。默认预览已退役 Catalog 中仍连到权限模型的 `release` 关联，核对当前 Catalog 和计划数量后执行。

```bash
python scripts/prune_retired_catalog_links.py --plan-file /secure/path/catalog-retirement-dry-run.json
python scripts/prune_retired_catalog_links.py --apply \
  --confirm-current CURRENT_RELEASE_KEY \
  --confirm-plan /secure/path/catalog-retirement-dry-run.json \
  --plan-file /secure/path/catalog-retirement-applied.json
```

执行时会重新核对 Store、当前 Catalog 和完整关联清单。核对通过后保存本次清单，再登记删除计划并提交。已退役发布的 SQL 历史和发布对象仍可供审计。部分失败后重新预览并用新清单重试，待执行计划会继续处理。恢复历史配置走正常的 Catalog 发布流程。

### 助手 3.2 模型引用兼容刷新

`refresh_assistant_model_references.py` 只重建一个租户的 `model_default/assistant_llm` 辅助引用，保留原始 llm_list 和 auto_llm，不触碰其他四类默认配置。请从 `src/backend/` 使用运行服务相同的 `config` 和 Python 环境执行。

```bash
python scripts/refresh_assistant_model_references.py --tenant-id 2
python scripts/refresh_assistant_model_references.py --tenant-id 2 --apply
```

默认只读；按租户分别执行。重复 apply 保持相同的业务引用集合，内部投影修订号可递增。中断/失败后重跑；不会回写业务配置。完整升级和回退步骤见 `features/v3.2.0-beta1/004-assistant-runtime-skills/model-reference-upgrade.md`。

对于旧版依赖默认模型、模型 ID 留空的历史助手，可使用同一命令的恢复模式。必须先确认助手 ID 和真实升级时间（数据库本地时间），不能把新版未配置模型的草稿一并恢复：

```bash
python scripts/refresh_assistant_model_references.py --tenant-id 2 \
  --restore-assistant-id ASSISTANT_UUID --created-before 2026-12-14T10:00:00
# 核对助手列表、原默认模型 ID 后，使用预览返回的 default_sha256：
python scripts/refresh_assistant_model_references.py --tenant-id 2 \
  --restore-assistant-id ASSISTANT_UUID --created-before 2026-12-14T10:00:00 \
  --apply --expected-default-sha PREVIEW_SHA256
```

每次最多 100 个 ID；多个 ID 可重复传参。仅将原始 `assistant_llm.llm_list` 中的原默认模型绑定给指定的历史空配置，保留其他业务字段和技能/知识库引用。预览不写入；apply 使用一个事务，任何一个对象不符合截止时间、归属或模型条件则全部回滚。已恢复到同一模型的对象保持不变。原默认模型缺失、下线或未获租户共享时拒绝恢复，不另选模型。无全表扫描，按指定 ID 做有界读写；保存预览和 apply 输出作为证据，回退时保留绑定，不删除模型或助手。此模式涉及业务数据恢复，与上面的辅助引用刷新不同；不能根据报错为所有空模型助手自动兜底。
