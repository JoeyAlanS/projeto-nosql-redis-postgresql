"""Gráficos dos relatórios de scripts.benchmark_completo (revisão 01/12/2026).

Uso: python -m scripts.plot_benchmark_completo [--dir results/benchmark_completo]
Gera em <dir>/graficos/:
  consultas_1M_5M.png       P50 com 1 cliente por consulta, 1M e 5M
  http_pool.png             vazão HTTP por ID antes/depois do pool de conexões
  escalabilidade_1M.png     operações/s por nível de concorrência (1M)
  quem_vence.png            razão de P50 PostgreSQL/Redis por operação (1M e 5M)
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

PG, PGMV, PGA, RD = '#2F62A8', '#8FB3E0', '#5B8BD0', '#D55C46'
plt.rcParams.update({'font.family': 'Roboto', 'font.size': 15, 'axes.spines.top': False,
                     'axes.spines.right': False, 'axes.titlesize': 18, 'axes.titleweight': 'bold',
                     'axes.titlelocation': 'left', 'axes.edgecolor': '#9AA4B2', 'axes.grid': True,
                     'grid.color': '#E6EAF0', 'grid.linewidth': 1, 'axes.axisbelow': True})


def load(directory, name):
    return json.loads((directory / name).read_text())


def cells(report):
    out = {}
    for c in report['cells']:
        lat = c['latency']
        p50 = lat['read']['p50_ms'] if 'read' in lat else sum(lat[g]['p50_ms'] for g in ('create', 'update', 'delete'))
        out[(c['operation'], c['clients'], c['variant'])] = dict(p50=p50, ops=c['ops_per_second'])
    return out


def fmt(v):
    return f'{v:,.3f}'.replace(',', 'X').replace('.', ',').replace('X', '.') if v < 10 else \
        f'{v:,.1f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def bars(ax, groups, series, title, ylabel='Mediana P50 (ms)'):
    n = len(series)
    width = 0.8 / n
    for i, (label, color, values) in enumerate(series):
        xs = [g + (i - (n - 1) / 2) * width for g in range(len(groups))]
        bs = ax.bar(xs, values, width * 0.92, label=label, color=color)
        for b, v in zip(bs, values):
            ax.annotate(fmt(v), (b.get_x() + b.get_width() / 2, b.get_height()), ha='center', va='bottom',
                        fontsize=12, color='#333', xytext=(0, 2), textcoords='offset points')
    ax.set_xticks(range(len(groups)), groups)
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.margins(y=0.15)


def consultas(d, out):
    r = {s: cells(load(d, f'depois_{s}.json')) for s in ('1M', '5M')}
    fig, axes = plt.subplots(1, 3, figsize=(16, 6.5), dpi=150)
    groups = ['1 milhão', '5 milhões']
    for ax, (op, title) in zip(axes, [('Q1_id', 'Q1 · Leitura por ID'), ('Q2_historico_200', 'Q2 · Histórico: 200 leituras')]):
        bars(ax, groups, [('PostgreSQL', PG, [r[s][(op, 1, 'postgres')]['p50'] for s in r]),
                          ('Redis', RD, [r[s][(op, 1, 'redis_optimized')]['p50'] for s in r])], title)
    bars(axes[2], groups, [('PostgreSQL bruto', PG, [r[s][('Q3_resumo_total', 1, 'postgres')]['p50'] for s in r]),
                           ('PostgreSQL pré-agregado', PGMV, [r[s][('Q3_resumo_total', 1, 'postgres_materialized')]['p50'] for s in r]),
                           ('Redis', RD, [r[s][('Q3_resumo_total', 1, 'redis_optimized')]['p50'] for s in r])],
         'Q3 · Resumo completo (escala log)')
    axes[2].set_yscale('log')
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (PG, PGMV, RD)]
    fig.legend(handles, ['PostgreSQL (bruto)', 'PostgreSQL pré-agregado', 'Redis'], loc='upper center', ncol=3,
               frameon=False, fontsize=15)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(out / 'consultas_1M_5M.png')
    plt.close(fig)


def http_pool(d, out):
    fig, axes = plt.subplots(1, 2, figsize=(15.36, 6.4), dpi=150, sharey=True)
    for ax, name, title in zip(axes, ('http_concorrente_antes_1M.json', 'http_concorrente_depois_1M.json'),
                               ('Antes: conexão nova a cada requisição', 'Depois: pool de conexões nos dois bancos')):
        m = load(d, name)['metrics']
        for source, color, label in (('postgres', PG, 'PostgreSQL'), ('redis', RD, 'Redis')):
            pts = sorted((x['concurrency'], x['requests_per_second']) for x in m if x['source'] == source)
            xs, ys = zip(*pts)
            ax.plot(xs, ys, marker='o', color=color, linewidth=3, markersize=9, label=label)
            for x, y in pts:
                dy = 10 if source == 'redis' else -22  # PostgreSQL abaixo da linha, Redis acima
                ax.annotate(f'{y:,.0f}'.replace(',', '.'), (x, y), xytext=(0, dy), textcoords='offset points',
                            ha='center', fontsize=12, color=color, fontweight='bold')
        ax.set_xscale('log', base=2)
        ax.set_xticks([1, 4, 16, 32], ['1', '4', '16', '32'])
        ax.set_xlabel('Clientes simultâneos')
        ax.set_title(title)
    axes[0].set_ylabel('Respostas corretas por segundo')
    axes[0].set_ylim(0, 1250)
    fig.legend(*axes[0].get_legend_handles_labels(), loc='upper center', ncol=2, frameon=False, fontsize=15)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(out / 'http_pool.png')
    plt.close(fig)


def escalabilidade(d, out):
    r = cells(load(d, 'depois_1M.json'))
    levels = [1, 4, 16, 32]
    fig, axes = plt.subplots(1, 3, figsize=(16, 6.5), dpi=150)
    specs = [('Q2_historico_200', 'Histórico (200 leituras)', [('postgres', PG, 'PostgreSQL'), ('redis_optimized', RD, 'Redis')]),
             ('Q3_resumo_total', 'Resumo de tudo', [('postgres_materialized', PGMV, 'PostgreSQL pré-agregado'),
                                                   ('redis_optimized', RD, 'Redis'), ('postgres', PG, 'PostgreSQL bruto')]),
             ('W_crud', 'Escrita (criar+alterar+apagar)', [('postgres', PG, 'PostgreSQL (commit síncrono)'),
                                                          ('postgres_async', PGA, 'PostgreSQL (commit assíncrono)'),
                                                          ('redis_optimized', RD, 'Redis (AOF everysec)')])]
    for ax, (op, title, variants) in zip(axes, specs):
        for v, color, label in variants:
            ys = [r[(op, c, v)]['ops'] for c in levels]
            style = '--' if v == 'postgres_async' else '-'
            ax.plot(levels, ys, style, marker='o', color=color, linewidth=3, markersize=8, label=label)
        ax.set_xscale('log', base=2)
        ax.set_xticks(levels, [str(c) for c in levels])
        ax.set_xlabel('Clientes simultâneos')
        ax.set_title(title)
        ax.set_ylim(bottom=0)
        ax.legend(frameon=False, fontsize=12, loc='best')
    axes[0].set_ylabel('Operações por segundo')
    fig.tight_layout()
    fig.savefig(out / 'escalabilidade_1M.png')
    plt.close(fig)


def quem_vence(d, out):
    names = [('Q1_id', 'Leitura por ID'), ('Q2_historico_200', 'Histórico 200'), ('Q3_resumo_total', 'Resumo de tudo*'),
             ('Q3_resumo_local', 'Resumo por local*'), ('Q3_resumo_1_sensor', 'Resumo de 1 sensor*'),
             ('Q3_resumo_janela_45min', 'Janela de 45 min'), ('W_crud', 'Escrita†')]
    fig, axes = plt.subplots(1, 2, figsize=(16, 6.5), dpi=150, sharey=True)
    for ax, scale, title in zip(axes, ('1M', '5M'), ('1 milhão de leituras', '5 milhões de leituras')):
        r = cells(load(d, f'depois_{scale}.json'))
        ratios = []
        for op, _ in names:
            ref = 'postgres_materialized' if op in ('Q3_resumo_total', 'Q3_resumo_local', 'Q3_resumo_1_sensor') else \
                'postgres_async' if op == 'W_crud' else 'postgres'
            ratios.append(r[(op, 1, ref)]['p50'] / r[(op, 1, 'redis_optimized')]['p50'])
        ys = range(len(names))[::-1]
        colors = [RD if x > 1 else PG for x in ratios]
        ax.barh(list(ys), ratios, color=colors, height=0.6)
        ax.axvline(1, color='#333', linewidth=1.5)
        for y, x in zip(ys, ratios):
            ax.annotate(f'{x:.2f}×'.replace('.', ','), (x, y), xytext=(6, 0), textcoords='offset points',
                        va='center', fontsize=13)
        ax.set_yticks(list(ys), [n for _, n in names])
        ax.set_title(title)
        ax.set_xlabel('P50 PostgreSQL ÷ P50 Redis  (>1 = Redis mais rápido)')
        ax.set_xlim(0, max(ratios) * 1.25)
        ax.grid(axis='y', visible=False)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (RD, PG)]
    fig.legend(handles, ['Redis mais rápido', 'PostgreSQL mais rápido'], loc='upper center', ncol=2, frameon=False, fontsize=15)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(out / 'quem_vence.png')
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dir', default='results/benchmark_completo')
    d = Path(parser.parse_args().dir)
    out = d / 'graficos'
    out.mkdir(parents=True, exist_ok=True)
    consultas(d, out); http_pool(d, out); escalabilidade(d, out); quem_vence(d, out)
    print(f'Gráficos gerados em {out}')


if __name__ == '__main__':
    main()
