# Backend Reference

Auto-loaded when editing files in `src/backend/`. Complements root `AGENTS.md`.
- Architectural **laws** (inviolable) → [`docs/constitution.md`](../../docs/constitution.md).
- Deep **subsystem architecture** (workflow / RAG / linsight / permission / gateway / multi-tenant / data models) → `docs/architecture/`.
- **This file = coding conventions + a quick map. Do not duplicate architecture prose here** — link to `architecture/` instead.

---

## Coding Conventions

**Module layout**: `<module>/{api/router.py, api/endpoints/, domain/services/, domain/models/, domain/schemas/, domain/repositories/}`. Register the router in `bisheng/api/router.py`. Layered call chain & prohibitions → constitution **C1**.

**API**:
```python
from bisheng.common.dependencies.user_deps import UserPayload
user: UserPayload = Depends(UserPayload.get_login_user)   # WebSocket: get_login_user_from_ws

from bisheng.common.schemas.api import resp_200, resp_500
return resp_200(data)        # success
return resp_500(code, msg)   # business error
```
Error codes (MMMEE) & module numbers → constitution **C5**. Pagination: `PageData[T]` (new code, fields `data` + `total`); `PageList[T]` legacy-compat only.

**Route paths never contain `config`** (any case or form — `configs`, `runtime-config` included); use `settings`. Customer WAFs block URLs containing `config` as sensitive-file probes, so the request dies before reaching the backend: no access-log line, and the page just fails. Path parameter names (`{config_id}`) don't reach the URL and are fine. Pre-rule routes are frozen in `test/api/test_route_path_naming.py`, shrink-only — rename one only on customer demand, updating its frontend callers in the same change.

**Logging**: project logger is loguru (`from loguru import logger`), which formats with **str.format `{}`**, *not* printf. So:

- Use `{}` / `{!r}` placeholders with each value passed as a separate arg — `logger.info("parsed {} files for kb={}", n, kb_id)`, `logger.debug("payload={!r}", obj)`. This is lazy (skipped when the level is off) and the loguru-native form.
- **Never use printf `%s` / `%r` / `%d` with loguru.** It does not interpolate them — the placeholder is printed literally and the args are silently dropped (this is a real bug, not a style nit: it has burned dry-run scripts).
- f-strings (`logger.info(f"...")`) are also safe and still common in the tree; acceptable, but prefer `{}` for new logs.
- Never downgrade `logger.exception(...)` (auto-attaches the traceback) to `logger.error`.
- **Never pass `exc_info=` to loguru** — it has no such parameter, and *any* kwarg makes loguru run `str.format()` on the message. A message embedding a provider error (`Error code: 429 - {'error': {...}}`) then raises `KeyError` from inside `Logger._log`, before any handler. Want a traceback? `logger.exception(msg)` for ERROR, `logger.opt(exception=True).warning(msg)` for other levels. Guarded by `test/common/test_loguru_exc_info_guard.py`. Files using stdlib `logging.getLogger` are exempt — there `exc_info=` is correct and `core/logger.py`'s `InterceptHandler` forwards it properly.

---

## Error Handling

**Never silently swallow exceptions.** `except: pass`, `except Exception: pass`, or discarding error returns without logging is forbidden. At minimum, use `logger.exception(...)` (auto-attaches traceback) and either re-raise, raise a domain error (`BaseErrorCode` subclass in `common/errcode/`), or let the middleware turn it into a 500.

The only exception: the failure is **explicitly** non-critical to the main flow — best-effort cleanup, optional cache write, opportunistic telemetry. Then the swallow must be intentional, narrow (catch the specific exception, not bare `Exception`), and carry a one-line comment stating *why* it's safe to ignore.

**Don't launder exceptions through `resp_500(message=str(e))`.** That erases the original exception type and traceback — a different flavor of silent swallow. `resp_500` is a generic response formatter, not a business-error sink: any failure the frontend may branch on belongs in a `BaseErrorCode` subclass (`raise XxxError()` / `XxxError.return_resp()`); truly internal failures should propagate.

```python
# ❌ Hides real failures
try:
    do_something()
except Exception:
    pass

# ✅ Critical path: log + propagate
try:
    do_something()
except Exception:
    logger.exception("do_something failed")
    raise

# ✅ Best-effort: narrow exception + reason comment
try:
    cache.delete(key)
except RedisError:
    logger.warning("cache eviction failed for {}; will expire via TTL", key)  # main flow unaffected
```

