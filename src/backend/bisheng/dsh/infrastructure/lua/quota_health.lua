local base, month, generation, owner = ARGV[1], ARGV[2], ARGV[3], ARGV[4]
local gate, lease, work, jobs, partitions = unpack(KEYS)

local function uint(value)
    return value and (value == '0' or string.match(value, '^[1-9][0-9]*$'))
        and (#value < 19 or (#value == 19 and value <= '9223372036854775807'))
end

-- Redis Lua numbers cannot represent all int64 counters.
local function add(a, b)
    local carry, result, i, j = 0, '', #a, #b
    while i > 0 or j > 0 or carry > 0 do
        local sum = (i > 0 and tonumber(string.sub(a, i, i)) or 0)
            + (j > 0 and tonumber(string.sub(b, j, j)) or 0) + carry
        result = tostring(sum % 10) .. result
        carry, i, j = math.floor(sum / 10), i - 1, j - 1
    end
    return result
end

local function check()
    if redis.call('TYPE', gate).ok ~= 'hash' then return 'missing_or_bad_gate' end
    local fields = redis.call('HGETALL', gate)
    local state, months, enabled = {}, {}, {}
    for index = 1, #fields, 2 do
        state[fields[index]] = fields[index + 1]
    end
    if state.state ~= 'READY' then return 'not_ready' end
    if not index_usable(base) or (redis.call('SISMEMBER', partitions, base) == 1
        and redis.call('EXISTS', recovery_index(base)) == 0) then return 'recovery_inventory_incomplete' end
    local applied, head = state.applied_sql_seq or '0', ARGV[6]
    if not uint(applied) or not uint(head) or #applied < #head or (#applied == #head and applied < head) then
        return 'quota_receipts_pending'
    end
    if state.redis_generation and state.redis_generation ~= generation then return 'redis_generation_changed' end
    if state.policy_revision_schema ~= '2' or state.quota_limit_schema ~= 'shared' or not uint(state.limit) then
        return 'bad_policy_metadata'
    end
    if state.write_in_progress == '1' then return 'ledger_write_incomplete' end
    local running = redis.call('TYPE', base .. ':running').ok
    if (running ~= 'none' and running ~= 'zset') or state.running_index ~= '1'
        or state.running_count ~= tostring(redis.call('ZCARD', base .. ':running')) then
        return 'running_index_mismatch'
    end
    local blocks = redis.call('TYPE', base .. ':blocks').ok
    if blocks ~= 'set' and blocks ~= 'none' then return 'bad_block_index' end
    for _, block in ipairs(redis.call('SMEMBERS', base .. ':blocks')) do
        if string.sub(block, 1, 18) == 'STORAGE_UNCERTAIN:' then return 'storage_uncertain' end
    end
    for field, _ in pairs(state) do
        if string.sub(field, 1, 6) == 'model:' then
            local id = string.sub(field, 7)
            if state['limit:' .. id] ~= state.limit then return 'model_limit_mismatch' end
            enabled[id] = true
        elseif month == '' and string.sub(field, 1, 6) == 'month:' then
            months[string.sub(field, 7)] = true
        end
    end
    if month ~= '' then months[month] = true end
    for name, _ in pairs(months) do
        local totals, model_key, tool_key = base .. ':month:' .. name, base .. ':models:' .. name, base .. ':tools:' .. name
        local tool_kind = redis.call('TYPE', tool_key).ok
        if redis.call('TYPE', totals).ok ~= 'hash' or redis.call('TYPE', model_key).ok ~= 'hash'
            or (tool_kind ~= 'hash' and tool_kind ~= 'none') then return 'missing_or_bad_month' end
        local used = redis.call('HGET', totals, 'used')
        if redis.call('HGET', totals, 'epoch') ~= state.epoch or redis.call('HGET', totals, 'state') ~= 'READY'
            or not uint(used) then return 'bad_month_counter' end
        for id, _ in pairs(enabled) do
            if redis.call('HEXISTS', model_key, id) ~= 1 then return 'model_counter_missing' end
        end
        local sum = '0'
        for _, key in ipairs({model_key, tool_key}) do
            local values = redis.call('HGETALL', key)
            for index = 1, #values, 2 do
                if values[index] ~= '_initialized' then
                    if not uint(values[index + 1]) then return 'bad_resource_counter' end
                    sum = add(sum, values[index + 1])
                    if not uint(sum) then return 'resource_counter_overflow' end
                end
            end
        end
        if sum ~= used then return 'month_total_mismatch' end
    end
    if not state.redis_generation then redis.call('HSET', gate, 'redis_generation', generation) end
end

local reason = check()
if not reason then return {'READY'} end
if owner == '' then return {'DENY', reason} end
local kind = redis.call('TYPE', gate).ok
if kind ~= 'none' and kind ~= 'hash' then return {'DENY', reason} end
if ARGV[5] == 'background' then
    local work_kind, jobs_kind = redis.call('TYPE',work).ok, redis.call('TYPE',jobs).ok
    if (work_kind ~= 'none' and work_kind ~= 'zset') or (jobs_kind ~= 'none' and jobs_kind ~= 'hash')
        then
        return {'DENY', 'bad_recovery_work_type'}
    end
    local pending = base .. ':recovery_pending_months'
    local pending_kind = redis.call('TYPE', pending).ok
    if pending_kind ~= 'none' and pending_kind ~= 'set' then
        return {'DENY', 'bad_recovery_months_type'}
    end
    local job = redis.call('HGET', jobs, base)
    local changed = month ~= '' and redis.call('SADD', pending, month) == 1
    if not job or changed then redis.call('HSET', jobs, base, owner) end
    local time=redis.call('TIME')
    redis.call('ZADD', work, 'NX', tonumber(time[1])*1000+math.floor(tonumber(time[2])/1000), base)
    redis.call('HSET', gate, 'state', 'FROZEN')
    return {'QUEUED', reason}
end
if not redis.call('SET', lease, owner, 'NX', 'PX', 30000) then
    return {'DENY', 'recovery_in_progress'}
end
redis.call('HSET', gate, 'state', 'FROZEN')
return {'RECOVER', reason}
