"""Verificação aleatória de equivalência Redis × PostgreSQL.

Complementa a conferência fixa do benchmark (5 parâmetros por operação) com
milhares de entradas sorteadas e uma sequência de escritas que exercita os
casos difíceis do layout v2: conflitos, sensor inexistente, ID ausente,
leitura que muda de sensor/dia e exclusão do mínimo/máximo de um dia.

Fases:
1. Leituras: busca por ID, histórico e resumo com parâmetros sorteados
   (inclusive janelas que cortam dias ao meio, vazias e fora da massa),
   comparando PostgreSQL, PostgreSQL pré-agregado, Redis v2 e Redis base.
2. Escritas: a mesma operação é aplicada aos dois bancos e o desfecho
   (resultado ou tipo de erro) precisa ser idêntico.
3. Integridade: para cada sensor/dia afetado, o agregado binário do Redis é
   recalculado no PostgreSQL; índices, unicidade e histórico são conferidos.
4. Restauração: leituras originais alteradas voltam ao valor inicial e as
   criadas são removidas; a massa final é conferida contra o manifesto.

Executar sem outras escritas e com os índices Redis v2 prontos.
"""
import argparse
import json
import os
import random
import struct
import time
from datetime import datetime, timezone

import redis

from app import redis_optimized as opt
from app.postgres_rollup import PostgresRollupStore, prepare
from app.store import (ROOT, DEFAULT_REDIS_URL, Conflict, Invalid, Missing, PostgresStore, RedisStore,
                       normalized, pg_connect, redis_connect)

DAY = opt.DAY
NEW_ID0 = 7_000_000_000_000


def outcome(fn, *args):
    try:
        value = fn(*args)
    except (Conflict, Missing, Invalid) as e:
        return ('erro', type(e).__name__)
    if isinstance(value, dict):
        return ('ok', normalized(value))
    if isinstance(value, list):
        return ('ok', [normalized(v) for v in value])
    return ('ok', value)