Applies to async (`asyncio.gather(..., return_exceptions=True)` results must be inspected) and Celery tasks (raise to let retry/dead-letter handle it; only swallow with an explicit reason).

---

## Commands (cwd: `src/backend/`)

```bash
# Dependencies (uv, lockfile = uv.lock, Python must be 3.11.x — pyproject requires-python >=3.11)
uv sync --frozen

# Tests
uv run pytest test/                               # all
uv run pytest test/<module>/test_xxx.py::test_fn  # single test
uv run pytest test/ -k "keyword"                  # filter by keyword
uv run pytest test/ -m "not e2e"                  # exclude e2e
# New tests go under test/<module>/ (e.g. test/approval/), not test/ root
# asyncio_mode=auto — no @pytest.mark.asyncio needed on async functions

# Lint / format a single file with the shared rules
uv run ruff check --fix <file>
uv run ruff format <file>

# Start API (port 7860; config = filename relative to the bisheng package dir)
export config=config.yaml
uv run uvicorn bisheng.main:app --host 0.0.0.0 --port 7860 --workers 1 --no-access-log

# Celery (one terminal per queue)
uv run celery -A bisheng.worker.main worker -l info -c 20  -P threads -Q knowledge_celery -n knowledge@%h
uv run celery -A bisheng.worker.main worker -l info -c 100 -P threads -Q workflow_celery  -n workflow@%h
uv run celery -A bisheng.worker.main beat -l info

# Linsight Worker (optional)
uv run python bisheng/linsight/worker.py --worker_num 4 --max_concurrency 5

# DB migration (alembic.ini in src/backend/; revisions live in bisheng/core/database/alembic/versions/)
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "msg"   # autogen reflects MySQL only; review DM8 compat manually
```

**Ruff is the sole authority on formatting.** On Write/Edit, the Claude Code PostToolUse hook runs `ruff check --fix` then `ruff format` on the edited `.py` under `src/backend` in this checkout or a linked worktree. It reports syntax errors instead of formatting invalid code. Only the hook allows `，；：？（）！` as unambiguous punctuation; the shared rules still apply to manual checks. Verified by [the hook regression test](../../.claude/hooks/test_ruff_hook.py). You don't need to format by hand; the hook does it. Do **not** work around the hook to keep the diff small — e.g. reaching for a different edit approach, partial writes, or reverting the hook's reflow because it "touched too many lines." If ruff reflows lines you didn't change, that reflow is correct and stays in. A smaller diff is never a reason to bypass formatting.

**Schema ownership and migration scripts:**

- **Whole-table creation** → declare the SQLModel with `table=True` under a discovered model directory. Every online Alembic upgrade imports all model modules and runs `create_all(checkfirst=True)` for missing tables before revisions. A new standalone table does not require a create-table revision unless a same-release migration depends on it or it needs database objects SQLModel cannot express.
- **Existing-table schema changes** (add/alter/drop columns, indexes, constraints; rename/drop tables) → Alembic revision under `bisheng/core/database/alembic/versions/`, replayed on every environment via `alembic upgrade head`. `create_all()` never changes an existing table. The **only** data effect allowed in a revision is a `server_default` fill on an added column (the engine backfills existing rows as part of the DDL).
- **Any data migration / maintenance** — backfill, transform, dedup, purge, seed, or *any* read-then-write on existing rows (`SELECT`→`UPDATE`/`INSERT`, `INSERT…SELECT`) — is a **separate operational procedure** (`scripts/` or a DBA runbook) run out-of-band, **never** in a revision. Even cleanup required before a schema change (e.g. dedup before a unique constraint) is an ops prerequisite run before deploy; the migration only issues the DDL and fails loudly if the data wasn't prepared. Migration authoring rules → `bisheng/core/database/alembic/AGENTS.md`.

---

## Config & Packaging Contracts

- **Unknown top-level YAML keys warn and are ignored; older images can still reject them.** `ConfigService.load_settings_from_yaml` (`common/services/config_service.py`) filters keys absent from `Settings.model_fields` before validation and logs only the key/path. Known fields retain their type validation. Verified by `test/common/test_yaml_settings_loading.py` (2026-11-10). Keep newly introduced keys commented out in shared deployment templates for compatibility with older images; ignored keys never enable the associated feature.

- **A component usually has more than one deployment form (source + systemd, docker-compose, release image); "it works in one" says nothing about the others.** Treat "check whether other branches already fixed this" as also meaning "check the other deployment forms" — the same environment-variable name misspelled in one form and correct in another is the normal case, not the exotic one. The failure mode is nasty too: missing configuration is often logged at error level without exiting, so health checks stay green while every request renders an error page. Keep container-side and host-side paths distinct as well — bind mounts are interpreted by the host daemon, not in the calling process's filesystem.

