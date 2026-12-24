"""Worker-side inventory limited to one already identified Redis user partition."""

from pathlib import Path

INVENTORY_SCRIPT = (Path(__file__).parent / "lua/recovery_index.lua").read_text()


async def read_recovery_inventory(redis, prefix: str, base: str, renew):
    from bisheng.dsh.infrastructure.quota_redis import QuotaRejected

    key = base + ":recovery_inventory"
    if await redis.get(prefix + ":recovery_inventory_version") != "1":
        raise QuotaRejected("recovery_inventory_unverified")
    expected = await redis.hget(key, "_count")
    if expected is None:
        if await redis.sismember(prefix + ":recovery_partitions", base):
            raise QuotaRejected("recovery_inventory_missing")
        return set(), set()

    requests, months = set(), set()
    async for field, _ in redis.hscan_iter(key, count=200):
        category, _, member = field.partition(":")
        if category == "request" and member:
            requests.add(member)
        elif category == "month" and member:
            months.add(member)
        elif field != "_count":
            raise QuotaRejected("recovery_inventory_invalid")
        if (len(requests) + len(months)) % 200 == 0:
            await renew()
    if int(expected) != len(requests) + len(months):
        raise QuotaRejected("recovery_inventory_incomplete")
    return requests, months
