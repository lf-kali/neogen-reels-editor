"""Área segura e grade de posições das camadas de texto e de logo (fase 4).

Área segura (decisão do Kali, 16/12/2026): a do guia de anúncios da Meta nos lados (65 px) e no
topo (269 px) e, na base, o mesmo limite da legenda (termina em y=1360, MarginV 560).

posicao é um nome da grade (encaixado na área segura) ou {x, y} em px: o canto de cima à esquerda
da caixa da camada (a caixa do texto inclui o fundo, quando há). Valor explícito é respeitado à
risca (decisão do Kali, 16/12/2026): nada é empurrado, só sai um aviso se a caixa passar da área.
"""

from __future__ import annotations

from . import legenda, video

LADO = legenda.LADO_LIVRE
TOPO = legenda.TOPO_LIVRE
BASE = video.ALTURA - legenda.MARGEM_BASE  # 1360
X0, X1, Y0, Y1 = LADO, video.LARGURA - LADO, TOPO, BASE
LARGURA_UTIL, ALTURA_UTIL = X1 - X0, Y1 - Y0
GRADE = ("topo-esq", "topo", "topo-dir", "meio-esq", "meio", "meio-dir", "base-esq", "base", "base-dir")


def eh_grade(posicao) -> bool:
    return isinstance(posicao, str)


def validar_posicao(posicao) -> None:
    if isinstance(posicao, str):
        if posicao not in GRADE:
            raise ValueError(f"posicao {posicao!r} não existe. Use {', '.join(GRADE)} ou {{x, y}} em px.")
        return
    if not isinstance(posicao, dict) or set(posicao) != {"x", "y"}:
        raise ValueError("posicao em px é {x, y} (canto de cima à esquerda da camada, no quadro de 1080x1920).")
    for eixo, limite in (("x", video.LARGURA), ("y", video.ALTURA)):
        valor = posicao[eixo]
        if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not -limite <= valor <= 2 * limite:
            raise ValueError(f"posicao.{eixo} precisa ser um número em px (veio {valor!r}).")


def alinhamento_da_grade(posicao) -> str:
    """Alinhamento padrão das linhas: segue o lado da grade (centro para {x, y})."""
    if isinstance(posicao, str) and posicao.endswith("-esq"):
        return "esquerda"
    if isinstance(posicao, str) and posicao.endswith("-dir"):
        return "direita"
    return "centro"


def posicionar(posicao, largura: float, altura: float) -> tuple[int, int]:
    """Canto de cima à esquerda (x, y) da caixa. Grade: encaixada na área segura (centralizada nela
    quando é maior que a área); {x, y}: o valor pedido."""
    if not isinstance(posicao, str):
        return round(posicao["x"]), round(posicao["y"])
    vertical, _, lado = posicao.partition("-")
    if lado == "esq":
        x = X0
    elif lado == "dir":
        x = X1 - largura
    else:
        x = (video.LARGURA - largura) / 2
    if vertical == "topo":
        y = Y0
    elif vertical == "base":
        y = Y1 - altura
    else:
        y = (Y0 + Y1 - altura) / 2
    if largura > LARGURA_UTIL:
        x = (video.LARGURA - largura) / 2
    if altura > ALTURA_UTIL:
        y = (Y0 + Y1 - altura) / 2
    return round(x), round(y)


def lados_fora(x: float, y: float, largura: float, altura: float) -> list[str]:
    lados = []
    if x < X0:
        lados.append(f"esquerda (começa em x={round(x)}, a área começa em {X0})")
    if x + largura > X1:
        lados.append(f"direita (vai até x={round(x + largura)}, a área vai até {X1})")
    if y < Y0:
        lados.append(f"topo (começa em y={round(y)}, a área começa em {Y0})")
    if y + altura > Y1:
        lados.append(f"base (vai até y={round(y + altura)}, a área vai até {Y1})")
    return lados


def aviso_fora(cid: str, x: float, y: float, largura: float, altura: float) -> str | None:
    lados = lados_fora(x, y, largura, altura)
    if not lados:
        return None
    return (f"A camada {cid} passa da área segura (a interface do Instagram pode cobrir): "
            + "; ".join(lados) + ".")


def sobrepoe(a: list[float], b: list[float]) -> bool:
    """Caixas [x0, y0, x1, y1] que se tocam."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
