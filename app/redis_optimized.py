"""Índice coberto e agregados diários exatos, sem módulos externos (layout v2).

Layout v2 (dia como dimensão principal):

- ``iot:opt:v2:sensor:<id>:full``  ZSET score=ts, membro "id,sensor,ts,temp,umid".
  Usado pelo histórico (uma única ZRANGE) e pelas bordas parciais do resumo.
- ``iot:opt:v2:day:<inicio_do_dia>``  HASH campo=<sensor_id>, valor = 8 inteiros
  de 64 bits empacotados (struct '<i8'x8): count, temperature_sum, humidity_sum,
  alerts, minimum, maximum, first_ts, last_ts do sensor naquele dia.
- ``iot:opt:v2:days``  ZSET dos dias que possuem ao menos uma leitura.

Por que v2: no layout v1 cada par sensor/dia era um hash próprio e o resumo
fazia 1 ZRANGE + N HMGET por sensor (~5.000 chamadas internas Lua para 1.000
sensores × 4 dias) e convertia texto em número campo a campo. No v2 o resumo
faz 1 HMGET por dia com todos os sensores pedidos e decodifica cada agregado
com ``struct.unpack`` (código C embutido no Redis), sem análise de texto.

As funções Lua são incorporadas ao script de escrita original: validações,
hashes e todos os índices são atualizados na mesma execução standalone.
"""
PREFIX = "iot:opt:v2"
STATE = PREFIX + ":state"
LEGACY_PREFIXES = ("iot:opt:v1",)
DAY = 86400
PACK = "<8q"           # formato Python equivalente ao Lua '<i8i8i8i8i8i8i8i8'
LUA_PACK = "<i8i8i8i8i8i8i8i8"
SUMMARY_FIELDS = ("count", "sensors", "temperature_sum", "humidity_sum", "alerts", "minimum", "maximum")
BUCKET_FIELDS = ("count", "temperature_sum", "humidity_sum", "alerts", "minimum", "maximum", "first_ts", "last_ts")
FIELDS = ("id", "sensor_id", "ts", "temperature_centi", "humidity_centi")


def unpack(member):
    return dict(zip(FIELDS, map(int, member.split(",")), strict=True))


def unpack_many(members):
    """Converte N membros "id,sensor,ts,temp,umid" em dicionários de uma vez.

    Uma única junção + split + map(int) evita 5 chamadas Python por linha;
    o resultado é idêntico a ``[unpack(m) for m in members]``.
    """
    if not members:
        return []
    v = list(map(int, ",".join(members).split(",")))
    if len(v) != 5 * len(members):
        raise ValueError("Membro do índice com formato inesperado")
    return [{"id": v[i], "sensor_id": v[i + 1], "ts": v[i + 2], "temperature_centi": v[i + 3],
             "humidity_centi": v[i + 4]} for i in range(0, len(v), 5)]


