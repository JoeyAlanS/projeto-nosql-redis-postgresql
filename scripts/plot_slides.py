"""Figuras dos slides (versão 2): gráficos de barras com legenda e critério de leitura.

Lê results/tres_cenarios/graficos/resumo.json (gerado por scripts.plot_tres_cenarios) e grava em
results/tres_cenarios/slides/:
- latencia_barras.png: Q1, Q2 e Q3 com 1 cliente nos três cenários (menor é melhor);
- acerto_falta.png: PostgreSQL puro × falta × acerto do cache (menor é melhor);
- concorrencia_barras.png: vazão com 1, 4, 16 e 32 clientes (maior é melhor);
- caminhos_leitura.png: o trabalho de cada banco em Q1, Q2 e Q3, com ilustrações;
- metodos.png: métodos de teste, finalidade e como ler cada resultado;
- escala_1M_5M.png: Q1, Q2 e Q3 com 1 milhão × 5 milhões de leituras (menor é melhor).

Paleta validada (dataviz/validate_palette.js, modo claro): #356FBF, #D9483B, #009AA5.
Uso: python -m scripts.plot_slides
"""
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, Rectangle

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "results" / "tres_cenarios" / "graficos" / "resumo.json"
OUT = ROOT / "results" / "tres_cenarios" / "slides"

PG, RD, CA = "#356FBF", "#D9483B", "#009AA5"
INK, MUTED, FAINT, GRID, ROW, LINE = "#16222D", "#5B6773", "#8A96A2", "#E6EAEF", "#F1F5F9", "#C9D3DD"
DPI = 150
W, H = 2640, 990
plt.rcParams.update({"font.family": ["Inter", "DejaVu Sans"], "text.color": INK, "savefig.facecolor": "white"})
SCEN = [("postgres", "PostgreSQL puro", PG), ("redis_optimized", "Redis otimizado", RD), ("cache_hit", "PostgreSQL + Redis", CA)]
QTITLE = {"Q1": "Q1 · Busca por ID", "Q2": "Q2 · Histórico de 200 leituras", "Q3": "Q3 · Resumo de 5 milhões de leituras"}


def pt(px):
    return px * 72 / DPI


def br(v, d):
    return f"{v:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def ms(v):
    return br(v, 3 if v < 1 else 2 if v < 10 else 1 if v < 100 else 0) + " ms"


def ops(v):
    if v >= 1000:
        return br(v / 1000, 1 if v < 10000 else 0) + " mil"
    return br(v, 1 if v < 10 else 0)


def canvas(w=W, h=H):
    fig = plt.figure(figsize=(w / DPI, h / DPI), dpi=DPI)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)
    ax.axis("off")
    return fig, ax


def rect(ax, x, y, w, h, fill="white", edge=None, lw=0, z=1, **kw):
    ax.add_patch(Rectangle((x, y), w, h, facecolor=fill, edgecolor=edge or fill, linewidth=lw, zorder=z, **kw))


def text(ax, x, y, s, size=30, color=INK, weight="normal", ha="left", va="center", z=5, **kw):
    ax.text(x, y, s, fontsize=pt(size), color=color, fontweight=weight, ha=ha, va=va, zorder=z, **kw)


def badge(ax, x, y, label, arrow):
    """Etiqueta do critério de leitura: ↓ Menor é melhor / ↑ Maior é melhor."""
    s = f"{arrow}  {label}"
    w = 26 * len(s) * 0.56 + 44
    rect(ax, x - w, y - 26, w, 52, fill=INK)
    text(ax, x - w / 2, y, s, 26, "white", "bold", ha="center")


def legend(ax, x, y, items, size=28):
    for name, color in items:
        rect(ax, x, y - 13, 26, 26, fill=color)
        text(ax, x + 40, y, name, size, INK)
        x += 40 + len(name) * size * 0.55 + 56
    return x


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=DPI)
    plt.close(fig)
    print(OUT / name)


