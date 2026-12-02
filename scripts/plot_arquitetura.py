"""Figuras dos slides de arquitetura e da tabela comparativa dos três tipos.

Gera, em results/benchmark_completo/graficos/:
- arquitetura_projeto.png: caminho de uma consulta pela API até PostgreSQL, Redis e cache-aside;
- redis_por_dentro.png: laço de eventos, estruturas em memória e AOF;
- tres_tipos_tabela.png: PostgreSQL × Redis × cache-aside (números lidos do relatório).

Uso: python -m scripts.plot_arquitetura [--report results/benchmark_completo/cache_aside_5M.json]
"""
import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "benchmark_completo" / "graficos"
PG, RD, CA = "#2F62A8", "#D55C46", "#6E4FA3"
BLUE, CARD, EDGE, INK, MUTED, DARK = "#4F7DB2", "#F4F7FA", "#AEC7DF", "#222222", "#555555", "#182A39"
W, H, DPI = 2640, 975, 150
plt.rcParams.update({"font.family": ["Inter", "Roboto", "DejaVu Sans"], "text.color": INK,
                     "savefig.transparent": True})


def pt(px):
    """Tamanho em pixels da imagem final → pontos do matplotlib."""
    return px * 72 / DPI


def canvas():
    fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)
    ax.axis("off")
    return fig, ax


def box(ax, x, y, w, h, fill=CARD, edge=EDGE, lw=2.5, r=18, z=1):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                                facecolor=fill, edgecolor=edge, linewidth=lw, zorder=z))


def header(ax, x, y, w, text, color=BLUE, h=78):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=18",
                                facecolor=color, edgecolor=color, linewidth=0, zorder=2))
    ax.add_patch(plt.Rectangle((x, y + h - 20), w, 20, facecolor=color, edgecolor=color, zorder=2))
    ax.text(x + 28, y + h / 2, text, fontsize=pt(36), fontweight="bold", color="white", va="center", zorder=3)


def text(ax, x, y, s, size=30, color=INK, weight="normal", ha="left", va="center", z=4, **kw):
    ax.text(x, y, s, fontsize=pt(size), color=color, fontweight=weight, ha=ha, va=va, zorder=z, **kw)


def arrow(ax, a, b, color=INK, lw=4, dashed=False, rad=0.0):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=34, color=color, linewidth=lw,
                                 linestyle=(0, (6, 4)) if dashed else "-", shrinkA=0, shrinkB=0,
                                 connectionstyle=f"arc3,rad={rad}", zorder=5))


def chip(ax, x, y, w, h, title, sub, color):
    box(ax, x, y, w, h, fill="white", edge=color, lw=4, r=14, z=3)
    text(ax, x + 26, y + h * 0.36, title, 32, color, "bold")
    text(ax, x + 26, y + h * 0.72, sub, 25, MUTED)


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=DPI)
    plt.close(fig)
    print(OUT / name)


def arquitetura():
    fig, ax = canvas()
    # Clientes
    text(ax, 20, 150, "Quem consulta", 28, MUTED, "bold")
    box(ax, 20, 200, 400, 200, fill="white")
    text(ax, 50, 265, "Painel web", 34, INK, "bold")
    text(ax, 50, 330, "navegador · HTTP/JSON", 25, MUTED)
    box(ax, 20, 470, 400, 200, fill="white")
    text(ax, 50, 535, "Benchmarks e testes", 34, INK, "bold")
    text(ax, 50, 600, "HTTP ou as mesmas classes", 25, MUTED)
    arrow(ax, (420, 300), (520, 420), INK, 3.5)
    arrow(ax, (420, 570), (520, 520), INK, 3.5)

    # API
    box(ax, 520, 40, 680, 900)
    header(ax, 520, 40, 680, "API FastAPI · app/main.py")
    text(ax, 550, 165, "pool de até 16 conexões por banco", 25, MUTED)
    text(ax, 550, 225, "?source= escolhe o caminho:", 27, INK, "bold")
    chip(ax, 550, 270, 620, 170, "PostgresStore", "SQL com índices", PG)
    chip(ax, 550, 480, 620, 170, "CacheAsideStore", "Redis primeiro, SQL se faltar", CA)
    chip(ax, 550, 690, 620, 170, "RedisOptimizedStore", "scripts Lua atômicos", RD)

    # Bancos
    box(ax, 1660, 40, 960, 420, fill="white", edge=PG, lw=4)
    header(ax, 1660, 40, 960, "PostgreSQL · relacional, em disco", PG)
    for i, s in enumerate(["tabelas sensors e readings (FK, UNIQUE)", "índices B-tree por sensor e instante",
                           "view diária pré-agregada", "WAL: o COMMIT só volta depois do disco"]):
        text(ax, 1695, 165 + i * 75, "•  " + s, 28)
    box(ax, 1660, 520, 960, 420, fill="white", edge=RD, lw=4)
    header(ax, 1660, 520, 960, "Redis · tudo em memória", RD)
    for i, s in enumerate(["como banco: hash, sorted set, agregado por dia", "como cache: cópias iot:cache:* por 5 min",
                           "1 thread executa um comando por vez", "AOF: log de escritas gravado a cada 1 s"]):
        text(ax, 1695, 645 + i * 75, "•  " + s, 28)

    # Caminhos
    arrow(ax, (1170, 355), (1660, 300), PG, 5)
    arrow(ax, (1170, 775), (1660, 775), RD, 5)
    arrow(ax, (1170, 590), (1660, 640), CA, 5)
    text(ax, 1415, 655, "1. procura a cópia", 25, CA, "bold", ha="center")
    arrow(ax, (1170, 530), (1660, 420), CA, 5, dashed=True)
    text(ax, 1395, 372, "2. se faltar: consulta", 25, CA, "bold", ha="center")
    text(ax, 1395, 406, "e guarda a cópia", 25, CA, "bold", ha="center")
    save(fig, "arquitetura_projeto.png")


