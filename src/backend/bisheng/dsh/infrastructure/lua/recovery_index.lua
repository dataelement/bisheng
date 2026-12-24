local function recovery_index(base)
    return base .. ':recovery_inventory'
end

local function index_usable(base)
    local key = recovery_index(base)
    local kind = redis.call('TYPE', key).ok
    if kind == 'none' then return true end
    if kind ~= 'hash' then return false end
    local count = redis.call('HGET', key, '_count')
    return count and tonumber(count) == redis.call('HLEN', key) - 1
end

local function index_add(base, field)
    local key = recovery_index(base)
    if redis.call('HSET', key, field, '1') == 1 then
        redis.call('HINCRBY', key, '_count', 1)
    end
end

local function index_remove(base, field)
    local key = recovery_index(base)
    if redis.call('HDEL', key, field) == 1 then
        redis.call('HINCRBY', key, '_count', -1)
    end
end
