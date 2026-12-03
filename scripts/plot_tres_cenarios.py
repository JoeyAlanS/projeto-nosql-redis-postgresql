"""Figuras dos slides a partir dos testes Q1, Q2 e Q3 nos três cenários.

Lê results/tres_cenarios/*.json (uma rodada por arquivo), usa a mediana entre as rodadas
e gera em results/tres_cenarios/graficos/:
- antes_depois.png: latência (1 cliente) de PostgreSQL puro × Redis otimizado × PostgreSQL com Redis;
- concorrencia.png: operações por segundo com 1, 4, 16 e 32 clientes;
- cache_aside_fluxo.png: fluxo de leitura (acerto e falta) e de escrita no cache-aside;
- caminhos_leitura.png: o que cada cenário faz por dentro em Q1, Q2 e Q3;
- axis_fluxo.png: antes e depois do caso Axis Bank (dados do relato público do fornecedor);
- resumo.json: os números usados nas figuras e nos textos dos slides.

Uso: python -m scripts.plot_tres_cenarios
"""
import json
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, Polygon, Rectangle

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "results" / "tres_cenarios"
OUT = SRC / "graficos"

# Paleta do próprio deck: azul do cabeçalho das tabelas, faixa verde-azulada e o vermelho do Redis.
PG, RD, CA, CA_LIGHT = "#4F7DB2", "#D9483B", "#2E8A99", "#A8D2D9"
INK, MUTED, GRID, ROW, LINE, BAND = "#1F2A33", "#5F6B76", "#E3E8EE", "#EEF3F8", "#9FB3C6", "#78BAC8"
NAMES = {"postgres": "PostgreSQL puro", "redis_optimized": "Redis otimizado", "cache_aside": "PostgreSQL + Redis"}
COLORS = {"postgres": PG, "redis_optimized": RD, "cache_aside": CA}
DPI = 150
plt.rcParams.update({"font.family": ["Inter", "DejaVu Sans"], "text.color": INK,
                     "axes.edgecolor": LINE, "axes.labelcolor": MUTED, "xtick.color": MUTED,
                     "ytick.color": MUTED, "savefig.facecolor": "white"})


def pt(px):
    return px * 72 / DPI


def br(value, decimals):
    s = f"{value:,.{decimals}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def ms(value):
    if value < 1:
        return br(value, 3) + " ms"
    if value < 10:
        return br(value, 2) + " ms"
    if value < 100:
        return br(value, 1) + " ms"
    return br(value, 0) + " ms"


def ops(value):
    return br(value, 1 if value < 10 else 0)


def gain(ratio):
    return br(ratio, 1 if ratio < 10 else 0) + "×"


# ------------------------------------------------------------------ dados
def load():
    runs = [json.loads(p.read_text()) for p in sorted(SRC.glob("tres_cenarios*_5M.json"))]
    if not runs:
        raise SystemExit("Rode antes: python -m scripts.benchmark_tres_cenarios")
    latency = {}
    for q in ("Q1", "Q2", "Q3"):
        rows = [next(r for r in run["latency"] if r["query"] == q) for run in runs]
        latency[q] = {"label": rows[0]["label"]}
        for k in ("postgres", "redis_optimized", "cache_hit", "cache_miss"):
            values = [r[k]["p50_ms"] for r in rows]
            latency[q][k] = {"p50_ms": statistics.median(values), "min": min(values), "max": max(values),
                             "p95_ms": statistics.median(r[k]["p95_ms"] for r in rows)}
    conc = {}
    for run in runs:
        for c in run["cells"]:
            conc.setdefault((c["query"], c["variant"], c["clients"]), []).append(c)
    concurrency = {}
    for (q, v, n), cells in sorted(conc.items()):
        entry = {"ops_per_second": statistics.median(c["ops_per_second"] for c in cells),
                 "p50_ms": statistics.median(next(iter(c["latency"].values()))["p50_ms"] for c in cells),
                 "rounds": len(cells)}
        hits = [c["cache"]["hit_rate"] for c in cells if c.get("cache", {}).get("hit_rate") is not None]
        if hits:
            entry["cache_hit_rate"] = statistics.median(hits)
        concurrency.setdefault(q, {}).setdefault(v, {})[n] = entry
    meta = runs[0]
    return dict(rounds=len(runs), records=meta["records"], sensors=meta["sensors"], reps=meta["reps_latency"],
                clients=meta["clients"], seconds=meta["seconds_per_cell"], environment=meta["environment"],
                ttl=meta["cache_ttl_seconds"], files=[p.name for p in sorted(SRC.glob("tres_cenarios*_5M.json"))],
                latency=latency, concurrency=concurrency)


