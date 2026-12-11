import ast
import json
import os
import re
import ssl
from datetime import date
from typing import Union
from urllib.parse import quote, urlparse, urlsplit, urlunparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from celery.schedules import crontab
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.engine.url import make_url

from bisheng.core.config.app_runtime import AppRuntimeConf
from bisheng.core.config.dsh import CreditBillingConf, DshSettings
from bisheng.core.config.llm import LLMConf
from bisheng.core.config.multi_tenant import MultiTenantConf
from bisheng.core.config.open_platform import OpenApiConf, OpenMcpConf, OpenPlatformConf
from bisheng.core.config.openfga import OpenFGAConf
from bisheng.core.config.reconcile import ReconcileConf
from bisheng.core.config.secret_crypto import (  # noqa: F401
    CredentialConfigurationError,
    CredentialDecryptionError,
    decrypt_token,
    encrypt_token,
    is_legacy_secret_mode,
)
from bisheng.core.config.sso_sync import SSOSyncConf
from bisheng.core.config.user_tenant_sync import UserTenantSyncConf


class _ResolvedSecret(str):
    """Internal-only marker preventing revalidation from decrypting twice."""


def _credential(value, field: str):
    """Resolve encrypt(...) or, in legacy mode only, accept plaintext.

    Managed mode (BS_SECRET_KEYS_FILE set) still requires encrypt(...). Legacy
    mode matches feat/3.1.0-beta1 MinIO/ES/Milvus env and config plaintext.
    """
    if value is None or isinstance(value, _ResolvedSecret):
        return value
    if not isinstance(value, str):
        raise CredentialConfigurationError(f"{field}: encrypted text required")
    if not value:
        return _ResolvedSecret("")
    if not value.startswith("encrypt(") or not value.endswith(")"):
        if is_legacy_secret_mode():
            return _ResolvedSecret(value)
        raise CredentialConfigurationError(f"{field}: encrypted credential required")
    try:
        return _ResolvedSecret(decrypt_token(value[8:-1]))
    except ValueError:
        raise CredentialConfigurationError(f"{field}: credential cannot be decrypted") from None


def _plain_or_decrypt_url_password(password: str, field: str) -> str:
    """Decrypt Fernet URL passwords; legacy also accepts already-plaintext passwords."""
    try:
        return decrypt_token(password)
    except (CredentialDecryptionError, ValueError):
        if is_legacy_secret_mode():
            return password
        raise CredentialConfigurationError(f"{field}: credential cannot be decrypted") from None


def _redis_credentials(value):
    if value is None:
        return None
    if isinstance(value, str):
        return decrypt_redis_url(value)
    if not isinstance(value, dict):
        raise CredentialConfigurationError("redis: URL or object required")
    result = dict(value)
    for name in ("password", "sentinel_password"):
        if name in result:
            result[name] = _credential(result[name], f"redis.{name}")
    if result.get("url"):
        if result.get("password"):
            raise CredentialConfigurationError("redis: URL and object password conflict")
        result["url"] = decrypt_redis_url(result["url"])
    return result


def decrypt_redis_url(value: str) -> str:
    """Replace the Fernet ciphertext in a Redis URL password and quote the plaintext once.

    The username is the raw text before the first colon in the userinfo. It is not
    quoted again. The host is the original netloc after the last ``@``, so IPv6
    brackets stay in place. A missing or empty password is left untouched.
    """
    if isinstance(value, _ResolvedSecret):
        return value
    try:
        parsed = urlparse(value)
        password = parsed.password
    except (TypeError, ValueError):
        raise CredentialConfigurationError("redis: invalid connection URL") from None
    if not password:
        return _ResolvedSecret(value)
    plain_password = _plain_or_decrypt_url_password(password, "redis.url")
    userinfo, separator, hostport = parsed.netloc.rpartition("@")
    if not separator:
        return value
    username = userinfo.partition(":")[0]
    netloc = f"{username}:{quote(plain_password, safe='')}@{hostport}"
    return _ResolvedSecret(urlunparse(parsed._replace(netloc=netloc)))


def decrypt_database_url(value: str) -> str:
    """Replace the Fernet ciphertext in a database URL password with the plaintext.

    The plaintext is set on the SQLAlchemy URL and rendered once. Callers must not
    quote the password first. A missing or empty password is left untouched.
    """
    if isinstance(value, _ResolvedSecret):
        return value
    try:
        parsed = make_url(value)
    except Exception:
        raise CredentialConfigurationError("database_url: invalid connection URL") from None
    if not parsed.password:
        return value
    plain_password = _plain_or_decrypt_url_password(parsed.password, "database_url")
    return _ResolvedSecret(parsed.set(password=plain_password).render_as_string(hide_password=False))


class LoggerConf(BaseModel):
    """Looger Config"""

    level: str = "DEBUG"
    format: str = "<level>[{level.name} process-{process.id}-{thread.id} {name}:{line}]</level> - <level>trace={extra[trace_id]} {message}</level>"
    handlers: list[dict] = Field(default_factory=list, description="Log Processor")

    @classmethod
    def parse_logger_sink(cls, sink: str) -> str:
        match = re.search(r"\{(.+?)\}", sink)
        if not match:
            return sink
        env_keys = {}
        for one in match.groups():
            env_keys[one] = os.getenv(one, "")
        return sink.format(**env_keys)

    @field_validator("handlers")
    @classmethod
    def set_handlers(cls, value):
        if value is None:
            value = []
        for one in value:
            one["sink"] = cls.parse_logger_sink(one["sink"])
            if one.get("filter"):
                one["filter"] = eval(one["filter"])
        return value


class PasswordConf(BaseModel):
    """Password Config"""

    password_valid_period: int | None = Field(
        default=0, description="Password overXDays must be modified, Login prompt to change password again"
    )
    login_error_time_window: int | None = Field(default=0, description="Login error time window,minutes unit")
    max_error_times: int | None = Field(
        default=0, description="Maximum number of errors, after which the user will be banned"
    )


class SystemLoginMethod(BaseModel):
    """System Login Method Config"""

    bisheng_pro: bool = Field(default=False, description="Whether it is a commercial version")
    dashboard_pro: bool = Field(default=False, description="Whether dashboard is a commercial version")
    admin_username: str | None = Field(default=None, description="Admin username registered via web")
    allow_multi_login: bool = Field(default=True, description="Whether to allow multi-sign-on")


class MilvusConf(BaseModel):
    """milvus Configure"""

    model_config = ConfigDict(hide_input_in_errors=True)
    connection_args: dict | None = Field(default=None, description="milvus Configure", repr=False)
    is_partition: bool | None = Field(
        default=True, description="Is itpartitionMode", deprecated="Not in SupportpartitionMode"
    )
    partition_suffix: str | None = Field(
        default="1", description="partitionSuffix", deprecated="Not in SupportpartitionMode"
    )

    @field_validator("connection_args", mode="before")
    @classmethod
    def convert_connection_args(cls, value):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                raise CredentialConfigurationError("milvus.connection_args: invalid JSON") from None
        if value is None:
            return None
        if not isinstance(value, dict):
            raise CredentialConfigurationError("milvus.connection_args: object required")
        result = dict(value)
        if result.get("token") and (result.get("password") or result.get("user")):
            raise CredentialConfigurationError("milvus.connection_args: conflicting authentication")
        for name in ("password", "token"):
            if name in result:
                result[name] = _credential(result[name], f"milvus.{name}")
        return result