- **`uv export --frozen --no-dev` writes the project itself into the output as `-e .`**, and the `--hash=` lines in that same file put pip into require-hashes mode, which rejects editable installs — the image then cannot build at all. Pass `--no-emit-project`.

- **Upgrade one dependency at a time with a pinned version.** A bare `uv lock --upgrade-package <pkg>` moves the whole closure to its newest resolvable state and the review surface explodes; use `--upgrade-package "pkg==ver"` for each package you actually intend to move.

- **The wheel under `src/bisheng-cli/dist/` is a build artifact committed to the repo** (the CLI ships with the backend package; its sources are not in the image). Editing the CLI sources without rebuilding and committing the wheel means the platform keeps distributing the old version, with no warning anywhere. The acceptance test for "the CLI is installed" is that it answers in a **fresh login shell** (`bash -lc '<cmd> --version'`) — installing into a project-local venv passes in the current shell and is command-not-found in the next one.

- **Check the license before adding a third-party dependency.** The tree already carries AGPL-3.0 code (`pymupdf`, imported directly at several points in the RAG pipeline), which some customer compliance terms conflict with outright; confirm there is no equivalent alternative before pulling in another strong-copyleft package. The same check applies to prompt and skill assets, which are frequently distributed under proprietary licenses that forbid redistribution and derivative works — those cannot be repackaged into a skill pack at all.

- **`bisheng_langchain` is a separate package sitting next to `bisheng`; it must not import `bisheng.*`.** When the two need to share a constant or a threshold, inject it as a parameter from the caller.

---

## Quick Map (indexes — architecture detail in `docs/architecture/`)

**Domain modules** — convention: own top dir under `bisheng/` with `api/` + `domain/` (knowledge, linsight, permission, approval, tenant, evaluation, llm, chat_session, …). `ls bisheng/` is the authoritative list — do not maintain a full enumeration here, it rots. Structural exceptions: `workflow/` (engine layout: graph/nodes/edges, no api/domain) and `mcp_manage/` (clients/langchain only).
**Non-standalone** (single-file routes under `api/v1/`, no top dir): assistant, audit, group, tag, mark, flows, skillcenter, variable, report, invite_code, plus legacy chat/dataset/endpoints.
→ responsibilities: `architecture/02-backend-modules.md`.

**API routes**: v1 `/api/v1` (frontend-facing) + v2 RPC `/api/v2` (in `open_endpoints/api/`) — authoritative registry: `bisheng/api/router.py`.

**Subsystems** (quick entry points; architecture in the linked doc):
- **Workflow engine** — LangGraph DAG. Key files `workflow/graph/{graph_engine,graph_state,workflow}.py`, `nodes/node_manage.py`. Node types = `NodeType` enum in `workflow/common/node.py`. Add node = enum member + node class under `workflow/nodes/<name>/` (inherit `BaseNode`) + register in `NODE_CLASS_MAP` (`node_manage.py`). → `architecture/03`
- **Knowledge/RAG** — Load → Transform → Ingest; Milvus (dense) + ES (sparse) dual write; async via `knowledge_celery`. Core: `knowledge/rag/pipeline/base.py`. → `architecture/04`
- **Linsight agent** — independent Worker via Redis queue. `linsight/worker.py`, `linsight/domain/task_exec.py`. → `architecture/05`
- **Permission** (ReBAC / OpenFGA) → `architecture/10` (+ constitution C4)
- **Multi-tenant** → `architecture/12` (+ constitution C3)
- **Gateway** (commercial) → `architecture/11`
- **Long-term memory (F132)** — `memory/` (domain module: gate / service / resident / search / tools / redaction / consolidation) + `worker/memory/` (scan, consolidate, reconcile, metrics, cleanup). Integration points live in each scene (`workstation/domain/services/daily_memory.py`, `api/services/assistant_memory.py`, `workflow/nodes/memory_retriever/`, `linsight/domain/services/memory_turns.py`). Design → `features/v3.0.0/132-long-term-memory/design.md`.
- **Approval center (F025)** — `approval/` (domain module) + `worker/approval/` (outbox exec) + `notification/` (in-app messages). Read the `approval-module` skill before touching it.