# ------------------------------------------------------------------ desenho
def canvas(w, h):
    fig = plt.figure(figsize=(w / DPI, h / DPI), dpi=DPI)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)
    ax.axis("off")
    return fig, ax


def rect(ax, x, y, w, h, fill="white", edge=LINE, lw=2, z=1, **kw):
    ax.add_patch(Rectangle((x, y), w, h, facecolor=fill, edgecolor=edge, linewidth=lw, zorder=z, **kw))


def text(ax, x, y, s, size=30, color=INK, weight="normal", ha="left", va="center", z=5, **kw):
    ax.text(x, y, s, fontsize=pt(size), color=color, fontweight=weight, ha=ha, va=va, zorder=z, **kw)


def arrow(ax, a, b, color=INK, lw=3, dashed=False, rad=0.0):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=28, color=color, linewidth=lw,
                                 linestyle=(0, (6, 5)) if dashed else "-", zorder=3,
                                 connectionstyle=f"arc3,rad={rad}", shrinkA=0, shrinkB=0))


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=DPI)
    plt.close(fig)
    print(OUT / name)


# ------------------------------------------------------------------ antes × depois (latência)
def antes_depois(d):
    W, H = 2640, 990
    fig, ax = canvas(W, H)
    rows = [("postgres", "PostgreSQL puro", PG), ("redis_optimized", "Redis otimizado", RD),
            ("cache_hit", "PostgreSQL + Redis", CA)]
    titles = {"Q1": "Q1 · Busca por ID", "Q2": "Q2 · Histórico de um sensor (200 leituras)",
              "Q3": "Q3 · Resumo de todas as leituras"}
    col_w, gap, x0 = 800, 70, 20
    for i, q in enumerate(("Q1", "Q2", "Q3")):
        L = d["latency"][q]
        x = x0 + i * (col_w + gap)
        text(ax, x, 40, titles[q], 34, weight="bold")
        ax.plot([x, x + col_w], [82, 82], color=INK, lw=2.5)
        base = L["postgres"]["p50_ms"]
        top = max(L[k]["p50_ms"] for k, _, _ in rows)
        label_w, bar_x, bar_w = 0, x, col_w - 250
        for j, (key, name, color) in enumerate(rows):
            y = 130 + j * 210
            v = L[key]["p50_ms"]
            text(ax, x, y, name + (" (antes)" if key == "postgres" else ""), 28, MUTED)
            w = max(4, bar_w * v / top)
            rect(ax, bar_x, y + 32, w, 70, fill=color, edge=color, lw=0)
            text(ax, bar_x + w + 16, y + 67, ms(v), 34, weight="bold")
            if key != "postgres":
                ratio = base / v
                txt = f"{gain(ratio)} mais rápido" if ratio >= 1.05 else ("igual" if ratio > 0.95 else f"{gain(1 / ratio)} mais lento")
                text(ax, x + col_w, y, txt, 28, color=color, weight="bold", ha="right")
        miss = L["cache_miss"]["p50_ms"]
        rect(ax, x, 770, col_w, 120, fill=ROW, edge=ROW, lw=0)
        text(ax, x + 24, 805, "Sem cópia no cache (falta)", 26, MUTED)
        text(ax, x + 24, 852, f"{ms(miss)}  ·  consulta o PostgreSQL e grava a cópia", 28)
    text(ax, 20, 955, f"Mediana (P50) de {d['reps']} consultas por cenário, 1 cliente, {br(d['records'] / 1e6, 0)} milhões "
         f"de leituras; mediana de {d['rounds']} rodadas. Barras na escala de cada consulta.", 24, MUTED)
    save(fig, "antes_depois.png")