class ElasticsearchConf(BaseModel):
    """elasticsearch Configure"""

    model_config = ConfigDict(hide_input_in_errors=True)
    elasticsearch_url: str | None = Field(
        default=None, alias="url", description="elasticsearchAccesses address", repr=False
    )

    ssl_verify: str | dict | None = Field(default="{}", description="Additional Arguments", repr=False)

    @model_validator(mode="after")
    def validate(self):
        value = self.ssl_verify
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                try:
                    value = ast.literal_eval(value)
                except (ValueError, SyntaxError):
                    raise CredentialConfigurationError("elasticsearch.ssl_verify: invalid object") from None
        if value is not None and not isinstance(value, dict):
            raise CredentialConfigurationError("elasticsearch.ssl_verify: object required")
        result = dict(value or {})
        if self.elasticsearch_url:
            try:
                parsed = urlparse(self.elasticsearch_url)
                if parsed.username is not None or parsed.password is not None:
                    raise CredentialConfigurationError("elasticsearch.url: move authentication to basic_auth")
            except ValueError:
                raise CredentialConfigurationError("elasticsearch.url: invalid or embedded authentication") from None
        if "basic_auth" in result:
            auth = result["basic_auth"]
            if not isinstance(auth, tuple | list) or len(auth) != 2 or not isinstance(auth[0], str):
                raise CredentialConfigurationError("elasticsearch.basic_auth: username and encrypted password required")
            result["basic_auth"] = (auth[0], _credential(auth[1], "elasticsearch.basic_auth"))
        self.ssl_verify = result
        return self


class VectorStores(BaseModel):
    """Vector Storage Configuration"""

    milvus: MilvusConf = Field(default_factory=MilvusConf, description="milvus Configure")
    elasticsearch: ElasticsearchConf = Field(default_factory=ElasticsearchConf, description="elasticsearch Configure")


class MinioConf(BaseModel):
    """minio Configure"""

    secure: bool | None = Field(default=False, description="Apakah ingin digunakan?https", alias="schema")
    cert_check: bool | None = Field(default=False, description="Whether to calibrate the certificate")
    endpoint: str | None = Field(default="127.0.0.1:9000", description="minio Service address")
    sharepoint: str | None = Field(default="127.0.0.1:9000", description="minio Public access address")
    share_schema: bool | None = Field(default=False, description="minio Whether the public access address is usedhttps")
    share_cert_check: bool | None = Field(
        default=False, description="minio Whether the public access address verifies the certificate"
    )
    model_config = ConfigDict(hide_input_in_errors=True)
    access_key: str | None = Field(default=None, description="minio Username")
    secret_key: str | None = Field(default=None, description="minio Passwords", repr=False)

    @field_validator("secret_key", mode="plain")
    @classmethod
    def decrypt_secret(cls, value):
        return _credential(value, "minio.secret_key")

    public_bucket: str | None = Field(
        default="bisheng",
        description="Store permanent files by defaultbucket. Files can be permanently accessed by anonymous users",
    )
    tmp_bucket: str | None = Field(
        default="tmp-dir", description="Ad hocbucket, stored files will have an expiration date"
    )
    upload_timeout_seconds: int = Field(
        default=1800,
        description="MinIO HTTP read/connect timeout for uploads and downloads (seconds). "
        "Default 1800 (30 min); minio-py otherwise caps at 300s and large video uploads fail.",
    )


class ObjectStore(BaseModel):
    """Object Storage Configuration"""

    type: str = Field(default="minio", description="Object Storage Type")
    minio: MinioConf | None = Field(default_factory=MinioConf, description="minio Configure")


class WorkflowConf(BaseModel):
    """Workflow Configuration"""

    max_steps: int = Field(default=50, description="Maximum number of steps a node can run")
    timeout: int = Field(default=720, description="Node timeout (min)")
    auto_rerun_on_open: bool = Field(
        default=False,
        description="Auto rerun an already-ended standalone workflow conversation when opened",
    )

    code_node_enabled: bool = Field(
        default=False,
        description=(
            "Whether workflows may run their Code node. Off when the key is absent; fresh installs "
            "ship it on via initdb_config.yaml. User code does not run in this process: it runs "
            "through the built-in code interpreter's configured type (local, container or e2b). "
            "With type=local the code runs on the backend host in a child process."
        ),
    )

    @field_validator("auto_rerun_on_open", mode="before")
    @classmethod
    def validate_auto_rerun_on_open(cls, value: object) -> bool:
        return value if isinstance(value, bool) else False

    @field_validator("code_node_enabled", mode="before")
    @classmethod
    def validate_code_node_enabled(cls, value: object) -> bool:
        # Anything but a literal `true` leaves the node off: a typo in the
        # config must not be the thing that opens code execution.
        return value if isinstance(value, bool) else False