WRITE_HELPERS = r"""
local opt_state = redis.call('GET', 'iot:opt:v2:state')
if opt_state == 'building' then return 'BUSY' end
local OPT_FMT = '<i8i8i8i8i8i8i8i8'
local function opt_change(row, delta)
  if opt_state ~= 'ready' then return end
  local id, sid, ts, t, h = row[1], row[2], tonumber(row[3]), tonumber(row[4]), tonumber(row[5])
  local full = 'iot:opt:v2:sensor:'..sid..':full'
  local day = math.floor(ts/86400)*86400
  local dayname = string.format('%.0f', day)
  local key = 'iot:opt:v2:day:'..dayname
  local member = table.concat(row, ',')
  if delta == 1 then redis.call('ZADD',full,ts,member)
  else redis.call('ZREM',full,member) end
  local packed = redis.call('HGET',key,sid)
  local c,ts_sum,hs_sum,al,low,high,first,last = 0,0,0,0,nil,nil,nil,nil
  if packed then c,ts_sum,hs_sum,al,low,high,first,last = struct.unpack(OPT_FMT,packed) end
  c = c + delta
  if c == 0 then
    redis.call('HDEL',key,sid)
    if redis.call('EXISTS',key) == 0 then redis.call('ZREM','iot:opt:v2:days',dayname) end
    return
  end
  ts_sum = ts_sum + delta*t
  hs_sum = hs_sum + delta*h
  if t > 3200 then al = al + delta end
  if delta == 1 then
    low = math.min(low or t,t); high = math.max(high or t,t)
    first = math.min(first or ts,ts); last = math.max(last or ts,ts)
    redis.call('ZADD','iot:opt:v2:days',day,dayname)
  elseif t == low or t == high or ts == first or ts == last then
    -- Exclusão de extremo: recalcula somente o dia/sensor afetado.
    local rows = redis.call('ZRANGE',full,day,day+86399,'BYSCORE')
    low, high, first, last = nil,nil,nil,nil
    for _, p in ipairs(rows) do
      local stamp,temp = string.match(p,'^[^,]+,[^,]+,([^,]+),([^,]+),')
      stamp,temp = tonumber(stamp),tonumber(temp)
      low = math.min(low or temp,temp); high = math.max(high or temp,temp)
      first = math.min(first or stamp,stamp); last = math.max(last or stamp,stamp)
    end
  end
  redis.call('HSET',key,sid,struct.pack(OPT_FMT,c,ts_sum,hs_sum,al,low,high,first,last))
end
"""

# ARGV = início, fim, sensor_id... (sem repetição; ordem indiferente).
SUMMARY_LUA = r"""
local first, last = tonumber(ARGV[1]), tonumber(ARGV[2])
local n = #ARGV - 2
if n <= 0 then return {0,0,0,0,0,false,false} end
local ids = {}
for i = 3, #ARGV do ids[i-2] = ARGV[i] end
local up = struct.unpack
local FMT = '<i8i8i8i8i8i8i8i8'
local days = redis.call('ZRANGE','iot:opt:v2:days',
  math.floor(first/86400)*86400, math.floor(last/86400)*86400,'BYSCORE')
local count,tsum,hsum,alerts,low,high = 0,0,0,0,nil,nil
local seen, sensors = {}, 0
local CHUNK = 4000  -- limite seguro para unpack() na pilha Lua
for _, day in ipairs(days) do
  local dstart = tonumber(day)
  local key = 'iot:opt:v2:day:'..day
  for s = 1, n, CHUNK do
    local e = math.min(s + CHUNK - 1, n)
    local vals = redis.call('HMGET', key, unpack(ids, s, e))
    for j = 1, e - s + 1 do
      local p = vals[j]
      if p then
        local i = s + j - 1
        local c,t,h,a,mn,mx,f,l = up(FMT,p)
        local added = 0
        if f >= first and l <= last then
          count=count+c; tsum=tsum+t; hsum=hsum+h; alerts=alerts+a
          if low == nil or mn < low then low = mn end
          if high == nil or mx > high then high = mx end
          added = c
        else
          -- Borda parcial: lê apenas o intervalo exato do sensor.
          local rows = redis.call('ZRANGE','iot:opt:v2:sensor:'..ids[i]..':full',
            math.max(first,dstart), math.min(last,dstart+86399),'BYSCORE')
          for _, packed in ipairs(rows) do
            local tt,hh = string.match(packed,'^[^,]+,[^,]+,[^,]+,([^,]+),([^,]+)$')
            tt,hh = tonumber(tt),tonumber(hh)
            count=count+1; tsum=tsum+tt; hsum=hsum+hh
            if tt > 3200 then alerts=alerts+1 end
            if low == nil or tt < low then low = tt end
            if high == nil or tt > high then high = tt end
          end
          added = #rows
        end
        if added > 0 and not seen[i] then seen[i] = true; sensors = sensors + 1 end
      end
    end
  end
end
return {count,sensors,tsum,hsum,alerts,low or false,high or false}
"""
