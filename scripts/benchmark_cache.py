"""Compara os três tipos: PostgreSQL, Redis como banco e cache-aside.

Parte 1 (1 cliente, latência): para cada operação mede o PostgreSQL direto,
o Redis v2 como banco e o cache-aside em dois estados:
- acerto: a cópia já está no Redis (aquecida antes, fora do tempo medido);
- falta: o cache é invalidado antes de cada chamada (fora do tempo medido),
  então a chamada vai ao PostgreSQL e grava a cópia.
As mesmas entradas são usadas em todas as variantes e as respostas são
conferidas antes da medição.

Parte 2 (concorrência): reaproveita o método do benchmark completo
(processos separados, barreira, tempo fixo) e registra a taxa de acerto real
de cada célula. "Busca por ID (quente)" pede IDs de um conjunto de 1.000
leituras populares; "Busca por ID" percorre a massa e quase nunca repete.

Escrita: no cache-aside, grava no PostgreSQL e invalida as cópias.
"""
import argparse
import json
import statistics
import time
from datetime import datetime, timezone

from app.cache_aside import TTL_SECONDS, CacheAsideStore
from app.store import ROOT, PostgresStore, RedisStore, pg_connect, redis_connect
from scripts import benchmark_completo as bc

READS = ['Q1_id', 'Q2_historico_200', 'Q3_resumo_1_sensor', 'Q3_resumo_local', 'Q3_resumo_total',
         'Q3_resumo_janela_45min']


def timed(fn, *args):
    t = time.perf_counter_ns()
    fn(*args)
    return (time.perf_counter_ns() - t) / 1e6


def p50(values):
    return statistics.median(values)


def part_latency(ops, load, reps):
    pg = pg_connect(); pg.autocommit = True
    rd = redis_connect()
    stores = {'postgres': PostgresStore(pg), 'redis_optimized': RedisStore(rd, optimized=True)}
    cache = CacheAsideStore(PostgresStore(pg), rd)
    rows = []
    try:
        for name in READS:
            build = ops[name]
            params = [build(i) for i in range(reps)]
            # Mesma resposta nas três fontes (e no acerto do cache).
            for op in params[:5]:
                ref = bc.run_read(stores['postgres'], op)
                assert ref == bc.run_read(stores['redis_optimized'], op) == bc.run_read(cache, op) == bc.run_read(cache, op)
            result = {'operation': name}
            for variant, store in stores.items():
                for op in params:      # aquece páginas e caches internos com as mesmas entradas
                    bc.run_read(store, op)
                result[variant] = p50([timed(bc.run_read, store, op) for op in params])
            for op in params:          # aquece todas as entradas
                bc.run_read(cache, op)
            result['cache_hit'] = p50([timed(bc.run_read, cache, op) for op in params])
            misses = []
            for op in params:
                cache.clear()          # fora do tempo medido
                misses.append(timed(bc.run_read, cache, op))
            result['cache_miss'] = p50(misses)
            rows.append(result)
            print(json.dumps(result), flush=True)
        # Escrita: ciclo criar -> atualizar -> excluir, mesma sequência nas três fontes.
        write = {'operation': 'W_crud'}
        for variant, store in [('postgres', stores['postgres']), ('redis_optimized', stores['redis_optimized']),
                               ('cache_aside', cache)]:
            cycles = []
            for i in range(reps):
                c, u, d = bc.write_cycle(store, 7000 + len(write), i, load['sensors'])
                cycles.append(c + u + d)
            write[variant] = p50(cycles)
        rows.append(write)
        print(json.dumps(write), flush=True)
    finally:
        pg.close()
    return rows


def hot_point(load):
    hot = 1000
    return lambda i: ('point', (1 + (i * 7919) % hot,))


def part_concurrency(ops, load, rd, clients, seconds, warmup):
    selected = ['Q1_id', 'Q1_id_quente', 'Q2_historico_200', 'Q3_resumo_local', 'Q3_resumo_total', 'W_crud']
    cells = []
    for op_name in selected:
        variants = ['postgres', 'redis_optimized', 'cache_aside']
        if op_name == 'W_crud':
            variants = ['postgres', 'postgres_async', 'redis_optimized', 'cache_aside']
        for level, n in enumerate(clients):
            order = variants[level % len(variants):] + variants[:level % len(variants)]
            for variant in order:
                cell = bc.run_cell(variant, op_name, n, seconds, warmup, load, rd)
                cells.append(cell)
                m = next(iter(cell['latency'].values()))
                hit = cell.get('cache', {}).get('hit_rate')
                print(f"{op_name:20} {variant:16} c={n:<3} {cell['ops_per_second']:10.1f} op/s p50={m['p50_ms']:.3f} ms"
                      + (f" acerto={hit:.1%}" if hit is not None else ''), flush=True)
    return cells


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--reps', type=int, default=60)
    parser.add_argument('--clients', type=int, nargs='+', default=[1, 4, 16, 32])
    parser.add_argument('--seconds', type=float, default=3.0)
    parser.add_argument('--warmup', type=int, default=3)
    parser.add_argument('--label', default='cache_aside')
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
        latency = part_latency(ops, load, args.reps)
        cells = part_concurrency(ops, load, rd, args.clients, args.seconds, args.warmup)
        leftovers = pg.execute('SELECT count(*) AS n FROM readings WHERE id >= %s', (bc.WRITE_ID0,)).fetchone()['n']
        report = dict(label=args.label, executed_at=datetime.now(timezone.utc).isoformat(), records=load['records'],
                      sensors=load['sensors'], reps_latency=args.reps, clients=args.clients,
                      seconds_per_cell=args.seconds, cache_ttl_seconds=TTL_SECONDS,
                      write_leftovers=leftovers,
                      environment=dict(cpus=__import__('os').cpu_count(),
                                       postgres=pg.execute('SHOW server_version').fetchone()['server_version'],
                                       redis=rd.info('server')['redis_version']),
                      latency_p50_ms=latency, cells=cells,
                      method='Parte 1: P50 de chamadas sequenciais no mesmo processo, mesmas entradas; acerto com '
                             'cache aquecido e falta com o cache invalidado antes de cada chamada. Parte 2: método '
                             'do benchmark completo, cache quente entre células.')
    out = ROOT / 'results/benchmark_completo' / f'{args.label}.json'
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(f'Relatório salvo em {out.relative_to(ROOT)}; resíduos de escrita: {leftovers}')


if __name__ == '__main__':
    main()