class CeleryConf(BaseModel):
    """Celery Configure"""

    task_routers: dict | None = Field(default_factory=dict, description="Task Routing Configuration")
    beat_schedule: dict | None = Field(default_factory=dict, description="Timed Task Configuration")

    @model_validator(mode="after")
    def validate(self):
        if not self.task_routers:
            self.task_routers = {
                "bisheng.worker.knowledge.*": {"queue": "knowledge_celery"},  # Knowledge Base Related Tasks
                "bisheng.worker.workflow.*": {"queue": "workflow_celery"},  # Workflow Execution Related Tasks
            }
        if self.beat_schedule is None:
            self.beat_schedule = {}
        obsolete_information_tasks = {
            "bisheng.worker.information.article.sync_information_article",
            "bisheng.worker.information.reconcile.reconcile_all_tenants",
        }
        for key, task_info in list(self.beat_schedule.items()):
            if task_info.get("task") in obsolete_information_tasks:
                self.beat_schedule.pop(key)
        if "telemetry_mid_user_increment" not in self.beat_schedule:
            self.beat_schedule["telemetry_mid_user_increment"] = {
                "task": "bisheng.worker.telemetry.mid_table.sync_mid_user_increment",
                "schedule": crontab.from_string("30 0 * * *"),  # 00:30 exec every day
            }
        if "telemetry_mid_knowledge_increment" not in self.beat_schedule:
            self.beat_schedule["telemetry_mid_knowledge_increment"] = {
                "task": "bisheng.worker.telemetry.mid_table.sync_mid_knowledge_increment",
                "schedule": crontab.from_string("30 0 * * *"),  # 00:30 exec every day
            }
        if "telemetry_sync_mid_app_increment" not in self.beat_schedule:
            self.beat_schedule["telemetry_sync_mid_app_increment"] = {
                "task": "bisheng.worker.telemetry.mid_table.sync_mid_app_increment",
                "schedule": crontab.from_string("30 0 * * *"),  # 00:30 exec every day
            }
        if "telemetry_sync_mid_user_interact_dtl" not in self.beat_schedule:
            self.beat_schedule["telemetry_sync_mid_user_interact_dtl"] = {
                "task": "bisheng.worker.telemetry.mid_table.sync_mid_user_interact_dtl",
                "schedule": crontab.from_string("30 0 * * *"),  # 00:30 exec every day
            }
        if "dispatch_information_subscription_reconcile" not in self.beat_schedule:
            self.beat_schedule["dispatch_information_subscription_reconcile"] = {
                "task": "bisheng.worker.information.reconcile.dispatch_information_subscription_reconcile",
                "schedule": 3600.0,
            }
        if "runtime_audit_reconcile" not in self.beat_schedule:
            self.beat_schedule["runtime_audit_reconcile"] = {"task": "runtime_audit_reconcile", "schedule": 30.0}
        if "dispatch_information_article_poll" not in self.beat_schedule:
            self.beat_schedule["dispatch_information_article_poll"] = {
                "task": "bisheng.worker.information.article.dispatch_information_article_poll",
                "schedule": 1800.0,
            }
        if "retry_failed_tuples" not in self.beat_schedule:
            self.beat_schedule["retry_failed_tuples"] = {
                "task": "bisheng.worker.permission.retry_failed_tuples.retry_failed_tuples",
                "schedule": 30.0,  # Every 30 seconds
            }
        if "cleanup_succeeded_failed_tuples" not in self.beat_schedule:
            self.beat_schedule["cleanup_succeeded_failed_tuples"] = {
                "task": "bisheng.worker.permission.retry_failed_tuples.cleanup_succeeded_failed_tuples",
                "schedule": crontab.from_string("30 3 * * *"),  # 03:30 every day
            }
        # v2.5.1 F012: 6h user-leaf-tenant catch-up reconcile.
        if "reconcile_user_tenant_assignments" not in self.beat_schedule:
            self.beat_schedule["reconcile_user_tenant_assignments"] = {
                "task": "bisheng.worker.tenant_reconcile.tasks.reconcile_user_tenant_assignments",
                "schedule": crontab.from_string("0 */6 * * *"),  # every 6 hours
            }
        # Browser management views no longer create Redis selections.
        self.beat_schedule.pop("admin_scope_cleanup", None)
        if "file_scheduler_dispatch" not in self.beat_schedule:
            self.beat_schedule["file_scheduler_dispatch"] = {
                "task": "bisheng.worker.knowledge.scheduler.trigger_dispatch_task",
                "schedule": 30.0,
            }
        if "file_scheduler_reconcile" not in self.beat_schedule:
            self.beat_schedule["file_scheduler_reconcile"] = {
                "task": "bisheng.worker.knowledge.scheduler.reconcile_file_scheduler_task",
                "schedule": 300.0,
            }
        # v3.0.0-beta1 052: 10min stale permission projection reconcile.
        if "reconcile_stale_parent_projections" not in self.beat_schedule:
            self.beat_schedule["reconcile_stale_parent_projections"] = {
                "task": "bisheng.worker.knowledge.stale_projection_reconciler.reconcile_stale_parent_projections",
                "schedule": crontab.from_string("*/10 * * * *"),  # every 10 minutes
            }
        if "refresh_etl_license" not in self.beat_schedule:
            self.beat_schedule["refresh_etl_license"] = {
                "task": "bisheng.worker.commercial_license.tasks.refresh_etl_license",
                "schedule": 3600.0,
            }
        # v3.0.0-beta3 F076: one child task per tenant deletes personal skill
        # objects that no skill row still points at. No new YAML key.
        if "dispatch_personal_skill_orphan_sweep" not in self.beat_schedule:
            self.beat_schedule["dispatch_personal_skill_orphan_sweep"] = {
                "task": "bisheng.worker.linsight.personal_skill_sweep.dispatch_personal_skill_orphan_sweep",
                "schedule": crontab.from_string("10 4 * * *"),
            }

        # F132 long-term memory. Tasks are referenced by name only; this module
        # must not import bisheng.memory (layering check). The scan runs every
        # minute and itself honours the configured scan interval.
        for key, task, schedule in (
            ("memory_scan_sessions", "bisheng.worker.memory.tasks.scan_memory_sessions", 60.0),
            ("memory_reconcile", "bisheng.worker.memory.tasks.reconcile_memory", 3600.0),
            ("memory_flush_metrics", "bisheng.worker.memory.tasks.flush_memory_metrics", 600.0),
            (
                "memory_cleanup_turns",
                "bisheng.worker.memory.tasks.cleanup_memory_turns",
                crontab.from_string("40 4 * * *"),
            ),
        ):
            if key not in self.beat_schedule:
                self.beat_schedule[key] = {"task": task, "schedule": schedule}

        # convert str to crontab
        for key, task_info in self.beat_schedule.items():
            if isinstance(task_info["schedule"], str):
                self.beat_schedule[key]["schedule"] = crontab(task_info["schedule"])
        return self


class FairSchedulerConf(BaseModel):
    """Fair scheduler runtime configuration.

    Beat schedule intervals (dispatch every 30 s, reconcile every 300 s) are
    configured via ``celery_task.beat_schedule.file_scheduler_dispatch`` and
    ``celery_task.beat_schedule.file_scheduler_reconcile`` in config.yaml.
    The defaults are set in ``CeleryConf.validate``; operators can override
    them without touching this model.
    """

    dispatch_lock_ttl_seconds: int = Field(default=24, ge=1, le=300)
    # Global per-queue concurrency cap = the only hard limit on simultaneous
    # parses. Should mirror the sum of `--concurrency` across the workers that
    # consume each queue (see scheduler design spec, decision D2).
    queue_concurrency: dict[str, int] = Field(default_factory=lambda: {"knowledge_celery": 20, "ocr_celery": 5})
    # Fairness weight, NOT an in-flight ceiling. A user's steady-state in-flight
    # share is proportional to its weight; default 1 means equal shares.
    per_user_pick_size: int = Field(default=1, ge=1)
    user_overrides: dict[str, int] = Field(default_factory=dict)
    # DEPRECATED / no longer read. Crash recovery used to wait out this timeout
    # before reconcile re-enqueued a stuck PROCESSING file; that could not tell a
    # long-but-healthy parse from a dead worker. Recovery is now driven by the
    # per-file parse lock's liveness (see ``parse_lock_ttl_seconds``): lock alive
    # → healthy parse, leave it; lock dead → worker crashed, recover immediately.
    # Kept only so existing config.yaml files don't fail to load.
    inflight_ttl_seconds: int = Field(default=7200, ge=60)
    # Payload TTL is only a leak backstop: payload is deleted on confirm/purge in
    # the normal lifecycle, so this just bounds how long an enqueued-but-never-
    # dispatched-or-purged payload lingers. It MUST exceed any realistic queue
    # residency — otherwise a file still waiting in the FIFO loses its dispatch
    # context (the historical poison-pill / head-of-line-blocking bug). Default 7d.
    payload_ttl_seconds: int = Field(default=604800, ge=3600)
    # Per-file parse lock TTL. A parse task holds ``parse_lock:<file_id>`` for its
    # whole duration so a file is never parsed by two workers at once (duplicates
    # arrive via acks_late broker redelivery or reconcile re-enqueue). A heartbeat
    # refreshes it every ~ttl/3, so on worker death the lock self-clears within
    # this window and recovery can re-dispatch. Keep it well above one refresh
    # interval but small enough that a dead worker frees the file promptly.
    parse_lock_ttl_seconds: int = Field(default=600, ge=30)

    @model_validator(mode="after")
    def validate(self):
        for user_id, weight in self.user_overrides.items():
            if weight < 1:
                raise ValueError(f"user_overrides[{user_id}] must be >= 1, got {weight}")
        return self

    def concurrency_for(self, queue: str) -> int:
        # Unknown queues fall back to per_user_pick_size so backfill stays bounded.
        return self.queue_concurrency.get(queue, self.per_user_pick_size)

    def weight_for(self, user_id: str) -> int:
        return self.user_overrides.get(str(user_id), self.per_user_pick_size)


class KnowledgeFileWorkerConf(BaseModel):
    """Knowledge file worker (parse pipeline) configuration."""

    ocr_queue_enabled: bool = Field(default=False)
    ocr_queue: str = Field(default="ocr_celery")
    fair_scheduler_enabled: bool = Field(default=False)
    fair_scheduler: FairSchedulerConf = Field(default_factory=FairSchedulerConf)