# ------------------------------------------------------------------ concorrência
def concorrencia(d):
    W, H = 2640, 990
    fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI)
    titles = {"Q1": "Q1 · Busca por ID (1.000 IDs populares)", "Q2": "Q2 · Histórico (200 leituras)",
              "Q3": "Q3 · Resumo de todas as leituras"}
    clients = d["clients"]
    for i, q in enumerate(("Q1", "Q2", "Q3")):
        ax = fig.add_axes([0.035 + i * 0.33, 0.17, 0.25, 0.6])
        data = d["concurrency"][q]
        scale = 1000 if q != "Q3" else 1
        series = {v: [data[v][n]["ops_per_second"] / scale for n in clients]
                  for v in ("postgres", "redis_optimized", "cache_aside")}
        top = max(max(ys) for ys in series.values())
        unit = " mil" if scale == 1000 else ""
        placed, gap = [], top * 1.12 * 0.07   # rótulos finais sem sobreposição
        for v, ys in sorted(series.items(), key=lambda kv: kv[1][-1]):
            ax.plot(range(len(clients)), ys, color=COLORS[v], lw=3.2, marker="o", ms=7, zorder=3)
            y = max(ys[-1], placed[-1] + gap) if placed else ys[-1]
            placed.append(y)
            ax.annotate(ops(ys[-1]) + unit, (len(clients) - 1, ys[-1]), xytext=(len(clients) - 1 + 0.12, y),
                        textcoords="data", va="center", fontsize=pt(26), color=COLORS[v], fontweight="bold",
                        annotation_clip=False)
        ax.set_xticks(range(len(clients)), [str(n) for n in clients], fontsize=pt(26))
        ax.set_xlim(-0.2, len(clients) - 1 + 0.2)
        ax.set_ylim(0, top * 1.12)
        ax.tick_params(axis="y", labelsize=pt(24), length=0)
        ax.tick_params(axis="x", length=0)
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: br(v, 0)))
        ax.grid(axis="y", color=GRID, lw=1.5)
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
        ax.spines["bottom"].set_color(LINE)
        ax.set_title(titles[q], loc="left", fontsize=pt(32), fontweight="bold", color=INK, pad=50)
        ax.text(0, 1.04, "mil operações por segundo" if scale == 1000 else "operações por segundo",
                transform=ax.transAxes, fontsize=pt(24), color=MUTED)
        ax.set_xlabel("clientes simultâneos", fontsize=pt(24), labelpad=8)
    x = 0.035
    for v in ("postgres", "redis_optimized", "cache_aside"):
        fig.text(x, 0.955, "■ " + NAMES[v], color=COLORS[v], fontsize=pt(30), fontweight="bold")
        x += 0.17
    fig.text(0.035, 0.03, f"Vazão: maior é melhor. Mediana de {d['rounds']} rodadas de {br(d['seconds'], 0)} s por ponto; "
             f"cada cliente é um processo; {d['environment']['cpus']} CPUs para bancos e clientes.",
             fontsize=pt(24), color=MUTED)
    save(fig, "concorrencia.png")


# ------------------------------------------------------------------ fluxo do cache-aside
def node(ax, x, y, w, h, title, sub=None, fill="white", edge=LINE, color=INK, lw=2.5, size=30):
    rect(ax, x, y, w, h, fill=fill, edge=edge, lw=lw, z=2)
    if sub:
        text(ax, x + w / 2, y + h / 2 - 20, title, size, color, "bold", ha="center")
        text(ax, x + w / 2, y + h / 2 + 22, sub, size - 6, MUTED if fill == "white" else color, ha="center")
    else:
        text(ax, x + w / 2, y + h / 2, title, size, color, "bold", ha="center")


