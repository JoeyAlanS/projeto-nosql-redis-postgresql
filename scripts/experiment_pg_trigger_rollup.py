"""Experimento: PostgreSQL com agregado diário mantido por trigger.

O Redis v2 atualiza o agregado sensor/dia dentro do script de escrita; a view
materializada usada como controle no benchmark não é atualizada nas escritas.
Este experimento dá ao PostgreSQL a mesma responsabilidade do Redis: uma
tabela sensor/dia mantida por trigger a cada INSERT/UPDATE/DELETE, com
recálculo do sensor/dia quando sai um mínimo, máximo, primeiro ou último.

Mede, na mesma sessão e com o mesmo método do benchmark completo:
- escrita (create -> update -> delete) com e sem trigger, commit síncrono e
  assíncrono, contra o Redis v2;
- resumos lendo a tabela mantida por trigger, contra a view materializada e
  o Redis v2.

Ao final remove trigger, função e tabela: o esquema da API não muda.
"""
import argparse
import json
from datetime import datetime, timezone

from app.postgres_rollup import SUMMARY as MV_SUMMARY, PostgresRollupStore, prepare
from app.store import ROOT, PostgresStore, pg_connect, redis_connect
from scripts import benchmark_completo as bc

TABLE = 'readings_daily_trigger'

SETUP = f"""
DROP TRIGGER IF EXISTS readings_daily_trigger_tg ON readings;
DROP FUNCTION IF EXISTS readings_daily_trigger_fn();
DROP FUNCTION IF EXISTS readings_daily_apply(integer, bigint, integer, integer, integer);
DROP TABLE IF EXISTS {TABLE};
CREATE TABLE {TABLE} (
  sensor_id integer NOT NULL, day bigint NOT NULL, count bigint NOT NULL,
  temperature_sum bigint NOT NULL, humidity_sum bigint NOT NULL, alerts bigint NOT NULL,
  minimum integer NOT NULL, maximum integer NOT NULL, first_ts bigint NOT NULL, last_ts bigint NOT NULL,
  PRIMARY KEY (sensor_id, day));
INSERT INTO {TABLE}
SELECT sensor_id, (ts/86400)*86400, count(*), sum(temperature_centi), sum(humidity_centi),
       count(*) FILTER (WHERE temperature_centi > 3200), min(temperature_centi), max(temperature_centi), min(ts), max(ts)
FROM readings GROUP BY 1, 2;
ANALYZE {TABLE};
CREATE FUNCTION readings_daily_apply(sid integer, rts bigint, t integer, h integer, delta integer) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE d bigint := (rts/86400)*86400; b {TABLE}%ROWTYPE;
BEGIN
  IF delta = 1 THEN
    INSERT INTO {TABLE} AS x VALUES (sid, d, 1, t, h, (t > 3200)::int, t, t, rts, rts)
    ON CONFLICT (sensor_id, day) DO UPDATE SET
      count = x.count + 1, temperature_sum = x.temperature_sum + t, humidity_sum = x.humidity_sum + h,
      alerts = x.alerts + (t > 3200)::int, minimum = least(x.minimum, t), maximum = greatest(x.maximum, t),
      first_ts = least(x.first_ts, rts), last_ts = greatest(x.last_ts, rts);
  ELSE
    UPDATE {TABLE} SET count = count - 1, temperature_sum = temperature_sum - t,
      humidity_sum = humidity_sum - h, alerts = alerts - (t > 3200)::int
    WHERE sensor_id = sid AND day = d RETURNING * INTO b;
    IF b.count = 0 THEN
      DELETE FROM {TABLE} WHERE sensor_id = sid AND day = d;
    ELSIF t = b.minimum OR t = b.maximum OR rts = b.first_ts OR rts = b.last_ts THEN
      UPDATE {TABLE} SET (minimum, maximum, first_ts, last_ts) =
        (SELECT min(temperature_centi), max(temperature_centi), min(ts), max(ts) FROM readings
         WHERE sensor_id = sid AND ts BETWEEN d AND d + 86399)
      WHERE sensor_id = sid AND day = d;
    END IF;
  END IF;
END $$;
CREATE FUNCTION readings_daily_trigger_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP IN ('UPDATE', 'DELETE') THEN
    PERFORM readings_daily_apply(OLD.sensor_id, OLD.ts, OLD.temperature_centi, OLD.humidity_centi, -1);
  END IF;
  IF TG_OP IN ('INSERT', 'UPDATE') THEN
    PERFORM readings_daily_apply(NEW.sensor_id, NEW.ts, NEW.temperature_centi, NEW.humidity_centi, 1);
  END IF;
  RETURN NULL;
END $$;
"""
ENABLE = 'CREATE TRIGGER readings_daily_trigger_tg AFTER INSERT OR UPDATE OR DELETE ON readings FOR EACH ROW EXECUTE FUNCTION readings_daily_trigger_fn()'
TEARDOWN = f"""
DROP TRIGGER IF EXISTS readings_daily_trigger_tg ON readings;
DROP FUNCTION IF EXISTS readings_daily_trigger_fn();
DROP FUNCTION IF EXISTS readings_daily_apply(integer, bigint, integer, integer, integer);
DROP TABLE IF EXISTS {TABLE};
"""


