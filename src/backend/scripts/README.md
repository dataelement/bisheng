# Script Directory

This directory contains manual maintenance and migration scripts for the backend.

## Channel article primary-shard maintenance (F078)

### `repartition_channel_articles.py`

Read the target primary-shard count from the same live `config` and shared
Settings as the service. `channel_article_index.number_of_shards` defaults to 3.
This script initializes the normal app context and uses its default **search ES**
connection; it does not use the telemetry/statistics ES connection. It creates no
schema or statistics records and never calls `init_config` or `create_all`.

Run from `src/backend/` with the service virtualenv active:

```bash
export config=config.yaml
python scripts/repartition_channel_articles.py --run-id maintenance-20261127
# Stop and drain every channel article writer across all nodes/tenants first.
python scripts/repartition_channel_articles.py \
  --apply --writers-paused --run-id maintenance-20261127
python scripts/repartition_channel_articles.py \
  --status --run-id maintenance-20261127
# Optional independent full-content audit (use the same options for apply):
python scripts/repartition_channel_articles.py \
  --run-id maintenance-full-20261127 --verification full --batch-size 100
```

The first command is read-only; `--dry-run` can also be explicit. `--apply` needs
an explicit run ID and `--writers-paused`. There is no command-line shard override.
`--strategy split` is the default: create a recovery index with `_clone`, verify
it, then create the target with `_split`. Neither copy reanalyzes the article
body or uses reindex scrolls. Both destinations start with **zero replicas** and
`auto_expand_replicas=false`. The verified backup stays read-only with zero
replicas. After target content/policy verification, the target restores the
source replica policy (in this deployment, `number_of_replicas=1`: one replica
per primary), and must reach green with no initializing/relocating shards before
cutover. The source replica policy is never reduced. A single primary can split into any count greater
than one (including 1 -> 3). For multiple source primaries, the target must be a
larger multiple and divide the actual `routing_num_shards` from cluster metadata.
Incompatible counts stop before any write; there is **no automatic reindex fallback**.
Use explicit `--strategy reindex` for arbitrary counts only after planning its
memory/indexing cost. It rebuilds both the recovery index and target.

Split defaults to `--verification native`: rely on Elasticsearch's native
segment-copy/routing consistency and check completed recovery, document counts,
mappings/settings and aliases. **It does not read, scroll or hash article bodies.**
Use `--verification full` only when an independent full-content audit is wanted;
this adds full ID/routing/source fingerprints. Reindex always uses full
verification and rejects `--verification native`. The report and run metadata
record which verification was actually performed; native results contain counts,
not content hashes.

`--batch-size` sets the number of documents in every optional full-content verification
page and, in reindex mode, each reindex scroll batch (`source.size`). It must be
a positive integer and defaults to **100**. Native verification does not paginate,
so this parameter does not affect the default split path. Smaller batches increase
request overhead; this is a document count, not a byte or memory limit, so a
single large document can still require substantial memory. Full verification
still scans every document. The chosen value is included in dry-run/completion
reports, copy progress and run metadata; `--status` reports the stored value
(`null` for runs created before this parameter existed). Pass the same value to
dry-run and apply. Changing this parameter does not resume or clear a failed run.

Already matching primary shards are skipped. Missing sources, multi-index aliases,
pre-existing artifacts/blocks, template alias injection, red clusters, required
disk-watermark violations and shard-limit violations stop the operation. Plan for the original index plus
one zero-replica recovery copy and one target with the existing replica policy. Reindex keeps its existing replica behavior. Split
also requires a green source index, including its replicas. Split preflight
uses the **low** disk watermark on the active source-primary nodes required for
initial clone/split recovery, including the reported
`low.max_headroom` cap for percentage/ratio watermarks. A node between low (usually
85%) and high (usually 90%) may still reject resize recovery. This is checked
before creating the reservation or blocking the source. Absolute byte watermarks
are not capped by percentage headroom. Free space or expand storage and rerun
dry-run if this precheck fails.

