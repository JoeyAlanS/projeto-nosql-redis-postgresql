"""Benchmark abrangente e imparcial: leituras, escritas e concorrência.

Regras aplicadas igualmente às duas tecnologias:
- mesma massa (conferida pelo manifesto de carga), mesmos parâmetros e mesma
  sequência determinística de entradas por operação;
- cada cliente é um PROCESSO separado (sem GIL compartilhado), com conexão
  própria aberta antes da barreira de início; conexão fora do tempo medido;
- aquecimento idêntico por célula; ordem das variantes rotacionada a cada
  nível de concorrência;
- cada célula roda pelo mesmo tempo fixo (carga fechada, sem think time);
- respostas de leitura comparadas campo a campo antes das medições;
- escritas usam IDs/instantes exclusivos fora da massa e são removidas no
  próprio ciclo (create -> update -> delete), conferindo que nada sobrou.

Métricas: média, P50, P95, P99, máximo, operações/s, CPU do servidor por
operação (quando os processos do servidor são visíveis em /proc ou, no Redis,
via INFO cpu) e memória ocupada por cada banco.

Variante ``cache_aside``: PostgreSQL como fonte e Redis como cache na frente
(app/cache_aside.py). Cada célula informa acertos e faltas do cache; o cache
fica quente entre as células, como numa aplicação em uso.
"""
import argparse
import json
import multiprocessing as mp
import os
import platform
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from app.store import ROOT, PostgresStore, RedisStore, pg_connect, redis_connect

