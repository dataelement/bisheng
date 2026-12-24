"""Key-by-key writes to the system config YAML for the setup guide (F001 decision 9).

The ``initdb_config`` row is YAML text whose comments document every key for administrators.
ruamel.yaml parses it with source positions; each changed scalar is replaced in place in
the text, so every other byte (comments, ``True`` spelling, line layout) stays as stored.
A key missing from the stored text is added through a ruamel.yaml round-trip dump, which
keeps comments and key order but may normalise some layout.
"""

import json
from io import StringIO

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.nodes import MappingNode, ScalarNode
from ruamel.yaml.util import load_yaml_guess_indent

from bisheng.api.services.audit_log import AuditLogService
from bisheng.common.errcode.selfcheck import OnboardingSettingKeyNotAllowedError
from bisheng.common.models.config import ConfigDao, ConfigKeyEnum
from bisheng.core.cache.redis_manager import get_redis_client_sync
from bisheng.database.models.audit_log import EventType, ObjectType

# Leaf keys the guide steps edit: file parsing (step 4), login and security (step 6),
# OnlyOffice and information subscription (step 7). Everything else stays admin-only.
ALLOWED_KEYS = frozenset(
    {
        "knowledges.loader_provider",
        "knowledges.etl4lm.url",
        "knowledges.etl4lm.ocr_sdk_url",
        "knowledges.mineru.url",
        "knowledges.mineru_v4.api_url",
        "knowledges.mineru_v4.api_key",
        "knowledges.paddle_ocr.url",
        "knowledges.paddle_ocr.auth_token",
        "knowledges.minicpm_ocr.base_url",
        "knowledges.minicpm_ocr.model",
        "knowledges.minicpm_ocr.api_key",
        "use_captcha",
        "env.enable_registration",
        "password_conf.password_valid_period",
        "password_conf.login_error_time_window",
        "password_conf.max_error_times",
        "env.office_url",
        "office_jwt_secret",
        "information_conf.base_url",
        "information_conf.api_key",
    }
)

# Never sent back to the browser; the guide only writes them.
SECRET_KEYS = frozenset(
    {
        "knowledges.mineru_v4.api_key",
        "knowledges.paddle_ocr.auth_token",
        "knowledges.minicpm_ocr.api_key",
        "office_jwt_secret",
        "information_conf.api_key",
    }
)

# No float: PyYAML (the reader) parses some float spellings such as ``1e-05`` as strings.
_SCALAR_TYPES = (str, int, bool, type(None))


def _check(updates: dict) -> None:
    for key, value in updates.items():
        if key not in ALLOWED_KEYS or isinstance(value, float) or not isinstance(value, _SCALAR_TYPES):
            raise OnboardingSettingKeyNotAllowedError(key=key)


def _render(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    # A JSON string is a valid YAML double-quoted scalar.
    return json.dumps(value, ensure_ascii=False)


def _scalar_node(root, dotted: str) -> tuple | None:
    """Return the (key, value) nodes of a scalar leaf, or None if the text has no such scalar."""
    key = node = root
    for name in dotted.split("."):
        if not isinstance(node, MappingNode):
            return None
        key, node = next(((k, v) for k, v in node.value if k.value == name), (None, None))
    if isinstance(node, ScalarNode) and node.style not in ("|", ">"):
        return key, node
    return None


def _splice(text: str, updates: dict) -> tuple[str, dict]:
    """Replace existing scalars in the text; return the keys that need a structural insert."""
    root = YAML(typ="rt").compose(text)
    edits, missing = [], {}
    for dotted, value in updates.items():
        nodes = _scalar_node(root, dotted)
        if nodes is None:
            missing[dotted] = value
            continue
        key, node = nodes
        start, end = node.start_mark.index, node.end_mark.index
        rendered = _render(value)
        if start == end:
            # An empty value (``key:``) is marked at the next token: write right after the colon.
            start = end = text.index(":", key.end_mark.index) + 1
            rendered = f" {rendered}"
        edits.append((start, end, rendered))
    for start, end, rendered in sorted(edits, reverse=True):
        text = f"{text[:start]}{rendered}{text[end:]}"
    return text, missing


def _insert(text: str, updates: dict) -> str:
    _, indent, block_seq_indent = load_yaml_guess_indent(text)
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.width = 4096  # do not re-wrap long values or comments
    indent, offset = indent or 2, block_seq_indent or 0
    yaml.indent(mapping=indent, sequence=indent + offset, offset=offset)
    data = yaml.load(text) or CommentedMap()
    for dotted, value in updates.items():
        *parents, leaf = dotted.split(".")
        node = data
        for name in parents:
            if not isinstance(node.get(name), dict):
                node[name] = CommentedMap()
            node = node[name]
        node[leaf] = value
    out = StringIO()
    yaml.dump(data, out)
    return out.getvalue()


def read_settings() -> dict:
    """Stored values of the whitelisted non-secret keys; a key missing from the text reads as None."""
    data = YAML(typ="safe").load(ConfigDao.get_config(ConfigKeyEnum.INIT_DB).value or "") or {}
    result = {}
    for dotted in sorted(ALLOWED_KEYS - SECRET_KEYS):
        node = data
        for name in dotted.split("."):
            node = node.get(name) if isinstance(node, dict) else None
        result[dotted] = node
    return result


def merge_settings(updates: dict, operator) -> None:
    """Write whitelisted dotted leaf keys into the system config, keeping every other byte."""
    _check(updates)
    db_config = ConfigDao.get_config(ConfigKeyEnum.INIT_DB)
    text, missing = _splice(db_config.value or "", updates)
    if missing:
        text = _insert(text, missing)

    # Same write path as POST /settings/save.
    db_config.value = text
    ConfigDao.insert_config(db_config)
    get_redis_client_sync().delete("config:initdb_config")
    # Key names only: values may hold secrets.
    AuditLogService.record(
        operator_id=operator.user_id,
        operator_name=operator.user_name,
        system_id="system",
        event_type=EventType.UPDATE_SYSTEM_SETTINGS.value,
        object_type=ObjectType.NONE.value,
        note=f"来源=新手配置；项={','.join(sorted(updates)) or '无'}；结果=成功",  # noqa: RUF001  # same note format as /settings/save
    )