class KnowledgeQAFilterConf(BaseModel):
    """Knowledge space AI Q&A retrieval permission filter (F029).

    Controls the two-layer view_file permission filter shared by chat_folder
    (KnowledgeSpaceChatService), queryChunksFromDB (WorkStationService) and
    citation source resolve (CitationResolveService). See
    features/v2.6.0/029-knowledge-qa-permission-filter/spec.md §4 (AD-02/03/08).
    """

    index_filter_threshold: int = Field(
        default=5000,
        ge=1,
        description=(
            "AD-02 threshold. When the user's visible-or-excluded file count for the "
            "queried space is at or below this value, the index-layer filter switches "
            "to an IN / NOT-IN clause; otherwise it falls back to post-filter only."
        ),
    )
    retrieval_initial_multiplier: int = Field(
        default=3,
        ge=1,
        description=(
            "AD-03 first attempt. Initial recall fetches top_k * this multiplier so "
            "result-layer view_file post-filter can still leave at least top_k chunks."
        ),
    )
    retrieval_expansion_multiplier: int = Field(
        default=6,
        ge=1,
        description=(
            "AD-03 capped expansion. When the first attempt fails to fill top_k, a "
            "single retry recalls top_k * this multiplier; no further expansion. "
            "Kept moderate (6 -> k=600 at base_k=100) to bound retry search cost; "
            "the Milvus wrapper raises ef to cover whatever k this produces."
        ),
    )
    fine_grained_concurrency: int = Field(
        default=8,
        ge=1,
        le=64,
        description=(
            "Legacy-compatible concurrency cap for bounded per-file checks. "
            "F048 authorization uses concrete actions through the unified "
            "permission facade."
        ),
    )

    @model_validator(mode="after")
    def validate(self):
        if self.retrieval_expansion_multiplier < self.retrieval_initial_multiplier:
            raise ValueError("retrieval_expansion_multiplier must be >= retrieval_initial_multiplier")
        return self


class LinsightConf(BaseModel):
    """Inspiration Configuration"""

    # F087 removed tool_buffer, file_content_length, max_file_num,
    # max_knowledge_num, retry_temperature and max_file_content_num: nothing read
    # them since the deepagents migration. Deployed configs may still carry them;
    # BaseModel ignores unknown keys, so those configs keep loading.

    debug: bool = Field(default=False, description="Whether to opendebugMode")
    citation_handles_enabled: bool = Field(
        default=True,
        description=(
            "F069 task-mode citation handles: retrieval results are numbered [Sn] for the model and "
            "converted back to the private-use citation markers at the workspace write boundary / "
            "answer path. False reverts the tool output, the rules text, the write boundary and the "
            "per-turn source table together to the verbatim-id contract (citation.yaml). A session "
            "keeps the contract it started with (pinned in its handle table)."
        ),
    )
    max_steps: int = Field(
        default=2500,
        description="LangGraph ``recursion_limit`` for a task graph — a runaway FUSE, not the business "
        "budget. It counts SUPER-STEPS, not model turns: one model turn costs ~4 super-steps "
        "(model -> tool-loop-breaker.after_model -> TodoList.after_model -> tools), so 500 ~= 115 turns. "
        "To bound how long a task may work, tune ``max_model_turns`` instead; task_exec raises this "
        "value automatically if it would trip before the turn budget.",
    )
    max_model_turns: int = Field(
        default=600,
        description="Turn budget for the MAIN graph: how many model calls one task run may make before "
        "the soft-landing ladder forces it to wrap up. This is the real business gate (see max_steps). "
        "Reset on every ask_user resume, since the middleware instance is rebuilt with the agent.",
    )
    max_model_turns_subagent: int = Field(
        default=120,
        description="Turn budget for the researcher subagent's own graph (counted separately — a subgraph "
        "runs its own Pregel loop with its own step counter).",
    )
    soft_landing_turns: int = Field(
        default=8,
        description="How many turns before the budget runs out to start nudging the model to wrap up. "
        "Within the last 2 turns the tool set is narrowed to the write/export tools; at zero the model "
        "is offered no tools at all, so it must answer in text and the graph ends normally.",
    )
    tool_failure_soft_limit: int = Field(
        default=3,
        description="L3 tool-loop breaker: after this many consecutive same-tool failures, append a "
        "stronger corrective hint to the error message so a recoverable model can self-correct.",
    )
    tool_failure_hard_limit: int = Field(
        default=8,
        description="L3 tool-loop breaker: after this many consecutive same-tool failures, abort the task "
        "gracefully and salvage the intermediate result (instead of spinning to recursion_limit).",
    )
    tool_repeat_soft_limit: int = Field(
        default=3,
        description="L3 tool-loop breaker: after this many consecutive BYTE-IDENTICAL tool calls (same tool, "
        "same arguments) that keep SUCCEEDING, append a counted corrective instruction to the next model "
        "request. Distinct from tool_failure_soft_limit, which only counts errors. 0 disables the tier.",
    )
    tool_repeat_hard_limit: int = Field(
        default=8,
        description="L3 tool-loop breaker: after this many consecutive byte-identical tool calls, abort the "
        "task gracefully and salvage the intermediate result. Measured baseline: healthy runs that COMPLETED "
        "reached at most 10 consecutive identical tool OUTPUTS (an upper bound on identical arguments), while "
        "the 2026-08-14 incident hit 48. 0 disables the abort and leaves only the soft nudge.",
    )
    truncation_retry_limit: int = Field(
        default=2,
        description="L2 truncation guard: max times to retry a model call whose tool-call arguments were "
        "cut off by finish_reason=length (with a 'write in smaller parts' corrective nudge) before giving up.",
    )
    direct_attachment_inline_chars: int = Field(
        default=4000,
        ge=0,
        description="F004 决策 12: a parsed attachment of a direct answer whose text is at most this many "
        "characters is put into the first model request; a longer one is listed with its workspace path and "
        "read on demand. 0 = never inline. The default is NOT measured on real attachments: it is half of the "
        "8000 characters a tool result keeps in an event. 系统配置 linsight.direct_attachment_inline_chars",
    )
    direct_attachment_inline_total_chars: int = Field(
        default=15000,
        ge=0,
        description="F004 决策 12: cap on the attachment text inlined into one first request, all files "
        "together. The default equals the legacy daily-chat cap (WorkstationConfig.maxTokens default). "
        "系统配置 linsight.direct_attachment_inline_total_chars",
    )
    skill_upload_max_size_mb: int = Field(
        default=200,
        ge=1,
        description="Upload cap for a skill bundle (.md/.zip/.skill), in MB. 系统配置 linsight.skill_upload_max_size_mb",
    )
    skill_unpacked_max_size_mb: int = Field(
        default=500,
        ge=1,
        description="Cap on a skill bundle's total unpacked size, in MB. Never below the upload cap; clamped to "
        "a 1024MB hard ceiling (skill_store.MAX_UNPACKED_CEILING). 系统配置 linsight.skill_unpacked_max_size_mb",
    )
    retry_num: int = Field(
        default=3, description="Number of times the model call was retried during the execution of the Ideas task"
    )
    retry_sleep: int = Field(
        default=5, description="Interval between retries of model calls during execution of Invisible Tasks (seconds)"
    )
    max_degrade: int = Field(
        default=3,
        description="Max number of model-call steps that may be gracefully skipped (content-filter / "
        "exhausted-transient) within a single task before it fails cleanly. Bounds runaway degradation.",
    )
    waiting_list_url: str = Field(default=None, description="waiting list Jump link")
    default_temperature: float = Field(default=0, description="Default Temperature at Model Request")
    skills_root: str = Field(
        default="data/linsight_skills",
        description="LEGACY: the pre-object-storage on-disk skill root. Skill bundles now live in object "
        "storage; this path is only read by the one-off migration/restore scripts to find bundles left "
        "on a node's local disk by an older release. Not used at runtime.",
    )
    skills_cache_dir: str = Field(
        default="",
        description="Local cache root for materialized skill bundles. Empty = a 'linsight_skills' folder "
        "under the process cache dir. Purely a cache: object storage is authoritative, entries are keyed "
        "by content hash and are safe to delete at any time. Do NOT point this at a shared volume.",
    )


