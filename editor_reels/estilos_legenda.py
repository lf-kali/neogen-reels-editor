"""Predefinições de estilo da legenda (parâmetro `estilo` da ferramenta legendar).

Só dados: para ajustar tamanho, cor ou contorno, mude aqui, sem mexer na lógica.
Valores em pixels do vídeo final (1080x1920). Cores em #RRGGBB, de editor_reels/marca.py.

borda:
  contorno  traço em volta das letras (`contorno` px) e sombra deslocada (`sombra` px).
  caixa     caixa atrás de cada linha; `contorno` vira o respiro da caixa.
animacao: nenhuma, pop (cresce de 85% a 100% em 90 ms) ou fade (aparece em 80 ms). Só na entrada da frase.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from . import marca


@dataclass(frozen=True)
class EstiloLegenda:
    fonte: str
    negrito: bool
    tamanho: int
    cor_texto: str
    cor_destaque: str | None  # None = sem destaque da palavra falada
    borda: Literal["contorno", "caixa"]
    cor_borda: str
    contorno: int
    sombra: int = 0
    cor_sombra: str = marca.PRETO
    opacidade_borda: float = 1.0  # 1 = opaco, 0 = transparente
    opacidade_sombra: float = 1.0
    animacao: Literal["nenhuma", "pop", "fade"] = "nenhuma"
    maiusculas: bool = False
    max_palavras: int | None = None  # None = o limite padrão do editor (config.Legenda)


ESTILOS: dict[str, EstiloLegenda] = {
    "neogen": EstiloLegenda(
        fonte=marca.FONTE_TITULO, negrito=True, tamanho=76,
        cor_texto=marca.BRANCO, cor_destaque=marca.AMARELO_SOL,
        borda="contorno", cor_borda=marca.GRAFITE, contorno=6, sombra=0,
        animacao="pop",
    ),
    "caixa": EstiloLegenda(
        fonte=marca.FONTE_TEXTO, negrito=True, tamanho=64,
        cor_texto=marca.BRANCO, cor_destaque=marca.AMARELO_SOL,
        borda="caixa", cor_borda=marca.AZUL, opacidade_borda=0.9, contorno=14,
        animacao="fade",
    ),
    "classico": EstiloLegenda(
        fonte=marca.FONTE_TEXTO_SEMINEGRITO, negrito=False, tamanho=62,
        cor_texto=marca.BRANCO, cor_destaque=None,
        borda="contorno", cor_borda=marca.PRETO, contorno=4, sombra=2, opacidade_sombra=0.6,
    ),
    "impacto": EstiloLegenda(
        fonte=marca.FONTE_IMPACTO, negrito=True, tamanho=88,  # Black é mais larga: 88 ~ o 96 de antes
        cor_texto=marca.BRANCO, cor_destaque=marca.AMARELO_SOL,  # azul tinha pouco contraste no grafite
        borda="contorno", cor_borda=marca.GRAFITE, contorno=8,
        animacao="pop", maiusculas=True, max_palavras=2,
    ),
}

NOMES = tuple(ESTILOS)
# Cor do destaque quando destacar_palavra=True num estilo que não tem destaque próprio (classico).
DESTAQUE_PADRAO = marca.AMARELO_SOL