# ------------------------------------------------------------------ latência (1 cliente)
def latencia(d):
    """Tempo com 1 cliente: melhor de cada consulta em cor cheia, os demais esmaecidos;
    etiqueta com quantas vezes cada cenário é mais rápido que o PostgreSQL puro."""
    fig, ax = canvas()
    legend(ax, 20, 40, [(n, c) for _, n, c in SCEN])
    badge(ax, W - 20, 40, "Menor é melhor", "↓")
    col_w, gap = 820, 70
    for i, q in enumerate(("Q1", "Q2", "Q3")):
        L = d["latency"][q]
        x = 20 + i * (col_w + gap)
        text(ax, x, 128, QTITLE[q], 34, weight="bold")
        ax.plot([x, x + col_w], [166, 166], color=INK, lw=2)
        vals = [L[k]["p50_ms"] for k, _, _ in SCEN]
        best = vals.index(min(vals))
        top = max(vals)
        bar_w = col_w - 230
        for j, ((k, name, color), v) in enumerate(zip(SCEN, vals)):
            y = 206 + j * 214
            is_best = j == best
            text(ax, x, y + 6, name, 27, INK if is_best else MUTED, "bold" if is_best else "normal")
            if j:  # etiqueta: quantas vezes mais rápido que o PostgreSQL puro
                g = vals[0] / v
                pill = f"{br(g, 1 if g < 10 else 0)}× mais rápido"
                pw = 26 * len(pill) * 0.55 + 36
                rect(ax, x + col_w - pw, y - 16, pw, 42, fill=INK if is_best else ROW)
                text(ax, x + col_w - pw / 2, y + 5, pill, 25, "white" if is_best else MUTED, "bold", ha="center")
            else:
                text(ax, x + col_w, y + 6, "base de comparação", 22, FAINT, ha="right")
            w = max(8, bar_w * v / top)
            rect(ax, x, y + 34, w, 96, fill=color if is_best else tint(color, 0.55))
            text(ax, x + w + 16, y + 82, ms(v), 40 if is_best else 30, INK if is_best else MUTED,
                 "bold" if is_best else "normal")
            if is_best:
                ax.plot([x - 10, x - 10], [y - 22, y + 130], color=INK, lw=pt(5), solid_capstyle="butt")
        ratio = vals[0] / min(vals)
        text(ax, x, 880, f"Melhor: {SCEN[best][1]}", 30, INK, "bold")
        text(ax, x, 925, f"{br(ratio, 1 if ratio < 10 else 0)}× mais rápido que o PostgreSQL puro", 26, MUTED)
    text(ax, 20, 975, f"Mediana (P50) de {d['reps']} consultas por cenário, 1 cliente, mediana de {d['rounds']} rodadas. "
         "Cor cheia = melhor da consulta. Cada consulta tem a própria escala.", 22, FAINT)
    save(fig, "latencia_barras.png")


# ------------------------------------------------------------------ acerto × falta
def acerto_falta(d):
    fig, ax = canvas()
    items = [("PostgreSQL puro", PG), ("Cache: falta (1ª consulta)", "#7FCCD2"), ("Cache: acerto (cópia pronta)", CA)]
    legend(ax, 20, 40, items)
    badge(ax, W - 20, 40, "Menor é melhor", "↓")
    col_w, gap = 820, 70
    keys = ["postgres", "cache_miss", "cache_hit"]
    for i, q in enumerate(("Q1", "Q2", "Q3")):
        L = d["latency"][q]
        x = 20 + i * (col_w + gap)
        text(ax, x, 140, QTITLE[q], 34, weight="bold")
        vals = [L[k]["p50_ms"] for k in keys]
        top = max(vals)
        base_y, plot_h = 820, 560
        ax.plot([x, x + col_w], [base_y, base_y], color=LINE, lw=2)
        bw = 190
        for j, ((name, color), v) in enumerate(zip(items, vals)):
            bx = x + 60 + j * (bw + 70)
            h = max(5, plot_h * v / top)
            rect(ax, bx, base_y - h, bw, h, fill=color)
            if j == 1:  # textura diagonal: a falta é um estado do mesmo cenário
                ax.add_patch(Rectangle((bx, base_y - h), bw, h, fill=False, hatch="//", edgecolor=CA, lw=0, zorder=2))
            text(ax, bx + bw / 2, base_y - h - 30, ms(v), 30 if j < 2 else 34, INK, "bold" if j == 2 else "normal",
                 ha="center")
            text(ax, bx + bw / 2, base_y + 36, ["PostgreSQL", "falta", "acerto"][j], 26, MUTED, ha="center")
    text(ax, 20, 925, "Na falta, o cache consulta o PostgreSQL e ainda grava a cópia: custa o mesmo ou um pouco mais. "
         "O ganho aparece quando a mesma resposta se repete.", 26, INK)
    text(ax, 20, 972, f"Mediana (P50), 1 cliente, mediana de {d['rounds']} rodadas. Falta medida com o cache esvaziado "
         "antes de cada consulta, fora do tempo.", 22, FAINT)
    save(fig, "acerto_falta.png")


