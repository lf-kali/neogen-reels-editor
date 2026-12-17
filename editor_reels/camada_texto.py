"""camada_texto (fase 4): texto por cima do vídeo, desenhado pelo libass na passada do compor.

Decisão do Kali (16/12/2026): texto e logo pelo ffmpeg, não pelo motor HTML. O libass desenha a cor
mas não grava transparência; por isso, com mescla normal o texto é queimado direto no vídeo e, com
as outras mesclas, sai em duas passadas (cor e máscara) juntadas com alphamerge.

Medidas:
- tamanho é o tamanho da fonte em px no sentido do CSS (o "em"). O libass mede pela altura total da
  fonte (ascendente + descendente do Windows), que muda de arquivo para arquivo: o tamanho do .ass é
  px * FATOR da fonte. A largura de cada linha é medida com o Pillow no mesmo arquivo de fonte.
- a caixa da camada é o bloco de texto (linhas de altura px * FATOR), mais o contorno e, com fundo,
  o padding de 24 px. posicao (grade ou {x, y}) diz onde fica o canto de cima à esquerda dela.
- tamanho por nome (pequeno, medio, grande, gigante) diminui sozinho até 48 px quando a caixa não
  cabe na área segura e avisa em ajustes; tamanho em px é respeitado à risca (só avisa).
"""

from __future__ import annotations

import re
import shutil
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import area, legenda, motor_html, video

TAMANHOS = {"pequeno": 48, "medio": 72, "grande": 110, "gigante": 170}
TAMANHO_MIN_AUTO = TAMANHOS["pequeno"]
TAMANHO_PX = (16, 400)
PESOS = (400, 600, 800)
FONTES_TEXTO = ("inter", "space-grotesk")
# Tokens de cor do design system (os mesmos do kit.js).
CORES = {"branco": "#FFFFFF", "grafite": "#1B1A18", "papel": "#FCFAF6", "primary": "#1F4FC8", "sol": "#FFC93C"}
CONTORNOS = ("nenhum", "grafite")
FUNDOS = ("nenhum", "caixa", "faixa")
ENTRADAS = ("corte", "sobe", "carimbo", "fade")
SAIDAS = ("corte", "fade")
ALINHAMENTOS = ("esquerda", "centro", "direita")
MAX_TEXTO = 120
PADDING, RAIO = 24, 12
LARGURA_MAX = (100, 1080)
ENTRADA_MS, FADE_MS, SOBE_PX = 170, 250, 40

PADROES = {
    "tamanho": "grande", "peso": 800, "fonte": "inter", "posicao": "meio", "alinhamento": None,
    "largura_max": None, "cor": "branco", "contorno": "grafite", "fundo": "nenhum", "cor_fundo": "grafite",
    "entrada": "sobe", "saida": "corte", "destaque": None,
}
CAMPOS = ("texto", *PADROES)


@dataclass(frozen=True)
class Fonte:
    nome_ass: str  # nome que o libass procura
    arquivo: str
    fator: float  # (usWinAscent + usWinDescent) / unitsPerEm: tamanho do .ass = px * fator
    de_fontes: bool  # True: fontes/ (TTF da legenda); False: editor_reels/motor/fontes/


# Métricas lidas dos arquivos (tabela OS/2 e head) em 16/12/2026; o teste de medida confere contra o
# desenho do libass. A Inter 400 do motor (subset) tem métricas do Windows maiores que as TTF.
FONTES = {
    ("inter", 400): Fonte("Inter", "Inter-Regular.woff2", (2269 + 660) / 2048, False),
    ("inter", 600): Fonte("Inter SemiBold", "Inter-SemiBold.ttf", (1984 + 494) / 2048, True),
    ("inter", 800): Fonte("Inter ExtraBold", "Inter-ExtraBold.ttf", (1984 + 494) / 2048, True),
    # Só existe a 700; o arquivo traz o nome de família "Space Grotesk Light" (o desenho é o Bold).
    ("space-grotesk", 700): Fonte("Space Grotesk Light", "SpaceGrotesk-Bold.woff2", (1150 + 292) / 1000, False),
}
PASTA_FONTES_CAMADAS = "fontes-camadas"


