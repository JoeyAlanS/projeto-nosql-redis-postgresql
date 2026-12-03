"""Q1, Q2 e Q3 nos três cenários: PostgreSQL puro, Redis otimizado e PostgreSQL com Redis.

Consultas (contrato do projeto):
- Q1: busca de uma leitura por ID;
- Q2: histórico de um sensor, 200 leituras do período;
- Q3: resumo de todas as leituras do período (contagem, médias, alertas, mín./máx.).

Cenários:
- postgres: PostgreSQL puro (SQL com índices, sem Redis);
- redis_optimized: Redis como banco, layout otimizado;
- cache_aside: PostgreSQL com Redis na frente (cache-aside). Medido em dois estados:
  acerto (cópia já no Redis) e falta (cache esvaziado antes de cada chamada, fora do tempo).

Parte 1 (1 cliente): mesmas entradas nos três cenários, respostas conferidas antes de medir,
aquecimento fora do tempo, P50 e P95 por consulta.
Parte 2 (concorrência): 1, 4, 16 e 32 clientes em processos separados, tempo fixo por
medição, ordem dos cenários alternada; Q1 usa um conjunto de 1.000 leituras populares.

Uso: python -m scripts.benchmark_tres_cenarios [--reps 60] [--seconds 3]
"""
import argparse
import json
import os
import statistics
import time
from datetime import datetime, timezone

from app.cache_aside import TTL_SECONDS, CacheAsideStore
from app.store import ROOT, PostgresStore, RedisStore, pg_connect, redis_connect
from scripts import benchmark_completo as bc
from scripts.benchmark_cache import hot_point

QUERIES = [('Q1', 'Q1_id', 'Busca por ID'),
           ('Q2', 'Q2_historico_200', 'Histórico (200 leituras)'),
           ('Q3', 'Q3_resumo_total', 'Resumo de todas as leituras')]
SCENARIOS = ['postgres', 'redis_optimized', 'cache_aside']


def timed(fn, *args):
    t = time.perf_counter_ns()
    fn(*args)
    return (time.perf_counter_ns() - t) / 1e6


def stats(values):
    ordered = sorted(values)
    return {'p50_ms': statistics.median(ordered),
            'p95_ms': ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))],
            'n': len(ordered)}


def part_latency(ops, reps):
    pg = pg_connect(); pg.autocommit = True
    rd = redis_connect()
    stores = {'postgres': PostgresStore(pg), 'redis_optimized': RedisStore(rd, optimized=True)}
    cache = CacheAsideStore(PostgresStore(pg), rd)
    rows = []
    try:
        for code, key, label in QUERIES:
            params = [ops[key](i) for i in range(reps)]
            for op in params[:10]:   # mesma resposta nos três cenários (e no acerto do cache)
                ref = bc.run_read(stores['postgres'], op)
                assert ref == bc.run_read(stores['redis_optimized'], op) == bc.run_read(cache, op) == bc.run_read(cache, op), code
            row = {'query': code, 'operation': key, 'label': label}
            order = list(stores.items())
            if QUERIES.index((code, key, label)) % 2:   # ordem alternada entre consultas
                order.reverse()
            for name, store in order:
                for op in params:
                    bc.run_read(store, op)          # aquecimento
                row[name] = stats([timed(bc.run_read, store, op) for op in params])
            for op in params:
                bc.run_read(cache, op)              # aquece as cópias
            row['cache_hit'] = stats([timed(bc.run_read, cache, op) for op in params])
            misses = []
            for op in params:
                cache.clear()                       # fora do tempo medido
                misses.append(timed(bc.run_read, cache, op))
            row['cache_miss'] = stats(misses)
            row['equivalent'] = True
            rows.append(row)
            print(json.dumps({k: (v['p50_ms'] if isinstance(v, dict) else v) for k, v in row.items()}), flush=True)
    finally:
        pg.close()
    return rows


def part_concurrency(load, rd, clients, seconds, warmup):
    cells = []
    for code, key, _ in QUERIES:
        op_name = 'Q1_id_quente' if code == 'Q1' else key
        for level, n in enumerate(clients):
            order = SCENARIOS[level % 3:] + SCENARIOS[:level % 3]
            for variant in order:
                cell = bc.run_cell(variant, op_name, n, seconds, warmup, load, rd)
                cell['query'] = code
                cells.append(cell)
                m = next(iter(cell['latency'].values()))
                hit = cell.get('cache', {}).get('hit_rate')
                print(f"{code} {variant:16} c={n:<3} {cell['ops_per_second']:10.1f} op/s p50={m['p50_ms']:.3f} ms"
                      + (f" acerto={hit:.1%}" if hit is not None else ''), flush=True)
    return cells


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--reps', type=int, default=60)
    parser.add_argument('--clients', type=int, nargs='+', default=[1, 4, 16, 32])
    parser.add_argument('--seconds', type=float, default=3.0)
    parser.add_argument('--warmup', type=int, default=3)
    parser.add_argument('--label', default='tres_cenarios')
    args = parser.parse_args()
    load = json.loads((ROOT / 'results/load.json').read_text())
    with pg_connect() as pg, redis_connect() as rd:
        pg.autocommit = True
        assert pg.execute('SELECT count(*) AS n FROM readings').fetchone()['n'] == load['records']
        assert RedisStore(rd).optimized, 'Execute make otimizar-redis antes'
        ops = bc.build_operations(load, PostgresStore(pg))
        ops['Q1_id_quente'] = hot_point(load)
        bc.OPS_CACHE.update(ops)
        pg.execute('CHECKPOINT')
        latency = part_latency(ops, args.reps)
        cells = part_concurrency(load, rd, args.clients, args.seconds, args.warmup)
        report = dict(label=args.label, executed_at=datetime.now(timezone.utc).isoformat(),
                      records=load['records'], sensors=load['sensors'], reps_latency=args.reps,
                      clients=args.clients, seconds_per_cell=args.seconds, cache_ttl_seconds=TTL_SECONDS,
                      environment=dict(cpus=os.cpu_count(),
                                       postgres=pg.execute('SHOW server_version').fetchone()['server_version'],
                                       redis=rd.info('server')['redis_version']),
                      queries={c: l for c, _, l in QUERIES}, latency=latency, cells=cells)
    out = ROOT / 'results' / 'tres_cenarios' / f'{args.label}_{load["records"] // 1_000_000}M.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n')
    print(out)


if __name__ == '__main__':
    main()
