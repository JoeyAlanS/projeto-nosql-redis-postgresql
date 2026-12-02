"""Gráficos da comparação entre os três tipos (scripts.benchmark_cache).

Uso: python -m scripts.plot_cache_aside [--report results/benchmark_completo/cache_aside_5M.json]

Gera em results/benchmark_completo/graficos/, no formato da área de gráfico
dos slides (1760 × 650, fundo transparente):
  tres_tipos.png         P50 com 1 cliente: PostgreSQL, Redis como banco,
                         cache-aside com acerto e com falta (escala log)
  tres_tipos_escala.png  operações/s com 1, 4, 16 e 32 clientes e a taxa de
                         acerto real do cache em cada nível

Todos os números vêm do JSON gerado pelo benchmark; nada é digitado à mão.
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator, NullLocator

from scripts.plot_benchmark_completo import DPI, FIGSIZE, MUTED, PG, RD, br, ms

CA, CA_MISS = '#6E4FA3', '#C9BBE3'
ROOT = Path(__file__).resolve().parents[1]
NAMES = {'Q1_id': 'Busca por ID', 'Q2_historico_200': 'Histórico (200)', 'Q3_resumo_1_sensor': 'Resumo de\n1 sensor',
         'Q3_resumo_local': 'Resumo de\num local', 'Q3_resumo_total': 'Resumo de tudo',
         'Q3_resumo_janela_45min': 'Janela de\n45 min', 'W_crud': 'Escrita\n(ciclo)'}


def legend(fig, labels, colors, hatches=None):
    hatches = hatches or [None] * len(labels)
    handles = [plt.Rectangle((0, 0), 1, 1, facecolor=c, hatch=h, edgecolor='white' if h else c, linewidth=0)
               for c, h in zip(colors, hatches)]
    fig.legend(handles, labels, loc='upper right', ncol=len(labels), frameon=False, fontsize=15,
               handlelength=1.1, handleheight=1.1, bbox_to_anchor=(0.995, 1.0))


def tres_tipos(report, out):
    rows = report['latency_p50_ms']
    groups = [NAMES[r['operation']] for r in rows]
    series = [('PostgreSQL', PG, None, [r['postgres'] for r in rows]),
              ('Redis (banco)', RD, None, [r['redis_optimized'] for r in rows]),
              ('Cache-aside: acerto', CA, None, [r.get('cache_hit', r.get('cache_aside')) for r in rows]),
              ('Cache-aside: falta', CA_MISS, '//', [r.get('cache_miss') for r in rows])]
    fig, ax = plt.subplots(figsize=FIGSIZE, dpi=DPI)
    width = 0.2
    for i, (_, color, hatch, values) in enumerate(series):
        for g, v in enumerate(values):
            if v is None:
                continue
            # A escrita do cache-aside não tem acerto nem falta: o grupo tem três barras, centralizadas.
            offset = (i - 1.5) * width if series[3][3][g] is not None else (i - 1) * width
            ax.bar(g + offset, v, width * 0.92, color=color, hatch=hatch, edgecolor='white' if hatch else color,
                   linewidth=0)
            ax.annotate(ms(v), (g + offset, v), ha='center', va='bottom', xytext=(0, 3), textcoords='offset points',
                        fontsize=10.5, fontweight='bold', color=MUTED if color == CA_MISS else color)
    ax.set_yscale('log')
    ax.set_ylim(0.03, 4000)
    ax.yaxis.set_major_locator(FixedLocator([0.1, 1, 10, 100, 1000]))
    ax.yaxis.set_minor_locator(NullLocator())
    ax.set_yticklabels(['0,1', '1', '10', '100', '1.000'])
    ax.set_ylabel('Mediana P50 (ms, escala log)')
    ax.set_xticks(range(len(groups)), groups)
    ax.tick_params(axis='x', length=0, labelsize=15)
    ax.tick_params(axis='y', length=0)
    legend(fig, [s[0] for s in series], [s[1] for s in series], [s[2] for s in series])
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(out / 'tres_tipos.png')
    plt.close(fig)


def tres_tipos_escala(report, out):
    cells = {(c['operation'], c['clients'], c['variant']): c for c in report['cells']}
    clients = report['clients']
    panels = [('Q1_id_quente', 'Busca por ID (1.000 populares)', 'mil operações/s', 1e-3),
              ('Q3_resumo_local', 'Resumo de um local', 'operações/s', 1),
              ('Q3_resumo_total', 'Resumo de tudo', 'operações/s', 1),
              ('W_crud', 'Escrita (ciclo)', 'mil ciclos/s', 1e-3)]
    variants = [('postgres', 'PostgreSQL', PG), ('redis_optimized', 'Redis (banco)', RD),
                ('cache_aside', 'Cache-aside', CA)]
    fig, axes = plt.subplots(1, 4, figsize=FIGSIZE, dpi=DPI)
    for ax, (op, title, unit, k) in zip(axes, panels):
        n = len(variants)
        width = 0.8 / n
        peak = max(cells[(op, c, v)]['ops_per_second'] * k for c in clients for v, _, _ in variants)
        for i, (v, _, color) in enumerate(variants):
            xs = [j + (i - (n - 1) / 2) * width for j in range(len(clients))]
            vals = [cells[(op, c, v)]['ops_per_second'] * k for c in clients]
            ax.bar(xs, vals, width * 0.9, color=color)
            for x, val in zip(xs, vals):
                text = br(val, 1) if val < 10 else br(val, 0)
                ax.annotate(text, (x, val), ha='center', va='bottom', xytext=(0, 2), textcoords='offset points',
                            fontsize=10.5, fontweight='bold', color=color, rotation=90 if peak > 0 else 0)
        hits = [cells[(op, c, 'cache_aside')].get('cache', {}).get('hit_rate') for c in clients]
        if op == 'W_crud':
            unit += ' · cache = PostgreSQL + invalidação'
        elif all(h is not None for h in hits):
            lo, hi = min(hits) * 100, max(hits) * 100
            unit += f' · acerto do cache {br(lo, 0)}%' + (f'–{br(hi, 0)}%' if round(hi) != round(lo) else '')
        ax.set_xticks(range(len(clients)), [str(c) for c in clients])
        ax.tick_params(axis='x', length=0, labelsize=14)
        ax.tick_params(axis='y', length=0)
        ax.set_yticklabels([])
        ax.set_ylim(0, peak * 1.3)
        ax.set_title(title, fontsize=16)
        ax.text(0, 1.015, unit, transform=ax.transAxes, fontsize=12, color=MUTED, va='bottom')
    fig.text(0.5, 0.01, 'Clientes simultâneos', ha='center', fontsize=14)
    legend(fig, [v[1] for v in variants], [v[2] for v in variants])
    fig.tight_layout(rect=(0, 0.03, 1, 0.92), w_pad=2.5)
    fig.savefig(out / 'tres_tipos_escala.png')
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--report', default='results/benchmark_completo/cache_aside_5M.json')
    args = parser.parse_args()
    report = json.loads((ROOT / args.report).read_text())
    out = ROOT / 'results/benchmark_completo/graficos'
    out.mkdir(parents=True, exist_ok=True)
    tres_tipos(report, out)
    tres_tipos_escala(report, out)
    print(f'Gráficos salvos em {out.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