def fonte_de(params: dict) -> Fonte:
    if params["fonte"] == "space-grotesk":
        return FONTES[("space-grotesk", 700)]
    return FONTES[("inter", params["peso"])]


def caminho_fonte(f: Fonte, pasta_fontes: Path) -> Path:
    caminho = (Path(pasta_fontes) if f.de_fontes else motor_html.FONTES_MOTOR) / f.arquivo
    if not caminho.is_file():
        raise ValueError(f"Fonte {f.arquivo} não encontrada em {caminho.parent}.")
    return caminho


def preparar_fontes(pasta_fontes: Path, destino: Path) -> Path:
    """Pasta de fontes só das camadas (fontsdir do libass), separada de fontes/: uma Inter 400 lá poderia
    ganhar da Bold na busca da legenda."""
    pasta = Path(destino) / PASTA_FONTES_CAMADAS
    pasta.mkdir(parents=True, exist_ok=True)
    for f in FONTES.values():
        alvo = pasta / f.arquivo
        if not alvo.exists():
            shutil.copyfile(caminho_fonte(f, pasta_fontes), alvo)
    return pasta


# ------------------------------------------------------------------ parâmetros


def _escolha(nome: str, valor, opcoes) -> None:
    if valor not in opcoes:
        raise ValueError(f"{nome} {valor!r} não existe. Use um destes: {', '.join(map(str, opcoes))}.")


def _comparavel(palavra: str) -> str:
    sem_acento = unicodedata.normalize("NFD", palavra.casefold())
    return re.sub(r"[^\w]", "", "".join(c for c in sem_acento if unicodedata.category(c) != "Mn"))


def validar(p: dict) -> None:
    texto = p["texto"]
    if not isinstance(texto, str) or not texto.strip():
        raise ValueError("A camada de texto precisa de texto.")
    if len(texto) > MAX_TEXTO:
        raise ValueError(f"O texto passa de {MAX_TEXTO} caracteres ({len(texto)}).")
    tam = p["tamanho"]
    if isinstance(tam, str):
        _escolha("tamanho", tam, TAMANHOS)
    elif isinstance(tam, bool) or not isinstance(tam, (int, float)) or not TAMANHO_PX[0] <= tam <= TAMANHO_PX[1]:
        raise ValueError(f"tamanho em px vai de {TAMANHO_PX[0]} a {TAMANHO_PX[1]} (ou pequeno, medio, grande, gigante).")
    _escolha("peso", p["peso"], PESOS)
    _escolha("fonte", p["fonte"], FONTES_TEXTO)
    area.validar_posicao(p["posicao"])
    if p["alinhamento"] is not None:
        _escolha("alinhamento", p["alinhamento"], ALINHAMENTOS)
    lm = p["largura_max"]
    if lm is not None and (isinstance(lm, bool) or not isinstance(lm, (int, float))
                           or not LARGURA_MAX[0] <= lm <= LARGURA_MAX[1]):
        raise ValueError(f"largura_max vai de {LARGURA_MAX[0]} a {LARGURA_MAX[1]} px.")
    _escolha("cor", p["cor"], CORES)
    _escolha("cor_fundo", p["cor_fundo"], CORES)
    _escolha("contorno", p["contorno"], CONTORNOS)
    _escolha("fundo", p["fundo"], FUNDOS)
    _escolha("entrada", p["entrada"], ENTRADAS)
    _escolha("saida", p["saida"], SAIDAS)
    if p["cor"] == "sol" and p["fundo"] == "nenhum":
        raise ValueError("Texto inteiro em amarelo-sol só com fundo (caixa ou faixa): a marca deixa o amarelo "
                         "solto só para a palavra de destaque. Use destaque para uma palavra em amarelo, ou "
                         "ponha fundo.")
    if p["fundo"] != "nenhum" and p["cor"] == p["cor_fundo"]:
        raise ValueError(f"O texto e o fundo estão na mesma cor ({p['cor']}): o texto some.")
    if p["destaque"] is not None:
        if not isinstance(p["destaque"], str) or len(p["destaque"].split()) != 1:
            raise ValueError(f"O destaque é uma palavra só (veio {p['destaque']!r}).")
        if p["cor"] == "sol" or (p["fundo"] != "nenhum" and p["cor_fundo"] == "sol"):
            raise ValueError("O destaque sai em amarelo-sol, e o texto ou o fundo já está em sol: ele não aparece.")
        alvo = _comparavel(p["destaque"])
        if not any(_comparavel(w) == alvo for w in texto.split()):
            raise ValueError(f"A palavra de destaque {p['destaque']!r} não está no texto.")


