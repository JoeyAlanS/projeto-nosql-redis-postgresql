"""Prints do painel comparando PostgreSQL, Redis e PostgreSQL + cache-aside.

Abre o painel (API rodando em http://127.0.0.1:8000), esvazia o cache (INCR iot:cache:gen)
e executa cada comparação duas vezes: a 1ª é uma falta no cache, a 2ª um acerto.
Faz isso para a busca por ID e para o resumo de todas as leituras, salva os recortes em
results/prints/ e monta prints_tres_caminhos.png (2640×975) para os slides.

Os tempos são de uma execução ao vivo; as medianas ficam em results/benchmark_completo/.
Requer: pip install playwright pillow && python -m playwright install chromium
Uso: python -m scripts.capture_prints [--url http://127.0.0.1:8000/]
"""
import argparse
import asyncio
import json
import os
from pathlib import Path

import redis
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "prints"
FONTS = [Path("/usr/share/fonts/opentype/inter"), Path("/usr/share/fonts/truetype/dejavu")]


def bump_cache():
    r = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:56379/0"))
    return r.incr("iot:cache:gen")


async def capture(url):
    from playwright.async_api import async_playwright

    async def run(page, name):
        await page.click("#lookup")
        await page.wait_for_function("!document.getElementById('lookup').disabled", timeout=60000)
        await page.wait_for_timeout(400)
        bb = await (await page.query_selector(".comparison-grid article.panel")).bounding_box()
        m = 10
        await page.screenshot(path=str(OUT / f"{name}.png"),
                              clip={"x": bb["x"] - m, "y": bb["y"] - m, "width": bb["width"] + 2 * m,
                                    "height": bb["height"] + 2 * m})
        return await page.eval_on_selector_all("#live-bars .bar-row",
                                               "rs=>rs.map(r=>r.innerText.replace(/\\n/g,' | '))")

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        await page.goto(url, wait_until="networkidle")
        await page.wait_for_timeout(3000)
        await page.locator("#comparison").scroll_into_view_if_needed()
        for _ in range(2):  # aquece as conexões antes de esvaziar o cache
            await page.click("#lookup")
            await page.wait_for_function("!document.getElementById('lookup').disabled")
        times = {}
        bump_cache()
        times["id_falta"] = await run(page, "id_falta")
        times["id_acerto"] = await run(page, "id_acerto")
        await page.select_option("#compare-op", "summary")
        await page.wait_for_function("!document.getElementById('lookup').disabled", timeout=60000)
        bump_cache()
        times["resumo_falta"] = await run(page, "resumo_falta")
        times["resumo_acerto"] = await run(page, "resumo_acerto")
        await browser.close()
    return times


def font(name, size):
    for folder in FONTS:
        if (folder / name).exists():
            return ImageFont.truetype(str(folder / name), size)
    return ImageFont.load_default()


def compose():
    bold, reg = font("Inter-Bold.otf", 46), font("Inter-Regular.otf", 34)
    names = [["id_falta", "id_acerto"], ["resumo_falta", "resumo_acerto"]]
    ims = [[Image.open(OUT / f"{n}.png").convert("RGBA") for n in row] for row in names]
    cw = max(im.width for row in ims for im in row)
    rh = [max(im.height for im in row) for row in ims]
    gapx, gapy, head = 60, 36, 120
    width, height = 2 * cw + gapx, head + sum(rh) + gapy
    grid = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(grid)
    heads = [("1ª vez", "falta no cache: vai ao PostgreSQL", "#8A6BBF"),
             ("2ª vez", "acerto: responde do Redis", "#5B3D99")]
    for c, (a, b, color) in enumerate(heads):
        x = c * (cw + gapx) + 8
        draw.text((x, 20), a, font=bold, fill=color)
        draw.text((x + draw.textlength(a + "  ", font=bold), 30), b, font=reg, fill="#333333")
    y = head
    for r, row in enumerate(ims):
        for c, im in enumerate(row):
            x0 = c * (cw + gapx)
            grid.alpha_composite(im, (x0, y))
            draw.rounded_rectangle((x0, y, x0 + im.width - 1, y + im.height - 1), radius=6, outline="#C9D3DD", width=3)
        y += rh[r] + gapy
    canvas = Image.new("RGBA", (2640, 975), (0, 0, 0, 0))
    scale = min(2640 / width, 975 / height)
    grid = grid.resize((round(width * scale), round(height * scale)), Image.LANCZOS)
    canvas.alpha_composite(grid, ((2640 - grid.width) // 2, (975 - grid.height) // 2))
    canvas.save(OUT / "prints_tres_caminhos.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000/")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    times = asyncio.run(capture(args.url))
    (OUT / "prints_tempos.json").write_text(json.dumps(times, ensure_ascii=False, indent=1) + "\n")
    compose()
    print(json.dumps(times, ensure_ascii=False, indent=1))