class DailyChatConf(BaseModel):
    """Daily-chat (日常模式) Agent runtime configuration.

    Stored in DB config (written by POST /api/v1/settings/save) under key `daily_chat`.
    Read at request time via ConfigService.aget_daily_chat_conf().
    """

    agent_max_iterations: int = Field(
        default=50,
        description="Max LangGraph recursion_limit for the daily-chat ReAct agent loop. "
        "Falls back to 50 on missing / non-int / <= 0 value.",
    )
    history_max_tokens: int = Field(
        default=8000,
        description="Upper bound (in tokens) on the combined length of chat history "
        "injected into the LLM prompt. When the stored history exceeds "
        "this budget, oldest turns are dropped one at a time until the "
        "remainder fits. Falls back to 8000 on missing / non-int / <= 0.",
    )

    @field_validator("agent_max_iterations", mode="before")
    @classmethod
    def _coerce_agent_max_iterations(cls, v):
        try:
            n = int(v)
        except (TypeError, ValueError):
            return 50
        return n if n > 0 else 50

    @field_validator("history_max_tokens", mode="before")
    @classmethod
    def _coerce_history_max_tokens(cls, v):
        try:
            n = int(v)
        except (TypeError, ValueError):
            return 8000
        return n if n > 0 else 8000


class ShougangConf(BaseModel):
    """Shougang (首钢) deployment-specific configuration.

    Stored in DB config under key `shougang`. When the block exists and
    `prefix` is set, the file-encoding feature is considered enabled.
    """

    prefix: str | None = Field(
        default=None,
        description='File-encoding prefix, e.g. "GF". Empty/None disables the feature.',
    )
    # The two below are reserved for other shougang sub-features and are not
    # consumed by the file-encoding pipeline. Kept here so the model accepts them.
    deployment_label: str | None = Field(default=None)
    portal_admin_url: str | None = Field(default=None)

    @property
    def enabled(self) -> bool:
        return bool(self.prefix and self.prefix.strip())


class CookieConf(BaseModel):
    """Cookie Configure"""

    max_age: int | None = Field(default=None, description="Cookie Maximum survival time in seconds")
    path: str = Field(default="/", description="Cookie Path Properties for")
    domain: str | None = Field(default=None, description="Cookie Domain Properties for")
    secure: bool = Field(default=False, description="enabled secure Property")
    httponly: bool = Field(default=True, description="enabled HttpOnly Property")
    samesite: str = Field(default=None, description="SameSite property, optional value is 'lax', 'strict', 'none'")

    jwt_token_expire_time: int = Field(default=86400, description="JwtTokenExpiration time in seconds")
    jwt_iss: str = Field(default="bisheng", description="JwtTokenIssuer of")


class Etl4lmConf(BaseModel):
    """Etl4lm Configure"""

    url: str = Field(default="", description="etl4lmService Address")
    timeout: int = Field(default=600, description="etl4lmService Request Timeout (sec)")
    ocr_sdk_url: str = Field(default="", description="etl4lm ocr sdkService Address")
    request_kwargs: dict = Field(default_factory=dict, description="etl4lmService Request Arguments")


class MineruConf(BaseModel):
    url: str = Field(default="", description="MineruService Address")
    timeout: int = Field(default=60, description="MineruService Request Timeout (sec)")
    headers: dict = Field(default_factory=dict, description="MineruService Request Headers")
    request_kwargs: dict = Field(default_factory=dict, description="MineruService Request Arguments")


class MineruV4Conf(BaseModel):
    api_url: str = Field(default="", description="MinerU V4 API root URL")
    api_key_env: str = Field(default="", description="Environment variable containing the API key")
    tier: str = Field(default="standard", min_length=1, description="Requested parse tier")
    ocr_mode: str = Field(default="auto", description="auto, txt, or ocr")
    request_kwargs: dict = Field(default_factory=dict, description="Extra parse-job JSON fields")
    connect_timeout_seconds: float = Field(default=10, gt=0)
    request_timeout_seconds: float = Field(default=60, gt=0)
    transfer_timeout_seconds: float = Field(default=300, gt=0)
    job_timeout_seconds: float = Field(default=1800, gt=0)
    poll_interval_seconds: float = Field(default=3, gt=0)

    @field_validator("ocr_mode")
    @classmethod
    def validate_ocr_mode(cls, value: str) -> str:
        if value not in {"auto", "txt", "ocr"}:
            raise ValueError("MinerU V4 ocr_mode must be auto, txt, or ocr")
        return value

    @field_validator("request_kwargs")
    @classmethod
    def validate_request_kwargs(cls, value: dict) -> dict:
        if not all(isinstance(key, str) for key in value):
            raise ValueError("MinerU V4 request_kwargs keys must be strings")
        reserved = {"files", "tier", "ocr_mode", "output_formats"}
        conflicts = reserved.intersection(value)
        if conflicts:
            raise ValueError(f"MinerU V4 request_kwargs contains managed fields: {', '.join(sorted(conflicts))}")
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("MinerU V4 request_kwargs must be JSON serializable") from exc
        return value


class PaddleOcrConf(BaseModel):
    """PaddleOcr Configure"""

    url: str = Field(default="", description="PaddleOcrService Address")
    timeout: int = Field(default=60, description="PaddleOcrService Request Timeout (sec)")
    max_retries: int = Field(default=3, ge=0, description="Retries for transient PaddleOcrService errors")
    retry_backoff: float = Field(default=1.0, ge=0, description="Initial PaddleOcrService retry delay (sec)")
    auth_token: str = Field(default="", description="PaddleOcrService Authentication Token")
    headers: dict = Field(default_factory=dict, description="PaddleOcrService Headers")
    request_kwargs: dict = Field(default_factory=dict, description="PaddleOcrService Request Arguments")


class MinicpmOcrConf(BaseModel):
    """MiniCPM-OCR Configure.

    MiniCPM-OCR is served by an OpenAI-compatible endpoint (vLLM / SGLang /
    llama.cpp). ``base_url`` is the API root, e.g. ``http://127.0.0.1:8000/v1``;
    the loader appends ``/chat/completions``.
    """

    base_url: str = Field(default="", description="OpenAI-compatible API root, e.g. http://127.0.0.1:8000/v1")
    model: str = Field(default="minicpm-ocr", description="Model name exposed by the endpoint")
    api_key: str = Field(default="", description="Bearer token for the OpenAI-compatible endpoint")
    prompt: str = Field(default="Text Recognition:", description="Instruction sent with each page image")
    timeout: int = Field(default=120, description="Per-page request timeout (sec)")
    max_retries: int = Field(default=3, ge=0, description="Retries for transient MiniCPM-OCR errors")
    retry_backoff: float = Field(default=1.0, ge=0, description="Initial MiniCPM-OCR retry delay (sec)")
    concurrency: int = Field(default=4, ge=1, le=32, description="Pages recognized in parallel")
    dpi: int = Field(default=200, ge=72, le=600, description="PDF rasterization resolution")
    max_tokens: int = Field(default=4096, ge=1, description="Per-page output token budget")
    temperature: float = Field(default=0.0, ge=0.0, le=2.0, description="Sampling temperature")
    mm_processor_kwargs: dict | None = Field(
        default=None,
        description="Request-level multimodal processor arguments; null sends none",
    )
    request_kwargs: dict = Field(default_factory=dict, description="Extra chat-completions request fields")
    headers: dict = Field(default_factory=dict, description="Additional HTTP headers")


class VersionManagementConf(BaseModel):
    """Version Management Configure"""

    enabled: bool = Field(default=False, description="Enable knowledge-space file version management")
    simhash_similarity_threshold: float = Field(
        default=0.85,
        ge=0.0,
        le=1.0,
        description="Similarity threshold (1 - hamming/64) to flag a file as 'similar'. Range [0, 1].",
    )