# ------------------------------------------------------------------ concorrência
def concorrencia(d):
    fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI)
    bg = fig.add_axes([0, 0, 1, 1]); bg.set_xlim(0, W); bg.set_ylim(H, 0); bg.axis("off")
    legend(bg, 20, 40, [("PostgreSQL puro", PG), ("Redis otimizado", RD), ("PostgreSQL + Redis", CA)])
    badge(bg, W - 20, 40, "Maior é melhor", "↑")
    clients = d["clients"]
    variants = [("postgres", PG), ("redis_optimized", RD), ("cache_aside", CA)]
    for i, q in enumerate(("Q1", "Q2", "Q3")):
        ax = fig.add_axes([0.03 + i * 0.333, 0.16, 0.285, 0.62])
        data = d["concurrency"][q]
        scale = 1000 if q != "Q3" else 1
        n = len(clients)
        bw = 0.26
        top = 0
        for k, (v, color) in enumerate(variants):
            ys = [data[v][str(c)]["ops_per_second"] / scale for c in clients]
            top = max(top, max(ys))
            xs = [g + (k - 1) * (bw + 0.02) for g in range(n)]
            ax.bar(xs, ys, width=bw, color=color, zorder=3)
            # rótulo só no grupo de 32 clientes (seletivo)
            ax.text(xs[-1], ys[-1] + top * 0.0, "", fontsize=1)
        for k, (v, color) in enumerate(variants):
            y = data[v][str(clients[-1])]["ops_per_second"]
            ax.text(n - 1 + (k - 1) * (bw + 0.02), y / scale, " " + ops(y), rotation=90, va="bottom", ha="center",
                    fontsize=pt(22), color=INK, fontweight="bold" if k == 2 or (q != "Q3" and k == 1) else "normal")
        ax.set_ylim(0, top * 1.28)
        ax.set_xticks(range(n), [str(c) for c in clients], fontsize=pt(26))
        ax.tick_params(axis="y", labelsize=pt(22), length=0, colors=MUTED)
        ax.tick_params(axis="x", length=0, colors=INK)
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: br(v, 0)))
        ax.grid(axis="y", color=GRID, lw=1.5, zorder=0)
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
        ax.spines["bottom"].set_color(LINE)
        ax.set_title(QTITLE[q], loc="left", fontsize=pt(32), fontweight="bold", color=INK, pad=46)
        ax.text(0, 1.035, "mil consultas por segundo" if scale == 1000 else "consultas por segundo",
                transform=ax.transAxes, fontsize=pt(22), color=MUTED)
        ax.set_xlabel("clientes simultâneos", fontsize=pt(24), color=MUTED, labelpad=10)
    bg.text(20, 975, f"Vazão: consultas atendidas por segundo. Mediana de {d['rounds']} rodadas de {br(d['seconds'], 0)} s; "
            f"rótulos no grupo de {clients[-1]} clientes; {d['environment']['cpus']} CPUs para bancos e clientes.",
            fontsize=pt(22), color=FAINT, va="center")
    save(fig, "concorrencia_barras.png")


# ------------------------------------------------------------------ caminhos de leitura (ilustrado)
def arrow(ax, a, b, color=INK, lw=3):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=26, color=color, lw=lw, zorder=4,
                                 shrinkA=0, shrinkB=0))


def tree(ax, cx, y, color):
    """Índice B-tree: raiz, dois nós e folhas; um caminho destacado."""
    nodes = [(cx, y), (cx - 70, y + 70), (cx + 70, y + 70)]
    for (a, b) in [(nodes[0], nodes[1]), (nodes[0], nodes[2])]:
        ax.plot([a[0], b[0]], [a[1] + 14, b[1] - 14], color=LINE, lw=3, zorder=2)
    for k, (nx, ny) in enumerate(nodes):
        rect(ax, nx - 34, ny - 14, 68, 28, fill=color if k != 2 else "white", edge=color, lw=3, z=3)
    for k in range(4):
        lx = cx - 105 + k * 70
        ax.plot([cx - 70 if k < 2 else cx + 70, lx], [y + 84, y + 126], color=LINE, lw=2, zorder=2)
        rect(ax, lx - 26, y + 126, 52, 22, fill=color if k == 1 else ROW, edge=color if k == 1 else LINE, lw=2, z=3)


