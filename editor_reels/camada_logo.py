"""camada_logo (fase 4): a logo oficial por cima do vídeo, pelo ffmpeg (decisão do Kali, 16/12/2026).

Os arquivos são os PNGs de marca/ (convertidos pelo Kali dos SVGs do design system, 1200 px de largura,
fundo transparente), nos mesmos nomes. Nunca recolorir, filtrar ou derivar uma variante de outra: se
faltar o arquivo, erro pedindo o arquivo. Mescla sempre normal.

Variante auto: escolhida no compor, pela luminosidade média (YAVG) do vídeo base na caixa da logo no
meio do intervalo: acima de 140, a colorida; abaixo, a branca. A branca-grafite (para o azul-marca) só
sai se for pedida.
"""

from __future__ import annotations

import re
import subprocess
from functools import lru_cache
from pathlib import Path

from . import area, video

MONTAGENS = ("horizontal", "empilhada", "simbolo")
VARIANTES = ("auto", "colorida", "branca", "branca-grafite")
SUFIXO = {"colorida": "", "branca": "-branco", "branca-grafite": "-branco-grafite"}
# Altura mínima do design system (px); o símbolo sozinho, 24 px (decisão do Kali, 16/12/2026).
ALTURA_MIN = {"horizontal": 24, "empilhada": 48, "simbolo": 24}
LARGURA_MAX = video.LARGURA
ENTRADAS = ("corte", "sobe", "carimbo", "fade")
SAIDAS = ("corte", "fade")
LIMIAR_YAVG = 140
ENTRADA_S, FADE_S, SOBE_PX, CARIMBO = 0.17, 0.25, 40, 1.35

PADROES = {"montagem": "horizontal", "variante": "auto", "largura": 320, "posicao": "base",
           "entrada": "fade", "saida": "corte"}
CAMPOS = tuple(PADROES)


def nome_arquivo(montagem: str, variante: str) -> str:
    prefixo = "neogen-simbolo" if montagem == "simbolo" else f"neogen-logo-{montagem}"
    return f"{prefixo}{SUFIXO[variante]}.png"


def arquivo(pasta_marca: Path, montagem: str, variante: str) -> Path:
    caminho = Path(pasta_marca) / nome_arquivo(montagem, variante)
    if not caminho.is_file():
        raise ValueError(f"A logo {caminho.name} não está em marca/. Peça o arquivo ao Kali (SVG do design "
                         "system, convertido em PNG); a logo nunca é derivada de outra variante.")
    return caminho


@lru_cache(maxsize=16)
def _tamanho_png(caminho: str) -> tuple[int, int]:
    from PIL import Image

    with Image.open(caminho) as im:
        return im.size


def altura_para(pasta_marca: Path, montagem: str, largura: int) -> int:
    # Todas as variantes de uma montagem têm a mesma proporção: mede pela colorida.
    w, h = _tamanho_png(str(arquivo(pasta_marca, montagem, "colorida")))
    return max(1, round(largura * h / w))


def _escolha(nome: str, valor, opcoes) -> None:
    if valor not in opcoes:
        raise ValueError(f"{nome} {valor!r} não existe. Use um destes: {', '.join(opcoes)}.")


def validar(p: dict, pasta_marca: Path) -> None:
    _escolha("montagem", p["montagem"], MONTAGENS)
    _escolha("variante", p["variante"], VARIANTES)
    _escolha("entrada", p["entrada"], ENTRADAS)
    _escolha("saida", p["saida"], SAIDAS)
    area.validar_posicao(p["posicao"])
    larg = p["largura"]
    if isinstance(larg, bool) or not isinstance(larg, int) or not 1 <= larg <= LARGURA_MAX:
        raise ValueError(f"largura da logo é um inteiro em px, até {LARGURA_MAX}.")
    for variante in (("colorida", "branca") if p["variante"] == "auto" else (p["variante"],)):
        arquivo(pasta_marca, p["montagem"], variante)
    altura = altura_para(pasta_marca, p["montagem"], larg)
    minimo = ALTURA_MIN[p["montagem"]]
    if altura < minimo:
        w, h = _tamanho_png(str(arquivo(pasta_marca, p["montagem"], "colorida")))
        raise ValueError(f"A logo {p['montagem']} precisa de pelo menos {minimo} px de altura (tamanho mínimo do "
                         f"design system): use largura de {-(-minimo * w // h)} px ou mais.")


def _sem(atual: dict | None, restaurar) -> dict:
    """Os parâmetros atuais menos os que voltam ao padrão."""
    return {k: v for k, v in (atual or {}).items() if k not in restaurar}


def normalizar(parcial: dict, pasta_marca: Path, atual: dict | None = None, restaurar=()) -> dict:
    desconhecidos = set(parcial) - set(CAMPOS)
    if desconhecidos:
        raise ValueError(f"Parâmetro(s) que a camada de logo não conhece: {', '.join(sorted(desconhecidos))}.")
    p = {**PADROES, **_sem(atual, restaurar), **parcial}
    p = {k: p[k] for k in CAMPOS}
    validar(p, pasta_marca)
    return p


def geometria(p: dict, pasta_marca: Path) -> tuple[int, int, int, int]:
    """(x, y, largura, altura) da logo no quadro."""
    largura = p["largura"]
    altura = altura_para(pasta_marca, p["montagem"], largura)
    x, y = area.posicionar(p["posicao"], largura, altura)
    return x, y, largura, altura