def cache_aside_fluxo(d):
    W, H = 2640, 990
    fig, ax = canvas(W, H)
    q3 = d["latency"]["Q3"]
    # Leitura
    text(ax, 20, 36, "LEITURA", 26, MUTED, "bold")
    node(ax, 20, 150, 300, 130, "Aplicação", "pede Q1, Q2 ou Q3")
    node(ax, 460, 150, 380, 130, "1. Procura no Redis", "chave da consulta", edge=CA, lw=3)
    # losango
    cx, cy = 1060, 215
    ax.add_patch(Polygon([(cx, cy - 95), (cx + 150, cy), (cx, cy + 95), (cx - 150, cy)], closed=True,
                         facecolor="white", edgecolor=INK, lw=2.5, zorder=2))
    text(ax, cx, cy, "Cópia\nexiste?", 28, weight="bold", ha="center", linespacing=1.1)
    arrow(ax, (320, 215), (460, 215))
    arrow(ax, (840, 215), (cx - 150, 215))
    # acerto
    node(ax, 1380, 150, 520, 130, "2. ACERTO: devolve a cópia", "não consulta o PostgreSQL", fill=CA, edge=CA, color="white")
    arrow(ax, (cx + 150, 215), (1380, 215), color=CA, lw=4)
    text(ax, 1265, 190, "sim", 26, CA, "bold", ha="center")
    # falta
    node(ax, 900, 430, 320, 130, "2. FALTA", "não há cópia válida", fill=CA_LIGHT, edge=CA_LIGHT)
    arrow(ax, (cx, cy + 95), (cx, 430), color=INK, lw=3)
    text(ax, cx + 22, 360, "não", 26, INK, "bold")
    node(ax, 1380, 430, 520, 130, "3. Consulta o PostgreSQL", "fonte oficial dos dados", edge=PG, lw=3)
    arrow(ax, (1220, 495), (1380, 495))
    node(ax, 2040, 430, 580, 130, "4. Grava a cópia no Redis", f"validade (TTL) de {d['ttl'] // 60} min · devolve a resposta", edge=CA, lw=3)
    arrow(ax, (1900, 495), (2040, 495))
    arrow(ax, (2150, 430), (1840, 284), dashed=True, color=MUTED)
    text(ax, 2030, 330, "próxima vez: acerto", 24, MUTED, ha="left")
    # medição Q3 ao lado do acerto
    rect(ax, 2040, 140, 580, 150, fill=ROW, edge=ROW, lw=0)
    text(ax, 2064, 175, "Q3 medido (resumo de 5 milhões)", 24, MUTED)
    text(ax, 2064, 222, f"acerto {ms(q3['cache_hit']['p50_ms'])}", 32, CA, "bold")
    text(ax, 2064, 266, f"falta {ms(q3['cache_miss']['p50_ms'])} · PG puro {ms(q3['postgres']['p50_ms'])}", 24, INK)
    # Escrita
    ax.plot([20, W - 20], [650, 650], color=GRID, lw=2)
    text(ax, 20, 700, "ESCRITA", 26, MUTED, "bold")
    node(ax, 20, 760, 300, 130, "Aplicação", "cria, altera, exclui")
    node(ax, 460, 760, 520, 130, "1. Grava no PostgreSQL", "COMMIT: dado confirmado", edge=PG, lw=3)
    node(ax, 1120, 760, 640, 130, "2. Invalida as cópias afetadas", "muda a versão do sensor no Redis", edge=CA, lw=3)
    node(ax, 1900, 760, 720, 130, "3. Próxima leitura é falta", "busca o dado novo e grava outra cópia", fill=CA_LIGHT, edge=CA_LIGHT)
    arrow(ax, (320, 825), (460, 825))
    arrow(ax, (980, 825), (1120, 825))
    arrow(ax, (1760, 825), (1900, 825))
    text(ax, 20, 950, "O PostgreSQL continua sendo a fonte oficial: o Redis guarda só cópias de respostas, que podem ser descartadas.",
         24, MUTED)
    save(fig, "cache_aside_fluxo.png")