class AgentKnowledgeSearchConf(BaseModel):
    """Workstation agent knowledge search (F002, both daily and deep-research runs)."""

    default_top_k: int = Field(default=10, ge=1, description="Chunks returned when the agent names no top_k")
    max_top_k: int = Field(default=50, ge=1, description="Upper bound for a top_k the agent asks for")
    rerank_candidate_size: int = Field(default=50, ge=1, description="Merged chunks sent to the rerank model")
    tag_list_limit: int = Field(default=100, ge=1, description="Tags listed per knowledge base in the tool description")

    @model_validator(mode="after")
    def validate(self):
        if self.default_top_k > self.max_top_k:
            raise ValueError("default_top_k must be <= max_top_k")
        return self


class KnowledgeConf(BaseModel):
    """Knowledge Configure"""

    loader_provider: str = Field(default="etl4lm", description="Knowledge Config Provide Settings")
    etl4lm: Etl4lmConf = Field(default_factory=Etl4lmConf, description="Etl4lm Configure")
    mineru: MineruConf = Field(default_factory=MineruConf, description="Mineru Configure")
    mineru_v4: MineruV4Conf = Field(default_factory=MineruV4Conf, description="MinerU V4 configuration")
    paddle_ocr: PaddleOcrConf = Field(default_factory=PaddleOcrConf, description="PaddleOcr Config")
    minicpm_ocr: MinicpmOcrConf = Field(default_factory=MinicpmOcrConf, description="MiniCPM-OCR Config")
    version_management: VersionManagementConf = Field(
        default_factory=VersionManagementConf,
        description="Version Management Configure",
    )
    agent_search: AgentKnowledgeSearchConf = Field(
        default_factory=AgentKnowledgeSearchConf,
        description="Workstation agent knowledge search",
    )

    @property
    def image_parser_enabled(self) -> bool:
        """Whether the active loader_provider can parse images (and richer PDFs).

        Mirrors the loader-selection logic in `knowledge/rag/base_file_pipeline.py`:
        an external OCR/ETL service is available only when `loader_provider`
        matches a configured provider. Legacy providers fall back to local PDF
        parsing when their URL is missing; explicit mineru_v4 selection fails.
        """
        provider = (self.loader_provider or "").strip()
        if provider == "etl4lm":
            return bool(self.etl4lm.url)
        if provider == "mineru":
            return bool(self.mineru.url)
        if provider == "mineru_v4":
            return bool(self.mineru_v4.api_url)
        if provider == "paddle_ocr":
            return bool(self.paddle_ocr.url)
        if provider == "minicpm_ocr":
            return bool(self.minicpm_ocr.base_url)
        return False


class IntelligenceCenterConf(BaseModel):
    """Intelligence Center Configure"""

    base_url: str = Field(default="", description="Intelligence Center Service Address")
    api_key: str = Field(default="", description="Intelligence Center Service API Key")
    kwargs: dict = Field(default_factory=dict, description="Additional Arguments")
    information_initial_article_limit: int = Field(default=36, ge=1, le=100)
    information_sync_jitter_seconds: int = Field(default=600, ge=0)
    information_subscription_auto_unsubscribe_enabled: bool = Field(default=True)
    information_knowledge_delivery_enabled: bool = Field(default=True)
    information_business_timezone: str = Field(default="Asia/Shanghai")
    setup_guide_url: str = Field(
        default="https://dataelem.feishu.cn/wiki/BWSMwdc2Ciwif4kfe5HcyGHgn3b#share-KqRwd00liojd8WxAbMeclj1onsd",
        description="Setup guide shown to system admins while the key is missing; empty hides the guide",
    )

    def is_configured(self) -> bool:
        return bool(self.api_key and self.base_url)

    @field_validator("information_business_timezone")
    @classmethod
    def validate_business_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("information_business_timezone must be a valid IANA timezone") from exc
        return value


class McpConf(BaseModel):
    """MCP Configure.

    ``enable_stdio`` is frozen off. YAML / env cannot re-enable STDIO MCP —
    ClientManager refuses that transport regardless of this field.
    """

    enable_stdio: bool = Field(default=False, description="Frozen off; STDIO MCP is not supported")

    @field_validator("enable_stdio", mode="after")
    @classmethod
    def force_stdio_off(cls, _value: bool) -> bool:
        return False


class CofcoForwardingConf(BaseModel):
    """E+ in-app message forwarding config for 中粮 (cofco) deployment."""

    enabled: bool = Field(default=False)
    api_base: str = Field(default="", description="E.g. http://10.28.64.30:8070/qwmsg-ui")
    app_id: str = Field(default="")
    secret: str = Field(default="")
    agentid: int | None = Field(default=None)
    timeout_seconds: float = Field(default=5.0)
    bisheng_inbox_url: str = Field(default="", description="BiSheng client base URL for textcard callback")
    enable_duplicate_check: int = Field(default=0)
    duplicate_check_interval: int = Field(default=1800)
    user_sources: list[str] = Field(
        default_factory=lambda: ["cofco_eplus", "wecom"],
        description="Accepted User.source values whose external_id is the E+ employee ID",
    )


class InAppMessageForwardingConf(BaseModel):
    """Top-level forwarding config; one sub-block per external system."""

    cofco: CofcoForwardingConf = CofcoForwardingConf()
    # Future: shougang / longhua etc. as parallel fields


class DatabaseSSLConf(BaseModel):
    """TLS settings for MySQL database connections.

    ``aiomysql`` requires an ``ssl.SSLContext`` rather than the dictionary
    accepted by PyMySQL's URL parser. The context is created here so the sync
    and async SQLAlchemy engines receive the same TLS configuration.
    """

    enabled: bool = Field(default=False, description="Enable TLS for MySQL connections")
    ca_file: str | None = Field(default=None, description="PEM file containing trusted CA certificates")
    cert_file: str | None = Field(default=None, description="Client certificate PEM file for mutual TLS")
    key_file: str | None = Field(default=None, description="Client private-key PEM file for mutual TLS")
    verify_hostname: bool = Field(default=True, description="Verify the database hostname against its certificate")

    @model_validator(mode="after")
    def validate_client_certificate(self):
        if bool(self.cert_file) != bool(self.key_file):
            raise ValueError("database_pool.ssl.cert_file and key_file must be configured together")
        return self

    def create_ssl_context(self) -> ssl.SSLContext | None:
        """Create a verified TLS context, or return ``None`` when disabled."""
        if not self.enabled:
            return None

        context = ssl.create_default_context(cafile=self.ca_file)
        context.check_hostname = self.verify_hostname
        if self.cert_file:
            context.load_cert_chain(certfile=self.cert_file, keyfile=self.key_file)
        return context


class DatabasePoolConf(BaseModel):
    """SQLAlchemy connection-pool configuration for the database engine.

    Defaults mirror the values previously hardcoded in
    ``DatabaseConnectionManager._get_default_engine_config`` so omitting the
    ``database_pool`` section in config.yaml changes nothing. Tune these per
    deployment so that ``num_db_processes * (pool_size + max_overflow)`` stays
    under the DB server's max-session cap.
    """

    pool_size: int = Field(default=100, description="Persistent connections kept per engine/process")
    max_overflow: int = Field(default=20, description="Extra connections allowed beyond pool_size under load")
    pool_timeout: int = Field(default=30, description="Seconds to wait for a free connection before timing out")
    pool_recycle: int = Field(default=3600, description="Recycle a connection after this many seconds")
    pool_pre_ping: bool = Field(default=True, description="Test connections with a ping before use")
    ssl: DatabaseSSLConf = Field(default_factory=DatabaseSSLConf, exclude=True)

    def as_engine_kwargs(self) -> dict:
        """Return the kwargs consumed by SQLAlchemy ``create_engine``.

        The TLS model itself is not an SQLAlchemy keyword. When enabled, pass
        the concrete ``SSLContext`` through ``connect_args`` so aiomysql does
        not receive an unsupported dictionary value.
        """
        engine_kwargs = self.model_dump()
        if ssl_context := self.ssl.create_ssl_context():
            engine_kwargs["connect_args"] = {"ssl": ssl_context}
        return engine_kwargs