def avisos(cid: str, camada: dict, pasta_marca: Path, outras: list[dict]) -> list[str]:
    """Fora da área segura e encostando em texto no mesmo intervalo (avisa, não move)."""
    x, y, w, h = geometria(camada["params"], pasta_marca)
    saida = [a for a in [area.aviso_fora(cid, x, y, w, h)] if a]
    caixa = [x, y, x + w, y + h]
    for o in outras:
        if o["tipo"] != "texto" or not o.get("caixa"):
            continue
        no_tempo = o["inicio"] < camada["fim"] and camada["inicio"] < o["fim"]
        if no_tempo and area.sobrepoe(caixa, o["caixa"]):
            saida.append(f"A logo {cid} encosta no texto {o['id']} no mesmo intervalo: a área de proteção da logo "
                         "pede espaço livre em volta. Mude a posição de um dos dois.")
    return saida


# ------------------------------------------------------------------ variante auto


def luminosidade(base: Path, t: float, x: int, y: int, w: int, h: int) -> float:
    """YAVG (0–255) do vídeo base no instante t, dentro da caixa (cortada no quadro)."""
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(video.LARGURA, x + w), min(video.ALTURA, y + h)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return 0.0
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(base),
                        "-frames:v", "1", "-vf", f"crop={x1 - x0}:{y1 - y0}:{x0}:{y0},signalstats,"
                        "metadata=mode=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"lavfi\.signalstats\.YAVG=([\d.]+)", r.stdout)
    if r.returncode != 0 or not m:
        raise video.ErroVideo(f"Não consegui medir a luminosidade do vídeo para a logo: {r.stderr.strip()[-300:]}")
    return float(m.group(1))


def variante_auto(yavg: float) -> str:
    return "colorida" if yavg > LIMIAR_YAVG else "branca"


# ------------------------------------------------------------------ ffmpeg


def args_entrada(png: Path, camada: dict) -> list[str]:
    duracao = camada["fim"] - camada["inicio"]
    return ["-loop", "1", "-framerate", str(video.FPS), "-t", f"{duracao:.3f}", "-i", str(png)]


def cadeia(k: int, camada: dict, w: int, h: int) -> str:
    """[k:v] -> [c{k}]: logo escalada, com entrada e saída, no tempo do vídeo montado."""
    return ",".join([f"[{k}:v]scale={w}:{h}:flags=lanczos", "format=rgba", *cauda(camada, w, h)]) + f"[c{k}]"


def cauda(camada: dict, w: int, h: int) -> list[str]:
    """Entrada, saída, opacidade e deslocamento no tempo de uma imagem rgba de w x h (logo e camada_midia)."""
    p = camada["params"]
    duracao = camada["fim"] - camada["inicio"]
    partes = []
    if p["entrada"] == "carimbo":
        pw, ph = 2 * round(w * CARIMBO / 2), 2 * round(h * CARIMBO / 2)
        # Tela de tamanho fixo (pw x ph, a logo no meio em 1x) e zoompan de 1.35x a 1x: no ffmpeg 7.1 (o da
        # imagem), o pad recusa quadros que mudam de tamanho, então o scale com eval=frame não serve.
        fator = f"{CARIMBO}-{CARIMBO - 1:.2f}*min(1,on/{video.FPS}/{ENTRADA_S})"
        partes += [f"pad={pw}:{ph}:(ow-iw)/2:(oh-ih)/2:color=black@0",
                   f"zoompan=z='{fator}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={pw}x{ph}:fps={video.FPS}"]
    entrada_s = {"corte": 0, "sobe": ENTRADA_S, "carimbo": 0, "fade": FADE_S}[p["entrada"]]
    saida_s = FADE_S if p["saida"] == "fade" else 0
    if entrada_s + saida_s > duracao:
        entrada_s, saida_s = (entrada_s * duracao / (entrada_s + saida_s), saida_s * duracao / (entrada_s + saida_s))
    if entrada_s:
        partes.append(f"fade=t=in:st=0:d={entrada_s:.3f}:alpha=1")
    if saida_s:
        partes.append(f"fade=t=out:st={duracao - saida_s:.3f}:d={saida_s:.3f}:alpha=1")
    if camada.get("opacidade", 1) < 1:
        partes.append(f"colorchannelmixer=aa={camada['opacidade']:.3f}")
    partes.append(f"setpts=PTS-STARTPTS+{camada['inicio']:.3f}/TB")
    return partes


def posicao_overlay(camada: dict, x: int, y: int, w: int, h: int) -> tuple[str, str]:
    """Expressões x e y do overlay (avaliadas por quadro)."""
    p, ini = camada["params"], camada["inicio"]
    if p["entrada"] == "carimbo":
        pw, ph = 2 * round(w * CARIMBO / 2), 2 * round(h * CARIMBO / 2)
        return str(x - (pw - w) // 2), str(y - (ph - h) // 2)
    if p["entrada"] == "sobe":
        return str(x), f"'{y}+{SOBE_PX}*(1-min(1,max(0,(t-{ini:.3f})/{ENTRADA_S})))'"
    return str(x), str(y)