# ------------------------------------------------------------------ caminhos de leitura
def mono(ax, x, y, s, size=24, color=INK, **kw):
    text(ax, x, y, s, size, color, family="DejaVu Sans Mono", **kw)


def caminhos_leitura(d):
    W, H = 2640, 1020
    fig, ax = canvas(W, H)
    cols = [(20, 330, "Consulta"), (370, 640, "PostgreSQL puro"), (1030, 1000, "Redis otimizado: o que fica guardado"),
            (2050, 570, "PostgreSQL + Redis")]
    heads = {"PostgreSQL puro": PG, "Redis otimizado: o que fica guardado": RD, "PostgreSQL + Redis": CA, "Consulta": INK}
    for x, w, t in cols:
        text(ax, x, 30, t, 30, heads[t], "bold")
        ax.plot([x, x + w], [62, 62], color=heads[t], lw=4)
    rows_y = [90, 400, 710]
    L = d["latency"]
    # Q1
    y = rows_y[0]
    text(ax, 20, y + 60, "Q1", 44, weight="bold")
    text(ax, 20, y + 120, "Busca por ID", 28, MUTED)
    text(ax, 20, y + 160, "1 leitura", 26, MUTED)
    text(ax, 370, y + 60, "Índice da chave primária", 28, weight="bold")
    text(ax, 370, y + 110, "acha a linha 500.001 na tabela readings", 26, MUTED)
    text(ax, 370, y + 160, f"{ms(L['Q1']['postgres']['p50_ms'])}", 30, PG, "bold")
    # hash desenhado
    rect(ax, 1030, y + 20, 560, 250, fill="white", edge=RD, lw=2.5)
    mono(ax, 1050, y + 50, "iot:reading:500001", 24, RD, weight="bold")
    mono(ax, 1520, y + 50, "HASH", 22, MUTED)
    for k, (f, v) in enumerate([("sensor_id", "1"), ("ts", "1793641200"), ("temperature_centi", "3059"), ("humidity_centi", "4573")]):
        yy = y + 100 + k * 40
        rect(ax, 1050, yy - 18, 520, 36, fill=ROW, edge=ROW, lw=0)
        mono(ax, 1062, yy, f, 22)
        mono(ax, 1350, yy, v, 22)
    text(ax, 1620, y + 120, "HGETALL", 28, RD, "bold")
    text(ax, 1620, y + 162, "1 comando, 1 chave", 26, MUTED)
    text(ax, 1620, y + 210, f"{ms(L['Q1']['redis_optimized']['p50_ms'])}", 30, RD, "bold")
    # Q2
    y = rows_y[1]
    ax.plot([20, 2010], [y - 15, y - 15], color=GRID, lw=2)
    text(ax, 20, y + 60, "Q2", 44, weight="bold")
    text(ax, 20, y + 120, "Histórico de", 28, MUTED)
    text(ax, 20, y + 160, "um sensor", 28, MUTED)
    text(ax, 20, y + 200, "200 leituras", 26, MUTED)
    text(ax, 370, y + 60, "Índice (sensor, instante)", 28, weight="bold")
    text(ax, 370, y + 110, "percorre o índice e lê 200 linhas", 26, MUTED)
    text(ax, 370, y + 150, "em ordem de tempo", 26, MUTED)
    text(ax, 370, y + 200, f"{ms(L['Q2']['postgres']['p50_ms'])}", 30, PG, "bold")
    rect(ax, 1030, y + 20, 560, 250, fill="white", edge=RD, lw=2.5)
    mono(ax, 1050, y + 50, "…:sensor:501:full", 24, RD, weight="bold")
    mono(ax, 1520, y + 50, "ZSET", 22, MUTED)
    mono(ax, 1050, y + 92, "score (ts)   membro (linha inteira)", 19, MUTED)
    for k, (s, m) in enumerate([("1793491200", "501,501,1793491200,2459,3573"), ("1793491500", "1501,501,1793491500,2466,3586"),
                                ("1793491800", "2501,501,1793491800,2473,3599")]):
        yy = y + 134 + k * 40
        rect(ax, 1050, yy - 18, 520, 36, fill=ROW, edge=ROW, lw=0)
        mono(ax, 1058, yy, s, 18)
        mono(ax, 1200, yy, m, 18)
    mono(ax, 1062, y + 252, "…  5.000 membros por sensor, ordenados por ts", 18, MUTED)
    text(ax, 1620, y + 120, "ZRANGE … LIMIT 200", 28, RD, "bold")
    text(ax, 1620, y + 162, "1 comando devolve as", 26, MUTED)
    text(ax, 1620, y + 198, "200 linhas completas", 26, MUTED)
    text(ax, 1620, y + 245, f"{ms(L['Q2']['redis_optimized']['p50_ms'])}", 30, RD, "bold")
    # Q3
    y = rows_y[2]
    ax.plot([20, 2010], [y - 15, y - 15], color=GRID, lw=2)
    text(ax, 20, y + 60, "Q3", 44, weight="bold")
    text(ax, 20, y + 120, "Resumo de", 28, MUTED)
    text(ax, 20, y + 160, "todas as leituras", 28, MUTED)
    text(ax, 370, y + 60, "Agrega na hora", 28, weight="bold")
    text(ax, 370, y + 110, "conta, soma, mín. e máx. sobre", 26, MUTED)
    text(ax, 370, y + 150, f"{br(d['records'] / 1e6, 0)} milhões de linhas", 26, MUTED)
    text(ax, 370, y + 200, f"{ms(L['Q3']['postgres']['p50_ms'])}", 30, PG, "bold")
    rect(ax, 1030, y + 20, 560, 250, fill="white", edge=RD, lw=2.5)
    mono(ax, 1050, y + 50, "…:day:<dia>", 24, RD, weight="bold")
    mono(ax, 1520, y + 50, "HASH", 22, MUTED)
    mono(ax, 1050, y + 92, "campo = sensor   valor = 8 números", 19, MUTED)
    for k, (s, m) in enumerate([("1", "contagem, somas, alertas,"), ("2", "mín., máx., 1º e último ts"), ("…", "até 1.000 sensores")]):
        yy = y + 134 + k * 40
        rect(ax, 1050, yy - 18, 520, 36, fill=ROW, edge=ROW, lw=0)
        mono(ax, 1062, yy, s, 20)
        mono(ax, 1130, yy, m, 20)
    mono(ax, 1062, y + 252, f"18 hashes (um por dia), agregados já calculados", 18, MUTED)
    text(ax, 1620, y + 120, "1 HMGET por dia", 28, RD, "bold")
    text(ax, 1620, y + 162, "soma os dias prontos;", 26, MUTED)
    text(ax, 1620, y + 198, "as bordas usam o ZSET", 26, MUTED)
    text(ax, 1620, y + 245, f"{ms(L['Q3']['redis_optimized']['p50_ms'])}", 30, RD, "bold")
    # coluna do cache, uma explicação para as três consultas
    x = 2050
    text(ax, x, 150, "1ª vez (falta)", 28, weight="bold")
    text(ax, x, 195, "faz o caminho do PostgreSQL", 26, MUTED)
    text(ax, x, 235, "e guarda a resposta no Redis", 26, MUTED)
    arrow(ax, (x + 30, 280), (x + 30, 360), color=CA)
    text(ax, x, 410, "Próximas vezes (acerto)", 28, CA, "bold")
    text(ax, x, 455, "1 GET da resposta pronta", 26, MUTED)
    text(ax, x, 495, "(chave inclui a versão do sensor)", 24, MUTED)
    text(ax, x, 580, "Acerto medido", 26, MUTED)
    for k, q in enumerate(("Q1", "Q2", "Q3")):
        text(ax, x, 630 + k * 48, f"{q}  {ms(L[q]['cache_hit']['p50_ms'])}", 30, CA, "bold")
    text(ax, x, 800, "Falta medida", 26, MUTED)
    text(ax, x, 848, f"Q3  {ms(L['Q3']['cache_miss']['p50_ms'])}", 30, INK, "bold")
    text(ax, x, 893, "≈ PostgreSQL puro", 24, MUTED)
    save(fig, "caminhos_leitura.png")