Extra disk estimates are **advisory**. Each node's estimate uses only its local
source-primary store, not the whole index. Low watermark on an unrelated or
replica-only node is reported as a warning for split; ES still enforces actual
replica allocation and relocation constraints. Reindex retains its existing
all-data-node high-watermark check. Shard-limit checks include the lock index
and final target replicas, not just the temporary zero-replica stage. For a
1-primary/1-replica source split to 3 primaries, 5 additional shard copies are
created initially (lock + backup primary + target primaries); the peak before
cutover is 8 additional copies after target replicas recover, instead of 9 with
a backup replica. These are shard counts, not byte multipliers.
The preflight uses the least-available data path instead of summing separate
filesystems. Missing primary placement or incomplete filesystem stats stop it.

Dry-run/completion and the JSON `PREFLIGHT` event include `capacity.nodes`,
source-primary placement, available/reserved/headroom bytes, local estimates
and `capacity.warnings`. Split reports also include `replica_policy`,
`additional_shard_copies_initial` and final `additional_shard_copies`. A watermark failure returns the same data in `details`.
`estimate_is_hard_limit=false` means a low estimate alone does not reject apply;
operators should monitor ES disk and recovery. Hardlinks, merging and relocation
make actual usage vary; successful preflight is not a capacity guarantee.

In split mode a fixed `channel_articles__lock_<source-UUID-hash>` index is
atomically created before changing the source. It holds original settings and
progress, and is **not a data backup**. Both resize destinations must remain
absent until their respective API calls. Reindex mode retains the fixed recovery
index reservation. The script then establishes a write barrier, refreshes the
source, copies a recovery index and a new target, and verifies them using the
selected mode. Source
mappings, analyzers and routing values are preserved. The target's final replica
policy is preserved, while the split backup intentionally has no replicas. Pipelines are
disabled during reindex copy and restored before the target becomes writable;
clone/split preserve them without executing them. In full mode, four scans cover
source baseline, recovery copy, target and final source; native mode uses counts
at these boundaries without reading source bodies. Restoring pipeline settings
checks policy again without redundantly scanning target content a second time.

For an original concrete `channel_articles`, the verified source is removed only
in the aliases cutover after an independent recovery copy has passed validation.
For an existing single-index alias, the old concrete source is retained. Related
aliases preserve their metadata. A cutover timeout or unexpected relationship is
an uncertain outcome: writers stay stopped until the actual state is inspected.
Successful completion prints `mode=complete`, verification mode, count and (only
in full mode) fingerprint, plus
artifact names; then operators can restore application writes. Verify normal
read/create/update/delete in an acceptance environment first.

#### Failure and recovery

No failure path automatically deletes artifacts, unlocks a source, resumes tasks
or restores application writers. Re-running an existing run only reports its
retained state/refuses replay. Use `--status` and inspect the named indices'
`_mapping._meta.bisheng_article_reshard` for original settings, aliases, source
UUID, run phase, task ID and baseline. Runtime JSON progress emits task IDs as soon
as they are returned. If the process died between dispatch and task-ID recording,
`COPY_PENDING` means the task outcome is unknown: inspect/cancel matching active
reindex tasks before interpreting or changing any artifact. Split mode records
`CLONING_PENDING`/`SPLITTING_PENDING` in the reservation **before** dispatch and
`CLONING`/`SPLITTING` after acknowledgment, including `recovery_index`. These
operations have no reindex task ID: inspect `GET /<exact-index>/_recovery` and
index health. `REPLICA_RESTORE_PENDING` is recorded before the target replica
settings request, and `REPLICA_RESTORING` after acknowledgment. A failed or
timed-out replica restoration never proceeds to alias cutover or unblocks the
target. The backup remains zero-replica even after successful completion.
Acknowledgment alone is insufficient; all configured replicas
must finish recovery. Status reads the reservation even if a newly created
target does not yet carry this run's metadata. It reports the current business
index's write block, not the reservation's block.