**Cross-cutting dirs** (not domain modules; touched constantly):
- `core/` — config loading, Alembic migrations (`core/database/alembic/versions/`), tenant ContextVar (`core/context/tenant.py`), OpenFGA client (`core/openfga/manager.py`)
- `common/` — `resp_*`/pagination schemas (`common/schemas/api.py`), error codes (`common/errcode/`), auth deps (`common/dependencies/`)
- `database/models/` — legacy ORM layer; many live models (e.g. `FlowType`) are here, not in domain modules
- `worker/` — Celery task tree (knowledge, workflow, approval, telemetry, …); app entry `worker/main.py`

**Key enums**: `FlowType` (`database/models/flow.py`) ASSISTANT=5, WORKFLOW=10, WORKSTATION=15, LINSIGHT=20, CHANNEL_ARTICLE=25, KNOLEDGE_SPACE=30 (member name is misspelled in code — no W; grep accordingly). File states: WAITING(5)→PROCESSING(1)→SUCCESS(2)/FAILED(3)/TIMEOUT(6). → models detail: `architecture/07-data-models.md` + `architecture/数据库表结构与关联说明.md`.

**Celery queues**: `knowledge_celery` (20 threads, doc parse/embed/vector), `workflow_celery` (100, DAG exec), `celery` default (100, telemetry). Beat iterates all active tenants per task.

**Storage (6 engines)**: MySQL, Redis, Milvus, Elasticsearch (dual: business + stats), MinIO, OpenFGA.

**Config**: load priority `YAML → env (BS_*) → DB (initdb_config) → Redis (100s TTL)`. Detail → `architecture/08-deployment.md`.

---

## Known Pitfalls