# ------------------------------------------------------------------ Axis Bank
def axis_fluxo():
    W, H = 2100, 1000
    fig, ax = canvas(W, H)
    text(ax, 10, 40, "ANTES", 28, MUTED, "bold")
    node(ax, 10, 80, 420, 150, "Aplicativo", "pede dados da conta", size=32)
    node(ax, 640, 80, 760, 150, "Tabelas do sistema bancário", "banco relacional tradicional", edge=PG, lw=3, size=32)
    arrow(ax, (430, 155), (640, 155))
    rect(ax, 1520, 80, 570, 150, fill=ROW, edge=ROW, lw=0)
    text(ax, 1545, 125, "170 ms de espera", 34, INK, "bold")
    text(ax, 1545, 180, "mudanças da agência não apareciam", 26, MUTED)
    ax.plot([10, W - 10], [300, 300], color=GRID, lw=2)
    text(ax, 10, 350, "DEPOIS", 28, CA, "bold")
    node(ax, 10, 390, 560, 150, "Tabelas do sistema bancário", "replicadas para um banco local", edge=PG, lw=3, size=30)
    node(ax, 720, 390, 640, 150, "Redis Data Integration", "captura e filtra cada mudança", edge=CA, lw=3, size=30)
    node(ax, 1510, 390, 580, 150, "Redis (hashes)", "9 tabelas prontas para leitura", fill=RD, edge=RD, color="white", size=32)
    arrow(ax, (570, 465), (720, 465))
    arrow(ax, (1360, 465), (1510, 465))
    node(ax, 1510, 640, 580, 150, "Aplicativo", "lê do Redis", size=32)
    arrow(ax, (1800, 540), (1800, 640))
    rect(ax, 10, 640, 1350, 150, fill=ROW, edge=ROW, lw=0)
    text(ax, 40, 690, "40 ms de espera: 76% menos", 38, CA, "bold")
    text(ax, 40, 745, "4,25× mais rápido que consultar as tabelas do sistema bancário", 26, INK)
    text(ax, 10, 860, "Mesma ideia do cenário PostgreSQL + Redis: a fonte continua no banco relacional", 26, INK)
    text(ax, 10, 905, "e o Redis guarda uma cópia pronta para leitura. No Axis a cópia é atualizada a cada mudança;", 26, INK)
    text(ax, 10, 950, "no projeto ela é criada na primeira consulta e invalidada na escrita.", 26, INK)
    save(fig, "axis_fluxo.png")


def main():
    d = load()
    OUT.mkdir(parents=True, exist_ok=True)
    resumo = dict(d)
    resumo["concurrency"] = {q: {v: {str(n): e for n, e in x.items()} for v, x in vs.items()}
                             for q, vs in d["concurrency"].items()}
    (OUT / "resumo.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=1) + "\n")
    antes_depois(d)
    concorrencia(d)
    cache_aside_fluxo(d)
    caminhos_leitura(d)
    axis_fluxo()


if __name__ == "__main__":
    main()