def rows(ax, x, y, n, w, color, hi=None, h=16, gap=6):
    for k in range(n):
        on = hi is None or k in hi
        rect(ax, x, y + k * (h + gap), w, h, fill=color if on else ROW, z=3)


def grid(ax, x, y, cols, rws, s, color, alpha=1.0):
    for r in range(rws):
        for c in range(cols):
            rect(ax, x + c * (s + 4), y + r * (s + 4), s, s, fill=color, z=3, alpha=alpha)


def caminhos(d):
    fig, ax = canvas(2640, 1000)
    L = d["latency"]
    col_w, gap = 830, 75
    lanes_y = (150, 520)
    for i, q in enumerate(("Q1", "Q2", "Q3")):
        x = 20 + i * (col_w + gap)
        text(ax, x, 40, QTITLE[q], 36, weight="bold")
        ax.plot([x, x + col_w], [82, 82], color=INK, lw=2)
        for lane, (name, color) in zip(lanes_y, [("PostgreSQL puro", PG), ("Redis otimizado", RD)]):
            rect(ax, x, lane - 40, 10, 330, fill=color)
            text(ax, x + 34, lane - 12, name, 28, color=INK, weight="bold")
        ix, iy = x + 34, lanes_y[0] + 40
        rx, ry = x + 34, lanes_y[1] + 40
        if q == "Q1":
            tree(ax, ix + 140, iy + 20, PG)
            text(ax, ix + 330, iy + 40, "índice da chave primária", 26, MUTED)
            text(ax, ix + 330, iy + 85, "→ acha 1 linha", 30, INK, "bold")
            rect(ax, rx, ry, 300, 220, fill="white", edge=RD, lw=3, z=2)
            text(ax, rx + 18, ry + 30, "reading:500001", 22, RD, "bold", family="DejaVu Sans Mono")
            for k, f in enumerate(("sensor_id", "ts", "temperatura", "umidade")):
                rect(ax, rx + 18, ry + 62 + k * 38, 264, 28, fill=ROW, z=3)
                text(ax, rx + 30, ry + 76 + k * 38, f, 20, INK, family="DejaVu Sans Mono")
            text(ax, rx + 330, ry + 40, "hash: os campos da leitura", 26, MUTED)
            text(ax, rx + 330, ry + 85, "→ 1 comando (HGETALL)", 30, INK, "bold")
        elif q == "Q2":
            tree(ax, ix + 140, iy + 20, PG)
            rows(ax, ix + 300, iy + 10, 7, 180, PG)
            text(ax, ix + 300, iy + 190, "índice (sensor, instante)", 26, MUTED)
            text(ax, ix + 300, iy + 235, "→ lê 200 linhas em ordem", 30, INK, "bold")
            rect(ax, rx, ry, 300, 220, fill="white", edge=RD, lw=3, z=2)
            text(ax, rx + 18, ry + 30, "sensor:501 (ZSET)", 22, RD, "bold", family="DejaVu Sans Mono")
            for k in range(6):
                rect(ax, rx + 18, ry + 60 + k * 26, 60, 18, fill=ROW, z=3)
                rect(ax, rx + 88, ry + 60 + k * 26, 194, 18, fill=RD if k < 4 else ROW, z=3)
            text(ax, rx + 330, ry + 40, "linhas inteiras, ordenadas por ts", 26, MUTED)
            text(ax, rx + 330, ry + 85, "→ 1 comando (ZRANGE)", 30, INK, "bold")
        else:
            grid(ax, ix, iy, 22, 7, 16, PG, 0.85)
            text(ax, ix + 470, iy + 40, "soma na hora", 26, MUTED)
            text(ax, ix + 470, iy + 85, "→ 5 milhões", 30, INK, "bold")
            text(ax, ix + 470, iy + 125, "de linhas", 30, INK, "bold")
            for k in range(18):
                cx_, cy_ = rx + (k % 6) * 50, ry + (k // 6) * 64
                rect(ax, cx_, cy_, 42, 52, fill=RD, z=3)
            text(ax, rx + 330, ry + 40, "1 hash por dia, já somado", 26, MUTED)
            text(ax, rx + 330, ry + 85, "→ soma 18 dias prontos", 30, INK, "bold")
        # comparação de tempo (menor é melhor)
        pv, rv = L[q]["postgres"]["p50_ms"], L[q]["redis_optimized"]["p50_ms"]
        by, bw = 870, col_w - 230
        for k, (v, color, label) in enumerate([(pv, PG, "PostgreSQL"), (rv, RD, "Redis")]):
            yy = by + k * 52
            text(ax, x, yy + 16, label, 24, MUTED)
            w = max(5, bw * v / max(pv, rv))
            rect(ax, x + 150, yy, w * 0.82, 32, fill=color)
            text(ax, x + 150 + w * 0.82 + 14, yy + 16, ms(v), 26, INK, "bold" if v == min(pv, rv) else "normal")
    text(ax, 2620, 990, "barras: tempo com 1 cliente · menor é melhor", 22, FAINT, ha="right", va="bottom")
    save(fig, "caminhos_leitura.png")


# ------------------------------------------------------------------ métodos de teste
def metodos(d):
    fig, ax = canvas(2640, 1000)
    cards = [
        ("1", "Conferência das respostas", "Q1, Q2 e Q3 comparadas campo a campo nos três cenários antes de medir.",
         "Garante que os bancos fazem o mesmo trabalho.", "passou / falhou"),
        ("2", "Latência com 1 cliente", f"{d['reps']} consultas por cenário, com aquecimento fora do tempo. Usa a mediana (P50).",
         "Tempo típico de uma consulta isolada.", "↓ menor é melhor"),
        ("3", "Acerto e falta do cache", "Acerto: cópia já no Redis. Falta: cache esvaziado antes de cada consulta.",
         "Mostra o melhor e o pior caso do cache.", "↓ menor é melhor"),
        ("4", "Carga concorrente", f"{', '.join(map(str, d['clients'][:-1]))} e {d['clients'][-1]} clientes, "
         f"{br(d['seconds'], 0)} s cada, um processo por cliente.", "Quantas consultas por segundo cada cenário atende.",
         "↑ maior é melhor"),
        ("5", "Repetição", f"Tudo repetido em {d['rounds']} rodadas; vale a mediana. Ordem dos cenários alternada.",
         "Reduz o efeito de uma rodada ruim.", "estabilidade"),
    ]
    cw, gap = 500, 35
    for i, (num, title, how, why, read) in enumerate(cards):
        x = 20 + i * (cw + gap)
        rect(ax, x, 20, cw, 900, fill=ROW)
        rect(ax, x, 20, cw, 8, fill=INK)
        text(ax, x + 36, 110, num, 64, INK, "bold")
        wrap(ax, x + 36, 210, title, 34, cw - 72, INK, "bold", 46)
        text(ax, x + 36, 360, "COMO", 22, FAINT, "bold")
        wrap(ax, x + 36, 405, how, 26, cw - 72, INK, "normal", 38)
        text(ax, x + 36, 630, "PARA QUÊ", 22, FAINT, "bold")
        wrap(ax, x + 36, 675, why, 26, cw - 72, INK, "normal", 38)
        rect(ax, x + 36, 820, cw - 72, 64, fill="white", edge=LINE, lw=2)
        text(ax, x + cw / 2, 852, read, 28, INK, "bold", ha="center")
    text(ax, 20, 970, f"Mesma massa nos dois bancos: {br(d['records'], 0)} leituras de {br(d['sensors'], 0)} sensores. "
         "Uma máquina com 2 CPUs: os números valem para este ambiente.", 24, MUTED)
    save(fig, "metodos.png")


def wrap(ax, x, y, s, size, width, color, weight, lh):
    """Quebra simples por largura aproximada (Inter ≈ 0,52 em por caractere)."""
    per = max(8, int(width / (size * 0.52)))
    line, out = "", []
    for word in s.split():
        if len(line) + len(word) + 1 > per:
            out.append(line)
            line = word
        else:
            line = (line + " " + word).strip()
    out.append(line)
    for k, l in enumerate(out):
        text(ax, x, y + k * lh, l, size, color, weight)


# ------------------------------------------------------------------ 1 milhão × 5 milhões
def tint(hex_color, k=0.45):
    """Mistura a cor com branco (1 milhão = tom claro da mesma cor)."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02X%02X%02X" % tuple(round(c + (255 - c) * k) for c in (r, g, b))


def escala(d5, d1):
    """1 milhão × 5 milhões: 1M = barra clara listrada, 5M = barra cheia; crescimento em destaque."""
    fig, ax = canvas()
    x = legend(ax, 20, 40, [(n, c) for _, n, c in SCEN])
    # Chave das massas: o mesmo padrão usado nas barras (listrado claro × cheio).
    rect(ax, x + 6, 22, 44, 36, fill=tint(INK, 0.75))
    ax.add_patch(Rectangle((x + 6, 22), 44, 36, fill=False, hatch="///", edgecolor=MUTED, lw=0, zorder=2))
    text(ax, x + 62, 40, "1 milhão", 28, INK, "bold")
    rect(ax, x + 230, 22, 44, 36, fill=INK)
    text(ax, x + 286, 40, "5 milhões", 28, INK, "bold")
    badge(ax, W - 20, 40, "Menor é melhor", "↓")
    titles = {"Q1": "Q1 · Busca por ID", "Q2": "Q2 · Histórico de 200 leituras", "Q3": "Q3 · Resumo de todas as leituras"}
    col_w, gap = 820, 70
    lab_w, val_w = 150, 190
    for i, q in enumerate(("Q1", "Q2", "Q3")):
        x = 20 + i * (col_w + gap)
        text(ax, x, 128, titles[q], 34, weight="bold")
        ax.plot([x, x + col_w], [166, 166], color=INK, lw=2)
        v1 = [d1["latency"][q][k]["p50_ms"] for k, _, _ in SCEN]
        v5 = [d5["latency"][q][k]["p50_ms"] for k, _, _ in SCEN]
        top = max(v1 + v5)
        bar_w = col_w - lab_w - val_w
        for j, (k, name, color) in enumerate(SCEN):
            y = 200 + j * 222
            text(ax, x, y + 6, name, 27, INK, "bold")
            g = v5[j] / v1[j]
            big = g >= 2
            pill = f"{br(g, 1)}× mais lento" if big else f"{br(g, 1)}×"
            pw = 30 * len(pill) * 0.55 + 36
            rect(ax, x + col_w - pw, y - 20, pw, 44, fill=INK if big else ROW)
            text(ax, x + col_w - pw / 2, y + 2, pill, 26 if big else 24, "white" if big else MUTED, "bold", ha="center")
            for r, (size, v) in enumerate((("1 milhão", v1[j]), ("5 milhões", v5[j]))):
                yy = y + 36 + r * 76
                text(ax, x, yy + 31, size, 25, INK if r else MUTED, "bold")
                w = max(8, bar_w * v / top)
                if r == 0:
                    rect(ax, x + lab_w, yy, w, 62, fill=tint(color, 0.6))
                    ax.add_patch(Rectangle((x + lab_w, yy), w, 62, fill=False, hatch="///", edgecolor=color, lw=0, zorder=2))
                else:
                    rect(ax, x + lab_w, yy, w, 62, fill=color)
                text(ax, x + lab_w + w + 14, yy + 31, ms(v), 31 if r else 28, INK if r else MUTED, "bold" if r else "normal")
        note = {"Q1": "Quase não muda: o índice acha só o ID pedido.",
                "Q2": "Quase não muda: lê só as 200 leituras do sensor.",
                "Q3": f"PostgreSQL soma todas as linhas; Redis soma {d1['q3_days']} → {d5['q3_days']} dias prontos."}[q]
        text(ax, x, 898, note, 25, INK)
    text(ax, 20, 965, f"Etiqueta à direita = quantas vezes o tempo cresceu de 1 para 5 milhões. P50 com 1 cliente; mediana de "
         f"{d1['rounds']} rodadas em cada massa; mesmo script e servidor, bases separadas. Cada consulta tem a própria escala.", 22, FAINT)
    save(fig, "escala_1M_5M.png")


def main():
    d = json.loads(DATA.read_text())
    latencia(d)
    acerto_falta(d)
    concorrencia(d)
    caminhos(d)
    metodos(d)
    d1_path = DATA.with_name("resumo_1M.json")
    if d1_path.exists():
        d1 = json.loads(d1_path.read_text())
        # Dias com agregados prontos no Redis otimizado (1 por dia de leituras na massa).
        d["q3_days"], d1["q3_days"] = 18, 4
        escala(d, d1)


if __name__ == "__main__":
    main()
