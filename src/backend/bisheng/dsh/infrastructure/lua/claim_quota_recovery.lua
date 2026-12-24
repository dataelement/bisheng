local now = redis.call('TIME')
local ms = tonumber(now[1])*1000 + math.floor(tonumber(now[2])/1000)
local pending = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ms, 'LIMIT', 0, 1)
local base = pending[1]
if not base then return {} end
local job = redis.call('HGET', KEYS[2], base)
if not job then
    redis.call('ZREM', KEYS[1], base)
    return {}
end
local lease = base .. ':automatic_recovery'
if not redis.call('SET', lease, ARGV[1], 'NX', 'PX', 30000) then
    redis.call('ZADD', KEYS[1], ms + math.max(250, redis.call('PTTL', lease)), base)
    return {}
end
redis.call('ZADD', KEYS[1], ms+30000, base)
return {base, job, redis.call('SMEMBERS', base .. ':recovery_pending_months')}