class MetricLogConf(BaseModel):
    """Structured metric-log emission switches + thresholds (F042).

    Emits ``BS_METRIC domain=...`` log lines that the external monitoring layer
    parses into metrics (DB query P95/QPS, object-storage success-rate/latency,
    model TTFT, E+ notify events). See
    ``features/v2.6.0/042-metric-log-observability/design.md`` §6.1 for the
    contract. Emission is best-effort and never affects the business flow; it can
    be disabled globally or per-domain. Defaults keep every domain ON so a fresh
    deploy emits metrics unless explicitly turned off.
    """

    enabled: bool = Field(default=True, description="Global switch for all BS_METRIC emission")
    db: bool = Field(default=True, description="Emit db_query / db_query_agg / db_pool")
    obj_storage: bool = Field(default=True, description="Emit obj_storage put/get metrics")
    model_invoke: bool = Field(default=True, description="Emit model_invoke TTFT/status metrics")
    eplus: bool = Field(default=True, description="Emit eplus_notify call-event metrics")
    db_slow_query_ms: int = Field(
        default=200,
        description="Emit a db_query detail line only for queries at/above this latency (ms)",
    )
    db_agg_window_s: int = Field(
        default=10,
        description="Window (seconds) for db_query_agg histogram flush + db_pool gauge sampling",
    )


class SandboxConf(BaseModel):
    """Isolation-environment (sandbox) access settings on worker/backend.

    Session capacity, idle TTL and uid isolation live on the runner
    (``SANDBOX_MAX_SESSIONS`` / ``SANDBOX_LEASE_TTL_S`` /
    ``SANDBOX_ENABLE_UID_ISOLATION``), not here.

    Env overlay uses ``BS_SANDBOX_CONF__<FIELD>`` (double underscore), e.g.
    ``BS_SANDBOX_CONF__ENDPOINTS``. Runners are that explicit URL list only.
    There is no hostname scan and no ``deploy_mode`` / ``orchestrator`` field.
    """

    model_config = ConfigDict(extra="ignore")

    endpoints: list[str] = Field(default_factory=list, description="Runner URLs, one per replica. Empty means no pool.")
    token: str = Field(default="", description="Shared runner auth token; override via BS_SANDBOX_CONF__TOKEN")
    pool_acquire_timeout_s: int = Field(default=30, description="How long a worker waits for a free replica")
    default_timeout_s: int = Field(default=600, description="Default exec timeout in seconds")
    max_copy_in_bytes: int = Field(default=50 * 1024 * 1024, description="Skip a copy-in file above this size")
    max_copy_in_total_bytes: int = Field(
        default=512 * 1024 * 1024,
        description="Skip copy-in files once the session's workspace would exceed this total size",
    )
    kb_image_stage_max_files: int = Field(
        default=100,
        description="Max knowledge-base images written into the code interpreter workspace per run",
    )
    kb_image_stage_max_total_bytes: int = Field(
        default=0,
        description="Total bytes of knowledge-base images written per run; 0 means 5 x max_copy_in_bytes",
    )

    # --- type=local isolation (LocalExecutor) ---
    local_isolation: str = Field(
        default="uid",
        description="type=local child processes. Default 'uid' runs them as a throwaway uid in a private "
        "run dir. Set 'off' (or an empty string) to keep the legacy same-user execution",
    )
    local_run_root: str = Field(default="/tmp/bisheng-local-run", description="Parent dir of per-run dirs")
    local_rlimit_as_bytes: int = Field(default=2 * 1024**3, description="RLIMIT_AS of the child")
    local_rlimit_nproc: int = Field(default=256, description="RLIMIT_NPROC of the child uid")
    local_rlimit_cpu_s: int = Field(default=600, description="RLIMIT_CPU of the child (seconds)")
    local_rlimit_fsize_bytes: int = Field(default=1024**3, description="RLIMIT_FSIZE; also the copy-back file cap")
    local_rlimit_nofile: int = Field(default=1024, description="RLIMIT_NOFILE of the child")
    local_disk_limit_bytes: int = Field(default=2 * 1024**3, description="Total size of one run dir")
    local_copy_in_file_bytes: int = Field(default=1024**3, description="Skip a copy-in file above this size")
    local_copy_in_total_bytes: int = Field(default=1024**3, description="Stop copying in above this total")

    @field_validator("local_isolation", mode="before")
    @classmethod
    def validate_local_isolation(cls, value: object) -> str:
        # Anything but an explicit 'off' means isolation: a typo must not be
        # the thing that turns it off.
        text = str(value or "").strip().lower()
        return "off" if text in ("", "off") else "uid"

    @model_validator(mode="after")
    def overlay_env(self):
        prefix = "BS_SANDBOX_CONF__"
        for name, field in type(self).model_fields.items():
            raw = os.getenv(f"{prefix}{name.upper()}")
            if raw is None:
                continue
            object.__setattr__(self, name, _coerce_sandbox_env(field.annotation, raw))
        return self


def _coerce_sandbox_env(annotation, raw: str):
    origin = getattr(annotation, "__origin__", annotation)
    args = getattr(annotation, "__args__", ())
    if origin is list or (args and origin is list):
        text = raw.strip()
        if text.startswith("["):
            parsed = json.loads(text)
            if not isinstance(parsed, list):
                raise ValueError("sandbox_conf list env must be a JSON array")
            return [str(item) for item in parsed]
        if not text:
            return []
        return [item.strip() for item in text.split(",") if item.strip()]
    if annotation is bool or origin is bool:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    if annotation is int or origin is int:
        return int(raw)
    return raw


class PlatformAuthSettings(BaseModel):
    enabled: bool = True
    reject_legacy_web_tokens: bool = True
    mobile_cutover_ready: bool = True
    minimum_client_version: str = "1.1.0"
    public_origin: str | None = None
    allowed_browser_origins: list[str] = Field(default_factory=list)
    trusted_proxy_hosts: list[str] = Field(default_factory=lambda: ["127.0.0.1", "::1"])
    access_ttl_seconds: int = Field(default=2592000, ge=60)
    idle_ttl_seconds: int = Field(default=7776000, ge=60)
    refresh_grace_seconds: int = Field(default=86400, ge=0)
    absolute_ttl_seconds: int | None = Field(default=None, ge=60)

    @model_validator(mode="after")
    def validate_session_policy(self):
        origins_by_field = {
            "public_origin": [self.public_origin] if self.public_origin else [],
            "allowed_browser_origins": self.allowed_browser_origins,
        }
        for field, values in origins_by_field.items():
            for value in values:
                origin = urlsplit(value)
                if (
                    origin.scheme not in {"http", "https"}
                    or not origin.hostname
                    or "*" in origin.netloc
                    or origin.username is not None
                    or origin.password is not None
                    or origin.path not in {"", "/"}
                    or origin.query
                    or origin.fragment
                    or any(char.isspace() or char == "\\" for char in value)
                ):
                    raise ValueError(f"platform_auth.{field} must use exact HTTP(S) origins")
        if self.public_origin:
            self.public_origin = self.public_origin.rstrip("/")
        self.allowed_browser_origins = [origin.rstrip("/") for origin in self.allowed_browser_origins]
        if self.idle_ttl_seconds < self.access_ttl_seconds:
            raise ValueError("platform_auth idle TTL must cover the access TTL")
        if self.reject_legacy_web_tokens and not self.mobile_cutover_ready:
            raise ValueError("legacy token rejection requires mobile_cutover_ready")
        if self.mobile_cutover_ready and not self.minimum_client_version.strip():
            raise ValueError("mobile cutover requires a minimum client version")
        return self