def random_window(rng, start, end):
    kind = rng.random()
    if kind < 0.15:                      # massa inteira
        return start, end
    if kind < 0.25:                      # fora da massa (vazio)
        a = end + rng.randint(1, 5) * DAY
        return a, a + rng.randint(0, 3) * DAY
    if kind < 0.35:                      # janela de um instante
        t = rng.randrange(start, end + 1, 300)
        return t, t
    if kind < 0.5:                       # dias inteiros alinhados
        a = (rng.randint(start, end) // DAY) * DAY
        return a, a + rng.randint(1, 4) * DAY - 1
    a = rng.randint(start - DAY, end)    # bordas arbitrárias (cortam dias)
    return a, a + rng.randint(0, 5 * DAY)


def read_phase(rng, load, pg, rd_opt, rd_base, pg_mat, n, all_ids, by_location):
    start, end, records, sensors = load['start'], load['end'], load['records'], load['sensors']
    counts = dict(point=0, history=0, summary=0, summary_base=0)
    for i in range(n):
        # Busca por ID: existentes, ausentes e acima do maior ID.
        rid = rng.choice([rng.randint(1, records), rng.randint(records + 1, records + 10_000)])
        a, b = pg.point(rid), rd_opt.point(rid)
        assert normalized(a) == b, f'point {rid}: {a} != {b}'
        counts['point'] += 1
        # Histórico: sensor existente ou inexistente, limites variados.
        sid = rng.choice([rng.randint(1, sensors)] * 9 + [sensors + 7])
        w0, w1 = random_window(rng, start, end)
        limit = rng.choice([1, 10, 200, 1000])
        args = (sid, w0, w1, limit)
        a = [normalized(r) for r in pg.history(*args)]
        b, c = rd_opt.history(*args), rd_base.history(*args)
        assert a == b == c, f'history {args}: {len(a)} / {len(b)} / {len(c)}'
        counts['history'] += 1
        # Resumo: subconjuntos de tamanhos diferentes, inclusive todos e por local.
        size = rng.choice([1, 2, 10, 100, 'local', 'todos'])
        if size == 'todos':
            ids = all_ids
        elif size == 'local':
            ids = by_location[rng.choice(sorted(by_location))]
        else:
            ids = sorted(rng.sample(all_ids, size))
        w0, w1 = random_window(rng, start, end)
        a, b, m = pg.summary(ids, w0, w1), rd_opt.summary(ids, w0, w1), pg_mat.summary(ids, w0, w1)
        assert a == b == m, f'summary {len(ids)} sensores [{w0},{w1}]: {a} / {b} / {m}'
        counts['summary'] += 1
        # O Lua base percorre cada leitura: conferido só em recortes pequenos.
        if len(ids) <= 10:
            assert a == rd_base.summary(ids, w0, w1), f'summary base {ids} [{w0},{w1}]'
            counts['summary_base'] += 1
    return counts


def bucket_from_pg(pg, sid, day):
    row = pg.conn.execute(
        """SELECT count(*) AS c, sum(temperature_centi) AS t, sum(humidity_centi) AS h,
           count(*) FILTER (WHERE temperature_centi > 3200) AS a, min(temperature_centi) AS mn,
           max(temperature_centi) AS mx, min(ts) AS f, max(ts) AS l
           FROM readings WHERE sensor_id=%s AND ts BETWEEN %s AND %s""", (sid, day, day + DAY - 1)).fetchone()
    return None if row['c'] == 0 else tuple(int(row[k]) for k in ('c', 't', 'h', 'a', 'mn', 'mx', 'f', 'l'))


def check_integrity(pg, rd, binary, touched):
    """Confere cada sensor/dia afetado e os índices completos dos sensores afetados."""
    sensors = {sid for sid, _ in touched}
    for sid, day in sorted(touched):
        packed = binary.hget(f'{opt.PREFIX}:day:{day}', sid)
        got = struct.unpack(opt.PACK, packed) if packed else None
        expected = bucket_from_pg(pg, sid, day)
        assert got == expected, f'agregado sensor {sid} dia {day}: {got} != {expected}'
        # O dia só pode estar no índice de dias se algum sensor tiver leitura nele.
        has_day = rd.zscore(f'{opt.PREFIX}:days', str(day)) is not None
        any_pg = pg.conn.execute('SELECT EXISTS(SELECT 1 FROM readings WHERE ts BETWEEN %s AND %s) AS e',
                                 (day, day + DAY - 1)).fetchone()['e']
        assert has_day == any_pg, f'índice de dias {day}: {has_day} != {any_pg}'
    for sid in sorted(sensors):
        rows = pg.conn.execute('SELECT * FROM readings WHERE sensor_id=%s ORDER BY ts,id', (sid,)).fetchall()
        rows = [normalized(r) for r in rows]
        full = opt.unpack_many(rd.zrange(f'{opt.PREFIX}:sensor:{sid}:full', 0, -1))
        base = [(int(m), int(s)) for m, s in rd.zrange(f'iot:sensor:{sid}:readings', 0, -1, withscores=True)]
        unique = {int(k): int(v) for k, v in rd.hgetall(f'iot:unique:{sid}').items()}
        assert full == rows, f'índice coberto do sensor {sid} diverge'
        assert base == [(r['id'], r['ts']) for r in rows], f'índice base do sensor {sid} diverge'
        assert unique == {r['ts']: r['id'] for r in rows}, f'unicidade do sensor {sid} diverge'
    return len(touched), len(sensors)


def write_phase(rng, load, pg, rd_opt, rd, binary, n):
    start, end, records, sensors = load['start'], load['end'], load['records'], load['sensors']
    created, originals, touched, recent = {}, {}, set(), set()
    stats = {}

    def mark(row):
        if row:
            touched.add((row['sensor_id'], row['ts'] // DAY * DAY))
            recent.add((row['sensor_id'], row['ts'] // DAY * DAY))

    def both(kind, fn_pg, fn_rd, *args):
        a, b = outcome(fn_pg, *args), outcome(fn_rd, *args)
        assert a == b, f'{kind} {args}: postgres={a} redis={b}'
        key = f"{kind}:{a[1] if a[0] == 'erro' else 'ok'}"
        stats[key] = stats.get(key, 0) + 1
        return a

    next_id = NEW_ID0
    for i in range(n):
        r = rng.random()
        sid = rng.randint(1, sensors)
        if r < 0.30:                                     # criar em instante livre ou ocupado
            ts = rng.randrange(start, end + 1, 300) + rng.choice([0, 0, 1, 150])
            temp = rng.choice([rng.randint(1500, 3500), -5000, 10000])
            row = dict(id=next_id, sensor_id=sid, ts=ts, temperature_centi=temp,
                       humidity_centi=rng.randint(0, 10000))
            before = pg.point(next_id)
            res = both('create', pg.create, rd_opt.create, row)
            if res[0] == 'ok':
                created[next_id] = row; mark(row); next_id += 1
            assert before is None
        elif r < 0.45 and created:                      # mover leitura criada (sensor/dia)
            rid = rng.choice(sorted(created))
            old = created[rid]
            new = dict(old, sensor_id=sid, ts=rng.randrange(start, end + 1, 300) + 1,
                       temperature_centi=rng.choice([-5000, 10000, rng.randint(1500, 3500)]))
            res = both('update', pg.update, rd_opt.update, rid, {k: new[k] for k in new if k != 'id'})
            if res[0] == 'ok':
                mark(old); mark(new); created[rid] = new
        elif r < 0.60 and created:                      # excluir leitura criada (inclui extremos)
            rid = rng.choice(sorted(created))
            res = both('delete', pg.delete, rd_opt.delete, rid)
            if res[0] == 'ok':
                mark(created.pop(rid))
        elif r < 0.80:                                  # alterar leitura original (restaurada no fim)
            rid = rng.randint(1, records)
            current = normalized(pg.point(rid))
            if current is None:                          # já excluída nesta sequência
                continue
            originals.setdefault(rid, current)
            new = dict(current, temperature_centi=rng.choice([-5000, 10000, current['temperature_centi'] + 1]))
            res = both('update', pg.update, rd_opt.update, rid, {k: new[k] for k in new if k != 'id'})
            if res[0] == 'ok':
                mark(new)
        elif r < 0.88:                                  # excluir original (mínimo/máximo do dia)
            rid = rng.randint(1, records)
            current = pg.point(rid)
            if current is not None and rid not in originals:
                originals[rid] = normalized(current)
            res = both('delete', pg.delete, rd_opt.delete, rid)
            if res[0] == 'ok':
                mark(res[1])
        elif r < 0.94:                                  # conflito: instante já ocupado
            other = normalized(pg.point(rng.randint(1, records)))
            if other:
                row = dict(id=next_id, sensor_id=other['sensor_id'], ts=other['ts'],
                           temperature_centi=2000, humidity_centi=5000)
                both('create', pg.create, rd_opt.create, row)
        elif r < 0.97:                                  # sensor inexistente
            row = dict(id=next_id, sensor_id=sensors + 50, ts=start, temperature_centi=2000, humidity_centi=5000)
            both('create', pg.create, rd_opt.create, row)
        else:                                           # ID ausente
            missing = NEW_ID0 - 1 - i
            both('update', pg.update, rd_opt.update, missing,
                 dict(sensor_id=1, ts=start + 7, temperature_centi=2000, humidity_centi=5000))
            both('delete', pg.delete, rd_opt.delete, missing)
        if i % 250 == 249:                               # conferência parcial frequente
            check_integrity(pg, rd, binary, recent)
            recent.clear()
    checked = check_integrity(pg, rd, binary, touched)
    return created, originals, touched, stats, checked


def restore(pg, rd_opt, created, originals, touched):
    for rid, row in created.items():
        pg.delete(rid); rd_opt.delete(rid)
    for rid, row in originals.items():
        if pg.point(rid) is None:
            pg.create(row); rd_opt.create(row)
        else:
            pg.update(rid, {k: row[k] for k in row if k != 'id'})
            rd_opt.update(rid, {k: row[k] for k in row if k != 'id'})
        touched.add((row['sensor_id'], row['ts'] // DAY * DAY))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--reads', type=int, default=1500)
    parser.add_argument('--writes', type=int, default=3000)
    parser.add_argument('--seed', type=int, default=20261201)
    parser.add_argument('--output', default='results/verificacao_equivalencia.json')
    args = parser.parse_args()
    load = json.loads((ROOT / 'results/load.json').read_text())
    rng = random.Random(args.seed)
    started = time.perf_counter()
    with pg_connect() as conn, redis_connect() as rd:
        conn.autocommit = True
        assert rd.get(opt.STATE) == 'ready', 'Índices Redis v2 não estão prontos'
        prepare(conn)
        pg, pg_mat = PostgresStore(conn), PostgresRollupStore(conn)
        rd_opt, rd_base = RedisStore(rd, optimized=True), RedisStore(rd, optimized=False)
        all_ids = pg.sensor_ids()
        by_location = {}
        for s in pg.sensors():
            by_location.setdefault(s['location'], []).append(s['id'])
        assert all_ids == rd_opt.sensor_ids()
        for loc, ids in by_location.items():
            assert ids == rd_opt.sensor_ids(loc), f'índice por local diverge: {loc}'
        reads = read_phase(rng, load, pg, rd_opt, rd_base, pg_mat, args.reads, all_ids, by_location)
        binary = redis.Redis.from_url(os.getenv('REDIS_URL', DEFAULT_REDIS_URL))  # agregados binários
        created, originals, touched, writes, (buckets, sensors) = write_phase(
            rng, load, pg, rd_opt, rd, binary, args.writes)
        restore(pg, rd_opt, created, originals, touched)
        buckets_final, sensors_final = check_integrity(pg, rd, binary, touched)
        total_pg = conn.execute('SELECT count(*) AS n FROM readings').fetchone()['n']
        total_rd = rd.dbsize()
        leftovers = conn.execute('SELECT count(*) AS n FROM readings WHERE id >= %s', (NEW_ID0,)).fetchone()['n']
        assert total_pg == load['records'] and leftovers == 0, 'massa não foi restaurada'
        for rid, row in originals.items():
            assert normalized(pg.point(rid)) == row == rd_opt.point(rid), f'original {rid} não restaurado'
        prepare(conn)  # view de controle volta a refletir a massa
        report = dict(executed_at=datetime.now(timezone.utc).isoformat(), seed=args.seed, records=load['records'],
                      reads=reads, writes=writes, original_rows_changed_and_restored=len(originals),
                      sensor_days_verified=buckets_final, sensors_fully_verified=sensors_final,
                      final_postgres_rows=total_pg, redis_keys=total_rd, seconds=round(time.perf_counter() - started, 1),
                      result='todas as respostas e todos os índices conferem')
    out = ROOT / args.output
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