- **Tenant auto-filter only intercepts SELECT.** The `do_orm_execute` listener (`core/database/tenant_filter.py`) returns early for non-SELECT. The separate `before_flush` hook fills an unset `tenant_id` on new ORM objects. Follow [C3](../../docs/constitution.md#c3-multi-tenant-data-isolation) for reads, bulk writes, and raw SQL. See `test/admin/test_migrated_resource_boundaries.py` for regression cases covering bulk writes with wider read visibility.
- **The Ruff PostToolUse hook deletes not-yet-used imports.** If you add an import in one edit and use it only in a later edit, `ruff check --fix` removes it as unused (F401) in between. Land import + usage in the same edit, or write the usage first. A green test run does **not** prove you escaped this — the deleted import only explodes on the code path that uses it. After adding imports, run `uv run ruff check --select F821` to catch "import removed, usage still there", and check `git diff --stat` for files outside the ones you meant to touch.
- **Celery Beat × multi-tenant.** A Beat schedule fires once; the task body iterates all active tenants — call `set_current_tenant_id()` per iteration, and wrap the cross-tenant enumeration query itself in `bypass_tenant_filter()` (`core/context/tenant.py`), otherwise queries fail on missing tenant context.
- **DB config changes take up to 100s.** DB-layer config is cached in Redis with a 100s TTL — don't chase "config not applied" inside that window. The cache lives on the db index named in `redis_url` (`/1` in the shipped `config.yaml`), **not** db0: after editing the `config` table directly, deleting the key from db0 is a no-op that returns 0 and looks like it worked, and the TTL then makes it read as "the change did not take". Delete it on the right index and the new config applies immediately — no backend restart needed.
- **A single-host compose hides multi-node bugs (constitution C8).** `backend` and `backend_worker` bind-mount the *same* `/app/data`, and the Linsight worker runs *inside* the worker container — so cross-process file sharing appears to work locally and breaks the moment the two land on different hosts. Before persisting anything, ask: which process writes, which reads, and would they still agree on separate machines? Same trap for startup work: `main.py`'s lifespan runs in the API process only; a Celery or Linsight worker that needs it must register it too (precedent: `02cbb921a`).
- **`create_time` is second-precision, so ordering by it needs the primary key as a tiebreaker.** The column is a plain `DateTime`, and `ORDER BY create_time DESC` leaves rows inserted within the same second completely unordered — combined with a `reverse()` on the caller side, a reply can render above the question that produced it. Order message and event queries by `(create_time.desc(), id.desc())`: the id is monotonic with insertion and independent of clock granularity. The same rule covers OFFSET pagination — ties make the page boundary non-deterministic, so rows get duplicated across adjacent pages while others never appear at all. A useful test asserts that the concatenated pages equal the full ordering, not merely that no row repeats; note that SQLite cannot reproduce the bug, because it returns tied rows in stable rowid order.
- **After moving or renaming a SQLModel module, confirm the old file is really gone.** Model discovery imports every module in the directory, so the same table declared `table=True` in two places raises `InvalidRequestError: Table 'X' is already defined for this MetaData instance` — and the real cause sits deep in the traceback while the surface error only says some module failed to import. Both Alembic and the backend then refuse to start. Copy-style deploys that sync sources without deleting removed files are the usual way an orphan survives.
- **Calling a Celery task body directly is not the same as letting Celery schedule it.** Real dispatch goes through the `task_prerun` signal, which falls back to a default tenant when no header is present and resets it in `task_postrun`; a direct call skips the signal entirely and reproduces `NoTenantContextError` that scheduling would never hit. Don't take a hand-invoked failure as evidence that the scheduled path is broken.
- **The knowledge-space upload path discards the chunking parameters sent by the frontend** — the service layer builds an all-default rule object instead. A request to "make chunking configurable" therefore cannot be satisfied on the frontend at all; it has to be fixed at that one backend site. Related: the Excel parsing chain has no splitter transformer, so whatever the loader emits *is* the final chunk. Never assume a later splitting stage will clean up after a loader.
- **Upload dedup matches content md5 OR file name, among the rows the file list shows** (`KnowledgeFileDao.get_file_by_condition(..., current_versions_only=True)` on the write path, `get_repeat_file` for the precheck; both use `_current_version_filter`: legacy rows without a version, or the primary of their chain). Renaming a file does not get a second copy in — the content md5 still matches — and choosing "keep the original" skips the upload rather than storing a second copy. To produce a sample that is byte-different but semantically equivalent, alter something outside the body — a zip comment, say. Any new dedup call site must pass `current_versions_only=True`: a match on a row the list hides is a duplicate the user can neither see nor delete, so every re-upload is rejected and never parsed (community report 2026-11-20; verified by `test/knowledge_unification/test_kn_space_upload_dedup_hidden_versions.py`).
- **On the hot path, rewriting a whole row of large JSON on every update is unusable on DM8.** Streaming events that persist full state per step are absorbed fine by MySQL/InnoDB, but DM8's undo segment is exhausted and reports that the undo record version is too old; the UPDATE then hangs holding its lock and every read of that row 500s. Accumulate high-frequency state in Redis (the lossless source of truth) and persist on a throttle. Divergence like this only shows up under the dual-database law (C2) — which is exactly what the DM8 environment is for. Reads matter as much as writes here: `update_by_id` SELECTs the row and refreshes it after the commit, so each call reads a large column back twice — use `update_fields_by_id` when the caller does not need the row.
- **dmPython ≤ 2.5.38 leaks one reference to every value returned by `fetchall()` / `fetchmany()`** (`fetchone()` is correct; fixed in 2.6.1). SQLAlchemy ORM loading always calls `fetchall`, so on DM8 every ORM read keeps its results alive for the life of the process — about one copy of a large CLOB per read; gc and `malloc_trim` recover nothing. Plain-SQL `.scalar()` / `.first()` go through `fetchone` and look clean, which hides it. To check a deployment, fetch one value (e.g. `SELECT LPAD('a', 8000, 'b') FROM DUAL`) on a raw dmPython cursor with `fetchone()` and with `fetchall()` and compare `sys.getrefcount` — 2 is correct, 3 means the leak. Keep `dmpython` pinned at ≥ 2.6.1.
- **Verify anything permission-related with a non-admin account.** `super_admin` short-circuits ReBAC, so an administrator still gets 200s while the permission runtime is broken. A smoke script reporting "3/3 endpoints OK" is not evidence either — **an empty list is also a 200**. And the specific triad "visible in the list, 403 on the detail page, blocked for admins too" points at a missing visibility projection rather than at authorization.
- **Judge regressions by the difference against a baseline, not by an absolute failure count.** Without local middleware the backend suite already fails in blocks (anything needing a database, object storage, or a search engine), and the frontend has pre-existing failing suites too. Take the baseline on the pre-change tree — a separate worktree for a pre-merge comparison — over the *same* selection, then diff. Two riders: a newly failing file may simply have arrived with the branch and be absent from the baseline; and **passing when run alone proves nothing**, because cross-test state leakage (an un-reset tenant ContextVar, for instance) only appears in a combined run. A fresh worktree also has no untracked `src/backend/bisheng/config.yaml` — copy one in before running pytest.

---

## Entry Points

- `main.py` — FastAPI app creation + lifespan
- `api/router.py` — global route registration
- `config.yaml` — main config (local dev)

Infra init order & middleware stack → `architecture/01-architecture-overview.md`.
