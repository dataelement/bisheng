"""SQLite-compatible CREATE TABLE definitions for testing.

Each table has a DDL constant that mirrors the production ORM definition but
uses SQLite-compatible syntax (no AUTO_INCREMENT, ON UPDATE CURRENT_TIMESTAMP,
ENUM, or INT UNSIGNED).

Usage:
    from test.fixtures.table_definitions import create_all_tables, create_tables

    create_all_tables(engine)                         # all tables
    create_tables(engine, 'tenant', 'department')     # specific tables

Tables from F001 (tenant, user_tenant) are extracted from test_tenant_dao.py.
Tables for F002-F008 are prepared based on production ORM definitions or PRD.

Created by F000-test-infrastructure.
"""

from sqlalchemy import text
from sqlalchemy.engine import Engine

# ---------------------------------------------------------------------------
# F001: Tenant tables (extracted from test_tenant_dao.py)
# ---------------------------------------------------------------------------

TABLE_TENANT = """\
CREATE TABLE IF NOT EXISTS tenant (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_code VARCHAR(64) NOT NULL UNIQUE,
    tenant_name VARCHAR(128) NOT NULL,
    logo VARCHAR(512),
    root_dept_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    parent_tenant_id INTEGER,
    share_default_to_children INTEGER NOT NULL DEFAULT 1,
    contact_name VARCHAR(64),
    contact_phone VARCHAR(32),
    contact_email VARCHAR(128),
    quota_config JSON,
    storage_config JSON,
    create_user INTEGER,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_USER_TENANT = """\
CREATE TABLE IF NOT EXISTS user_tenant (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    tenant_id INTEGER NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    is_active INTEGER,
    last_access_time DATETIME,
    join_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(user_id, is_active)
)"""

# ---------------------------------------------------------------------------
# Existing tables: user, group, role, roleaccess, flow, knowledge
# ---------------------------------------------------------------------------

TABLE_CONFIG = """\
CREATE TABLE IF NOT EXISTS config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    "key" VARCHAR(255) NOT NULL UNIQUE,
    value TEXT NOT NULL,
    comment VARCHAR(255),
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_USER = """\
CREATE TABLE IF NOT EXISTS user (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_name VARCHAR(255) UNIQUE,
    password VARCHAR(255) NOT NULL,
    email VARCHAR(255),
    phone_number VARCHAR(64),
    dept_id VARCHAR(255),
    remark VARCHAR(512),
    avatar VARCHAR(512),
    source VARCHAR(32) NOT NULL DEFAULT 'local',
    external_id VARCHAR(128),
    wechat_user_id VARCHAR(256),
    "delete" INTEGER DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    password_update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    token_version INTEGER NOT NULL DEFAULT 0
)"""

TABLE_GROUP = """\
CREATE TABLE IF NOT EXISTS "group" (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_name VARCHAR(255),
    remark VARCHAR(512),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    visibility VARCHAR(16) NOT NULL DEFAULT 'public',
    create_user INTEGER,
    update_user INTEGER,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(tenant_id, group_name)
)"""