def _sem(atual: dict | None, restaurar) -> dict:
    """Os parâmetros atuais menos os que voltam ao padrão."""
    return {k: v for k, v in (atual or {}).items() if k not in restaurar}


def normalizar(parcial: dict, atual: dict | None = None, restaurar=()) -> dict:
    """Parâmetros completos: os informados por cima dos atuais (edição) ou dos padrões (camada nova).
    Os campos em restaurar ignoram o valor atual e voltam ao padrão."""
    desconhecidos = set(parcial) - set(CAMPOS)
    if desconhecidos:
        raise ValueError(f"Parâmetro(s) que a camada de texto não conhece: {', '.join(sorted(desconhecidos))}.")
    base = {**PADROES, **_sem(atual, restaurar)}
    p = {**{k: base.get(k) for k in CAMPOS}, **parcial}
    if p.get("texto") is None:
        raise ValueError("A camada de texto precisa de texto.")
    validar(p)
    return p


# ------------------------------------------------------------------ medida


@dataclass(frozen=True)
class Layout:
    px: float  # tamanho final da fonte (em px)
    linhas: tuple[str, ...]
    caixa: tuple[int, int, int, int]  # x0, y0, x1, y1 da camada (fundo incluído)
    texto: tuple[int, int, int, int]  # x0, y0, x1, y1 do bloco de texto
    contorno: int
    ajustes: tuple[str, ...]


@lru_cache(maxsize=64)
def _fonte_pillow(caminho: str, px: float):
    from PIL import ImageFont

    return ImageFont.truetype(caminho, size=max(1, round(px)))


def _largura(caminho: str, px: float, texto: str) -> float:
    # A medida é no tamanho inteiro mais próximo, escalada para o px pedido (o Pillow só aceita inteiro).
    return _fonte_pillow(caminho, px).getlength(texto) * px / max(1, round(px))


def quebrar(texto: str, caminho: str, px: float, largura: float) -> list[str]:
    """Quebra em linhas que cabem na largura (palavra maior que a largura fica sozinha). \\n quebra a linha."""
    linhas = []
    for paragrafo in texto.split("\n"):
        atual = ""
        for palavra in paragrafo.split():
            tentativa = f"{atual} {palavra}" if atual else palavra
            if atual and _largura(caminho, px, tentativa) > largura:
                linhas.append(atual)
                atual = palavra
            else:
                atual = tentativa
        linhas.append(atual)
    return linhas


def contorno_px(p: dict, px: float) -> int:
    return 0 if p["contorno"] == "nenhum" else max(2, round(px * 0.05))


def _medir(p: dict, pasta_fontes: Path, px: float) -> tuple[list[str], float, float, int, int, int]:
    f = fonte_de(p)
    caminho = str(caminho_fonte(f, pasta_fontes))
    bord = contorno_px(p, px)
    pad_h = PADDING if p["fundo"] == "caixa" else 0
    pad_v = PADDING if p["fundo"] != "nenhum" else 0
    largura = p["largura_max"] if p["largura_max"] is not None else area.LARGURA_UTIL - 2 * (pad_h + bord)
    linhas = quebrar(p["texto"], caminho, px, largura)
    tw = max(_largura(caminho, px, l) for l in linhas)
    th = len(linhas) * px * f.fator
    return linhas, tw, th, bord, pad_h, pad_v


