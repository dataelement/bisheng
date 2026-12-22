"""Read-only plan for inspecting retired role grants before a quota migration."""


def role_migration_plan(users):
    plan = []
    for user in users:
        role_limit = max(
            (source["monthly_token_limit"] for source in user["sources"] if source["subject_type"] == "ROLE"), default=0
        )
        if role_limit > 0:
            personal = user["direct_monthly_token_limit"] if user["direct_enabled"] else 0
            plan.append(
                {
                    "user_id": user["user_id"],
                    "before_limit": personal,
                    "configured": user["direct_enabled"],
                    "target_limit": personal if user["direct_enabled"] else user["monthly_token_limit"],
                    "effective_limit": user["monthly_token_limit"],
                    "version": user["direct_version"],
                    "pending": user["direct_pending_operation_id"],
                }
            )
    return plan


async def preview_role_policy_migration(service, *, actor_id, tenant_id, model_id):
    inventory = await service.model_subjects(actor_id, model_id, tenant_id=tenant_id)
    roles = [role for role in inventory["roles"] if role["enabled"] and role["monthly_token_limit"] > 0]

    async def read_users():
        users, cursor, seen = [], None, set()
        while True:
            page = await service.model_user_permissions(
                actor_id, model_id, tenant_id=tenant_id, cursor=cursor, limit=100
            )
            users.extend(page["items"])
            if not page["has_more"]:
                return users
            cursor = page["next_cursor"]
            if cursor in seen:
                raise RuntimeError("Repeated migration page cursor")
            seen.add(cursor)

    original = await read_users()
    plan = role_migration_plan(original) if roles else []
    return {"tenant_id": tenant_id, "model_id": model_id, "roles": roles, "users": plan, "applied": False}
