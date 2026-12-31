"""Resolve an existing directory account without creating or updating users."""

from bisheng.user.domain.models.user import User, UserDao


async def find_synced_account(source: str, external_id: str) -> User | None:
    """Require one exact active match, including under case-insensitive collations."""
    if not external_id.strip():
        return None
    users = await UserDao.aget_users_by_external_id(external_id)
    candidates = [
        user for user in users
        if user.source == source and user.external_id == external_id
        and user.delete == 0 and user.user_id is not None
    ]
    return candidates[0] if len(candidates) == 1 else None
