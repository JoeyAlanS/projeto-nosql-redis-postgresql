"""Cache-aside: o PostgreSQL é a fonte oficial e o Redis guarda cópias com prazo.

Leitura: procura no Redis; se não achar, consulta o PostgreSQL, devolve a
resposta e grava uma cópia com TTL. Escrita: grava no PostgreSQL, confirma a
transação e só então invalida as cópias afetadas.

Invalidação por versão (sem varrer chaves):
- cada sensor tem um contador ``iot:cache:ver:<sensor>`` que só cresce;
- a chave do histórico e do resumo inclui a soma das versões dos sensores
  consultados; qualquer escrita em um deles muda a soma, então a cópia antiga
  deixa de ser lida e some pelo TTL;
- a busca por ID usa a chave da própria leitura, apagada a cada escrita;
- ``iot:cache:gen`` invalida tudo de uma vez (``clear``), sem apagar chaves.

Uma leitura com cache usa uma única ida ao Redis (script Lua). Este módulo não
mexe nas chaves do Redis usado como banco (``iot:reading:*``, ``iot:opt:*``).
"""
import hashlib
import json
import os

import psycopg

from app.redis_optimized import unpack_many
from app.store import FIELDS, Conflict, Invalid, Missing, validate_reading

PREFIX = 'iot:cache'
TTL_SECONDS = int(os.getenv('CACHE_TTL_SECONDS', '300'))

# ARGV[1] = chave base; ARGV[2..] = sensores cujas versões entram na chave.
READ_LUA = """
local gen = redis.call('GET', 'iot:cache:gen') or '0'
local sum = 0
local n = #ARGV - 1
if n > 0 then
  local keys = {}
  for i = 2, #ARGV do keys[i-1] = 'iot:cache:ver:'..ARGV[i] end
  for s = 1, n, 4000 do
    local e = math.min(s + 3999, n)
    for _, v in ipairs(redis.call('MGET', unpack(keys, s, e))) do
      if v then sum = sum + tonumber(v) end
    end
  end
end
local key = ARGV[1]..':g'..gen..':v'..string.format('%.0f', sum)
return {key, redis.call('GET', key)}
"""

# ARGV[1] = ID da leitura; ARGV[2..] = sensores afetados pela escrita.
INVALIDATE_LUA = """
local gen = redis.call('GET', 'iot:cache:gen') or '0'
redis.call('DEL', 'iot:cache:point:'..ARGV[1]..':g'..gen..':v0')
for i = 2, #ARGV do redis.call('INCR', 'iot:cache:ver:'..ARGV[i]) end
return #ARGV - 1
"""

MISSING = '-'  # leitura inexistente também é guardada (apagada quando for criada)


def _row(text):
    return dict(zip(FIELDS, map(int, text.split(','))))


def _encode_row(row):
    return ','.join(str(int(row[k])) for k in FIELDS)


class CacheAsideStore:
    """Mesmo contrato do PostgresStore, com o Redis como cache na frente."""

    strategy = 'cache_aside'

    def __init__(self, pg_store, redis_connection, ttl=TTL_SECONDS):
        self.pg = pg_store
        self.rd = redis_connection
        self.ttl = ttl
        self._read = redis_connection.register_script(READ_LUA)
        self._invalidate = redis_connection.register_script(INVALIDATE_LUA)
        self.hits = 0
        self.misses = 0
        self.last = None  # 'hit' ou 'miss' da última leitura (a API mostra no console)

    # ------------------------------------------------------------- leitura
    def _cached(self, base, sensors, compute, encode, decode):
        key, value = self._read(args=[base, *sensors])
        if value is not None:
            self.hits += 1
            self.last = 'hit'
            return decode(value)
        self.misses += 1
        self.last = 'miss'
        result = compute()
        self.rd.set(key, encode(result), ex=self.ttl)
        return result

    def point(self, reading_id):
        return self._cached(
            f'{PREFIX}:point:{int(reading_id)}', [],
            lambda: self.pg.point(reading_id),
            lambda row: MISSING if row is None else _encode_row(row),
            lambda text: None if text == MISSING else _row(text))

    def history(self, sensor_id, start, end, limit=200):
        base = f'{PREFIX}:hist:{int(sensor_id)}:{int(start)}:{int(end)}:{int(limit)}'
        return self._cached(
            base, [int(sensor_id)],
            lambda: [{k: int(r[k]) for k in FIELDS} for r in self.pg.history(sensor_id, start, end, limit)],
            lambda rows: ';'.join(_encode_row(r) for r in rows),
            lambda text: unpack_many(text.split(';')) if text else [])

    def summary(self, sensor_ids, start, end):
        ids = sorted(set(int(s) for s in sensor_ids))
        digest = hashlib.sha1(','.join(map(str, ids)).encode()).hexdigest()[:16]
        base = f'{PREFIX}:sum:{digest}:{int(start)}:{int(end)}'
        return self._cached(base, ids, lambda: self.pg.summary(ids, start, end),
                            lambda d: json.dumps(d, separators=(',', ':')), json.loads)

    def sensors(self, location=None):
        return self.pg.sensors(location)

    def sensor_ids(self, location=None):
        return self.pg.sensor_ids(location)

    # -------------------------------------------------------------- escrita
    def _commit(self):
        # Invalidar antes do COMMIT deixaria outra leitura recolocar o dado antigo
        # no cache com a versão nova. Em autocommit, commit() não faz nada.
        if not self.pg.conn.autocommit:
            self.pg.conn.commit()

    def _after_write(self, reading_id, *sensors):
        self._commit()
        self._invalidate(args=[int(reading_id), *sorted({int(s) for s in sensors})])

    def create(self, row):
        result = self.pg.create(row)
        self._after_write(row['id'], row['sensor_id'])
        return result

    def update(self, reading_id, row):
        validate_reading(dict(row, id=reading_id))
        try:
            # Um único comando devolve o sensor antigo e o novo: a leitura pode mudar de sensor.
            result = self.pg.conn.execute(
                """UPDATE readings r SET sensor_id=%s, ts=%s, temperature_centi=%s, humidity_centi=%s
                   FROM (SELECT id, sensor_id AS old_sensor FROM readings WHERE id=%s FOR UPDATE) o
                   WHERE r.id = o.id
                   RETURNING r.id, r.sensor_id, r.ts, r.temperature_centi, r.humidity_centi, o.old_sensor""",
                (row['sensor_id'], row['ts'], row['temperature_centi'], row['humidity_centi'], reading_id),
            ).fetchone()
        except psycopg.errors.UniqueViolation as e:
            raise Conflict('Par sensor/instante já existe') from e
        except psycopg.errors.ForeignKeyViolation as e:
            raise Invalid('Sensor não existe') from e
        if result is None:
            raise Missing('Leitura não encontrada')
        old_sensor = result.pop('old_sensor')
        self._after_write(reading_id, old_sensor, result['sensor_id'])
        return result

    def delete(self, reading_id):
        result = self.pg.delete(reading_id)
        self._after_write(reading_id, result['sensor_id'])
        return result

    # ----------------------------------------------------------- utilidades
    def clear(self):
        """Invalida todas as cópias de uma vez (as antigas expiram pelo TTL)."""
        return self.rd.incr(f'{PREFIX}:gen')

    def stats(self):
        total = self.hits + self.misses
        return {'hits': self.hits, 'misses': self.misses, 'hit_rate': self.hits / total if total else None}