1. **Before cutover:** keep writers stopped. Confirm every copy task/recovery is stopped or complete,
   the original source UUID is unchanged and the source is complete. Restore only
   its original block settings from the metadata; then restore application writes.
   A `RESERVED`/partially copied index is not a verified recovery copy.
2. **Cutover response unknown:** inspect `channel_articles` and every affected
   alias, comparing actual target/UUID with the recorded plan. Do not repeat
   `remove_index`, unblock arbitrary candidates or report success from HTTP 200.
3. **After cutover, before writers resume:** keep all writers stopped. Select the
   verified old concrete source or recovery copy. For a recovery copy, restore its
   original replica/auto-expand policy, wait for its required copies to recover,
   and restore default/final pipelines, refresh and other original dynamic settings
   from metadata **before** it serves new writes. Repoint business/related aliases
   using the recorded alias metadata, verify the unique write target, restore its
   original write-block state and only then restore application writers. Do not
   delete the failed/new target during recovery.
4. **After writers resumed:** a backup is stale. Stop/drain writers again, freeze
   and refresh the current authoritative target and migrate its complete current
   data to the desired recovery target. Verify before switching; pointing directly
   to an old backup would lose new changes.

Example ES operations during operator-led recovery (replace names with the exact
recorded plan; these are not automatic script actions):

```text
GET /channel_articles/_alias
GET /<recorded-backup>/_mapping
GET /<recorded-lock>/_mapping
GET /<recorded-recovery-index>/_recovery
GET /_tasks/<recorded-task-id>
POST /_tasks/<recorded-task-id>/_cancel
PUT /<verified-recovery>/_settings
{"index":{"default_pipeline":"<original-or-_none>","final_pipeline":"<original-or-_none>"}}
# Repoint the recorded aliases, verify them, then restore original write settings.
```

The script never archives or deletes fixed recovery or lock reservations. Old
reindex failures, partial backups and existing source write blocks must be
audited and resolved explicitly before a new split run; changing strategy or
run ID does not take ownership of the old run. Before a new
apply following a failed run, an operator must audit the old run and preserve a
verified independent recovery copy before explicitly resolving that exact reserved
name. Do not use wildcard deletes. Retained same-cluster copies are recovery aids,
not off-cluster disaster-recovery snapshots.

Exit codes: 0 complete/no-op/read-only plan, 2 parameters/preconditions, 3 copy or
write-barrier failure, 4 verification failure, 5 uncertain cutover, 6 manual recovery
or unclassified external failure. No production migration is part of local tests.

## E+ Maintenance

### `clear_eplus_history.py`

Export and then delete all E+ conversation turns to reset model context. Preserve
robot configuration, space bindings, conversation mappings/sequence counters and
inbound deduplication records. Internal assistant history is not touched.
Run with the live backend `config`; no schema migrations or Redis cleanup.

```bash
PYTHONPATH=./ .venv/bin/python scripts/clear_eplus_history.py \
  --all-tenants --backup /data/eplus-history.json
# First drain requests and stop every E+ worker. Copy and verify the backup
# outside the Pod before deletion. The file must match the current DB exactly.
PYTHONPATH=./ .venv/bin/python scripts/clear_eplus_history.py \
  --all-tenants --backup /data/eplus-history.json \
  --apply --workers-stopped --confirm CLEAR_ALL_EPLUS_HISTORY
```

Use `--tenant-id 1` instead of `--all-tenants` to restrict the scope. Never
overwrite the backup. Non-terminal turns and changed snapshots block deletion;
errors roll back the transaction. The default deadline is 180 seconds.
The backup stores all columns with tagged datetime/date/decimal/bytes values;
recovery requires decoding these tags and inserting the original rows into
`eplus_turn` after stopping workers and checking IDs for conflicts.
K8s instructions: [clear_eplus_history_agent.md](clear_eplus_history_agent.md).
SQLite safety tests cover the cleanup logic; DM/MySQL live execution is an
operator verification step, not a claimed local integration test.

## Approval Scripts

### `recover_approval_decision_events.py`