TABLE_USERGROUP = """\
CREATE TABLE IF NOT EXISTS usergroup (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    group_id INTEGER,
    is_group_admin INTEGER DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    remark VARCHAR(512),
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_ROLE = """\
CREATE TABLE IF NOT EXISTS role (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_name VARCHAR(255) NOT NULL,
    group_id INTEGER,
    remark VARCHAR(512),
    knowledge_space_file_limit INTEGER DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(group_id, role_name)
)"""

TABLE_ROLE_ACCESS = """\
CREATE TABLE IF NOT EXISTS roleaccess (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id INTEGER,
    third_id VARCHAR(255),
    type INTEGER,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_GROUP_RESOURCE = """\
CREATE TABLE IF NOT EXISTS groupresource (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id VARCHAR(255),
    third_id VARCHAR(255),
    type INTEGER,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_FLOW = """\
CREATE TABLE IF NOT EXISTS flow (
    id VARCHAR(255) PRIMARY KEY,
    name VARCHAR(255),
    user_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    description VARCHAR(1000),
    data JSON,
    logo VARCHAR(512),
    status INTEGER DEFAULT 1,
    flow_type INTEGER DEFAULT 10,
    guide_word VARCHAR(1000),
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_KNOWLEDGE_TAG_LIBRARY_LINK = """\
CREATE TABLE IF NOT EXISTS knowledge_tag_library_link (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    knowledge_id INTEGER NOT NULL,
    tag_library_id INTEGER NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(knowledge_id, tag_library_id)
)"""

# F079: tag console operates directly on the approved/pending tag tables.
# reviewer_id / review_time are the audit-trail columns added by F079.
TABLE_TAG = """\
CREATE TABLE IF NOT EXISTS tag (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(255),
    business_type VARCHAR(64) DEFAULT 'application',
    business_id VARCHAR(36),
    user_id INTEGER DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    resource_type VARCHAR(64) DEFAULT 'manual_tag',
    reviewer_id INTEGER,
    review_time DATETIME,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_TAG_LINK = """\
CREATE TABLE IF NOT EXISTS taglink (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_id INTEGER NOT NULL,
    resource_id VARCHAR(255) NOT NULL,
    resource_type INTEGER NOT NULL,
    user_id INTEGER DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(resource_id, resource_type, tag_id)
)"""

TABLE_REVIEW_TAG = """\
CREATE TABLE IF NOT EXISTS review_tag (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(255),
    business_type VARCHAR(64) DEFAULT 'application',
    business_id VARCHAR(36),
    user_id INTEGER DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    resource_type VARCHAR(64) DEFAULT 'manual_tag',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    review_status INTEGER NOT NULL DEFAULT 0,
    reject_reason VARCHAR(256),
    review_time DATETIME,
    reviewer_id INTEGER,
    remark VARCHAR(256),
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_TAG_BLACKLIST = """\
CREATE TABLE IF NOT EXISTS tag_blacklist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(255) NOT NULL,
    name_key VARCHAR(255) NOT NULL,
    user_id INTEGER DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(tenant_id, name_key)
)"""

TABLE_REVIEW_TAG_LINK = """\
CREATE TABLE IF NOT EXISTS review_tag_link (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_id INTEGER NOT NULL,
    resource_id VARCHAR(255) NOT NULL,
    resource_type INTEGER NOT NULL,
    user_id INTEGER DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    remark VARCHAR(256),
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(resource_id, resource_type, tag_id)
)"""

TABLE_KNOWLEDGE_SPACE_TAG_LIBRARY = """\
CREATE TABLE IF NOT EXISTS knowledge_space_tag_library (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(64) NOT NULL,
    description VARCHAR(1024),
    is_builtin INTEGER NOT NULL DEFAULT 0,
    user_id INTEGER,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_KNOWLEDGE = """\
CREATE TABLE IF NOT EXISTS knowledge (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(200) NOT NULL,
    type INTEGER DEFAULT 0,
    description VARCHAR(512),
    model VARCHAR(255),
    collection_name VARCHAR(255),
    index_name VARCHAR(255),
    state INTEGER DEFAULT 1,
    is_released INTEGER DEFAULT 0,
    is_favorite INTEGER NOT NULL DEFAULT 0,
    auth_type VARCHAR(32) DEFAULT 'public',
    is_shared INTEGER NOT NULL DEFAULT 0,
    auto_tag_enabled INTEGER NOT NULL DEFAULT 0,
    auto_tag_library_id INTEGER,
    business_domain_codes JSON,
    sort_weight INTEGER,
    metadata_fields JSON,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_KNOWLEDGE_SPACE_SCOPE = """\
CREATE TABLE IF NOT EXISTS knowledge_space_scope (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    space_id INTEGER NOT NULL UNIQUE,
    level VARCHAR(32) NOT NULL,
    owner_type VARCHAR(64) NOT NULL,
    owner_id INTEGER NOT NULL,
    created_by INTEGER NOT NULL DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

# ---------------------------------------------------------------------------
# F002 preparation: department tables (based on PRD, not yet in production)
# F002-department-tree will create the real ORM; update DDL here to match.
# ---------------------------------------------------------------------------

TABLE_DEPARTMENT = """\
CREATE TABLE IF NOT EXISTS department (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dept_id VARCHAR(64) NOT NULL UNIQUE,
    name VARCHAR(128) NOT NULL,
    parent_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    path VARCHAR(512) NOT NULL DEFAULT '',
    sort_order INTEGER DEFAULT 0,
    source VARCHAR(32) DEFAULT 'local',
    external_id VARCHAR(128),
    status VARCHAR(16) DEFAULT 'active',
    is_tenant_root INTEGER NOT NULL DEFAULT 0,
    mounted_tenant_id INTEGER,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    last_sync_ts BIGINT NOT NULL DEFAULT 0,
    default_role_ids JSON,
    create_user INTEGER,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(source, external_id)
)"""

TABLE_AUDIT_LOG = """\
CREATE TABLE IF NOT EXISTS auditlog (
    id VARCHAR(255) PRIMARY KEY,
    operator_id INTEGER NOT NULL,
    operator_name VARCHAR(255),
    group_ids JSON,
    system_id VARCHAR(64),
    event_type VARCHAR(64),
    object_type VARCHAR(64),
    object_id VARCHAR(64),
    object_name TEXT,
    note TEXT,
    ip_address VARCHAR(64),
    tenant_id INTEGER,
    operator_tenant_id INTEGER,
    action VARCHAR(64),
    target_type VARCHAR(32),
    target_id VARCHAR(64),
    reason TEXT,
    metadata JSON,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_USER_DEPARTMENT = """\
CREATE TABLE IF NOT EXISTS user_department (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    department_id INTEGER NOT NULL,
    is_primary INTEGER DEFAULT 1,
    source VARCHAR(32) DEFAULT 'local',
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(user_id, department_id)
)"""

# ---------------------------------------------------------------------------
# F006 migration: additional source tables
# ---------------------------------------------------------------------------

TABLE_USER_ROLE = """\
CREATE TABLE IF NOT EXISTS userrole (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_SPACE_CHANNEL_MEMBER = """\
CREATE TABLE IF NOT EXISTS space_channel_member (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id VARCHAR(36) NOT NULL,
    business_type VARCHAR(16) NOT NULL,
    user_id INTEGER NOT NULL,
    user_role VARCHAR(16) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    membership_source VARCHAR(32) NOT NULL DEFAULT 'manual',
    department_admin_promoted_from_role VARCHAR(32),
    relation VARCHAR(32),
    grant_subject_type VARCHAR(32),
    grant_subject_id INTEGER,
    grant_relation VARCHAR(32),
    grant_include_children INTEGER NOT NULL DEFAULT 0,
    grant_model_id VARCHAR(64),
    grant_binding_key VARCHAR(255),
    is_pinned INTEGER DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_KNOWLEDGE_FILE = """\
CREATE TABLE IF NOT EXISTS knowledgefile (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    user_name VARCHAR(255),
    knowledge_id INTEGER NOT NULL,
    thumbnails VARCHAR(512),
    file_name VARCHAR(200) NOT NULL,
    alias_name VARCHAR(200),
    file_type INTEGER DEFAULT 1,
    file_source VARCHAR(32),
    level INTEGER DEFAULT 0,
    file_level_path VARCHAR(512),
    sort_weight INTEGER,
    abstract TEXT,
    file_size INTEGER,
    md5 VARCHAR(255),
    parse_type VARCHAR(32),
    parse_priority VARCHAR(16),
    split_rule TEXT,
    preview_file_object_name VARCHAR(512),
    bbox_object_name VARCHAR(512) DEFAULT '',
    status INTEGER DEFAULT 5,
    object_name VARCHAR(512),
    user_metadata JSON,
    remark VARCHAR(4096) DEFAULT '',
    abnormal_auto_delete_exempt INTEGER NOT NULL DEFAULT 0,
    abnormal_auto_delete_claimed_at DATETIME,
    file_encoding VARCHAR(64),
    file_subcategory_code VARCHAR(16),
    file_subcategory_source VARCHAR(16),
    simhash VARCHAR(16),
    similar_status INTEGER NOT NULL DEFAULT 0,
    updater_id INTEGER,
    updater_name VARCHAR(255),
    original_uploader_id INTEGER,
    original_knowledge_id INTEGER,
    belonging_organization_id INTEGER,
    reference_document_id INTEGER,
    entry_type VARCHAR(24),
    entry_status VARCHAR(16),
    predecessor_logic_file_id INTEGER,
    share_source_file_id INTEGER,
    allow_download INTEGER NOT NULL DEFAULT 0,
    approval_instance_id INTEGER,
    projection_previous_file_id INTEGER,
    desired_content_generation INTEGER NOT NULL DEFAULT 0,
    applied_content_generation INTEGER NOT NULL DEFAULT 0,
    desired_entry_generation INTEGER NOT NULL DEFAULT 0,
    applied_entry_generation INTEGER NOT NULL DEFAULT 0,
    projection_status VARCHAR(16) NOT NULL DEFAULT 'pending',
    projection_retry_count INTEGER NOT NULL DEFAULT 0,
    projection_next_retry_at DATETIME,
    projection_lease_owner VARCHAR(64),
    projection_lease_until DATETIME,
    projection_last_error TEXT,
    deleted_at DATETIME,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_KNOWLEDGE_DOCUMENT = """\
CREATE TABLE IF NOT EXISTS knowledge_document (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    knowledge_id INTEGER NOT NULL,
    file_level_path VARCHAR(512),
    level INTEGER DEFAULT 0,
    primary_version_id INTEGER,
    predecessor_logic_file_id INTEGER,
    content_generation INTEGER NOT NULL DEFAULT 0,
    lifecycle_status VARCHAR(16) NOT NULL DEFAULT 'active',
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

TABLE_KNOWLEDGE_DOCUMENT_VERSION = """\
CREATE TABLE IF NOT EXISTS knowledge_document_version (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL,
    knowledge_file_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT uk_kdv_document_version UNIQUE (document_id, version_no),
    CONSTRAINT uk_kdv_knowledge_file UNIQUE (knowledge_file_id)
)"""

TABLE_KNOWLEDGE_FILE_SIMILARITY_CANDIDATE = """\
CREATE TABLE IF NOT EXISTS knowledge_file_similarity_candidate (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    knowledge_id INTEGER NOT NULL,
    source_file_id INTEGER NOT NULL,
    candidate_file_id INTEGER NOT NULL,
    candidate_document_id INTEGER NOT NULL,
    similarity FLOAT NOT NULL,
    refined_similarity FLOAT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT uk_kf_similarity_source_document UNIQUE (source_file_id, candidate_document_id)
)"""

TABLE_KNOWLEDGE_UPLOAD_BATCH = """\
CREATE TABLE IF NOT EXISTS knowledge_upload_batch (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    knowledge_id INTEGER NOT NULL,
    batch_key VARCHAR(36) NOT NULL,
    created_by INTEGER NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT uk_upload_batch_tenant_key UNIQUE (tenant_id, batch_key)
)"""

TABLE_KNOWLEDGE_UPLOAD_BATCH_FILE = """\
CREATE TABLE IF NOT EXISTS knowledge_upload_batch_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    batch_id INTEGER NOT NULL,
    file_id INTEGER NOT NULL,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT uk_upload_batch_file UNIQUE (file_id)
)"""

TABLE_KNOWLEDGE_FULLTEXT_OUTBOX = """\
CREATE TABLE IF NOT EXISTS knowledge_fulltext_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    aggregate_type VARCHAR(16) NOT NULL,
    aggregate_id INTEGER NOT NULL,
    knowledge_id INTEGER,
    desired_action VARCHAR(32) NOT NULL,
    desired_revision INTEGER NOT NULL DEFAULT 1,
    applied_revision INTEGER NOT NULL DEFAULT 0,
    trigger_type VARCHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 8,
    next_retry_at DATETIME,
    lease_owner VARCHAR(64),
    lease_until DATETIME,
    fanout_cursor JSON,
    payload_snapshot JSON,
    error_summary TEXT,
    last_success_at DATETIME,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(tenant_id, aggregate_type, aggregate_id)
)"""

INDEX_KNOWLEDGE_FULLTEXT_OUTBOX_DISPATCH = """\
CREATE INDEX IF NOT EXISTS ix_kfo_dispatch
    ON knowledge_fulltext_outbox (status, next_retry_at, lease_until, update_time)"""

INDEX_KNOWLEDGE_FILE_SIMILARITY_TENANT = """\
CREATE INDEX IF NOT EXISTS ix_kf_similarity_tenant_id
    ON knowledge_file_similarity_candidate (tenant_id)"""

INDEX_KNOWLEDGE_FILE_SIMILARITY_KNOWLEDGE_SOURCE = """\
CREATE INDEX IF NOT EXISTS ix_kf_similarity_knowledge_source
    ON knowledge_file_similarity_candidate (knowledge_id, source_file_id)"""

INDEX_KNOWLEDGE_FILE_SIMILARITY_SOURCE = """\
CREATE INDEX IF NOT EXISTS ix_kf_similarity_source_file_id
    ON knowledge_file_similarity_candidate (source_file_id)"""

INDEX_KNOWLEDGE_FILE_SIMILARITY_CANDIDATE_FILE = """\
CREATE INDEX IF NOT EXISTS ix_kf_similarity_candidate_file_id
    ON knowledge_file_similarity_candidate (candidate_file_id)"""

INDEX_KNOWLEDGE_FILE_SIMILARITY_CANDIDATE_DOCUMENT = """\
CREATE INDEX IF NOT EXISTS ix_kf_similarity_candidate_document_id
    ON knowledge_file_similarity_candidate (candidate_document_id)"""

TABLE_GPTS_TOOLS = """\
CREATE TABLE IF NOT EXISTS t_gpts_tools (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(255),
    description TEXT,
    is_delete INTEGER DEFAULT 0,
    is_preset INTEGER DEFAULT 0,
    type INTEGER DEFAULT 0,
    extra TEXT,
    logo VARCHAR(512),
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

# Channel id is CHAR(36) in production (UUID hex). Use VARCHAR here so the
# F018 transfer flow that binds str ids into ``WHERE id IN (...)`` behaves
# the same in SQLite as in MySQL.
TABLE_CHANNEL = """\
CREATE TABLE IF NOT EXISTS channel (
    id VARCHAR(36) PRIMARY KEY,
    user_id INTEGER NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(255) NOT NULL,
    logo VARCHAR(512),
    status INTEGER DEFAULT 1,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

# F018 requires the assistant table for the "assistant" transfer type.
# Production schema (src/backend/bisheng/database/models/assistant.py) uses
# UUID string ids.
TABLE_ASSISTANT = """\
CREATE TABLE IF NOT EXISTS assistant (
    id VARCHAR(36) PRIMARY KEY,
    user_id INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(255),
    logo VARCHAR(512),
    desc TEXT,
    system_prompt TEXT,
    prompt TEXT,
    model_name VARCHAR(255),
    status INTEGER DEFAULT 1,
    is_delete INTEGER DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

# ---------------------------------------------------------------------------
# F004: ReBAC compensation queue
# ---------------------------------------------------------------------------

TABLE_FAILED_TUPLE = """\
CREATE TABLE IF NOT EXISTS failed_tuple (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action VARCHAR(8) NOT NULL DEFAULT 'write',
    fga_user VARCHAR(256) NOT NULL,
    relation VARCHAR(64) NOT NULL,
    object VARCHAR(256) NOT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    error_message TEXT,
    lease_owner VARCHAR(64),
    lease_until DATETIME,
    next_retry_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

# ---------------------------------------------------------------------------
# F009 + F015: org_sync_config / org_sync_log
# ---------------------------------------------------------------------------

TABLE_ORG_SYNC_CONFIG = """\
CREATE TABLE IF NOT EXISTS org_sync_config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    provider VARCHAR(32) NOT NULL,
    config_name VARCHAR(128) NOT NULL,
    auth_type VARCHAR(16) NOT NULL,
    auth_config TEXT NOT NULL,
    sync_scope JSON,
    schedule_type VARCHAR(16) NOT NULL DEFAULT 'manual',
    cron_expression VARCHAR(64),
    sync_status VARCHAR(16) NOT NULL DEFAULT 'idle',
    last_sync_at DATETIME,
    last_sync_result VARCHAR(16),
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    create_user INTEGER,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE (tenant_id, provider, config_name)
)"""

# F015: event_type / level / external_id / source_ts + idx_conflict_lookup
TABLE_ORG_SYNC_LOG = """\
CREATE TABLE IF NOT EXISTS org_sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    config_id INTEGER NOT NULL,
    trigger_type VARCHAR(16) NOT NULL,
    trigger_user INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'running',
    dept_created INTEGER NOT NULL DEFAULT 0,
    dept_updated INTEGER NOT NULL DEFAULT 0,
    dept_archived INTEGER NOT NULL DEFAULT 0,
    member_created INTEGER NOT NULL DEFAULT 0,
    member_updated INTEGER NOT NULL DEFAULT 0,
    member_disabled INTEGER NOT NULL DEFAULT 0,
    member_reactivated INTEGER NOT NULL DEFAULT 0,
    error_details JSON,
    event_type VARCHAR(32) NOT NULL DEFAULT '',
    level VARCHAR(16) NOT NULL DEFAULT 'info',
    external_id VARCHAR(128),
    source_ts BIGINT,
    start_time DATETIME,
    end_time DATETIME,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

# Composite index supporting F015 weekly conflict aggregation.
# SQLite does not support inline INDEX DDL in CREATE TABLE, so emit separately.
INDEX_ORG_SYNC_LOG_CONFLICT = """\
CREATE INDEX IF NOT EXISTS idx_conflict_lookup
    ON org_sync_log (level, event_type, external_id, create_time)"""


# ---------------------------------------------------------------------------
# F057: message push outbox for Shougang enterprise WeChat
# ---------------------------------------------------------------------------

TABLE_MESSAGE_PUSH_OUTBOX = """\
CREATE TABLE IF NOT EXISTS message_push_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    inbox_message_id INTEGER,
    action_code VARCHAR(64) NOT NULL,
    receiver_user_ids JSON NOT NULL DEFAULT '[]',
    wechat_user_ids JSON NOT NULL DEFAULT '[]',
    body TEXT NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    next_retry_at DATETIME,
    failure_reason TEXT,
    sent_at DATETIME,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

INDEX_MESSAGE_PUSH_OUTBOX_TENANT = """\
CREATE INDEX IF NOT EXISTS ix_message_push_outbox_tenant_id
    ON message_push_outbox (tenant_id)"""

INDEX_MESSAGE_PUSH_OUTBOX_STATUS_NEXT_RETRY = """\
CREATE INDEX IF NOT EXISTS ix_message_push_outbox_status_next_retry_at
    ON message_push_outbox (status, next_retry_at)"""

INDEX_MESSAGE_PUSH_OUTBOX_INBOX_MESSAGE = """\
CREATE INDEX IF NOT EXISTS ix_message_push_outbox_inbox_message_id
    ON message_push_outbox (inbox_message_id)"""

INDEX_MESSAGE_PUSH_OUTBOX_ACTION_CODE = """\
CREATE INDEX IF NOT EXISTS ix_message_push_outbox_action_code
    ON message_push_outbox (action_code)"""

# ---------------------------------------------------------------------------
# F056: portal personalized recommendation
# ---------------------------------------------------------------------------

TABLE_PORTAL_RECOMMENDATION_FILE_PROJECTION = """\
CREATE TABLE IF NOT EXISTS portal_recommendation_file_projection (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    file_id INTEGER NOT NULL,
    space_id INTEGER NOT NULL,
    business_domain_code VARCHAR(16),
    permission_scope VARCHAR(16) NOT NULL DEFAULT 'unknown',
    recommendable INTEGER NOT NULL DEFAULT 0,
    reason_code VARCHAR(32) NOT NULL DEFAULT 'unknown',
    source_update_time DATETIME NOT NULL,
    projection_version BIGINT NOT NULL DEFAULT 0,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE(tenant_id, file_id)
)"""

INDEX_PRFP_DOMAIN_RECENCY = """\
CREATE INDEX IF NOT EXISTS ix_prfp_domain_recency
    ON portal_recommendation_file_projection
    (tenant_id, business_domain_code, recommendable, source_update_time, file_id)"""

INDEX_PRFP_GENERIC_RECENCY = """\
CREATE INDEX IF NOT EXISTS ix_prfp_generic_recency
    ON portal_recommendation_file_projection
    (tenant_id, recommendable, source_update_time, file_id)"""

INDEX_PRFP_SPACE_RECOMMENDABLE = """\
CREATE INDEX IF NOT EXISTS ix_prfp_space_recommendable
    ON portal_recommendation_file_projection (tenant_id, space_id, recommendable)"""

# ---------------------------------------------------------------------------
# F048: portal home hot-search snapshot / batch run / candidate diagnostics
# ---------------------------------------------------------------------------

TABLE_PORTAL_HOT_SEARCH_SNAPSHOT = """\
CREATE TABLE IF NOT EXISTS portal_hot_search_snapshot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    rank_no SMALLINT NOT NULL,
    intent_key VARCHAR(64) NOT NULL,
    display_query VARCHAR(100) NOT NULL,
    canonical_query VARCHAR(100) NOT NULL,
    heat_score INTEGER NOT NULL DEFAULT 0,
    unique_users INTEGER NOT NULL DEFAULT 0,
    search_count_7d INTEGER NOT NULL DEFAULT 0,
    search_count_8_30d INTEGER NOT NULL DEFAULT 0,
    batch_id VARCHAR(32) NOT NULL,
    computed_at DATETIME NOT NULL,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

INDEX_PHSS_TENANT_BATCH = """\
CREATE INDEX IF NOT EXISTS ix_phss_tenant_batch
    ON portal_hot_search_snapshot (tenant_id, batch_id)"""

INDEX_PHSS_TENANT_RANK = """\
CREATE INDEX IF NOT EXISTS ix_phss_tenant_rank
    ON portal_hot_search_snapshot (tenant_id, rank_no)"""

TABLE_PORTAL_HOT_SEARCH_BATCH_RUN = """\
CREATE TABLE IF NOT EXISTS portal_hot_search_batch_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    batch_id VARCHAR(32) NOT NULL,
    status VARCHAR(16) NOT NULL,
    window_start DATETIME NOT NULL,
    window_end DATETIME NOT NULL,
    scanned_count INTEGER NOT NULL DEFAULT 0,
    distinct_query_count INTEGER NOT NULL DEFAULT 0,
    candidate_count INTEGER NOT NULL DEFAULT 0,
    dedup_record_count INTEGER NOT NULL DEFAULT 0,
    qualified_count INTEGER NOT NULL DEFAULT 0,
    llm_group_calls INTEGER NOT NULL DEFAULT 0,
    llm_rewrite_calls INTEGER NOT NULL DEFAULT 0,
    llm_degraded SMALLINT NOT NULL DEFAULT 0,
    truncated SMALLINT NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    es_pages INTEGER NOT NULL DEFAULT 0,
    error_message VARCHAR(500),
    computed_at DATETIME NOT NULL,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

INDEX_PHSBR_TENANT_TIME = """\
CREATE INDEX IF NOT EXISTS ix_phsbr_tenant_time
    ON portal_hot_search_batch_run (tenant_id, computed_at)"""

INDEX_PHSBR_TENANT_BATCH = """\
CREATE INDEX IF NOT EXISTS ix_phsbr_tenant_batch
    ON portal_hot_search_batch_run (tenant_id, batch_id)"""

TABLE_PORTAL_HOT_SEARCH_CANDIDATE = """\
CREATE TABLE IF NOT EXISTS portal_hot_search_candidate (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    batch_id VARCHAR(32) NOT NULL,
    intent_key VARCHAR(64) NOT NULL,
    canonical_query VARCHAR(100) NOT NULL,
    display_query VARCHAR(100),
    member_queries TEXT,
    heat_score INTEGER NOT NULL DEFAULT 0,
    unique_users INTEGER NOT NULL DEFAULT 0,
    search_count_7d INTEGER NOT NULL DEFAULT 0,
    search_count_8_30d INTEGER NOT NULL DEFAULT 0,
    qualified SMALLINT NOT NULL DEFAULT 0,
    final_rank SMALLINT,
    rewrite_source VARCHAR(16),
    llm_sample TEXT,
    computed_at DATETIME NOT NULL
)"""

INDEX_PHSC_TENANT_BATCH = """\
CREATE INDEX IF NOT EXISTS ix_phsc_tenant_batch
    ON portal_hot_search_candidate (tenant_id, batch_id)"""

TABLE_FILELIB_SCHEDULED_SYNC_RUN_LOG = """\
CREATE TABLE IF NOT EXISTS filelib_scheduled_sync_run_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    job_code VARCHAR(64) NOT NULL,
    trigger_type VARCHAR(16) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'running',
    developer_token_id INTEGER,
    file_id INTEGER,
    knowledge_id INTEGER,
    file_name VARCHAR(200),
    error_message VARCHAR(500),
    start_time DATETIME NOT NULL,
    end_time DATETIME,
    duration_ms INTEGER,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)"""

INDEX_FSSRL_TENANT_JOB_ID = """\
CREATE INDEX IF NOT EXISTS ix_fssrl_tenant_job_id
    ON filelib_scheduled_sync_run_log (tenant_id, job_code, id)"""

TABLE_DEPARTMENT_TRANSFER_PERMISSION_CLEANUP_EVENT = """\
CREATE TABLE IF NOT EXISTS department_transfer_permission_cleanup_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    event_key VARCHAR(128) NOT NULL UNIQUE,
    user_id INTEGER NOT NULL,
    old_department_id INTEGER NOT NULL,
    new_department_id INTEGER NOT NULL,
    trigger_source VARCHAR(32) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'preparing',
    requested_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    changed_at DATETIME,
    deadline_at DATETIME,
    completed_at DATETIME,
    overdue_at DATETIME,
    next_retry_at DATETIME,
    retry_count INTEGER NOT NULL DEFAULT 0,
    snapshot_complete INTEGER NOT NULL DEFAULT 0,
    total_count INTEGER NOT NULL DEFAULT 0,
    revoked_count INTEGER NOT NULL DEFAULT 0,
    protected_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
)"""

TABLE_DEPARTMENT_TRANSFER_PERMISSION_CLEANUP_ITEM = """\
CREATE TABLE IF NOT EXISTS department_transfer_permission_cleanup_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    event_id INTEGER NOT NULL,
    item_key VARCHAR(255) NOT NULL,
    item_type VARCHAR(32) NOT NULL,
    user_id INTEGER NOT NULL,
    resource_type VARCHAR(32) NOT NULL,
    resource_id VARCHAR(64) NOT NULL,
    root_space_id INTEGER,
    relation VARCHAR(32),
    source_ref VARCHAR(128),
    snapshot JSON NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    protected_at DATETIME,
    protected_source VARCHAR(32),
    processed_at DATETIME,
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(event_id, item_key)
)"""

INDEX_DTPC_STATUS_RETRY = """\
CREATE INDEX IF NOT EXISTS idx_dtpc_status_retry
    ON department_transfer_permission_cleanup_event (status, next_retry_at)"""
INDEX_DTPC_USER_CHANGED = """\
CREATE INDEX IF NOT EXISTS idx_dtpc_user_changed
    ON department_transfer_permission_cleanup_event (user_id, changed_at)"""
INDEX_DTPC_ITEM_USER_STATUS = """\
CREATE INDEX IF NOT EXISTS idx_dtpc_item_user_status
    ON department_transfer_permission_cleanup_item (user_id, status)"""
INDEX_DTPC_ITEM_EVENT_STATUS = """\
CREATE INDEX IF NOT EXISTS idx_dtpc_item_event_status
    ON department_transfer_permission_cleanup_item (event_id, status)"""


# ---------------------------------------------------------------------------
# Registry & helpers
# ---------------------------------------------------------------------------

TABLE_KNOWLEDGE_BACKGROUND_JOB = """CREATE TABLE IF NOT EXISTS knowledge_background_job (
    id VARCHAR(64) PRIMARY KEY, tenant_id INTEGER NOT NULL, kind VARCHAR(32) NOT NULL,
    parent_id VARCHAR(64), payload JSON NOT NULL, status VARCHAR(16) NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0, lease_owner VARCHAR(64), lease_until DATETIME,
    next_retry_at DATETIME, last_error VARCHAR(1000), create_time DATETIME NOT NULL,
    update_time DATETIME NOT NULL)"""

TABLE_DEFINITIONS: dict[str, str] = {
    "knowledge_background_job": TABLE_KNOWLEDGE_BACKGROUND_JOB,
    "tenant": TABLE_TENANT,
    "user_tenant": TABLE_USER_TENANT,
    "user": TABLE_USER,
    "config": TABLE_CONFIG,
    "group": TABLE_GROUP,
    "usergroup": TABLE_USERGROUP,
    "role": TABLE_ROLE,
    "roleaccess": TABLE_ROLE_ACCESS,
    "groupresource": TABLE_GROUP_RESOURCE,
    "flow": TABLE_FLOW,
    "knowledge": TABLE_KNOWLEDGE,
    "knowledge_space_scope": TABLE_KNOWLEDGE_SPACE_SCOPE,
    "knowledge_tag_library_link": TABLE_KNOWLEDGE_TAG_LIBRARY_LINK,
    # F079: tag management console.
    "tag": TABLE_TAG,
    "taglink": TABLE_TAG_LINK,
    "review_tag": TABLE_REVIEW_TAG,
    "review_tag_link": TABLE_REVIEW_TAG_LINK,
    "tag_blacklist": TABLE_TAG_BLACKLIST,
    "knowledge_space_tag_library": TABLE_KNOWLEDGE_SPACE_TAG_LIBRARY,
    "department": TABLE_DEPARTMENT,
    "user_department": TABLE_USER_DEPARTMENT,
    "auditlog": TABLE_AUDIT_LOG,
    "failed_tuple": TABLE_FAILED_TUPLE,
    # F006 migration source tables
    "userrole": TABLE_USER_ROLE,
    "space_channel_member": TABLE_SPACE_CHANNEL_MEMBER,
    "knowledgefile": TABLE_KNOWLEDGE_FILE,
    "knowledge_document": TABLE_KNOWLEDGE_DOCUMENT,
    "knowledge_document_version": TABLE_KNOWLEDGE_DOCUMENT_VERSION,
    "knowledge_file_similarity_candidate": TABLE_KNOWLEDGE_FILE_SIMILARITY_CANDIDATE,
    "knowledge_upload_batch": TABLE_KNOWLEDGE_UPLOAD_BATCH,
    "knowledge_upload_batch_file": TABLE_KNOWLEDGE_UPLOAD_BATCH_FILE,
    "knowledge_fulltext_outbox": TABLE_KNOWLEDGE_FULLTEXT_OUTBOX,
    "t_gpts_tools": TABLE_GPTS_TOOLS,
    "channel": TABLE_CHANNEL,
    # F018: owner transfer targets the standalone assistant table.
    "assistant": TABLE_ASSISTANT,
    # F009 + F015: organization sync config + event-scoped log rows.
    "org_sync_config": TABLE_ORG_SYNC_CONFIG,
    "org_sync_log": TABLE_ORG_SYNC_LOG,
    # F057: message push outbox for Shougang enterprise WeChat.
    "message_push_outbox": TABLE_MESSAGE_PUSH_OUTBOX,
    # F056: portal personalized recommendation.
    "portal_recommendation_file_projection": TABLE_PORTAL_RECOMMENDATION_FILE_PROJECTION,
    # F048: portal home hot-search snapshot / batch run / candidate.
    "portal_hot_search_snapshot": TABLE_PORTAL_HOT_SEARCH_SNAPSHOT,
    "portal_hot_search_batch_run": TABLE_PORTAL_HOT_SEARCH_BATCH_RUN,
    "portal_hot_search_candidate": TABLE_PORTAL_HOT_SEARCH_CANDIDATE,
    "filelib_scheduled_sync_run_log": TABLE_FILELIB_SCHEDULED_SYNC_RUN_LOG,
    "department_transfer_permission_cleanup_event": TABLE_DEPARTMENT_TRANSFER_PERMISSION_CLEANUP_EVENT,
    "department_transfer_permission_cleanup_item": TABLE_DEPARTMENT_TRANSFER_PERMISSION_CLEANUP_ITEM,
}

# Indexes emitted after CREATE TABLE via create_all_tables.
INDEX_DEFINITIONS: list[str] = [
    INDEX_ORG_SYNC_LOG_CONFLICT,
    INDEX_KNOWLEDGE_FILE_SIMILARITY_TENANT,
    INDEX_KNOWLEDGE_FILE_SIMILARITY_KNOWLEDGE_SOURCE,
    INDEX_KNOWLEDGE_FILE_SIMILARITY_SOURCE,
    INDEX_KNOWLEDGE_FILE_SIMILARITY_CANDIDATE_FILE,
    INDEX_KNOWLEDGE_FILE_SIMILARITY_CANDIDATE_DOCUMENT,
    INDEX_KNOWLEDGE_FULLTEXT_OUTBOX_DISPATCH,
    INDEX_MESSAGE_PUSH_OUTBOX_TENANT,
    INDEX_MESSAGE_PUSH_OUTBOX_STATUS_NEXT_RETRY,
    INDEX_MESSAGE_PUSH_OUTBOX_INBOX_MESSAGE,
    INDEX_MESSAGE_PUSH_OUTBOX_ACTION_CODE,
    INDEX_PRFP_DOMAIN_RECENCY,
    INDEX_PRFP_GENERIC_RECENCY,
    INDEX_PRFP_SPACE_RECOMMENDABLE,
    INDEX_PHSS_TENANT_BATCH,
    INDEX_PHSS_TENANT_RANK,
    INDEX_PHSBR_TENANT_TIME,
    INDEX_PHSBR_TENANT_BATCH,
    INDEX_PHSC_TENANT_BATCH,
    INDEX_FSSRL_TENANT_JOB_ID,
    INDEX_DTPC_STATUS_RETRY,
    INDEX_DTPC_USER_CHANGED,
    INDEX_DTPC_ITEM_USER_STATUS,
    INDEX_DTPC_ITEM_EVENT_STATUS,
]


def create_all_tables(engine: Engine) -> None:
    """Create all registered tables + supporting indexes."""
    with engine.begin() as conn:
        for ddl in TABLE_DEFINITIONS.values():
            conn.execute(text(ddl))
        for idx in INDEX_DEFINITIONS:
            conn.execute(text(idx))


def create_tables(engine: Engine, *table_names: str) -> None:
    """Create only the specified tables + their supporting indexes.

    Raises KeyError if a table name is not in TABLE_DEFINITIONS.
    """
    with engine.begin() as conn:
        for name in table_names:
            conn.execute(text(TABLE_DEFINITIONS[name]))
        # Also emit indexes whose underlying table was just created.
        if "org_sync_log" in table_names:
            conn.execute(text(INDEX_ORG_SYNC_LOG_CONFLICT))
        if "knowledge_file_similarity_candidate" in table_names:
            conn.execute(text(INDEX_KNOWLEDGE_FILE_SIMILARITY_TENANT))
            conn.execute(text(INDEX_KNOWLEDGE_FILE_SIMILARITY_KNOWLEDGE_SOURCE))
            conn.execute(text(INDEX_KNOWLEDGE_FILE_SIMILARITY_SOURCE))
            conn.execute(text(INDEX_KNOWLEDGE_FILE_SIMILARITY_CANDIDATE_FILE))
            conn.execute(text(INDEX_KNOWLEDGE_FILE_SIMILARITY_CANDIDATE_DOCUMENT))
        if "knowledge_fulltext_outbox" in table_names:
            conn.execute(text(INDEX_KNOWLEDGE_FULLTEXT_OUTBOX_DISPATCH))
        if "message_push_outbox" in table_names:
            conn.execute(text(INDEX_MESSAGE_PUSH_OUTBOX_TENANT))
            conn.execute(text(INDEX_MESSAGE_PUSH_OUTBOX_STATUS_NEXT_RETRY))
            conn.execute(text(INDEX_MESSAGE_PUSH_OUTBOX_INBOX_MESSAGE))
            conn.execute(text(INDEX_MESSAGE_PUSH_OUTBOX_ACTION_CODE))
        if "portal_recommendation_file_projection" in table_names:
            conn.execute(text(INDEX_PRFP_DOMAIN_RECENCY))
            conn.execute(text(INDEX_PRFP_GENERIC_RECENCY))
            conn.execute(text(INDEX_PRFP_SPACE_RECOMMENDABLE))
        if "portal_hot_search_snapshot" in table_names:
            conn.execute(text(INDEX_PHSS_TENANT_BATCH))
            conn.execute(text(INDEX_PHSS_TENANT_RANK))
        if "portal_hot_search_batch_run" in table_names:
            conn.execute(text(INDEX_PHSBR_TENANT_TIME))
            conn.execute(text(INDEX_PHSBR_TENANT_BATCH))
        if "portal_hot_search_candidate" in table_names:
            conn.execute(text(INDEX_PHSC_TENANT_BATCH))
        if "filelib_scheduled_sync_run_log" in table_names:
            conn.execute(text(INDEX_FSSRL_TENANT_JOB_ID))