def medir(p: dict, pasta_fontes: Path) -> Layout:
    auto = isinstance(p["tamanho"], str)
    px = float(TAMANHOS[p["tamanho"]] if auto else p["tamanho"])
    pedido = px
    while True:
        linhas, tw, th, bord, pad_h, pad_v = _medir(p, pasta_fontes, px)
        cw, ch = tw + 2 * (pad_h + bord), th + 2 * (pad_v + bord)
        cabe = cw <= area.LARGURA_UTIL and ch <= area.ALTURA_UTIL
        if cabe or not auto or px <= TAMANHO_MIN_AUTO:
            break
        px = max(TAMANHO_MIN_AUTO, px - 2)
    ajustes = [f"fonte reduzida de {pedido:g} para {px:g} px para caber na área segura"] if px < pedido else []
    if p["fundo"] == "faixa":
        # A faixa vai de borda a borda; a grade posiciona o texto e a altura da faixa.
        tx, y = area.posicionar(p["posicao"], tw + 2 * bord, ch)
        caixa = (0, y, video.LARGURA, round(y + ch))
        texto = (tx + bord, y + pad_v + bord, round(tx + bord + tw), round(y + pad_v + bord + th))
    else:
        x, y = area.posicionar(p["posicao"], cw, ch)
        caixa = (x, y, round(x + cw), round(y + ch))
        texto = (x + pad_h + bord, y + pad_v + bord, round(x + pad_h + bord + tw), round(y + pad_v + bord + th))
    return Layout(px=px, linhas=tuple(linhas), caixa=caixa, texto=texto, contorno=bord, ajustes=tuple(ajustes))


def avisos(cid: str, p: dict, lay: Layout) -> list[str]:
    saida = []
    x0, y0, x1, y1 = lay.texto if p["fundo"] == "faixa" else lay.caixa
    aviso = area.aviso_fora(cid, x0 - lay.contorno, y0 - lay.contorno, x1 - x0 + 2 * lay.contorno,
                            y1 - y0 + 2 * lay.contorno) if p["fundo"] == "faixa" else area.aviso_fora(
        cid, x0, y0, x1 - x0, y1 - y0)
    if aviso:
        saida.append(aviso)
    if isinstance(p["tamanho"], str) and lay.px <= TAMANHO_MIN_AUTO and (
            lay.caixa[2] - lay.caixa[0] > area.LARGURA_UTIL and p["fundo"] != "faixa"
            or lay.caixa[3] - lay.caixa[1] > area.ALTURA_UTIL):
        saida.append(f"A camada {cid} não coube na área segura nem com a fonte em {TAMANHO_MIN_AUTO} px: "
                     "encurte o texto ou quebre as linhas.")
    return saida


# ------------------------------------------------------------------ .ass


def _cor_ass(hex_: str) -> str:
    return f"&H{legenda.hex_para_ass(hex_)[4:]}&"


def _ms(segundos: float) -> int:
    return round(segundos * 1000)


def _retangulo(w: float, h: float, r: float) -> str:
    """Desenho do libass (\\p1) de um retângulo w x h com cantos de raio r (curvas de Bézier)."""
    w, h = round(w), round(h)
    r = max(0, min(r, w / 2, h / 2))
    if r == 0:
        return f"m 0 0 l {w} 0 l {w} {h} l 0 {h}"
    c = round(r * 0.4477)  # 1 - 0.5523: ponto de controle da curva de 90 graus
    r = round(r)
    return (f"m {r} 0 l {w - r} 0 b {w - c} 0 {w} {c} {w} {r} l {w} {h - r} b {w} {h - c} {w - c} {h} {w - r} {h} "
            f"l {r} {h} b {c} {h} 0 {h - c} 0 {h - r} l 0 {r} b 0 {c} {c} 0 {r} 0")