Audit and re-dispatch terminal approval decision events that remain recoverable
in `approval_decision_outbox`. The script supports the F045 resource-user invite
and F046 knowledge-space file-change scenarios. It validates the terminal
approval instance and reuses each subscriber's binding/idempotency checks on an
in-memory copy. It never updates approval or business tables directly.

Run a tenant-scoped dry-run first from `src/backend/` with the live `config`:

```bash
export config=config.yaml
PYTHONPATH=./ .venv/bin/python scripts/recover_approval_decision_events.py \
  --tenant-id 1 \
  --scenario knowledge_space_file_change_request
```

After reviewing every event record, publish exact `tenant_id + event_id`
deliveries to the existing default Celery queue:

```bash
PYTHONPATH=./ .venv/bin/python scripts/recover_approval_decision_events.py \
  --tenant-id 1 \
  --event-id 123 124 \
  --apply
```

Only due `pending` rows and expired `processing` leases are eligible. Active
leases, future retries, delivered/failed rows, non-terminal instances, binding
mismatches, and invalid business states are reported and skipped. Exit code `3`
means at least one selected row was skipped; exit code `4` means publishing
failed. Re-running is safe because the normal worker atomically claims the exact
event and the business subscribers are idempotent.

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

### `set_space_owner.py` / `set_space_owner.sh`

Hand over one knowledge space or folder. From `src/backend` use the running
service's config and environment. Arguments are the resource kind, resource ID
and the new owner’s employee number (member list personnel ID, `user.external_id`).
Leading zeros are significant. Only a unique active match in this tenant is accepted. Check the preview before adding `--apply`.

```bash
bash scripts/set_space_owner.sh space 123 00007
bash scripts/set_space_owner.sh space 123 00007 --apply
bash scripts/set_space_owner.sh folder 456 00007
bash scripts/set_space_owner.sh folder 456 00007 --apply
```

Department spaces use the space admin binding and retain the historical creator.
Other spaces and folders transfer the protected creator grant. Independent grants
and inheritance mode are preserved. By default only the selected resource changes.

Add `--recursive` to transfer inherited files and folders owned by the original
owner (the previous space admin for department spaces). A custom child and its
entire subtree are excluded. An inherited folder owned by another user is
preserved but its inherited children are still checked. Recycled and deleting
items are excluded. For an already transferred root, supply the verified old
numeric user ID with `--previous-owner-id`. The script cannot infer historical
ownership from a root that has already changed.

```bash
bash scripts/set_space_owner.sh folder 456 00007 --recursive
bash scripts/set_space_owner.sh folder 456 00007 --recursive --apply
# Preview catch-up only after the root was already transferred from user 42.
bash scripts/set_space_owner.sh folder 456 00007 --recursive --previous-owner-id 42
```

Check the IDs and totals. File ownership also affects uploader attribution,
personal space upload usage (`space_quota_bytes`) and failed file visibility.
Separate grants may still allow the previous owner access. No file content is
rewritten. Avoid concurrent uploads, moves, deletions or permission changes.
Each run plans against current data. Writes commit per item, descendants first,
root last. A failure can leave a partial transfer. Preview again and retry with
the same arguments after resolving any error. Use an active account in the same tenant. Exit 1 means invalid
input/target, 2 means runtime failure. SQL and permission projection have separate
commit points. After a failure inspect the preview and retry the same handover
after restoring service. Do not directly edit OpenFGA.

### `set_admin.py` / `set_admin.sh`

Inspect, grant or revoke a user's **global Super Admin** identity, preserving
all other roles and tenant memberships. Run from `src/backend/` using the same
`config` and environment variables as the live backend:

```bash
export config=config.yaml
bash scripts/set_admin.sh 7 --action status
bash scripts/set_admin.sh 7 --dry-run                 # preview grant
bash scripts/set_admin.sh 7                           # grant (legacy usage)
bash scripts/set_admin.sh 7 --action revoke           # preview revoke
bash scripts/set_admin.sh 7 --action revoke --apply   # execute revoke
```

