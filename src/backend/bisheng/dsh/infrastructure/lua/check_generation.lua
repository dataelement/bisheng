-- KEYS[1] is the user gate for operations that require a prepared ledger.
local generation = string.match(redis.call('INFO', 'server'), 'run_id:(%w+)')
if not generation or redis.call('HGET', KEYS[1], 'redis_generation') ~= generation then
    return {'DENY', 'recovery_required'}
end