def _animacao(p: dict, x: int, y: int, duracao: float) -> str:
    """Tags de posição e de entrada/saída (iguais no fundo e no texto, para andarem juntos)."""
    entrada_ms = {"corte": 0, "sobe": ENTRADA_MS, "carimbo": 0, "fade": FADE_MS}[p["entrada"]]
    saida_ms = FADE_MS if p["saida"] == "fade" else 0
    total = _ms(duracao)
    if entrada_ms + saida_ms > total:  # camada curta: as duas animações dividem o tempo
        entrada_ms, saida_ms = (entrada_ms * total // max(1, entrada_ms + saida_ms),
                                saida_ms * total // max(1, entrada_ms + saida_ms))
    if p["entrada"] == "sobe":
        tags = f"\\move({x},{y + SOBE_PX},{x},{y},0,{min(ENTRADA_MS, total)})"
    else:
        tags = f"\\pos({x},{y})"
    if p["entrada"] == "carimbo":
        tags += f"\\fscx135\\fscy135\\t(0,{min(ENTRADA_MS, total)},\\fscx100\\fscy100)"
    if entrada_ms or saida_ms:
        tags += f"\\fad({entrada_ms},{saida_ms})"
    return tags


def _alfa(opacidade: float) -> str:
    if opacidade >= 1:
        return ""
    a = f"&H{round(255 * (1 - opacidade)):02X}&"
    return f"\\1a{a}\\3a{a}"


def _texto_com_destaque(p: dict, linhas: tuple[str, ...], cor: str, mascara: bool) -> str:
    alvo = _comparavel(p["destaque"]) if p["destaque"] else None
    achou, saida = False, []
    for linha in linhas:
        palavras = []
        for w in linha.split():
            e = legenda.escapar_texto(w)
            if alvo and not achou and not mascara and _comparavel(w) == alvo:
                achou = True
                e = f"{{\\1c{_cor_ass(CORES['sol'])}}}{e}{{\\1c{cor}}}"
            palavras.append(e)
        saida.append(" ".join(palavras))
    return "\\N".join(saida)


def gerar_ass(camada: dict, lay: Layout, mascara: bool = False) -> str:
    """.ass da camada (tempos do vídeo montado). mascara=True: tudo em branco (a máscara de
    transparência para as mesclas que não são normal)."""
    p, f = camada["params"], fonte_de(camada["params"])
    branco = _cor_ass("#FFFFFF")
    cor = branco if mascara else _cor_ass(CORES[p["cor"]])
    cor_contorno = branco if mascara else _cor_ass(CORES["grafite"])
    cor_fundo = branco if mascara else _cor_ass(CORES[p["cor_fundo"]])
    tam_ass = round(lay.px * f.fator, 2)
    ini, fim = legenda._tempo_ass(camada["inicio"]), legenda._tempo_ass(camada["fim"])
    duracao = camada["fim"] - camada["inicio"]
    alfa = _alfa(camada.get("opacidade", 1.0))
    linhas = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {video.LARGURA}", f"PlayResY: {video.ALTURA}",
        "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        f"Style: T,{f.nome_ass},{tam_ass},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,"
        f"{lay.contorno},0,7,0,0,0,1",
        "Style: F,Inter,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if p["fundo"] != "nenhum":
        x0, y0, x1, y1 = lay.caixa
        raio = RAIO if p["fundo"] == "caixa" else 0
        linhas.append(f"Dialogue: 0,{ini},{fim},F,,0,0,0,,{{\\an7{_animacao(p, x0, y0, duracao)}"
                      f"\\1c{cor_fundo}{alfa}\\bord0\\shad0\\p1}}{_retangulo(x1 - x0, y1 - y0, raio)}")
    alinhamento = p["alinhamento"] or area.alinhamento_da_grade(p["posicao"])
    tx0, ty0, tx1, _ = lay.texto
    an, x = {"esquerda": (7, tx0), "centro": (8, round((tx0 + tx1) / 2)), "direita": (9, tx1)}[alinhamento]
    contorno = f"\\3c{cor_contorno}" if lay.contorno else ""
    linhas.append(f"Dialogue: 1,{ini},{fim},T,,0,0,0,,{{\\an{an}{_animacao(p, x, ty0, duracao)}\\1c{cor}"
                  f"{contorno}{alfa}}}{_texto_com_destaque(p, lay.linhas, cor, mascara)}")
    return "\n".join(linhas) + "\n"


def resumo_layout(lay: Layout) -> dict:
    return {"tamanho_px": lay.px, "linhas": list(lay.linhas), "caixa": list(lay.caixa)}