The number is the **internal user ID**, not the personnel ID. Before changing
anything, the script prints the name, personnel ID, disabled state and both DB
and OpenFGA identities. User `1` (the first administrator) can never be revoked;
revoking the last enabled DB administrator is also refused. Disabled users
cannot be promoted, but their existing administrator identity can be revoked.

The script initializes the service context and identity-only permission runtime
and closes them in `finally`, including on failure. It requires an existing,
matching OpenFGA Store/model and a ready F048 runtime. It never creates a Store
or publishes an authorization model; `openfga.force_write_model` must be false.
Normal first-install Catalog seeding may still occur as part of runtime setup.
Status/preview do not mutate user roles, user identity tuples or user caches.

Writes update the DB, synchronize OpenFGA through the existing permission service
with strict failure propagation and caller-owned recovery,
clear the user's permission caches across tenants and the global-super cache,
then read OpenFGA with higher consistency to verify the requested state.
DB and OpenFGA are separate systems: failure after DB commit is reported as
incomplete rather than rolled back. Inspect status, restore connectivity, then
retry the **same action**. This script does not enqueue background compensation.
Run maintenance
serially; the role-row lock protects DB prechecks, not a distributed transaction
or concurrent account deletion/disable operations. Requests already running
with a resolved identity can finish with that identity.

Exit codes: `0` success/preview (status: identities agree), `1` target or safety
precondition rejected, `2` runtime failure, identity mismatch or partial update
(also argparse parameter errors). No live-account changes are part of local tests.

For an existing F048 installation, run the model publisher below in the release
maintenance window even when its dry-run says the model is already current.
Model equality does not establish that historical service-account resource
markers exist. This is an explicit deployment operation: container startup,
`alembic upgrade head`, and `docker/deploy.sh update` do not run data repairs.

For a first migration from legacy RBAC, use `migrate_f048_permission_data.py`;
its resource projection already writes both `user:*` and `service_account:*`
markers at every hierarchy level. Do not repeat the first migration to repair
an existing F048 installation.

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

Apply refuses active F048 runtime heartbeats, in-flight permission projection
operations, a write-fenced CURRENT Catalog, or a confirmation mismatch. It
idempotently ensures `service_account:*` `permission_enabled` and the existing
`custom_mode`/`inherit_mode` on every CURRENT resource, including nested folders
and files, then verifies them with higher consistency. It preserves CUSTOM
boundaries, existing parent edges, and per-account Grants. This also runs before
the `already_current` result; `service_account_marker_tuples_verified` records
successful verification. A write or verification failure exits nonzero.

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
resources. The current inventory covers preset tool categories
(`is_preset=1 AND user_id IS NULL`). Preset dashboards are intentionally
excluded: they are ordinary resources owned by the first super administrator.
The reconciler does not infer system ownership from the resource-type
allowlist alone.

The default dry-run reports missing/non-current modes for those tool
categories:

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

Apply calls the regular `authorize_system_owned` facade. The resulting mode,
durable projection operation/tuples, and OpenFGA marker tuples are therefore
created by the same path as online resource creation. An existing
non-`CURRENT` mode is a blocker and remains owned by the ordinary
operation/FAILED_CLOSED recovery scripts.

The general projection-operation reconciler cannot repair this case because a
freshly seeded resource has no durable operation yet. The visible reconciler
also cannot repair it because system-owned resources intentionally have no
Grant/assignee source rows.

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

Formal, forward-only migration from the legacy relation-model Config and
resource tuples to the F048 Catalog / Model / Grant control plane. This is the
only F048 business-data migration entry point. Alembic remains DDL-only, and
the service never invokes this script from API startup, Celery, or Linsight.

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

### 部门权限投影校对（F086 / cofco-1118）

`reconcile_department_projections.py` 默认只读扫描；显式 `--apply` 按当前业务/模型及必要IAM证明执行可续跑修复。无新表，不要求pyproject字节匹配或重复备份，保留串行、限速与安全核验。步骤、备份确认、停服加速、证据清理及告警见 [F086运维手册](../../../features/v3.0.0-beta1/086-cofco-department-projection-recovery/OPERATIONS.md)。
