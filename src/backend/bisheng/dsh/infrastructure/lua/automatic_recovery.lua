-- Every mutation checks the expiring shared owner; a stale restorer cannot overwrite a successor.
if redis.call('GET',KEYS[1])~=ARGV[1] then return {'DENY','recovery_fence_lost'} end
redis.call('PEXPIRE',KEYS[1],30000)
local command=ARGV[2]
local base=string.gsub(KEYS[2],':gate$','')
if not index_usable(base) then return {'DENY','recovery_inventory_incomplete'} end
if command=='renew' then return {'OK'} end
if command=='begin' then
  redis.call('HSET',KEYS[2],'state','FROZEN')
elseif command=='reset' then
  redis.call('DEL',KEYS[2],KEYS[3],KEYS[4],KEYS[5])
  redis.call('HSET',KEYS[2],'state','FROZEN','write_in_progress','0')
  for k,v in pairs(cjson.decode(ARGV[3])) do redis.call('HSET',KEYS[2],k,v) end
  for _,v in ipairs(cjson.decode(ARGV[4])) do redis.call('SADD',KEYS[5],v) end
elseif command=='month' then
  redis.call('DEL',KEYS[3],KEYS[4])
  if #KEYS>=5 then redis.call('DEL',KEYS[5]) end
  redis.call('HSET',KEYS[3],'used',ARGV[5],'epoch',ARGV[4],'state','READY')
  redis.call('HSET',KEYS[4],'_initialized','1')
  for k,v in pairs(cjson.decode(ARGV[6])) do redis.call('HSET',KEYS[4],k,v) end
  if #KEYS>=5 and #ARGV>=7 then
    redis.call('HSET',KEYS[5],'_initialized','1')
    for k,v in pairs(cjson.decode(ARGV[7])) do redis.call('HSET',KEYS[5],k,v) end
  end
  redis.call('HSET',KEYS[2],'month:'..ARGV[3],'1')
  index_add(base,'month:'..ARGV[3])
elseif command=='events' then
  for i,event in ipairs(cjson.decode(ARGV[3])) do
    local key=KEYS[i+5]
    local event_kind=event.event_kind or 'model'
    redis.call('HSET',key,'event',event.event,'event_kind',event_kind,'version',event.version,'status',event.status,'month',event.month,'model',event.model,'epoch',event.epoch,'identity',event.identity)
    if event_kind=='tool' then redis.call('HSET',key,'billed_tokens',event.billed_tokens) end
    index_add(base,'request:'..event.id)
    local id=redis.call('XADD',KEYS[3],'*','event',event.event,'event_kind',event_kind)
    redis.call('HSET',key,'latest_stream_id',id)
    redis.call('HINCRBY',key,'retained_stream_count',1)
    if event.status=='RUNNING' then redis.call('ZADD',KEYS[4],event.started,event.id) end
    if event.status=='USAGE_UNKNOWN' then redis.call('SADD',KEYS[5],event.id) end
  end
elseif command=='counts' then
  for i=3,#KEYS do redis.call('HSET',KEYS[i],'retained_stream_count',ARGV[i]) end
elseif command=='finish' then
  if ARGV[3] ~= '' and redis.call('HGET',KEYS[5],base) ~= ARGV[3] then
    local now=redis.call('TIME')
    redis.call('ZADD',KEYS[4],tonumber(now[1])*1000+math.floor(tonumber(now[2])/1000),base)
    return {'DENY','recovery_job_changed'}
  end
  local running=base..':running'
  redis.call('SADD',KEYS[3],base)
  redis.call('HSET',KEYS[2],'state','READY','running_count',redis.call('ZCARD',running),'applied_sql_seq',ARGV[4])
  if ARGV[3] ~= '' then
    redis.call('ZREM',KEYS[4],base)
    redis.call('HDEL',KEYS[5],base)
    redis.call('DEL',base..':recovery_pending_months')
  end
else return {'DENY','invalid_recovery_phase'} end
return {'OK'}
