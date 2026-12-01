"""Tabelas Markdown a partir dos relatórios de scripts.benchmark_completo.

Uso: python -m scripts.compare_benchmark_completo antes.json depois.json [...]
Mostra, por operação e nível de concorrência, P50/P95/P99 e op/s de cada
variante, e a razão PostgreSQL/Redis (>1 significa Redis mais rápido).
"""
import json
import sys
from pathlib import Path


def fmt(x, digits=3):
    return '—' if x is None else f'{x:,.{digits}f}'


def table(report):
    cells = report['cells']
    ops = list(dict.fromkeys(c['operation'] for c in cells))
    lines = [f"### {report['label']} — {report['records']:,} leituras ({report['environment']['postgres']} / Redis {report['environment']['redis']})", '',
             '| Operação | Clientes | Variante | Média | P50 | P95 | P99 | op/s | CPU servidor ms/op |',
             '|---|---:|---|---:|---:|---:|---:|---:|---:|']
    for op in ops:
        for clients in report['clients']:
            for c in sorted((c for c in cells if c['operation'] == op and c['clients'] == clients), key=lambda c: c['variant']):
                m = c['latency'].get('read') or c['latency'].get('create')
                if op == 'W_crud':
                    m = {k: sum(c['latency'][g][k] for g in ('create', 'update', 'delete')) for k in ('mean_ms', 'p50_ms', 'p95_ms', 'p99_ms')}
                lines.append(f"| {op} | {clients} | {c['variant']} | {fmt(m['mean_ms'])} | {fmt(m['p50_ms'])} | {fmt(m['p95_ms'])} | "
                             f"{fmt(m['p99_ms'])} | {fmt(c['ops_per_second'], 1)} | {fmt(c.get('server_cpu_ms_per_op'))} |")
    mem = report['memory']
    lines += ['', f"Memória: Redis used_memory {mem['redis_used_memory_bytes']/2**20:,.1f} MiB (RSS {mem['redis_rss_bytes']/2**20:,.1f} MiB); "
              f"PostgreSQL banco {mem['postgres_database_bytes']/2**20:,.1f} MiB em disco, shared_buffers {mem['postgres_shared_buffers']}, "
              f"RSS visível {fmt((mem.get('postgres_rss_bytes_visible') or 0)/2**20, 1)} MiB.", '']
    return '\n'.join(lines)


def ratios(report):
    """Razão de P50 e de op/s entre PostgreSQL bruto e Redis."""
    redis = report['redis_strategy']
    out = {}
    for c in report['cells']:
        out.setdefault((c['operation'], c['clients']), {})[c['variant']] = c
    lines = ['| Operação | Clientes | P50 PG/Redis | op/s Redis/PG | Vencedor (P50) |', '|---|---:|---:|---:|---|']
    for (op, clients), v in out.items():
        if 'postgres' not in v or redis not in v:
            continue
        key = 'read' if 'read' in v['postgres']['latency'] else 'create'
        p = v['postgres']['latency'][key]['p50_ms']; r = v[redis]['latency'][key]['p50_ms']
        thr = v[redis]['ops_per_second'] / v['postgres']['ops_per_second']
        lines.append(f"| {op} | {clients} | {p/r:.2f}× | {thr:.2f}× | {'Redis' if r < p else 'PostgreSQL'} |")
    return '\n'.join(lines)


def main():
    for path in sys.argv[1:]:
        report = json.loads(Path(path).read_text())
        print(table(report))
        print(ratios(report))
        print()


if __name__ == '__main__':
    main()