class PostgresTriggerStore(PostgresRollupStore):
    SQL = MV_SUMMARY.replace('readings_daily_experiment', TABLE)

    def summary(self, sensor_ids, start, end):
        row = self.conn.execute(self.SQL, (sensor_ids, start, end, start, end, start, end, start, end)).fetchone()
        return {k: int(v) if v is not None else None for k, v in row.items()}


_original_open = bc.open_store


def open_store(variant):
    if variant in ('postgres_trigger', 'postgres_trigger_async'):
        conn = pg_connect()
        conn.autocommit = True
        if variant == 'postgres_trigger_async':
            conn.execute('SET synchronous_commit TO off')
        return conn, PostgresTriggerStore(conn)
    return _original_open(variant)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--clients', type=int, nargs='+', default=[1, 4, 16])
    parser.add_argument('--seconds', type=float, default=3.0)
    parser.add_argument('--warmup', type=int, default=5)
    parser.add_argument('--output', default='results/benchmark_completo/experimento_trigger.json')
    args = parser.parse_args()
    bc.open_store = open_store          # os processos clientes herdam (fork)
    load = json.loads((ROOT / 'results/load.json').read_text())
    cells = []
    with pg_connect() as pg, redis_connect() as rd:
        pg.autocommit = True
        prepare(pg)
        pg.execute(SETUP)
        try:
            ops = bc.build_operations(load, PostgresStore(pg))
            bc.OPS_CACHE.update(ops)
            # A tabela mantida por trigger responde igual às outras variantes.
            reads = ['Q3_resumo_total', 'Q3_resumo_janela_45min', 'Q3_resumo_local', 'Q3_resumo_1_sensor']
            checked = bc.check_equivalence(load, {k: ops[k] for k in reads},
                                           {k: ['postgres', 'postgres_materialized', 'postgres_trigger', 'redis_optimized']
                                            for k in reads})
            plan = [('W_crud', ['postgres', 'postgres_async', 'redis_optimized'], False),
                    ('W_crud', ['postgres_trigger', 'postgres_trigger_async'], True)]
            plan += [(name, ['postgres_materialized', 'postgres_trigger', 'redis_optimized'], True) for name in reads]
            for op_name, variants, trigger_on in plan:
                pg.execute('DROP TRIGGER IF EXISTS readings_daily_trigger_tg ON readings')
                if trigger_on:
                    pg.execute(ENABLE)
                pg.execute('CHECKPOINT')
                for level, clients in enumerate(args.clients):
                    order = variants[level % len(variants):] + variants[:level % len(variants)]
                    for variant in order:
                        cell = bc.run_cell(variant, op_name, clients, args.seconds, args.warmup, load, rd)
                        cell['trigger_enabled'] = trigger_on
                        cells.append(cell)
                        m = next(iter(cell['latency'].values()))
                        print(f"{op_name:24} {variant:24} c={clients:<3} {cell['ops_per_second']:9.1f} op/s "
                              f"p50={m['p50_ms']:.3f} p95={m['p95_ms']:.3f} ms", flush=True)
            # O agregado mantido por trigger continua exato depois de milhares de escritas.
            drift = pg.execute(f"""SELECT count(*) AS n FROM (
                SELECT sensor_id, (ts/86400)*86400 AS day, count(*) AS count, sum(temperature_centi) AS t,
                       sum(humidity_centi) AS h, min(temperature_centi) AS mn, max(temperature_centi) AS mx
                FROM readings GROUP BY 1, 2) r FULL JOIN {TABLE} x USING (sensor_id, day)
                WHERE x.count IS DISTINCT FROM r.count OR x.temperature_sum IS DISTINCT FROM r.t
                   OR x.humidity_sum IS DISTINCT FROM r.h OR x.minimum IS DISTINCT FROM r.mn
                   OR x.maximum IS DISTINCT FROM r.mx""").fetchone()['n']
            leftovers = pg.execute('SELECT count(*) AS n FROM readings WHERE id >= %s', (bc.WRITE_ID0,)).fetchone()['n']
        finally:
            pg.execute(TEARDOWN)
        report = dict(executed_at=datetime.now(timezone.utc).isoformat(), records=load['records'],
                      clients=args.clients, seconds_per_cell=args.seconds, equivalence_checks=checked,
                      trigger_rollup_rows_divergent_after_writes=drift, write_leftovers=leftovers,
                      environment=dict(cpus=__import__('os').cpu_count(),
                                       postgres=pg.execute('SHOW server_version').fetchone()['server_version'],
                                       redis=rd.info('server')['redis_version']),
                      cells=cells)
    out = ROOT / args.output
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(f'Relatório salvo em {out.relative_to(ROOT)}; agregados divergentes: {drift}; resíduos: {leftovers}')


if __name__ == '__main__':
    main()
