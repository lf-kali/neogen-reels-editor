"""Fase 3: capa a partir do melhor frame do vídeo (antes da legenda).

1. Candidatos: frames a 4 por segundo, em 270x480 e cinza. A nitidez é a variância
   do Laplaciano (numpy, sem OpenCV). Frames abaixo de metade da mediana de nitidez
   são descartados como borrados. O vídeo (sem 0,3 s em cada ponta) é dividido em 4
   faixas, e o frame mais nítido de cada faixa vira candidato.
2. Folha de contato (JPG) com os 4 candidatos e o segundo de cada um.
3. capa-frame.png: o frame escolhido limpo, 1080x1920, para o Claude montar outras
   versões no canvas de design.
4. capa.png (com título): título em Inter ExtraBold, palavra de destaque em amarelo-sol,
   logo pequena. Tudo dentro da área 3:4 do centro (1080x1440, y de 240 a 1680),
   porque o grid do perfil corta o 9:16. Fora dessa área a capa é igual ao frame.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import marca, video
from ..textos import indice_destaque

FPS_AMOSTRA = 4
AMOSTRA_L, AMOSTRA_A = 270, 480
PONTA = 0.3  # segundos ignorados no começo e no fim (transição, quadro preto)
BORRADO = 0.5  # nitidez abaixo de 50% da mediana = borrado
N_CANDIDATOS = 4
AREA_34 = (240, 1680)  # y de cima e de baixo da área 3:4 central (1080x1440)
MARGEM = 90  # margem dos lados e das bordas da área 3:4
TITULO_MAX_PALAVRAS = 5
TITULO_TAMANHO, TITULO_MINIMO = 132, 72
TITULO_LINHAS = 3
CONTORNO = 6
LOGO_LARGURA = 260
FOLHA_L, FOLHA_A = 405, 720  # cada candidato na folha de contato


@dataclass(frozen=True)
class Candidato:
    segundo: float
    nitidez: float


# ------------------------------------------------------------------ candidatos


def nitidez(cinza: np.ndarray) -> float:
    """Variância do Laplaciano 3x3 (quanto maior, mais nítido)."""
    g = cinza.astype(np.float32)
    lap = g[1:-1, :-2] + g[1:-1, 2:] + g[:-2, 1:-1] + g[2:, 1:-1] - 4 * g[1:-1, 1:-1]
    return float(lap.var())


def amostrar(origem: Path) -> list[tuple[float, np.ndarray]]:
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(origem),
         "-vf", f"fps={FPS_AMOSTRA},scale={AMOSTRA_L}:{AMOSTRA_A},format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
    )
    if r.returncode != 0:
        raise video.ErroVideo(f"Não consegui ler os frames: {r.stderr.decode(errors='ignore')[-300:]}")
    quadros = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, AMOSTRA_A, AMOSTRA_L)
    return [(k / FPS_AMOSTRA, q) for k, q in enumerate(quadros)]


def escolher(amostras: list[tuple[float, float]], duracao: float, n: int = N_CANDIDATOS) -> list[Candidato]:
    """(segundo, nitidez) -> até n candidatos nítidos, um por faixa do vídeo, em ordem de tempo."""
    uteis = [(t, s) for t, s in amostras if PONTA <= t <= duracao - PONTA] or list(amostras)
    if not uteis:
        return []
    corte = BORRADO * float(np.median([s for _, s in uteis]))
    nitidas = [(t, s) for t, s in uteis if s >= corte] or uteis
    ini, fim = uteis[0][0], uteis[-1][0] + 1e-6
    passo = (fim - ini) / n
    escolhidos: list[tuple[float, float]] = []
    for k in range(n):
        faixa = [(t, s) for t, s in nitidas if ini + k * passo <= t < ini + (k + 1) * passo]
        if faixa:
            escolhidos.append(max(faixa, key=lambda x: x[1]))
    # Faixa toda borrada: completa com o frame nítido mais distante dos já escolhidos.
    while len(escolhidos) < n:
        livres = [x for x in nitidas if x not in escolhidos]
        if not livres:
            break
        escolhidos.append(max(livres, key=lambda x: min((abs(x[0] - t) for t, _ in escolhidos), default=x[1])))
    return [Candidato(round(t, 2), round(s, 1)) for t, s in sorted(escolhidos)]


def candidatos(origem: Path, duracao: float) -> list[Candidato]:
    return escolher([(t, nitidez(q)) for t, q in amostrar(origem)], duracao)


# ------------------------------------------------------------------ frames e folha


def extrair_quadro(origem: Path, segundo: float, destino: Path) -> Path:
    video.rodar(["-ss", f"{segundo:.3f}", "-i", str(origem), "-frames:v", "1",
                 "-vf", f"scale={video.LARGURA}:{video.ALTURA}", str(destino)])
    if not Path(destino).is_file():
        raise video.ErroVideo(f"Não consegui tirar o frame do segundo {segundo:.2f}: escolha um momento um pouco antes.")
    return destino


def _fonte(pasta_fontes: Path, tamanho: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(Path(pasta_fontes) / marca.ARQUIVO_FONTE_TITULO), tamanho)


def folha_de_contato(origem: Path, lista: list[Candidato], destino: Path, pasta_fontes: Path, tmp: Path) -> None:
    """Grade 2x2 com os candidatos e o número e o segundo de cada um."""
    respiro, rotulo = 24, 64
    colunas = 2
    linhas = (len(lista) + 1) // 2 or 1
    folha = Image.new("RGB", (colunas * FOLHA_L + (colunas + 1) * respiro,
                              linhas * (FOLHA_A + rotulo) + (linhas + 1) * respiro), marca.GRAFITE)
    desenho = ImageDraw.Draw(folha)
    fonte = _fonte(pasta_fontes, 40)
    for k, c in enumerate(lista):
        quadro = Image.open(extrair_quadro(origem, c.segundo, tmp / f"candidato-{k}.png")).convert("RGB")
        x = respiro + (k % colunas) * (FOLHA_L + respiro)
        y = respiro + (k // colunas) * (FOLHA_A + rotulo + respiro)
        folha.paste(quadro.resize((FOLHA_L, FOLHA_A), Image.LANCZOS), (x, y))
        texto = f"{k + 1} · {c.segundo:.1f} s".replace(".", ",")
        desenho.text((x + FOLHA_L / 2, y + FOLHA_A + rotulo / 2), texto, font=fonte, fill=marca.BRANCO, anchor="mm")
    folha.save(destino, "JPEG", quality=88)


# ------------------------------------------------------------------ capa


def validar_titulo(titulo: str, destaque: str | None) -> None:
    palavras = titulo.split()
    if not palavras:
        raise ValueError("O título da capa está vazio.")
    if len(palavras) > TITULO_MAX_PALAVRAS:
        raise ValueError(f"O título da capa tem {len(palavras)} palavras; o máximo é {TITULO_MAX_PALAVRAS}.")
    indice_destaque(titulo, destaque)


def _quebrar(palavras: list[str], fonte, largura: int) -> list[list[int]]:
    """Índices das palavras de cada linha, sem passar de `largura`."""
    linhas, atual = [], []
    for k, p in enumerate(palavras):
        teste = " ".join(palavras[j] for j in atual + [k])
        if atual and fonte.getlength(teste) > largura:
            linhas.append(atual)
            atual = []
        atual.append(k)
    return linhas + [atual] if atual else linhas


def _layout(palavras: list[str], pasta_fontes: Path):
    largura = video.LARGURA - 2 * MARGEM
    for tamanho in range(TITULO_TAMANHO, TITULO_MINIMO - 1, -6):
        fonte = _fonte(pasta_fontes, tamanho)
        linhas = _quebrar(palavras, fonte, largura)
        if len(linhas) <= TITULO_LINHAS and all(fonte.getlength(palavras[ls[0]]) <= largura for ls in linhas):
            return fonte, linhas
    fonte = _fonte(pasta_fontes, TITULO_MINIMO)
    return fonte, _quebrar(palavras, fonte, largura)


def _degrade(altura: int, opacidade: float, cheio: tuple[int, int]) -> Image.Image:
    """Faixa preta atrás do texto (para ler bem em qualquer frame): sobe do zero até `opacidade`
    no trecho `cheio` (y dentro da faixa) e volta a zero, sem linha dura nas bordas."""
    y = np.arange(altura)
    a = np.interp(y, [0, cheio[0], cheio[1], altura - 1], [0.0, opacidade, opacidade, 0.0])
    alfa = (np.repeat(a[:, None], video.LARGURA, axis=1) * 255).astype(np.uint8)
    camada = Image.new("RGBA", (video.LARGURA, altura), (0, 0, 0, 0))
    camada.putalpha(Image.fromarray(alfa, "L"))
    return camada


def desenhar(quadro: Path, titulo: str, destaque: str | None, logo: Path | None, pasta_fontes: Path,
             destino: Path) -> dict:
    """Desenha título e logo dentro da área 3:4 e grava a capa em PNG 1080x1920."""
    validar_titulo(titulo, destaque)
    capa = Image.open(quadro).convert("RGBA")
    topo, base = AREA_34
    palavras = titulo.split()
    k_dest = indice_destaque(titulo, destaque)
    fonte, linhas = _layout(palavras, pasta_fontes)
    longas = [p for p in palavras if fonte.getlength(p) > video.LARGURA - 2 * MARGEM]
    if longas:
        raise ValueError(f"A palavra {longas[0]!r} não cabe na largura da capa nem no menor tamanho. "
                         "Use uma palavra mais curta.")
    altura_linha = int(fonte.size * 1.12)
    y0 = topo + MARGEM
    fim_titulo = y0 + altura_linha * len(linhas)
    altura = min(fim_titulo + 200, base) - topo
    capa.alpha_composite(_degrade(altura, 0.55, (y0 - topo, fim_titulo - topo)), (0, topo))
    texto = Image.new("RGBA", capa.size, (0, 0, 0, 0))
    sombra = Image.new("RGBA", capa.size, (0, 0, 0, 0))
    d_texto, d_sombra = ImageDraw.Draw(texto), ImageDraw.Draw(sombra)
    espaco = fonte.getlength(" ")
    for n, ids in enumerate(linhas):
        largura = fonte.getlength(" ".join(palavras[k] for k in ids))
        x, y = (video.LARGURA - largura) / 2, y0 + n * altura_linha
        for k in ids:
            cor = marca.AMARELO_SOL if k == k_dest else marca.BRANCO
            d_sombra.text((x, y + 8), palavras[k], font=fonte, fill=(0, 0, 0, 150))
            d_texto.text((x, y), palavras[k], font=fonte, fill=cor, stroke_width=CONTORNO, stroke_fill=marca.GRAFITE)
            x += fonte.getlength(palavras[k]) + espaco
    capa.alpha_composite(sombra.filter(ImageFilter.GaussianBlur(10)))
    capa.alpha_composite(texto)
    caixa_logo = None
    if logo is not None:
        img = Image.open(logo).convert("RGBA")
        img = img.resize((LOGO_LARGURA, round(img.height * LOGO_LARGURA / img.width)), Image.LANCZOS)
        y_logo = base - MARGEM - img.height
        inicio = y_logo - 140
        capa.alpha_composite(_degrade(base - inicio, 0.45, (110, 140 + img.height)), (0, inicio))
        capa.alpha_composite(img, ((video.LARGURA - img.width) // 2, y_logo))
        caixa_logo = [(video.LARGURA - img.width) // 2, y_logo, img.width, img.height]
    capa.convert("RGB").save(destino, "PNG")
    return {"titulo_linhas": [" ".join(palavras[k] for k in ids) for ids in linhas],
            "titulo_caixa_y": [y0, fim_titulo], "logo_caixa": caixa_logo, "area_3x4_y": list(AREA_34)}