WRITE_ID0 = 8_000_000_000_000
WRITE_TS0 = 2_000_000_000
TICKS = os.sysconf('SC_CLK_TCK')


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    k = (len(values) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


# ---------------------------------------------------------------- variantes
def open_store(variant):
    """Abre conexão e store da variante (fora do tempo medido)."""
    if variant == 'cache_aside':
        from app.cache_aside import CacheAsideStore
        conn = pg_connect()
        conn.autocommit = True  # o COMMIT acontece antes da invalidação
        return conn, CacheAsideStore(PostgresStore(conn), redis_connect())
    if variant.startswith('postgres'):
        conn = pg_connect()
        conn.autocommit = True  # cada escrita é uma transação própria, como na API
        if variant == 'postgres_async':
            # Controle de durabilidade equivalente ao AOF everysec do Redis.
            conn.execute('SET synchronous_commit TO off')
        if variant == 'postgres_materialized':
            from app.postgres_rollup import PostgresRollupStore
            return conn, PostgresRollupStore(conn)
        return conn, PostgresStore(conn)
    conn = redis_connect()
    return conn, RedisStore(conn, optimized=(variant == 'redis_optimized'))


# --------------------------------------------------------------- operações
def build_operations(load, pg_store):
    start, end = load['start'], load['end']
    sensors, records = load['sensors'], load['records']
    all_ids = pg_store.sensor_ids()
    location_ids = pg_store.sensor_ids('Laboratório')
    window_end = min(end, start + 2700)  # 00:00-00:45: 10 leituras por sensor

    def point(i):
        return ('point', (1 + (i * 7919) % records,))

    def history(i):
        return ('history', (1 + (i * 37) % sensors, start, end, 200))

    return {
        'Q1_id': point,
        'Q2_historico_200': history,
        'Q3_resumo_total': lambda i: ('summary', (all_ids, start, end)),
        'Q3_resumo_janela_45min': lambda i: ('summary', (all_ids, start, window_end)),
        'Q3_resumo_local': lambda i: ('summary', (location_ids, start, end)),
        'Q3_resumo_1_sensor': lambda i: ('summary', ([1 + (i * 37) % sensors], start, end)),
    }


def run_read(store, op):
    method, args = op
    return getattr(store, method)(*args)


def write_cycle(store, worker, i, sensors):
    seq = worker * 10_000_000 + i
    rid = WRITE_ID0 + seq
    row = dict(id=rid, sensor_id=1 + seq % sensors, ts=WRITE_TS0 + seq,
               temperature_centi=2000 + seq % 1500, humidity_centi=4000 + seq % 3000)
    t0 = time.perf_counter_ns()
    store.create(row)
    t1 = time.perf_counter_ns()
    store.update(rid, dict(row, temperature_centi=row['temperature_centi'] + 1))
    t2 = time.perf_counter_ns()
    store.delete(rid)
    t3 = time.perf_counter_ns()
    return (t1 - t0) / 1e6, (t2 - t1) / 1e6, (t3 - t2) / 1e6


# ------------------------------------------------------------ processo cliente
def backend_cpu(conn, variant):
    """CPU do processo servidor desta conexão PostgreSQL (se visível em /proc)."""
    if not (variant.startswith('postgres') or variant == 'cache_aside'):
        return None
    try:
        return cpu_seconds([conn.info.backend_pid]) if Path(f'/proc/{conn.info.backend_pid}').exists() else None
    except Exception:
        return None


def worker_main(variant, op_name, worker, seconds, warmup, barrier, queue, load):
    conn, store = open_store(variant)
    try:
        samples = {}
        if op_name == 'W_crud':
            sensors = load['sensors']
            for i in range(warmup):
                write_cycle(store, worker + 1000, i, sensors)
            cpu0 = backend_cpu(conn, variant)
            if hasattr(store, 'hits'):
                store.hits = store.misses = 0  # o aquecimento não entra na taxa de acerto
            barrier.wait()
            deadline = time.perf_counter() + seconds
            i = 0
            c, u, d = [], [], []
            while True:
                a, b, e = write_cycle(store, worker, i, sensors)
                c.append(a); u.append(b); d.append(e)
                i += 1
                if time.perf_counter() >= deadline:
                    break
            samples = {'create': c, 'update': u, 'delete': d}
            ops = i
        else:
            ops_builder = OPS_CACHE[op_name]
            for i in range(warmup):
                run_read(store, ops_builder(i))
            cpu0 = backend_cpu(conn, variant)
            if hasattr(store, 'hits'):
                store.hits = store.misses = 0  # o aquecimento não entra na taxa de acerto
            barrier.wait()
            deadline = time.perf_counter() + seconds
            lat = []
            i = worker * 1_000_003
            n = 0
            while True:
                op = ops_builder(i)
                t = time.perf_counter_ns()
                run_read(store, op)
                lat.append((time.perf_counter_ns() - t) / 1e6)
                i += 1; n += 1
                if time.perf_counter() >= deadline:
                    break
            samples = {'read': lat}
            ops = n
        finished = time.perf_counter()
        cpu1 = backend_cpu(conn, variant)
        cpu = cpu1 - cpu0 if cpu0 is not None and cpu1 is not None else None
        stats = store.stats() if hasattr(store, 'stats') else None  # acertos/faltas do cache
        queue.put((worker, ops, samples, finished, cpu, stats))
    finally:
        conn.close()


OPS_CACHE = {}


# --------------------------------------------------------------- CPU/memória
def server_pids():
    found = {'postgres': [], 'redis': []}
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            comm = (p / 'comm').read_text().strip()
        except OSError:
            continue
        if comm.startswith('postgres'):
            found['postgres'].append(int(p.name))
        elif comm.startswith('redis-server'):
            found['redis'].append(int(p.name))
    return found


def cpu_seconds(pids):
    total = 0.0
    for pid in pids:
        try:
            fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
            total += (int(fields[11]) + int(fields[12])) / TICKS
        except (OSError, IndexError):
            continue
    return total


def rss_bytes(pids):
    total = 0
    for pid in pids:
        try:
            for line in Path(f'/proc/{pid}/status').read_text().splitlines():
                if line.startswith('VmRSS:'):
                    total += int(line.split()[1]) * 1024
        except OSError:
            continue
    return total


def redis_cpu(rd):
    info = rd.info('cpu')
    return info['used_cpu_sys'] + info['used_cpu_user']


# -------------------------------------------------------------------- célula
def run_cell(variant, op_name, clients, seconds, warmup, load, rd):
    ctx = mp.get_context('fork')
    barrier = ctx.Barrier(clients + 1)
    queue = ctx.Queue()
    procs = [ctx.Process(target=worker_main, args=(variant, op_name, w, seconds, warmup, barrier, queue, load))
             for w in range(clients)]
    for p in procs:
        p.start()
    barrier.wait(timeout=300)
    family = 'postgres' if variant.startswith('postgres') else 'redis' if variant.startswith('redis') else 'cache'
    rcpu0 = redis_cpu(rd) if family in ('redis', 'cache') else None
    started = time.perf_counter()
    results = [queue.get(timeout=seconds + 600) for _ in procs]
    finished = max(r[3] for r in results)
    rcpu1 = redis_cpu(rd) if family in ('redis', 'cache') else None
    for p in procs:
        p.join()
        if p.exitcode != 0:
            raise RuntimeError(f'Cliente falhou: {variant} {op_name}')
    wall = finished - started
    ops = sum(r[1] for r in results)
    groups = {}
    for result in results:
        for k, v in result[2].items():
            groups.setdefault(k, []).extend(v)
    metrics = {}
    for k, v in groups.items():
        metrics[k] = dict(samples=len(v), mean_ms=statistics.fmean(v), p50_ms=percentile(v, .50),
                          p95_ms=percentile(v, .95), p99_ms=percentile(v, .99), max_ms=max(v))
    cell = dict(variant=variant, operation=op_name, clients=clients, seconds=wall, operations=ops,
                ops_per_second=ops / wall, latency=metrics)
    parts = [r[4] for r in results]
    pg_used = sum(parts) if all(x is not None for x in parts) else None  # backends das conexões medidas
    if family == 'redis':
        used = rcpu1 - rcpu0  # INFO cpu: processo Redis inteiro (inclui threads de fundo)
    elif family == 'cache':
        used = (rcpu1 - rcpu0) + pg_used if pg_used is not None else None  # Redis + backends PostgreSQL
    else:
        used = pg_used
    stats = [r[5] for r in results if r[5]]
    if stats:
        hits, misses = sum(x['hits'] for x in stats), sum(x['misses'] for x in stats)
        cell['cache'] = dict(hits=hits, misses=misses, hit_rate=hits / max(hits + misses, 1))
    if used is not None:
        cell['server_cpu_seconds'] = used
        cell['server_cpu_ms_per_op'] = used * 1000 / max(ops, 1)
        cell['server_cpu_cores_busy'] = used / wall
    return cell


def check_equivalence(load, ops, variants_by_op):
    """Mesmo parâmetro -> mesma resposta em todas as variantes avaliadas."""
    opened = {}
    try:
        checked = 0
        for op_name, builder in ops.items():
            for i in (0, 1, 2, 999, 123_457):
                op = builder(i)
                values = []
                for variant in variants_by_op[op_name]:
                    if variant not in opened:
                        opened[variant] = open_store(variant)
                    values.append(run_read(opened[variant][1], op))
                if any(v != values[0] for v in values[1:]):
                    raise AssertionError(f'Resultados divergentes em {op_name} ({i})')
                checked += 1
        return checked
    finally:
        for conn, _ in opened.values():
            conn.close()


def memory_report(pg, rd):
    pids = server_pids()
    info = rd.info('memory')
    sizes = pg.execute("""SELECT pg_database_size(current_database()) AS database,
        pg_total_relation_size('readings') AS readings,
        COALESCE(pg_total_relation_size(to_regclass('readings_daily_experiment')),0) AS rollup""").fetchone()
    return {'redis_used_memory_bytes': info['used_memory'], 'redis_used_memory_dataset_bytes': info.get('used_memory_dataset'),
            'redis_rss_bytes': info['used_memory_rss'],
            'postgres_database_bytes': sizes['database'], 'postgres_readings_bytes': sizes['readings'],
            'postgres_rollup_bytes': sizes['rollup'],
            'postgres_shared_buffers': pg.execute('SHOW shared_buffers').fetchone()['shared_buffers'],
            'postgres_rss_bytes_visible': rss_bytes(pids['postgres']) or None}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--clients', type=int, nargs='+', default=[1, 4, 16, 32])
    parser.add_argument('--seconds', type=float, default=3.0, help='Duração medida de cada célula')
    parser.add_argument('--warmup', type=int, default=5, help='Operações de aquecimento por cliente')
    parser.add_argument('--operations', nargs='*', default=None)
    parser.add_argument('--label', default='execucao')
    parser.add_argument('--output', default='results/benchmark_completo')
    args = parser.parse_args()
    load = json.loads((ROOT / 'results/load.json').read_text())
    out = ROOT / args.output
    out.mkdir(parents=True, exist_ok=True)
    with pg_connect() as pg, redis_connect() as rd:
        pg.autocommit = True
        assert pg.execute('SELECT count(*) AS n FROM readings').fetchone()['n'] == load['records'], 'Massa SQL difere do manifesto'
        from app.postgres_rollup import prepare
        prepare(pg)  # view de controle atualizada fora do tempo medido
        ops = build_operations(load, PostgresStore(pg))
        pg.execute('CHECKPOINT')  # mesmo ponto de partida de WAL para todas as execuções
        OPS_CACHE.update(ops)
        redis_opt = RedisStore(rd).optimized
        redis_variant = 'redis_optimized' if redis_opt else 'redis_baseline'
        variants_by_op = {name: ['postgres', redis_variant, 'cache_aside'] for name in ops}
        for name in ('Q3_resumo_total', 'Q3_resumo_janela_45min', 'Q3_resumo_local', 'Q3_resumo_1_sensor'):
            variants_by_op[name].append('postgres_materialized')
        checked = check_equivalence(load, ops, variants_by_op)
        variants_by_op['W_crud'] = ['postgres', 'postgres_async', redis_variant, 'cache_aside']
        selected = args.operations or list(variants_by_op)
        cells = []
        for op_name in selected:
            for level, clients in enumerate(args.clients):
                variants = variants_by_op[op_name]
                order = variants[level % len(variants):] + variants[:level % len(variants)]
                for variant in order:
                    cell = run_cell(variant, op_name, clients, args.seconds, args.warmup, load, rd)
                    cells.append(cell)
                    main_metric = next(iter(cell['latency'].values()))
                    print(f"{op_name:24} {variant:22} c={clients:<3} {cell['ops_per_second']:10.1f} op/s "
                          f"p50={main_metric['p50_ms']:.3f} p95={main_metric['p95_ms']:.3f} p99={main_metric['p99_ms']:.3f} ms",
                          flush=True)
        leftovers_pg = pg.execute('SELECT count(*) AS n FROM readings WHERE id >= %s', (WRITE_ID0,)).fetchone()['n']
        # IDs de escrita têm 13 dígitos começando por 80; a massa nunca chega a isso.
        leftovers_rd = sum(1 for _ in rd.scan_iter('iot:reading:80' + '?' * 11, count=10000))
        assert pg.execute('SELECT count(*) AS n FROM readings').fetchone()['n'] == load['records'], 'Escritas deixaram resíduos'
        report = dict(label=args.label, executed_at=datetime.now(timezone.utc).isoformat(), records=load['records'],
                      sensors=load['sensors'], dataset_sha256=load['csv_sha256'], seconds_per_cell=args.seconds,
                      warmup_per_client=args.warmup, clients=args.clients, equivalence_checks=checked,
                      write_leftovers=dict(postgres=leftovers_pg, redis=leftovers_rd),
                      redis_strategy=redis_variant,
                      environment=dict(platform=platform.platform(), cpus=os.cpu_count(), python=platform.python_version(),
                                       postgres=pg.execute('SHOW server_version').fetchone()['server_version'],
                                       redis=rd.info('server')['redis_version'],
                                       redis_appendfsync=rd.config_get('appendfsync')['appendfsync'],
                                       postgres_synchronous_commit=pg.execute('SHOW synchronous_commit').fetchone()['synchronous_commit']),
                      memory=memory_report(pg, rd), cells=cells,
                      method=('Clientes em processos separados, carga fechada sem think time, tempo fixo por célula, '
                              'ordem de variantes rotacionada por nível, respostas conferidas antes da medição. '
                              'Latência medida no cliente (execução + rede + desserialização), sem HTTP.'))
        path = out / f'{args.label}.json'
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
        print(f'Relatório salvo em {path.relative_to(ROOT)}; resíduos de escrita: {report["write_leftovers"]}')


if __name__ == '__main__':
    main()
