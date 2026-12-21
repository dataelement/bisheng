import asyncio

from bisheng.dsh.domain.services.automatic_quota_recovery import AutomaticQuotaRecovery
from test.dsh.test_quota_admission import quota as quota
from test.dsh.test_quota_admission import running


async def test_health_check_observes_one_consistent_redis_state(quota):
    """AC-01: running count and charged balances can change during another client's check."""
    gate, month, models, *_ = quota.keys(running())
    base = gate.removesuffix(":gate")
    limit = "9223372036854775807"
    await quota.redis.hset(
        gate,
        mapping={
            "quota_limit_schema": "shared",
            "limit": limit,
            "limit:4": limit,
            "limit:5": limit,
        },
    )
    recovery = AutomaticQuotaRecovery(quota, None, billing_timezone="Asia/Shanghai")

    async def move_ledger():
        for current in range(20):
            used = str(9007199254740993 + current)
            await quota.redis.eval(
                "redis.call('HSET',KEYS[1],'used',ARGV[1]); "
                "redis.call('HSET',KEYS[2],'4',ARGV[1]); "
                "if ARGV[2]=='0' then redis.call('ZREM',KEYS[3],'active') "
                "else redis.call('ZADD',KEYS[3],0,'active') end; "
                "redis.call('HSET',KEYS[4],'running_count',ARGV[2]); return 1",
                4,
                month,
                models,
                base + ":running",
                gate,
                used,
                str(current % 2),
            )

    async def check_ledger():
        for _ in range(20):
            assert await recovery.healthy(base, "2026-09")

    await asyncio.gather(move_ledger(), check_ledger())
    assert await quota.redis.hget(gate, "state") == "READY"
    await quota.redis.hincrby(month, "used", 1)
    assert not await recovery.healthy(base, "2026-09")