class ClientUsageTelemetryConf(BaseModel):
    enabled: bool = True
    start_date: date | None = None


class Settings(BaseModel):
    """Application Settings"""

    model_config = ConfigDict(
        validate_assignment=True, arbitrary_types_allowed=True, extra="ignore", hide_input_in_errors=True
    )

    client_usage_telemetry: ClientUsageTelemetryConf = Field(default_factory=ClientUsageTelemetryConf)

    chains: dict = {}
    agents: dict = {}
    prompts: dict = {}
    llms: dict = {}
    tools: dict = {}
    memories: dict = {}
    embeddings: dict = {}
    knowledges: dict = {}
    vectorstores: dict = {}
    documentloaders: dict = {}
    wrappers: dict = {}
    retrievers: dict = {}
    toolkits: dict = {}
    textsplitters: dict = {}
    utilities: dict = {}
    input_output: dict = {}
    output_parsers: dict = {}
    dev: bool = False
    environment: Union[dict, str] = "dev"
    # ↑↑↑ before config for langchain flow, will be deprecated
    debug: bool = False
    bs_client: DshSettings = Field(
        default_factory=DshSettings,
        description="BS Client deployment settings, native Desktop access and quota/audit bounds.",
    )
    credit_billing: CreditBillingConf = Field(
        default_factory=CreditBillingConf,
        description="Global master switch for credit billing, quota checks and tool pricing.",
    )
    database_url: str | None = Field(default=None, repr=False, validate_default=True)
    redis_url: Union[str, dict] | None = Field(default=None, repr=False)
    celery_redis_url: Union[str, dict] | None = Field(default=None, repr=False)
    redis: dict | None = None
    cache: str = "InMemoryCache"
    remove_api_keys: bool = False
    bisheng_rt: dict = {}
    default_llm: dict = {}
    # F072: no shipped default. Empty means "generate once and keep in the config
    # table" — see ``bisheng.user.domain.services.jwt_secret``.
    jwt_secret: str = ""
    platform_auth: PlatformAuthSettings = Field(default_factory=PlatformAuthSettings)
    gpts: dict = {}
    openai_conf: dict = {}
    minio_conf: dict = {}
    linsight_conf: LinsightConf = LinsightConf()
    logger_conf: LoggerConf = LoggerConf()
    password_conf: PasswordConf = PasswordConf()
    system_login_method: SystemLoginMethod = SystemLoginMethod()
    vector_stores: VectorStores = VectorStores()
    object_storage: ObjectStore = ObjectStore()
    sandbox_conf: SandboxConf = Field(default_factory=SandboxConf)
    celery_task: CeleryConf = CeleryConf()
    knowledge_file_worker: KnowledgeFileWorkerConf = KnowledgeFileWorkerConf()
    knowledge_qa_filter: KnowledgeQAFilterConf = KnowledgeQAFilterConf()
    cookie_conf: CookieConf = CookieConf()
    telemetry_elasticsearch: ElasticsearchConf = ElasticsearchConf()

    license_str: str | None = None  # license Contents

    information_conf: IntelligenceCenterConf = IntelligenceCenterConf()
    mcp: McpConf = McpConf()
    multi_tenant: MultiTenantConf = MultiTenantConf()
    # Open platform switch (three-stage: yaml → /env → appConfig) and open API
    # auth tuning; both models live in core/config/open_platform.py. Process-level,
    # not DB hot config.
    open_platform: OpenPlatformConf = OpenPlatformConf()
    open_api: OpenApiConf = OpenApiConf()
    # F054: app-factory runtime layer switch + runtime-manager / app-proxy
    # wiring. Sibling key of open_platform, never merged with it — any
    # combination of the two must boot (AC-61).
    app_runtime: AppRuntimeConf = AppRuntimeConf()
    open_mcp: OpenMcpConf = OpenMcpConf()
    openfga: OpenFGAConf = OpenFGAConf()
    user_tenant_sync: UserTenantSyncConf = UserTenantSyncConf()
    sso_sync: SSOSyncConf = SSOSyncConf()
    reconcile: ReconcileConf = ReconcileConf()
    llm: LLMConf = LLMConf()
    in_app_message_forwarding: InAppMessageForwardingConf = InAppMessageForwardingConf()
    database_pool: DatabasePoolConf = DatabasePoolConf()
    metric_log: MetricLogConf = MetricLogConf()
    sandbox_conf: SandboxConf = Field(default_factory=SandboxConf)

    @field_validator("database_url", mode="plain")
    @classmethod
    def set_database_url(cls, value):
        if isinstance(value, _ResolvedSecret):
            return value
        legacy = os.getenv("bisheng_DATABASE_URL")
        if value and legacy and value != legacy:
            raise CredentialConfigurationError("database_url: conflicting configuration sources")
        value = value or legacy
        return decrypt_database_url(value) if value else None

    @field_validator("redis_url", "celery_redis_url", mode="plain")
    @classmethod
    def parse_redis_credentials(cls, value):
        return _redis_credentials(value)

    @classmethod
    def set_redis_url(cls, values):
        result = dict(values)
        if "redis_url" in result:
            result["redis_url"] = _redis_credentials(result["redis_url"])
        return result

    @classmethod
    def set_celery_redis_url(cls, values):
        result = dict(values)
        if "celery_redis_url" in result:
            result["celery_redis_url"] = _redis_credentials(result["celery_redis_url"])
        return result

    @model_validator(mode="before")
    @classmethod
    def validate_lists(cls, values):
        if not isinstance(values, dict):
            return values
        result = dict(values)
        legacy_keys = {
            "chains",
            "agents",
            "prompts",
            "llms",
            "tools",
            "memories",
            "embeddings",
            "knowledges",
            "vectorstores",
            "documentloaders",
            "retrievers",
            "toolkits",
            "textsplitters",
            "utilities",
            "input_output",
            "output_parsers",
        }
        for key in legacy_keys.intersection(result):
            if not result[key]:
                result[key] = []
        return result

    @model_validator(mode="before")
    @classmethod
    def normalize_client_settings(cls, values):
        if isinstance(values, dict):
            values = dict(values)
            if "dsh" in values:
                legacy = values.pop("dsh")
                if "bs_client" not in values:
                    values["bs_client"] = legacy
            for key in ("bs_client",):
                raw_client = values.get(key)
                if isinstance(raw_client, dict) and "enabled" in raw_client:
                    cleaned = dict(raw_client)
                    cleaned.pop("enabled", None)
                    values[key] = cleaned
                    logger.warning(
                        "Deprecated configuration key 'bs_client.enabled'/'dsh.enabled' is ignored; "
                        "desktop access is always enabled and billing is controlled by 'credit_billing.enabled'"
                    )
        return values

    @property
    def dsh(self) -> DshSettings:
        """Compatibility for existing internal consumers; one canonical configuration."""
        return self.bs_client

    def get_minio_conf(self) -> MinioConf:
        return self.object_storage.minio

    def get_vectors_conf(self) -> VectorStores:
        return self.vector_stores

    def get_search_conf(self) -> ElasticsearchConf:
        return self.vector_stores.elasticsearch

    def get_telemetry_conf(self) -> ElasticsearchConf:
        if not self.telemetry_elasticsearch.elasticsearch_url:
            return self.vector_stores.elasticsearch
        return self.telemetry_elasticsearch