def redis_por_dentro():
    fig, ax = canvas()
    text(ax, 20, 150, "Clientes · TCP", 28, MUTED, "bold")
    for i, (a, b) in enumerate([("API", "pool de conexões"), ("benchmark", "vários processos"), ("redis-cli", "terminal")]):
        y = 200 + i * 210
        box(ax, 20, y, 340, 160, fill="white")
        text(ax, 48, y + 58, a, 32, INK, "bold")
        text(ax, 48, y + 112, b, 24, MUTED)
        arrow(ax, (360, y + 80), (470, 480), INK, 3)

    # Laço de eventos
    box(ax, 470, 40, 640, 900)
    header(ax, 470, 40, 640, "1 thread · laço de eventos", DARK)
    text(ax, 500, 170, "fila de comandos", 26, MUTED, "bold")
    for i, (cmd, col) in enumerate([("HGETALL", RD), ("ZRANGE", RD), ("EVALSHA (Lua)", RD), ("SET … EX 300", CA)]):
        y = 205 + i * 95
        box(ax, 500, y, 380, 75, fill="white", edge=col, lw=3, r=12, z=3)
        text(ax, 525, y + 38, cmd, 28, col, "bold", family="DejaVu Sans Mono")
    arrow(ax, (900, 245), (1000, 245), INK, 3)
    text(ax, 1010, 245, "1 por\nvez", 26, INK, "bold", va="center", linespacing=1.1)
    for i, s in enumerate(["cada comando roda inteiro,", "sem locks entre clientes;", "um script Lua também é atômico.",
                           "Rápido, mas usa ~1 núcleo", "de CPU por instância."]):
        text(ax, 500, 625 + i * 56, s, 27, INK if i < 3 else RD, "bold" if i >= 3 else "normal")

    # Memória
    box(ax, 1240, 40, 1380, 560, fill="white", edge=RD, lw=4)
    header(ax, 1240, 40, 1380, "Memória RAM · estruturas prontas", RD)
    cells = [("HASH", "iot:reading:500001", "campos de uma leitura"),
             ("SORTED SET", "iot:opt:v2:sensor:1:full", "leituras ordenadas pelo instante"),
             ("HASH binário", "iot:opt:v2:day:<dia>", "agregado de cada sensor no dia"),
             ("STRING com TTL", "iot:cache:…", "cópia do cache-aside, 5 min")]
    for i, (kind, key, desc) in enumerate(cells):
        x = 1270 + (i % 2) * 670
        y = 150 + (i // 2) * 220
        box(ax, x, y, 640, 195, fill=CARD, edge=EDGE, r=14, z=3)
        text(ax, x + 24, y + 42, kind, 29, RD if i < 3 else CA, "bold")
        text(ax, x + 24, y + 98, key, 25, INK, family="DejaVu Sans Mono")
        text(ax, x + 24, y + 152, desc, 25, MUTED)
    arrow(ax, (1110, 330), (1240, 330), INK, 4)
    text(ax, 1175, 300, "lê e\nescreve", 22, MUTED, ha="center", va="bottom", linespacing=1.0)

    # Disco
    box(ax, 1240, 660, 1380, 280, fill="white", edge=EDGE, lw=3)
    header(ax, 1240, 660, 1380, "Disco · AOF everysec", MUTED, h=70)
    for i, s in enumerate(["toda escrita entra num log; fsync a cada 1 s (pode perder até ~1 s)",
                           "ao reiniciar, o Redis relê o log  ·  noeviction: memória cheia gera erro"]):
        text(ax, 1270, 780 + i * 72, s, 27)
    arrow(ax, (1110, 800), (1240, 800), INK, 4, dashed=True)
    text(ax, 1175, 770, "escritas", 22, MUTED, ha="center", va="bottom")
    save(fig, "redis_por_dentro.png")


def br(v, digits):
    return f"{v:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_ms(v):
    return br(v, 3 if v < 1 else (2 if v < 10 else (1 if v < 100 else 0))) + " ms"


def tabela(report):
    data = json.loads(Path(report).read_text())
    lat = {r["operation"]: r for r in data["latency_p50_ms"]}
    ops = {}
    for c in data["cells"]:
        if c["clients"] == 16:
            ops[(c["operation"], c["variant"])] = c["ops_per_second"]

    def row_lat(op):
        r = lat[op]
        vals = [r["postgres"], r["redis_optimized"], r["cache_hit"]]
        best = vals.index(min(vals))
        cells = [fmt_ms(vals[0]), fmt_ms(vals[1]), f"{fmt_ms(vals[2])}  (falta {fmt_ms(r['cache_miss'])})"]
        return cells, best

    w = lat["W_crud"]
    wv = [w["postgres"], w["redis_optimized"], w["cache_aside"]]
    t16 = [ops[("Q3_resumo_total", v)] for v in ("postgres", "redis_optimized", "cache_aside")]
    rows = [("Busca por ID", *row_lat("Q1_id")),
            ("Resumo de tudo", *row_lat("Q3_resumo_total")),
            ("Janela de 45 min", *row_lat("Q3_resumo_janela_45min")),
            ("Escrita (ciclo)", [fmt_ms(v) for v in wv], wv.index(min(wv))),
            ("Resumo de tudo, 16 clientes", [br(v, 1 if v < 10 else 0) + " op/s" for v in t16], t16.index(max(t16))),
            ("Dado sempre atual?", ["sim", "sim", "sim: a escrita invalida a cópia"], None),
            ("Se o servidor cair", ["WAL: nada confirmado se perde", "AOF: perde até ~1 s", "cópias somem; o SQL continua"], None),
            ("Melhor para", ["consultas variadas e integridade", "muita escrita, estrutura pronta", "leituras que se repetem"], None)]

    fig, ax = canvas()
    cols = [(0, 560), (570, 680), (1262, 655), (1929, 700)]
    heads = [("", DARK), ("PostgreSQL", PG), ("Redis (banco)", RD), ("PG + cache-aside", CA)]
    light = {1: "#E4ECF7", 2: "#F9E3DE", 3: "#ECE6F6"}
    top, hh = 10, 95
    rh = (H - top - hh - 10) / len(rows)
    for (x, w_), (s, col) in zip(cols, heads):
        if s:
            box(ax, x, top, w_, hh, fill=col, edge=col, r=12)
            text(ax, x + w_ / 2, top + hh / 2, s, 36, "white", "bold", ha="center")
    for i, (label, cells, best) in enumerate(rows):
        y = top + hh + 8 + i * rh
        if i % 2 == 0:
            ax.add_patch(plt.Rectangle((0, y), W, rh, facecolor="#F6F8FB", edgecolor="none", zorder=0))
        ax.plot([0, W], [y + rh, y + rh], color="#DCE3EA", lw=1.5, zorder=1)
        text(ax, 20, y + rh / 2, label, 31, BLUE, "bold")
        for j, s in enumerate(cells, start=1):
            x, w_ = cols[j]
            win = best is not None and best == j - 1
            if win:
                box(ax, x + 6, y + 8, w_ - 12, rh - 16, fill=light[j], edge=light[j], r=10, z=1)
            text(ax, x + w_ / 2, y + rh / 2, s + ("  ★" if win else ""), 30, INK, "bold" if win else "normal",
                 ha="center")
    save(fig, "tres_tipos_tabela.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", default=str(ROOT / "results" / "benchmark_completo" / "cache_aside_5M.json"))
    args = parser.parse_args()
    arquitetura()
    redis_por_dentro()
    tabela(args.report)
