from hashlib import sha256
from typing import Literal

from bisheng.core.cache.redis_manager import get_redis_client

_BINDING_TTL_SECONDS = 3600


def _binding_key(qwen_user_id: str) -> str:
    digest = sha256(qwen_user_id.encode()).hexdigest()
    return f"qwenwork:sso-probe:v1:{digest}"


async def record_binding(
    qwen_user_id: str, *, tenant_id: int, user_id: int
) -> Literal["recorded", "existing", "conflict"]:
    key = _binding_key(qwen_user_id)
    account = f"{tenant_id}:{user_id}"
    redis = await get_redis_client()
    await redis.acluster_nodes(key)
    connection = redis.async_connection
    if await connection.set(key, account, nx=True, ex=_BINDING_TTL_SECONDS):
        return "recorded"
    existing = await connection.get(key)
    return "existing" if existing in (account, account.encode()) else "conflict"


async def has_binding(qwen_user_id: str) -> bool:
    key = _binding_key(qwen_user_id)
    redis = await get_redis_client()
    await redis.acluster_nodes(key)
    return await redis.async_connection.get(key) is not None
