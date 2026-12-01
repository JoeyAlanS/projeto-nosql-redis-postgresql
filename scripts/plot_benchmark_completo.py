"""Gráficos dos relatórios de scripts.benchmark_completo (revisão 01/12/2026).

Uso: python -m scripts.plot_benchmark_completo [--dir results/benchmark_completo]

Gera em <dir>/graficos/, no formato da área de gráfico dos slides (1760 × 650,
fundo transparente):
  consultas_1M_5M.png       P50 com 1 cliente: ID, histórico, resumo de tudo e janela de 45 min
  quem_vence.png            quantas vezes o banco mais rápido supera o outro (P50, 1M e 5M)
  escalabilidade_1M.png     operações/s com 1, 4, 16 e 32 clientes (histórico, resumo, escrita)
  http_pool.png             respostas/s via HTTP antes e depois do pool de conexões

Todos os números vêm dos JSON gerados pelos benchmarks; nada é digitado à mão.
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

PG, RD, GRID, INK, MUTED = '#2F62A8', '#D55C46', '#E6EAF0', '#222222', '#555555'
FIGSIZE, DPI = (17.6, 6.5), 150
plt.rcParams.update({'font.family': ['Inter', 'Roboto', 'DejaVu Sans'], 'font.size': 15, 'axes.spines.top': False,
                     'axes.spines.right': False, 'axes.spines.left': False,
                     'axes.titlesize': 19, 'axes.titleweight': 'bold', 'axes.titlelocation': 'left',
                     'axes.titlepad': 26, 'axes.edgecolor': '#9AA4B2', 'axes.grid': True,
                     'axes.grid.axis': 'y', 'grid.color': GRID, 'grid.linewidth': 1,
                     'axes.axisbelow': True, 'text.color': INK, 'axes.labelcolor': INK,
                     'xtick.color': INK, 'ytick.color': MUTED, 'savefig.transparent': True})


def load(directory, name):
    return json.loads((directory / name).read_text())


def cells(report):
    out = {}
    for c in report['cells']:
        lat = c['latency']
        p50 = lat['read']['p50_ms'] if 'read' in lat else sum(lat[g]['p50_ms'] for g in ('create', 'update', 'delete'))
        out[(c['operation'], c['clients'], c['variant'])] = dict(p50=p50, ops=c['ops_per_second'])
    return out


def br(v, d):
    return f'{v:,.{d}f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def ms(v):
    return br(v, 3 if v < 1 else 2 if v < 10 else 1)


def subtitle(ax, text):
    ax.text(0, 1.015, text, transform=ax.transAxes, fontsize=13, color=MUTED, va='bottom')


def legend(fig, labels=('PostgreSQL', 'Redis'), colors=(PG, RD)):
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in colors]
    fig.legend(handles, labels, loc='upper right', ncol=len(labels), frameon=False, fontsize=15,
               handlelength=1.1, handleheight=1.1, bbox_to_anchor=(0.995, 1.0))


def grouped(ax, groups, series, fmt, ymax=None):
    """series: [(label, color, values)]; rótulo do valor sobre cada barra."""
    n = len(series)
    width = 0.8 / n
    for i, (_, color, values) in enumerate(series):
        xs = [g + (i - (n - 1) / 2) * width for g in range(len(groups))]
        bars = ax.bar(xs, values, width * 0.9, color=color)
        for b, v in zip(bars, values):
            ax.annotate(fmt(v), (b.get_x() + b.get_width() / 2, b.get_height()), ha='center', va='bottom',
                        xytext=(0, 3), textcoords='offset points', fontsize=13, fontweight='bold', color=color)
    ax.set_xticks(range(len(groups)), groups)
    ax.tick_params(axis='x', length=0, labelsize=15)
    ax.tick_params(axis='y', length=0)
    ax.set_ylim(0, (ymax or max(max(v) for _, _, v in series)) * 1.15)


def consultas(d, out):
    r = {s: cells(load(d, f'depois_{s}.json')) for s in ('1M', '5M')}
    groups = ['1 milhão', '5 milhões']
    panels = [('Q1_id', 'postgres', 'Leitura por ID', None),
              ('Q2_historico_200', 'postgres', 'Histórico (200)', None),
              ('Q3_resumo_total', 'postgres_materialized', 'Resumo de tudo', 'SQL pré-agregado'),
              ('Q3_resumo_janela_45min', 'postgres', 'Janela de 45 min', None)]
    fig, axes = plt.subplots(1, 4, figsize=FIGSIZE, dpi=DPI)
    for ax, (op, pg, title, note) in zip(axes, panels):
        grouped(ax, groups, [('PostgreSQL', PG, [r[s][(op, 1, pg)]['p50'] for s in r]),
                             ('Redis', RD, [r[s][(op, 1, 'redis_optimized')]['p50'] for s in r])], ms)
        ax.set_title(title)
        if note:
            subtitle(ax, note)
        ax.set_yticklabels([])
    axes[0].set_ylabel('Mediana P50 (ms) · escala própria')
    legend(fig)
    fig.tight_layout(rect=(0, 0, 1, 0.93), w_pad=3)
    fig.savefig(out / 'consultas_1M_5M.png')
    plt.close(fig)


def quem_vence(d, out):
    names = [('Q1_id', 'Leitura por ID'), ('Q2_historico_200', 'Histórico (200)'),
             ('Q3_resumo_total', 'Resumo de tudo'), ('Q3_resumo_local', 'Resumo por local'),
             ('Q3_resumo_1_sensor', 'Resumo de 1 sensor'), ('Q3_resumo_janela_45min', 'Janela de 45 min'),
             ('W_crud', 'Escrita')]
    fig, axes = plt.subplots(1, 2, figsize=FIGSIZE, dpi=DPI, sharey=True)
    for ax, scale, title in zip(axes, ('1M', '5M'), ('1 milhão de leituras', '5 milhões de leituras')):
        r = cells(load(d, f'depois_{scale}.json'))
        ys = list(range(len(names)))[::-1]
        for y, (op, _) in zip(ys, names):
            ref = 'postgres_materialized' if op in ('Q3_resumo_total', 'Q3_resumo_local', 'Q3_resumo_1_sensor') else \
                'postgres_async' if op == 'W_crud' else 'postgres'
            pg, rd = r[(op, 1, ref)]['p50'], r[(op, 1, 'redis_optimized')]['p50']
            factor = max(pg, rd) / min(pg, rd)
            sign, color = (1, RD) if pg >= rd else (-1, PG)
            length = max(factor - 1, 0.03) * sign
            ax.barh(y, length, height=0.58, color=color)
            ax.annotate(f'{br(factor, 1)}×', (length, y), xytext=(8 * sign, 0), textcoords='offset points',
                        ha='left' if sign > 0 else 'right', va='center', fontsize=15, fontweight='bold', color=color)
        ax.axvline(0, color='#333', linewidth=2)
        ax.set_xlim(-3.4, 1.6)
        ax.set_xticks([])
        ax.grid(False)
        ax.set_yticks(ys, [n for _, n in names], fontsize=15)
        ax.tick_params(axis='y', length=0, colors=INK)
        ax.set_title(title, loc='center')
        ax.text(0.5, 1.015, '← PostgreSQL mais rápido   ·   Redis mais rápido →', transform=ax.transAxes,
                ha='center', va='bottom', fontsize=13, color=MUTED)
    fig.tight_layout(w_pad=4)
    fig.savefig(out / 'quem_vence.png')
    plt.close(fig)


def escalabilidade(d, out):
    r = cells(load(d, 'depois_1M.json'))
    levels = [1, 4, 16, 32]
    specs = [('Q2_historico_200', 'postgres', 'Histórico (200)', 'mil operações/s', 1000),
             ('Q3_resumo_total', 'postgres_materialized', 'Resumo de tudo', 'operações/s · SQL pré-agregado', 1),
             ('W_crud', 'postgres_async', 'Escrita', 'mil operações/s · SQL commit assíncrono', 1000)]
    fig, axes = plt.subplots(1, 3, figsize=FIGSIZE, dpi=DPI)
    for ax, (op, pg, title, note, div) in zip(axes, specs):
        fmt = (lambda v: br(v, 1)) if div > 1 else (lambda v: br(v, 0))
        grouped(ax, [str(c) for c in levels],
                [('PostgreSQL', PG, [r[(op, c, pg)]['ops'] / div for c in levels]),
                 ('Redis', RD, [r[(op, c, 'redis_optimized')]['ops'] / div for c in levels])], fmt)
        ax.set_title(title)
        subtitle(ax, note)
        ax.set_yticklabels([])
        ax.set_xlabel('Clientes simultâneos', fontsize=14)
    legend(fig)
    fig.tight_layout(rect=(0, 0, 1, 0.93), w_pad=3)
    fig.savefig(out / 'escalabilidade_1M.png')
    plt.close(fig)


def http_pool(d, out):
    fig, axes = plt.subplots(1, 2, figsize=FIGSIZE, dpi=DPI, sharey=True)
    data = {}
    for name in ('http_concorrente_antes_1M.json', 'http_concorrente_depois_1M.json'):
        m = load(d, name)['metrics']
        data[name] = {s: dict(sorted((x['concurrency'], x['requests_per_second']) for x in m if x['source'] == s))
                      for s in ('postgres', 'redis')}
    ymax = max(v for run in data.values() for s in run.values() for v in s.values())
    for ax, (name, title) in zip(axes, (('http_concorrente_antes_1M.json', 'Antes: conexão nova por pedido'),
                                        ('http_concorrente_depois_1M.json', 'Depois: pool nos dois bancos'))):
        run = data[name]
        levels = sorted(run['postgres'])
        grouped(ax, [str(c) for c in levels], [('PostgreSQL', PG, [run['postgres'][c] for c in levels]),
                                               ('Redis', RD, [run['redis'][c] for c in levels])],
                lambda v: br(v, 0), ymax=ymax)
        ax.set_title(title)
        subtitle(ax, 'respostas corretas por segundo · mesma escala nos dois painéis')
        ax.set_xlabel('Clientes simultâneos', fontsize=14)
        ax.tick_params(axis='y', labelleft=False)
    legend(fig)
    fig.tight_layout(rect=(0, 0, 1, 0.93), w_pad=4)
    fig.savefig(out / 'http_pool.png')
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dir', default='results/benchmark_completo')
    d = Path(parser.parse_args().dir)
    out = d / 'graficos'
    out.mkdir(parents=True, exist_ok=True)
    consultas(d, out); quem_vence(d, out); escalabilidade(d, out); http_pool(d, out)
    print(f'Gráficos gerados em {out}')


if __name__ == '__main__':
    main()
